"""Optional geometry toolchain adapters for Photo2Game3D.

Trimesh is the always-on mesh inspection layer. Open3D remains the primary
registration/fusion engine. MeshLab, CloudCompare and PCL are detected and
invoked only when explicitly requested and installed; source assets are never
modified. External tools are isolated behind bounded subprocess calls.
"""
from __future__ import annotations

import importlib.util
import json
import math
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MAX_TOOL_TIMEOUT = 900
SUPPORTED_MESH = {".glb", ".gltf", ".obj", ".ply", ".stl", ".off"}
SUPPORTED_CLOUD = {".ply", ".pcd", ".xyz", ".pts"}


def _module_available(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def _find_binary(*names: str) -> str | None:
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    return None


def status() -> dict:
    meshlab = _find_binary("meshlabserver", "meshlabserver.exe")
    cloudcompare = _find_binary("CloudCompare", "cloudcompare", "CloudCompare.exe")
    pcl_tools = {
        name: _find_binary(name, name + ".exe")
        for name in ("pcl_pcd2ply", "pcl_ply2pcd", "pcl_viewer")
    }
    pcl_python = _module_available("pcl")
    return {
        "trimesh": {
            "available": _module_available("trimesh"),
            "required": True,
            "role": "validação, limpeza básica, métricas e conversão de malhas",
        },
        "open3d": {
            "available": _module_available("open3d"),
            "required": False,
            "role": "registro, ICP, fusão de nuvens e reconstrução de superfície",
        },
        "pcl": {
            "available": pcl_python,
            "cli_available": any(pcl_tools.values()),
            "python_bindings": pcl_python,
            "executables": {key: bool(value) for key, value in pcl_tools.items()},
            "role": "filtragem estatística de nuvens de pontos (bindings PCL)",
        },
        "meshlab": {
            "available": bool(meshlab),
            "executable": meshlab,
            "role": "limpeza topológica e simplificação por filtros MeshLab",
        },
        "cloudcompare": {
            "available": bool(cloudcompare),
            "executable": cloudcompare,
            "role": "amostragem e inspeção de nuvens de pontos",
        },
        "policy": "Ferramentas externas são opcionais; arquivos de origem nunca são sobrescritos.",
    }


def _load_as_mesh(path: Path):
    import numpy as np
    import trimesh

    loaded = trimesh.load(str(path), force="scene", process=False)
    if isinstance(loaded, trimesh.Trimesh):
        meshes = [loaded.copy()]
    elif isinstance(loaded, trimesh.Scene):
        meshes = []
        for node in loaded.graph.nodes_geometry:
            transform, geometry_name = loaded.graph.get(node)
            geometry = loaded.geometry.get(geometry_name)
            if isinstance(geometry, trimesh.Trimesh) and len(geometry.vertices) and len(geometry.faces):
                item = geometry.copy()
                item.apply_transform(np.asarray(transform, dtype=float))
                meshes.append(item)
    else:
        meshes = []
    if not meshes:
        raise ValueError("O arquivo não contém malha triangular.")
    mesh = trimesh.util.concatenate(meshes)
    mesh.remove_unreferenced_vertices()
    if not len(mesh.vertices) or not len(mesh.faces):
        raise ValueError("A malha não contém vértices e faces.")
    if not np.isfinite(mesh.vertices).all():
        raise ValueError("A malha contém coordenadas não finitas.")
    return mesh


def _mesh_metrics(mesh) -> dict:
    import numpy as np
    import trimesh

    vertices = np.asarray(mesh.vertices)
    faces = np.asarray(mesh.faces)
    area_faces = mesh.area_faces if len(faces) else np.asarray([])
    degenerate = int(np.count_nonzero(~np.isfinite(area_faces) | (area_faces <= 1e-12)))
    unique_faces = int(len(mesh.unique_faces()))
    components = 1
    try:
        components = len(mesh.split(only_watertight=False))
    except Exception:
        pass
    bounds = mesh.bounds
    extents = mesh.extents
    return {
        "vertices": int(len(vertices)),
        "triangles": int(len(faces)),
        "unique_faces": unique_faces,
        "duplicate_faces": max(0, int(len(faces)) - unique_faces),
        "degenerate_faces": degenerate,
        "connected_components": int(components),
        "watertight": bool(mesh.is_watertight),
        "winding_consistent": bool(mesh.is_winding_consistent),
        "is_volume": bool(mesh.is_volume),
        "surface_area": float(mesh.area) if math.isfinite(float(mesh.area)) else None,
        "volume": float(mesh.volume) if mesh.is_volume and math.isfinite(float(mesh.volume)) else None,
        "bounds_min": [float(v) for v in bounds[0]],
        "bounds_max": [float(v) for v in bounds[1]],
        "extents": [float(v) for v in extents],
        "finite_coordinates": bool(np.isfinite(vertices).all()),
    }


def validate_mesh_file(source_path: str | Path) -> dict:
    source = Path(source_path).resolve()
    if source.suffix.lower() not in SUPPORTED_MESH:
        raise ValueError("Formato de malha não suportado.")
    if not source.is_file():
        raise FileNotFoundError("Arquivo de malha não encontrado.")
    mesh = _load_as_mesh(source)
    metrics = _mesh_metrics(mesh)
    warnings = []
    if not metrics["watertight"]:
        warnings.append("Malha aberta: não é um sólido fechado.")
    if metrics["duplicate_faces"]:
        warnings.append("Existem faces duplicadas.")
    if metrics["degenerate_faces"]:
        warnings.append("Existem faces degeneradas.")
    if not metrics["winding_consistent"]:
        warnings.append("Orientação das faces inconsistente.")
    if metrics["connected_components"] > 1:
        warnings.append("A malha contém múltiplos componentes conectados.")
    return {
        "engine": "Trimesh",
        "status": "validated",
        "source_file": source.name,
        "source_preserved": True,
        "metrics": metrics,
        "warnings": warnings,
        "valid_for_visualization": metrics["finite_coordinates"] and metrics["triangles"] > 0,
        "valid_for_physics": metrics["watertight"] and metrics["winding_consistent"] and metrics["is_volume"],
    }


def clean_with_trimesh(source_path: str | Path, output_dir: str | Path,
                       target_triangles: int = 180000) -> dict:
    import trimesh

    if not isinstance(target_triangles, int) or not 100 <= target_triangles <= 500000:
        raise ValueError("target_triangles deve estar entre 100 e 500000.")
    source = Path(source_path).resolve()
    mesh = _load_as_mesh(source)
    before = _mesh_metrics(mesh)
    mesh.update_faces(mesh.unique_faces())
    mesh.update_faces(mesh.nondegenerate_faces())
    mesh.remove_unreferenced_vertices()
    try:
        trimesh.repair.fix_normals(mesh, multibody=True)
    except Exception:
        pass
    if not len(mesh.faces):
        raise RuntimeError("A limpeza Trimesh removeu todas as faces.")
    triangles_before_decimation = int(len(mesh.faces))
    decimation = "not_required"
    if triangles_before_decimation > target_triangles:
        try:
            simplified = mesh.simplify_quadric_decimation(face_count=target_triangles)
            if len(simplified.faces):
                mesh = simplified
                decimation = "applied"
        except (ImportError, ModuleNotFoundError):
            decimation = "skipped_fast_simplification_not_installed"
    out = Path(output_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    target = out / "malha_limpa_trimesh.glb"
    mesh.export(str(target), file_type="glb")
    return {
        "engine": "Trimesh",
        "status": "generated",
        "artifact_file": target.name,
        "source_file": source.name,
        "source_preserved": True,
        "before": before,
        "after": _mesh_metrics(mesh),
        "triangles_before_decimation": triangles_before_decimation,
        "decimation": decimation,
        "textured": False,
    }


def _write_meshlab_script(path: Path, target_triangles: int) -> None:
    # MeshLab filter IDs are stable across the meshlabserver filter-script API.
    path.write_text(f"""<!DOCTYPE FilterScript>
<FilterScript>
 <filter name="meshing_remove_duplicate_faces"/>
 <filter name="meshing_remove_duplicate_vertices"/>
 <filter name="meshing_remove_null_faces"/>
 <filter name="meshing_remove_unreferenced_vertices"/>
 <filter name="meshing_repair_non_manifold_edges"/>
 <filter name="simplification_quadric_edge_collapse_decimation">
  <Param name="TargetFaceNum" value="{target_triangles}" type="RichInt"/>
  <Param name="TargetPerc" value="0" type="RichFloat"/>
  <Param name="QualityThr" value="0.3" type="RichFloat"/>
  <Param name="PreserveBoundary" value="true" type="RichBool"/>
  <Param name="BoundaryWeight" value="1" type="RichFloat"/>
  <Param name="PreserveNormal" value="true" type="RichBool"/>
  <Param name="PlanarQuadric" value="false" type="RichBool"/>
  <Param name="PreserveTopology" value="true" type="RichBool"/>
  <Param name="OptimalPlacement" value="true" type="RichBool"/>
  <Param name="QualityWeight" value="true" type="RichBool"/>
 </filter>
</FilterScript>
""", encoding="utf-8")


def clean_with_meshlab(source_path: str | Path, output_dir: str | Path,
                       target_triangles: int = 180000, timeout: int = 600) -> dict:
    binary = _find_binary("meshlabserver", "meshlabserver.exe")
    if not binary:
        raise RuntimeError("MeshLab Server não está instalado ou não está no PATH.")
    if not isinstance(target_triangles, int) or not 100 <= target_triangles <= 500000:
        raise ValueError("target_triangles deve estar entre 100 e 500000.")
    source = Path(source_path).resolve()
    if source.suffix.lower() not in SUPPORTED_MESH or not source.is_file():
        raise ValueError("Arquivo de entrada MeshLab inválido.")
    out = Path(output_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="photo2game-meshlab-") as tmp:
        script = Path(tmp) / "cleanup.mlx"
        intermediate = Path(tmp) / "meshlab_cleaned.ply"
        _write_meshlab_script(script, target_triangles)
        completed = subprocess.run(
            [binary, "-i", str(source), "-o", str(intermediate), "-s", str(script), "-om", "vn"],
            capture_output=True, text=True, timeout=min(max(int(timeout), 10), MAX_TOOL_TIMEOUT),
            check=False,
        )
        if completed.returncode != 0 or not intermediate.is_file():
            raise RuntimeError("MeshLab falhou: " + (completed.stderr or completed.stdout)[-3000:])
        import trimesh
        loaded = trimesh.load(str(intermediate), force="mesh", process=True)
        if not isinstance(loaded, trimesh.Trimesh) or not len(loaded.faces):
            raise RuntimeError("MeshLab não produziu uma malha válida.")
        target = out / "malha_limpa_meshlab.glb"
        loaded.export(str(target), file_type="glb")
    return {
        "engine": "MeshLab",
        "status": "generated",
        "artifact_file": target.name,
        "source_file": source.name,
        "source_preserved": True,
        "triangles": int(len(loaded.faces)),
        "vertices": int(len(loaded.vertices)),
        "textured": False,
        "log_tail": (completed.stdout or completed.stderr)[-2000:],
    }


def sample_with_cloudcompare(source_path: str | Path, output_dir: str | Path,
                             points: int = 100000, timeout: int = 600) -> dict:
    binary = _find_binary("CloudCompare", "cloudcompare", "CloudCompare.exe")
    if not binary:
        raise RuntimeError("CloudCompare não está instalado ou não está no PATH.")
    if not isinstance(points, int) or not 1000 <= points <= 1000000:
        raise ValueError("A amostragem deve conter entre 1000 e 1000000 pontos.")
    source = Path(source_path).resolve()
    if source.suffix.lower() not in SUPPORTED_MESH or not source.is_file():
        raise ValueError("Arquivo de entrada CloudCompare inválido.")
    out = Path(output_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="cloudcompare-", dir=str(out)) as tmp:
        temp_dir = Path(tmp)
        staged_source = temp_dir / source.name
        shutil.copy2(source, staged_source)
        completed = subprocess.run(
            [binary, "-SILENT", "-O", str(staged_source), "-SAMPLE_MESH", "POINTS", str(points),
             "-C_EXPORT_FMT", "PLY", "-SAVE_CLOUDS"],
            cwd=str(temp_dir), capture_output=True, text=True,
            timeout=min(max(int(timeout), 10), MAX_TOOL_TIMEOUT), check=False,
        )
        generated = next((p for p in temp_dir.glob("*.ply") if p.is_file() and p.stat().st_size > 0), None)
        if completed.returncode != 0 or generated is None:
            raise RuntimeError("CloudCompare não gerou a nuvem amostrada: " +
                               (completed.stderr or completed.stdout)[-3000:])
        artifact = out / "cloudcompare_sample.ply"
        shutil.copy2(generated, artifact)
    import trimesh
    cloud = trimesh.load(str(artifact), process=False)
    points_array = getattr(cloud, "vertices", [])
    return {
        "engine": "CloudCompare",
        "status": "generated",
        "artifact_file": artifact.name,
        "source_file": source.name,
        "source_preserved": True,
        "points": int(len(points_array)),
        "log_tail": (completed.stdout or completed.stderr)[-2000:],
    }


def filter_with_pcl(cloud_path: str | Path, output_dir: str | Path,
                    mean_k: int = 30, std_ratio: float = 1.5) -> dict:
    if not _module_available("pcl"):
        raise RuntimeError("Bindings Python PCL (módulo 'pcl') não estão instalados.")
    if not isinstance(mean_k, int) or not 5 <= mean_k <= 200:
        raise ValueError("mean_k deve estar entre 5 e 200.")
    if not isinstance(std_ratio, (int, float)) or not math.isfinite(std_ratio) or not 0.1 <= std_ratio <= 5:
        raise ValueError("std_ratio deve estar entre 0.1 e 5.")
    source = Path(cloud_path).resolve()
    if source.suffix.lower() not in SUPPORTED_CLOUD or not source.is_file():
        raise ValueError("PCL requer uma nuvem PLY, PCD, XYZ ou PTS.")
    import pcl

    try:
        cloud = pcl.load(str(source))
        sor = cloud.make_statistical_outlier_filter()
        sor.set_mean_k(mean_k)
        sor.set_std_dev_mul_thresh(float(std_ratio))
        filtered = sor.filter()
    except Exception as exc:
        raise RuntimeError(f"Bindings PCL incompatíveis ou falha no filtro: {type(exc).__name__}: {exc}") from exc
    out = Path(output_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    target = out / "nuvem_filtrada_pcl.ply"
    try:
        pcl.save(filtered, str(target))
    except Exception as exc:
        raise RuntimeError(f"PCL não conseguiu exportar a nuvem: {exc}") from exc
    if not target.is_file() or target.stat().st_size == 0:
        raise RuntimeError("PCL não salvou a nuvem filtrada.")
    return {
        "engine": "PCL",
        "status": "generated",
        "artifact_file": target.name,
        "source_file": source.name,
        "source_preserved": True,
        "points_before": int(len(cloud)),
        "points_after": int(len(filtered)),
        "filter": "StatisticalOutlierRemoval",
        "mean_k": mean_k,
        "std_ratio": float(std_ratio),
    }


def validate_toolchain(source_path: str | Path, output_dir: str | Path,
                       *, run_meshlab: bool = False, run_cloudcompare: bool = False,
                       target_triangles: int = 180000) -> dict:
    report = validate_mesh_file(source_path)
    report["toolchain"] = status()
    report["artifacts"] = []
    if run_meshlab:
        report["artifacts"].append(clean_with_meshlab(source_path, output_dir, target_triangles))
    if run_cloudcompare:
        report["artifacts"].append(sample_with_cloudcompare(source_path, output_dir))
    return report
