"""Isolated MapAnything inference worker.

Run only inside the dedicated MapAnything Python environment. The web server
communicates with this process through JSON status files; heavyweight imports
are intentionally deferred until inference starts.
"""
from __future__ import annotations

import argparse
import json
import os
import traceback
from pathlib import Path


def write_status(path: Path, **values) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    current = {}
    if path.is_file():
        try:
            current = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
    current.update(values)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temp, path)


def _numpy(value):
    import numpy as np
    if hasattr(value, "detach"):
        value = value.detach().float().cpu().numpy()
    return np.asarray(value)


def _batch_first(value):
    arr = _numpy(value)
    if arr.ndim and arr.shape[0] == 1:
        arr = arr[0]
    return arr


def _rgb_image(value, fallback_path, width, height):
    import numpy as np
    from PIL import Image
    if value is not None:
        arr = _batch_first(value)
        if arr.ndim == 3 and arr.shape[0] in (3, 4) and arr.shape[-1] not in (3, 4):
            arr = np.moveaxis(arr, 0, -1)
        if arr.ndim == 3 and arr.shape[-1] >= 3:
            arr = arr[..., :3]
            if np.issubdtype(arr.dtype, np.floating):
                if float(np.nanmax(arr)) <= 1.5:
                    arr = arr * 255.0
            arr = np.nan_to_num(arr, nan=0.0, posinf=255.0, neginf=0.0)
            return np.asarray(Image.fromarray(np.clip(arr, 0, 255).astype("uint8")).resize(
                (width, height), Image.Resampling.BILINEAR))
    with Image.open(fallback_path) as image:
        return np.asarray(image.convert("RGB").resize((width, height), Image.Resampling.BILINEAR))


def mesh_from_prediction(prediction, fallback_path: Path, stride: int = 2):
    """Convert one MapAnything dense world-space prediction to a colored surface."""
    import numpy as np
    import trimesh

    points = _batch_first(prediction["pts3d"])
    if points.ndim != 3 or points.shape[-1] != 3:
        raise ValueError("MapAnything retornou pts3d em formato inesperado.")
    points = points[::stride, ::stride, :]
    height, width = points.shape[:2]

    mask_value = prediction.get("mask")
    if mask_value is None:
        valid = np.ones((height, width), dtype=bool)
    else:
        valid = _batch_first(mask_value)
        if valid.ndim == 3 and valid.shape[-1] == 1:
            valid = valid[..., 0]
        if valid.ndim == 3 and valid.shape[0] == 1:
            valid = valid[0]
        valid = np.asarray(valid, dtype=bool)[::stride, ::stride]
    valid &= np.isfinite(points).all(axis=-1)

    conf_value = prediction.get("conf")
    confidence = None
    if conf_value is not None:
        confidence = _batch_first(conf_value)
        if confidence.ndim == 3 and confidence.shape[-1] == 1:
            confidence = confidence[..., 0]
        if confidence.ndim == 3 and confidence.shape[0] == 1:
            confidence = confidence[0]
        confidence = np.asarray(confidence, dtype=float)[::stride, ::stride]
        valid &= np.isfinite(confidence) & (confidence > 0)

    if valid.shape != (height, width):
        raise ValueError("A máscara de validade não corresponde à geometria.")

    # OpenCV camera/world axes -> Three.js convention (Y up, forward -Z).
    vertices_grid = points.copy()
    vertices_grid[..., 1] *= -1.0
    vertices_grid[..., 2] *= -1.0
    vertices = vertices_grid.reshape(-1, 3)
    flat_valid = valid.reshape(-1)

    image = _rgb_image(prediction.get("img_no_norm"), fallback_path, width, height)
    colors = image.reshape(-1, 3)
    colors = np.column_stack((colors, np.full(len(colors), 255, dtype=np.uint8)))

    if width < 2 or height < 2:
        raise ValueError("Resolução insuficiente para gerar superfície.")
    tl = np.arange((height - 1) * (width - 1)).reshape(height - 1, width - 1)
    tr = tl + 1
    bl = tl + width
    br = bl + 1
    cell_valid = (flat_valid[tl] & flat_valid[tr] & flat_valid[bl] & flat_valid[br])
    faces_a = np.stack((tl, bl, tr), axis=-1)[cell_valid]
    faces_b = np.stack((tr, bl, br), axis=-1)[cell_valid]
    faces = np.concatenate((faces_a, faces_b), axis=0)
    if not len(faces):
        raise ValueError("Nenhuma célula válida restou após aplicar a máscara/confiança.")

    # Retain only vertices used by faces; remap indices to keep GLB compact.
    used = np.unique(faces.reshape(-1))
    remap = np.full(len(vertices), -1, dtype=np.int64)
    remap[used] = np.arange(len(used))
    mesh = trimesh.Trimesh(
        vertices=vertices[used],
        faces=remap[faces],
        vertex_colors=colors[used],
        process=False,
    )
    mesh.remove_unreferenced_vertices()
    return mesh, {
        "width": int(width),
        "height": int(height),
        "vertices": int(len(mesh.vertices)),
        "triangles": int(len(mesh.faces)),
        "valid_pixel_ratio": round(float(valid.mean()), 5),
        "confidence_mean": round(float(np.nanmean(confidence[valid])), 5)
            if confidence is not None and valid.any() else None,
    }


