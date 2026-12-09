"""Optional Open3D geometry processing for Photo2Game3D.

The original GLB is never modified. This adapter creates a separate, untextured,
simplified geometry artifact suitable for collision/proxy use. Open3D is an
isolated optional dependency and is never imported at module import time.
"""
from __future__ import annotations

import importlib.util
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PROJECTS = ROOT / "projects"


def status() -> dict:
    try:
        available = importlib.util.find_spec("open3d") is not None
    except (ImportError, ValueError):
        available = False
    return {
        "available": available,
        "installed": available,
        "required": False,
        "engine": "Open3D",
        "purpose": "limpeza, normais e simplificação de malhas para proxies/colliders",
        "source_preserved": True,
    }


def resolve_project_file(project_id: str, relative_path: str) -> Path:
    """Resolve an existing mesh strictly inside a project directory."""
    if not isinstance(project_id, str) or len(project_id) != 8 or any(
        c not in "0123456789abcdef" for c in project_id
    ):
        raise ValueError("Projeto inválido.")
    if not isinstance(relative_path, str) or not relative_path.strip():
        raise ValueError("Informe o caminho relativo da malha.")
    project = (PROJECTS / project_id).resolve()
    candidate = (project / relative_path).resolve()
    if candidate == project or project not in candidate.parents:
        raise ValueError("O arquivo deve permanecer dentro da pasta do projeto.")
    if candidate.suffix.lower() not in {".glb", ".gltf", ".obj", ".ply", ".stl"}:
        raise ValueError("Formato não suportado para processamento geométrico.")
    if not candidate.is_file():
        raise FileNotFoundError("Arquivo de malha não encontrado no projeto.")
    return candidate


def process_mesh(project_id: str, source_path: str | Path, output_dir: str | Path,
                 target_triangles: int = 50000) -> dict:
    """Clean and simplify a mesh using Open3D, exporting a separate GLB proxy.

    Materials/UVs are intentionally not copied to the proxy. The textured source
    asset remains untouched and should continue to be used for visual rendering.
    """
    if not status()["available"]:
        raise RuntimeError("Open3D não está instalado. Instale-o no ambiente opcional do Photo2Game3D.")
    if not isinstance(target_triangles, int) or not 100 <= target_triangles <= 500000:
        raise ValueError("target_triangles deve estar entre 100 e 500000.")

    import numpy as np
    import open3d as o3d
    import trimesh

    source = Path(source_path).resolve()
    out_dir = Path(output_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    loaded = trimesh.load(str(source), force="scene", process=False)
    geometries = []
    if isinstance(loaded, trimesh.Trimesh):
        geometries = [(loaded, np.eye(4))]
    elif isinstance(loaded, trimesh.Scene):
        for node_name in loaded.graph.nodes_geometry:
            transform, geometry_name = loaded.graph.get(node_name)
            geometry = loaded.geometry.get(geometry_name)
            if isinstance(geometry, trimesh.Trimesh) and len(geometry.vertices) and len(geometry.faces):
                geometries.append((geometry, np.asarray(transform, dtype=float)))
    if not geometries:
        raise ValueError("O arquivo não contém malhas triangulares processáveis.")

    vertices_all, faces_all = [], []
    offset = 0
    for geometry, transform in geometries:
        vertices = trimesh.transform_points(np.asarray(geometry.vertices, dtype=float), transform)
        faces = np.asarray(geometry.faces, dtype=np.int64)
        valid = np.isfinite(vertices).all(axis=1)
        if not valid.all():
            remap = np.full(len(vertices), -1, dtype=np.int64)
            remap[valid] = np.arange(int(valid.sum()))
            face_valid = valid[faces].all(axis=1)
            faces = remap[faces[face_valid]]
            vertices = vertices[valid]
        if len(vertices) and len(faces):
            vertices_all.append(vertices)
            faces_all.append(faces + offset)
            offset += len(vertices)

    if not vertices_all or not faces_all:
        raise ValueError("A malha não possui vértices e faces válidos.")
    vertices = np.vstack(vertices_all)
    faces = np.vstack(faces_all)
    if not np.isfinite(vertices).all() or faces.min() < 0 or faces.max() >= len(vertices):
        raise ValueError("A geometria contém índices ou coordenadas inválidas.")

    mesh = o3d.geometry.TriangleMesh(
        o3d.utility.Vector3dVector(vertices),
        o3d.utility.Vector3iVector(faces.astype(np.int32)),
    )
    mesh.remove_degenerate_triangles()
    mesh.remove_duplicated_triangles()
    mesh.remove_duplicated_vertices()
    mesh.remove_non_manifold_edges()
    mesh.remove_unreferenced_vertices()
    if len(mesh.triangles) == 0:
        raise ValueError("A limpeza geométrica removeu todas as faces.")
    original_triangles = int(len(mesh.triangles))
    if original_triangles > target_triangles:
        reduced = mesh.simplify_quadric_decimation(target_number_of_triangles=target_triangles)
        if len(reduced.triangles) > 0:
            mesh = reduced
    mesh.compute_vertex_normals()

    result = trimesh.Trimesh(
        vertices=np.asarray(mesh.vertices),
        faces=np.asarray(mesh.triangles),
        process=False,
    )
    result.remove_unreferenced_vertices()
    output = out_dir / "collider_simplificado.glb"
    result.export(str(output), file_type="glb")
    extents = [float(v) for v in result.extents]
    if not all(math.isfinite(v) for v in extents):
        output.unlink(missing_ok=True)
        raise ValueError("A malha simplificada gerou dimensões inválidas.")

    return {
        "engine": "open3d",
        "status": "generated",
        "source_preserved": True,
        "source_file": source.name,
        "artifact_file": output.name,
        "vertices": int(len(result.vertices)),
        "triangles_before_simplification": original_triangles,
        "triangles": int(len(result.faces)),
        "bounds": extents,
        "textured": False,
        "intended_use": "collision_proxy",
    }
