"""Open3D fusion of MapAnything and AliceVision/Meshroom mesh candidates.

The fusion is deliberately conservative: source GLBs remain untouched; the
AliceVision candidate is scale-normalized to MapAnything's bounding diagonal,
then globally registered with FPFH/RANSAC and refined with point-to-plane ICP.
A voxelized, outlier-filtered point cloud is reconstructed with Poisson to
suppress duplicate/overlapping surfaces. The output is a new, untextured GLB.
"""
from __future__ import annotations

import importlib.util
import math
import re
from pathlib import Path

JOB_ID_RE = re.compile(r"^[0-9a-f]{12}$")


def validate_job_id(value: str) -> str:
    if not isinstance(value, str) or not JOB_ID_RE.fullmatch(value):
        raise ValueError("Identificador de tarefa inválido.")
    return value


def status() -> dict:
    try:
        available = importlib.util.find_spec("open3d") is not None
    except (ImportError, ValueError):
        available = False
    return {
        "engine": "Open3D fusion",
        "available": available,
        "required": False,
        "purpose": "alinhamento FPFH/RANSAC + ICP, fusão por voxels/Poisson e limpeza",
        "source_preserved": True,
    }


def _load_mesh(path: Path, trimesh, np):
    loaded = trimesh.load(str(path), force="scene", process=False)
    meshes = []
    if isinstance(loaded, trimesh.Trimesh):
        meshes = [loaded]
    elif isinstance(loaded, trimesh.Scene):
        for node in loaded.graph.nodes_geometry:
            transform, geometry_name = loaded.graph.get(node)
            geometry = loaded.geometry.get(geometry_name)
            if isinstance(geometry, trimesh.Trimesh) and len(geometry.vertices) and len(geometry.faces):
                copy = geometry.copy()
                copy.apply_transform(np.asarray(transform, dtype=float))
                meshes.append(copy)
    if not meshes:
        raise ValueError(f"Nenhuma malha triangular encontrada em {path.name}.")
    merged = trimesh.util.concatenate(meshes)
    merged.remove_unreferenced_vertices()
    if len(merged.vertices) < 30 or len(merged.faces) < 20:
        raise ValueError(f"A malha {path.name} é pequena demais para registro confiável.")
    if not np.isfinite(merged.vertices).all():
        raise ValueError(f"A malha {path.name} contém coordenadas não finitas.")
    return merged


def _sample_cloud(mesh, o3d, np, sample_count: int):
    cloud = mesh.sample(min(sample_count, max(2000, len(mesh.faces) * 2)))
    pcd = o3d.geometry.PointCloud(o3d.utility.Vector3dVector(np.asarray(cloud, dtype=float)))
    try:
        colors = np.asarray(mesh.visual.to_color().vertex_colors, dtype=float)[:, :3] / 255.0
        if len(colors) == len(mesh.vertices):
            indices = np.asarray(mesh.nearest.vertex(cloud)[0], dtype=int)
            pcd.colors = o3d.utility.Vector3dVector(colors[indices])
    except Exception:
        pass
    return pcd