def run(args):
    import numpy as np
    import torch
    import trimesh
    from PIL import Image
    from mapanything.models import MapAnything
    from mapanything.utils.image import load_images

    input_dir = Path(args.input_dir).resolve()
    output_dir = Path(args.output_dir).resolve()
    status_path = output_dir / "status.json"
    output_dir.mkdir(parents=True, exist_ok=True)
    images = sorted(p for p in input_dir.iterdir() if p.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"})
    if len(images) < 2:
        raise ValueError("MapAnything exige pelo menos duas imagens nesta integração.")
    if len(images) > 30:
        raise ValueError("O limite desta integração é de 30 imagens por tarefa.")

    device = "cuda" if torch.cuda.is_available() else "cpu"
    write_status(status_path, status="running", stage="loading", progress=5,
                 message="Carregando MapAnything e pesos oficiais.", device=device,
                 model_id=args.model_id, image_count=len(images))
    model = MapAnything.from_pretrained(args.model_id).to(device)
    model.eval()

    write_status(status_path, stage="preprocessing", progress=20,
                 message="Preparando fotografias e vistas.")
    views = load_images(
        folder_or_list=[str(p) for p in images],
        resolution_set=518,
        norm_type="dinov2",
        patch_size=14,
    )

    write_status(status_path, stage="inference", progress=35,
                 message="Estimando geometria métrica, câmeras e confiança.")
    use_amp = device == "cuda"
    amp_dtype = "bf16" if use_amp and torch.cuda.is_bf16_supported() else "fp16"
    with torch.inference_mode():
        predictions = model.infer(
            views,
            memory_efficient_inference=True,
            minibatch_size=1,
            use_amp=use_amp,
            amp_dtype=amp_dtype,
            apply_mask=True,
            mask_edges=True,
            apply_confidence_mask=True,
            confidence_percentile=10,
        )

    if len(predictions) != len(images):
        raise RuntimeError(
            f"Quantidade de previsões ({len(predictions)}) diferente das imagens ({len(images)})."
        )

    scene = trimesh.Scene()
    view_reports = []
    for index, (prediction, image_path) in enumerate(zip(predictions, images)):
        write_status(status_path, stage="mesh", progress=60 + int(30 * index / max(1, len(images))),
                     message=f"Construindo superfície da vista {index + 1}/{len(images)}.")
        mesh, report = mesh_from_prediction(prediction, image_path, stride=args.stride)
        scene.add_geometry(mesh, node_name=f"mapanything_view_{index + 1}",
                           geom_name=f"surface_{index + 1}")
        report["image"] = image_path.name
        for key in ("camera_poses", "intrinsics", "metric_scaling_factor"):
            if key in prediction:
                value = _batch_first(prediction[key])
                report[key] = np.asarray(value).tolist()
        view_reports.append(report)

    glb_path = output_dir / "mapanything_scene.glb"
    glb_path.write_bytes(scene.export(file_type="glb"))
    metadata = {
        "engine": "MapAnything",
        "model_id": args.model_id,
        "device": device,
        "license": "Apache-2.0 checkpoint variant",
        "input_count": len(images),
        "coordinate_conversion": "OpenCV XYZ -> Three.js X,-Y,-Z",
        "views": view_reports,
        "total_vertices": sum(item["vertices"] for item in view_reports),
        "total_triangles": sum(item["triangles"] for item in view_reports),
        "limitations": [
            "As superfícies das vistas são mantidas como componentes separados; não há fusão TSDF/ICP nesta etapa.",
            "Áreas não observadas ou ocultas não são recuperadas automaticamente.",
            "O GLB é um resultado candidato e não substitui o cenário original.",
        ],
    }
    metadata_path = output_dir / "mapanything_metadata.json"
    metadata_path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    write_status(status_path, status="completed", stage="completed", progress=100,
                 message="Reconstrução MapAnything concluída.",
                 artifact_file=glb_path.name, metadata_file=metadata_path.name,
                 report=metadata)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input-dir", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--model-id", default="facebook/map-anything-apache")
    parser.add_argument("--stride", type=int, default=2)
    args = parser.parse_args()
    status_path = Path(args.output_dir).resolve() / "status.json"
    try:
        if args.stride < 1 or args.stride > 8:
            raise ValueError("stride deve estar entre 1 e 8.")
        run(args)
    except Exception as exc:
        write_status(status_path, status="failed", stage="failed", progress=0,
                     message=f"{type(exc).__name__}: {exc}",
                     traceback=traceback.format_exc()[-12000:])


if __name__ == "__main__":
    main()
