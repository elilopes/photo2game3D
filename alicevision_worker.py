"""Run Meshroom's AliceVision photogrammetry pipeline and publish a textured GLB candidate."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import traceback
import zipfile
from pathlib import Path


def write_status(path: Path, **values) -> None:
    current = {}
    if path.is_file():
        try:
            current = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
    current.update(values, updated_at=time.time())
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temp, path)


def find_mesh(output: Path) -> Path:
    candidates = []
    preferred = ("texturedMesh.obj", "mesh.obj", "texturedMesh.ply", "mesh.ply")
    for name in preferred:
        candidates.extend(output.rglob(name))
    if not candidates:
        candidates = [p for p in output.rglob("*") if p.suffix.lower() in {".obj", ".ply"} and p.is_file()]
    if not candidates:
        raise RuntimeError("AliceVision terminou sem produzir uma malha OBJ/PLY. Verifique meshroom.log e os nós que falharam.")
    # Prefer textured OBJ, then the largest mesh candidate.
    candidates.sort(key=lambda p: (p.name.lower() == "texturedmesh.obj", p.stat().st_size), reverse=True)
    return candidates[0]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input-dir", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--meshroom-batch", required=True)
    args = parser.parse_args()
    input_dir, output_dir = Path(args.input_dir), Path(args.output_dir)
    status_path = output_dir / "status.json"
    try:
        import trimesh
        image_count = len([p for p in input_dir.iterdir() if p.is_file()])
        if image_count < 2:
            raise ValueError("São necessárias pelo menos duas fotografias.")
        graph = output_dir / "photogrammetry.mg"
        command = [
            args.meshroom_batch, "--pipeline", "photogrammetry", "--input", str(input_dir), "--output", str(output_dir),
            "--save", str(graph), "--forceCompute",
        ]
        write_status(status_path, status="running", stage="photogrammetry", progress=5,
                     message="Executando Structure-from-Motion, Depth Maps, Meshing e Texturing.",
                     image_count=image_count)
        log_path = output_dir.parent / "meshroom.log"
        timeout = max(600, int(os.environ.get("PHOTO2GAME_ALICEVISION_TIMEOUT", "28800")))
        with log_path.open("a", encoding="utf-8") as log:
            process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT,
                                       stdin=subprocess.DEVNULL, env=os.environ.copy())
            started = time.monotonic()
            last_progress = 5
            while process.poll() is None:
                elapsed = time.monotonic() - started
                if elapsed > timeout:
                    process.kill()
                    raise TimeoutError(f"Tempo limite do AliceVision excedido ({timeout} segundos).")
                # Meshroom does not expose a stable machine-readable progress API in batch mode.
                progress = min(90, 5 + int(elapsed / max(timeout, 1) * 85))
                if progress != last_progress:
                    write_status(status_path, status="running", stage="photogrammetry",
                                 progress=progress, message=f"Pipeline AliceVision em execução ({int(elapsed // 60)} min).")
                    last_progress = progress
                time.sleep(2)
            if process.returncode != 0:
                tail = log_path.read_text(encoding="utf-8", errors="replace")[-3000:]
                raise RuntimeError(f"Meshroom/AliceVision falhou (código {process.returncode}). {tail[-1800:]}")
        write_status(status_path, status="running", stage="mesh_export", progress=92,
                     message="Convertendo a malha fotogramétrica para GLB.")
        mesh_path = find_mesh(output_dir)
        loaded = trimesh.load(str(mesh_path), force="scene", process=False)
        if isinstance(loaded, trimesh.Trimesh):
            loaded = trimesh.Scene(loaded)
        if not isinstance(loaded, trimesh.Scene) or not loaded.geometry:
            raise RuntimeError(f"A malha produzida não pôde ser carregada: {mesh_path.name}")
        glb_path = output_dir / "alicevision_scene.glb"
        exported = loaded.export(file_type="glb")
        glb_path.write_bytes(exported if isinstance(exported, bytes) else bytes(exported))
        vertices = sum(len(g.vertices) for g in loaded.geometry.values() if hasattr(g, "vertices"))
        faces = sum(len(g.faces) for g in loaded.geometry.values() if hasattr(g, "faces"))
        bounds = loaded.bounds.tolist() if loaded.bounds is not None else None
        report = {
            "input_count": image_count, "source_mesh": str(mesh_path.relative_to(output_dir)),
            "geometry_count": len(loaded.geometry), "total_vertices": int(vertices),
            "total_triangles": int(faces), "bounds": bounds,
            "textured_source": mesh_path.name.lower() == "texturedmesh.obj",
            "coordinate_units": "AliceVision/Meshroom reconstruction scale; not guaranteed metric",
            "progress_note": "Meshroom batch does not expose stable per-node progress; displayed progress is elapsed-time based.",
        }
        metadata_path = output_dir / "alicevision_metadata.json"
        metadata_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        workspace_path = output_dir.parent / "meshroom_workspace.zip"
        with zipfile.ZipFile(workspace_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=3) as archive:
            for source in sorted(output_dir.parent.rglob("*")):
                if source.is_file() and source != workspace_path:
                    archive.write(source, source.relative_to(output_dir.parent).as_posix())
        write_status(status_path, status="completed", stage="completed", progress=100,
                     message="Reconstrução fotogramétrica concluída; projeto Meshroom e workspace empacotados.",
                     artifact_file=glb_path.name, metadata_file=metadata_path.name,
                     project_file=graph.name, workspace_file=workspace_path.name, report=report)
        return 0
    except Exception as exc:
        write_status(status_path, status="failed", stage="failed", progress=100,
                     message=f"{type(exc).__name__}: {exc}", traceback=traceback.format_exc()[-12000:])
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