def fuse_candidates(mapanything_path: str | Path, alicevision_path: str | Path,
                    output_dir: str | Path, *, voxel_size: float = 0.025,
                    target_triangles: int = 180000) -> dict:
    if not status()["available"]:
        raise RuntimeError("Open3D não está instalado no ambiente Python do servidor.")
    if not isinstance(voxel_size, (int, float)) or not math.isfinite(voxel_size) or not 0.002 <= voxel_size <= 0.25:
        raise ValueError("voxel_size deve estar entre 0.002 e 0.25 unidades da cena.")
    if not isinstance(target_triangles, int) or not 1000 <= target_triangles <= 500000:
        raise ValueError("target_triangles deve estar entre 1000 e 500000.")

    import numpy as np
    import open3d as o3d
    import trimesh

    map_path = Path(mapanything_path).resolve()
    alice_path = Path(alicevision_path).resolve()
    out = Path(output_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)

    map_mesh = _load_mesh(map_path, trimesh, np)
    alice_mesh = _load_mesh(alice_path, trimesh, np)

    map_extent = float(np.linalg.norm(map_mesh.extents))
    alice_extent = float(np.linalg.norm(alice_mesh.extents))
    if map_extent <= 1e-8 or alice_extent <= 1e-8:
        raise ValueError("Não foi possível estimar a escala dos candidatos.")
    scale = map_extent / alice_extent
    if not 0.02 <= scale <= 50.0:
        raise ValueError("A diferença de escala entre MapAnything e Meshroom é extrema; confira as reconstruções.")
    alice_mesh.apply_scale(scale)
    alice_mesh.apply_translation(map_mesh.centroid - alice_mesh.centroid)

    sample_count = int(min(250000, max(30000, (len(map_mesh.faces) + len(alice_mesh.faces)) * 2)))
    target = _sample_cloud(map_mesh, o3d, np, sample_count)
    source = _sample_cloud(alice_mesh, o3d, np, sample_count)
    voxel = float(voxel_size)
    target = target.voxel_down_sample(voxel)
    source = source.voxel_down_sample(voxel)
    if len(target.points) < 100 or len(source.points) < 100:
        raise ValueError("Poucos pontos após amostragem; não é possível alinhar as malhas.")

    radius_normal = voxel * 2.5
    radius_feature = voxel * 5.0
    for cloud in (source, target):
        cloud.estimate_normals(o3d.geometry.KDTreeSearchParamHybrid(radius=radius_normal, max_nn=40))
    source_fpfh = o3d.pipelines.registration.compute_fpfh_feature(
        source, o3d.geometry.KDTreeSearchParamHybrid(radius=radius_feature, max_nn=100))
    target_fpfh = o3d.pipelines.registration.compute_fpfh_feature(
        target, o3d.geometry.KDTreeSearchParamHybrid(radius=radius_feature, max_nn=100))

    distance = voxel * 1.5
    global_result = o3d.pipelines.registration.registration_ransac_based_on_feature_matching(
        source, target, source_fpfh, target_fpfh, True, distance,
        o3d.pipelines.registration.TransformationEstimationPointToPoint(False), 4,
        [o3d.pipelines.registration.CorrespondenceCheckerBasedOnEdgeLength(0.9),
         o3d.pipelines.registration.CorrespondenceCheckerBasedOnDistance(distance)],
        o3d.pipelines.registration.RANSACConvergenceCriteria(100000, 0.999))
    if float(global_result.fitness) < 0.05:
        raise RuntimeError(
            "Registro global inconclusivo (fitness abaixo de 0.05). "
            "As fotos precisam representar o mesmo espaço e ter sobreposição suficiente."
        )

    source.estimate_normals(o3d.geometry.KDTreeSearchParamHybrid(radius=radius_normal, max_nn=50))
    target.estimate_normals(o3d.geometry.KDTreeSearchParamHybrid(radius=radius_normal, max_nn=50))
    icp = o3d.pipelines.registration.registration_icp(
        source, target, voxel * 1.25, global_result.transformation,
        o3d.pipelines.registration.TransformationEstimationPointToPlane(),
        o3d.pipelines.registration.ICPConvergenceCriteria(max_iteration=80))
    if float(icp.fitness) < 0.12 or not math.isfinite(float(icp.inlier_rmse)):
        raise RuntimeError(
            f"Refinamento ICP não confiável (fitness={icp.fitness:.3f}). "
            "Nenhum GLB unificado foi publicado."
        )

    aligned_mesh = alice_mesh.copy()
    aligned_mesh.apply_transform(np.asarray(icp.transformation))
    aligned_cloud = _sample_cloud(aligned_mesh, o3d, np, sample_count)
    map_cloud = _sample_cloud(map_mesh, o3d, np, sample_count)
    combined = map_cloud + aligned_cloud
    combined = combined.voxel_down_sample(voxel)
    if len(combined.points) < 500:
        raise RuntimeError("A fusão produziu poucos pontos válidos.")
    combined, _ = combined.remove_statistical_outlier(nb_neighbors=24, std_ratio=2.0)
    combined.estimate_normals(o3d.geometry.KDTreeSearchParamHybrid(radius=voxel * 3.0, max_nn=50))
    combined.orient_normals_consistent_tangent_plane(30)

    poisson, density = o3d.geometry.TriangleMesh.create_from_point_cloud_poisson(
        combined, depth=9, scale=1.05, linear_fit=False)
    density = np.asarray(density)
    if len(density):
        cutoff = float(np.quantile(density, 0.02))
        keep = density >= cutoff
        poisson.remove_vertices_by_mask(~keep)
    bounds = combined.get_axis_aligned_bounding_box()
    poisson = poisson.crop(bounds)
    poisson.remove_degenerate_triangles()
    poisson.remove_duplicated_triangles()
    poisson.remove_duplicated_vertices()
    poisson.remove_non_manifold_edges()
    poisson.remove_unreferenced_vertices()
    if len(poisson.triangles) < 100:
        raise RuntimeError("A reconstrução Poisson não produziu uma superfície utilizável.")
    before_decimation = int(len(poisson.triangles))
    if before_decimation > target_triangles:
        reduced = poisson.simplify_quadric_decimation(target_number_of_triangles=target_triangles)
        if len(reduced.triangles):
            poisson = reduced
    poisson.compute_vertex_normals()

    result = trimesh.Trimesh(
        vertices=np.asarray(poisson.vertices),
        faces=np.asarray(poisson.triangles),
        process=False,
    )
    result.remove_unreferenced_vertices()
    output = out / "geometria_unificada_open3d.glb"
    result.export(str(output), file_type="glb")
    return {
        "engine": "Open3D",
        "status": "generated",
        "artifact_file": output.name,
        "source_files": {"mapanything": map_path.name, "alicevision": alice_path.name},
        "source_preserved": True,
        "alignment": {
            "method": "FPFH + RANSAC + point-to-plane ICP",
            "alicevision_scale_factor": float(scale),
            "ransac_fitness": float(global_result.fitness),
            "icp_fitness": float(icp.fitness),
            "icp_inlier_rmse": float(icp.inlier_rmse),
            "transformation": np.asarray(icp.transformation).tolist(),
        },
        "fusion": {
            "method": "voxel downsampling + statistical outlier removal + Poisson reconstruction",
            "voxel_size": voxel,
            "input_points": int(len(map_cloud.points) + len(aligned_cloud.points)),
            "fused_points": int(len(combined.points)),
            "poisson_triangles_before_decimation": before_decimation,
            "triangles": int(len(result.faces)),
            "vertices": int(len(result.vertices)),
            "bounds": [float(value) for value in result.extents],
            "textured": False,
            "overlap_handling": "duplicate surfaces are consolidated through voxel sampling and a single Poisson surface",
        },
        "limitations": [
            "The initial scale normalization uses bounding-box diagonals; it is an estimate, not metric calibration.",
            "Poisson reconstruction may smooth thin structures and close small openings.",
            "Unobserved geometry is not recovered; validate the candidate before using it as the visual scene or collider.",
        ],
    }
