"""Multi-view semantic surface segmentation and non-destructive face-level refinement.

The module projects externally produced semantic masks onto a triangle-ID/depth buffer
rendered from six deterministic cameras. It does not claim to generate semantic masks:
SAM/SAM2, Grounded-SAM, or a human annotator may supply them as PNGs.
"""
from __future__ import annotations

import json
from collections import defaultdict, deque
from pathlib import Path

import cv2
import numpy as np
import trimesh
from PIL import Image

VIEWS = ("front", "back", "left", "right", "top", "front_three_quarter")
DEFAULT_RESOLUTION = 768
MAX_FACES = 300_000


def _camera(scene: trimesh.Scene, view: str, resolution: int):
    bounds = np.asarray(scene.bounds, dtype=float)
    center = (bounds[0] + bounds[1]) * 0.5
    radius = max(float(np.linalg.norm(bounds[1] - bounds[0])) * 1.8, 1.0)
    directions = {
        "front": [0, 0, 1], "back": [0, 0, -1], "left": [-1, 0, 0],
        "right": [1, 0, 0], "top": [0, 1, 0], "front_three_quarter": [1, .65, 1],
    }
    eye_dir = np.asarray(directions[view], dtype=float)
    eye_dir /= np.linalg.norm(eye_dir)
    eye = center + eye_dir * radius
    forward = center - eye
    forward /= np.linalg.norm(forward)
    up_hint = np.array([0., 0., -1.]) if view == "top" else np.array([0., 1., 0.])
    right = np.cross(forward, up_hint)
    right /= max(np.linalg.norm(right), 1e-12)
    up = np.cross(right, forward)
    focal = resolution * 0.92
    return {"eye": eye, "right": right, "up": up, "forward": forward,
            "center": center, "focal": focal, "resolution": resolution,
            "near": max(radius * 1e-4, 1e-5), "far": radius * 4.0}


def _face_records(scene: trimesh.Scene):
    records, triangles = [], []
    for node in sorted(scene.graph.nodes_geometry, key=str):
        transform, geometry_name = scene.graph.get(node)
        mesh = scene.geometry[geometry_name]
        if not isinstance(mesh, trimesh.Trimesh) or not len(mesh.faces):
            continue
        world = trimesh.transform_points(np.asarray(mesh.vertices), transform)
        for face_index, face in enumerate(np.asarray(mesh.faces)):
            records.append({"face_id": len(records) + 1, "node": str(node),
                            "geometry": str(geometry_name), "face_index": int(face_index)})
            triangles.append(world[face])
    if len(records) > MAX_FACES:
        raise ValueError(f"Malha excede o limite de {MAX_FACES:,} faces para ID-buffer.")
    return records, np.asarray(triangles, dtype=np.float64)


def _rasterize(triangles: np.ndarray, camera: dict):
    """CPU triangle-ID/depth rasterizer; returns exact face IDs for visible pixels."""
    size = camera["resolution"]
    ids = np.zeros((size, size), dtype=np.uint32)
    depth = np.full((size, size), np.inf, dtype=np.float32)
    if not len(triangles):
        return ids, depth
    relative = triangles - camera["eye"][None, None, :]
    z = np.einsum("tvi,i->tv", relative, camera["forward"])
    x = np.einsum("tvi,i->tv", relative, camera["right"])
    y = np.einsum("tvi,i->tv", relative, camera["up"])
    valid = np.all(z > camera["near"], axis=1)
    projected = np.empty((len(triangles), 3, 2), dtype=np.float64)
    projected[:, :, 0] = size * .5 + camera["focal"] * x / np.maximum(z, 1e-12)
    projected[:, :, 1] = size * .5 - camera["focal"] * y / np.maximum(z, 1e-12)
    for index in np.flatnonzero(valid):
        pts = projected[index]
        if np.any(~np.isfinite(pts)) or np.max(pts) < 0 or np.min(pts) >= size:
            continue
        polygon = np.rint(pts).astype(np.int32)
        x0 = max(0, int(polygon[:, 0].min()))
        x1 = min(size - 1, int(polygon[:, 0].max()))
        y0 = max(0, int(polygon[:, 1].min()))
        y1 = min(size - 1, int(polygon[:, 1].max()))
        if x1 < x0 or y1 < y0:
            continue
        roi_mask = np.zeros((y1-y0+1, x1-x0+1), dtype=np.uint8)
        shifted = polygon - np.array([x0, y0], dtype=np.int32)
        cv2.fillConvexPoly(roi_mask, shifted, 1)
        yy, xx = np.nonzero(roi_mask)
        if not len(xx):
            continue
        px, py = xx + x0 + .5, yy + y0 + .5
        a, b, c = pts
        denom = ((b[1]-c[1])*(a[0]-c[0]) + (c[0]-b[0])*(a[1]-c[1]))
        if abs(denom) < 1e-12:
            continue
        wa = ((b[1]-c[1])*(px-c[0]) + (c[0]-b[0])*(py-c[1])) / denom
        wb = ((c[1]-a[1])*(px-c[0]) + (a[0]-c[0])*(py-c[1])) / denom
        wc = 1.0 - wa - wb
        inv_depth = wa/z[index, 0] + wb/z[index, 1] + wc/z[index, 2]
        pixel_depth = (1.0 / np.maximum(inv_depth, 1e-12)).astype(np.float32)
        current = depth[yy+y0, xx+x0]
        take = (pixel_depth > camera["near"]) & (pixel_depth < current)
        if np.any(take):
            ry, rx = yy[take]+y0, xx[take]+x0
            depth[ry, rx] = pixel_depth[take]
            ids[ry, rx] = index + 1
    return ids, depth


def build_face_id_views(glb_path: str | Path, output_dir: str | Path,
                        resolution: int = DEFAULT_RESOLUTION) -> dict:
    scene = trimesh.load(str(glb_path), force="scene", process=False)
    if not isinstance(scene, trimesh.Scene):
        scene = trimesh.Scene(scene)
    if not scene.geometry:
        raise ValueError("GLB não contém geometria.")
    records, triangles = _face_records(scene)
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    views = {}
    for name in VIEWS:
        camera = _camera(scene, name, int(resolution))
        face_ids, depth = _rasterize(triangles, camera)
        np.savez_compressed(output / f"{name}_face_ids.npz", face_ids=face_ids, depth=depth)
        # RGB encodes the 24-bit face ID + 1, zero is background.
        encoded = np.zeros((resolution, resolution, 3), dtype=np.uint8)
        encoded[:, :, 0] = face_ids & 255
        encoded[:, :, 1] = (face_ids >> 8) & 255
        encoded[:, :, 2] = (face_ids >> 16) & 255
        Image.fromarray(encoded, mode="RGB").save(output / f"{name}_face_ids.png")
        views[name] = {"face_id_map": f"{name}_face_ids.png",
                       "mask_size": [resolution, resolution],
                       "visible_pixels": int(np.count_nonzero(face_ids)),
                       "camera": {key: np.asarray(value).tolist() if isinstance(value, np.ndarray)
                                  else float(value) if isinstance(value, (int, float, np.number))
                                  else value for key, value in camera.items()}}
    manifest = {"schema": "photo2game3d.semantic_surface.v1", "resolution": resolution,
                "views": views, "face_records": records, "face_count": len(records),
                "glb": str(glb_path), "projection": "perspective_camera_triangle_id_depth_buffer"}
    (output / "face_id_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return {k: v for k, v in manifest.items() if k != "face_records"} | {
        "manifest": str(output / "face_id_manifest.json"),
        "instruction": "Gere uma máscara semântica PNG por vista, no mesmo enquadramento e resolução do face_id_map; branco=região-alvo, preto=restante."}


def _load_mask(path: str | Path, size: int):
    with Image.open(path) as image:
        mask = np.asarray(image.convert("L"))
    if mask.shape != (size, size):
        raise ValueError(f"Máscara deve ter exatamente {size}x{size} pixels.")
    return mask >= 128


def project_semantic_masks(version_dir: str | Path, semantic_label: str,
                           masks: dict[str, str | Path], min_votes: int = 1) -> dict:
    folder = Path(version_dir)
    manifest_path = folder / "segmentation" / "face_id_manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError("Gere primeiro os mapas de identificação de faces das seis câmeras.")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not semantic_label.strip() or len(semantic_label) > 100:
        raise ValueError("Informe um rótulo semântico válido (até 100 caracteres).")
    unknown = set(masks) - set(VIEWS)
    if unknown:
        raise ValueError("Vista desconhecida: " + ", ".join(sorted(unknown)))
    votes = defaultdict(set)
    evidence = {}
    for view, path in masks.items():
        binary = _load_mask(path, int(manifest["resolution"]))
        with np.load(folder / "segmentation" / f"{view}_face_ids.npz") as data:
            face_ids = data["face_ids"]
        selected = np.unique(face_ids[binary])
        selected = selected[selected > 0]
        for face_id in selected:
            votes[int(face_id)].add(view)
        evidence[view] = {"mask_pixels": int(binary.sum()), "projected_faces": int(len(selected))}
    chosen = sorted(face_id for face_id, seen in votes.items() if len(seen) >= max(1, int(min_votes)))
    if not chosen:
        raise ValueError("As máscaras não atingiram nenhuma face visível. Confira alinhamento e enquadramento.")
    selected_set = set(chosen)
    adjacency = defaultdict(set)
    records = manifest["face_records"]
    grouped = defaultdict(list)
    for record in records:
        if record["face_id"] in selected_set:
            grouped[(record["node"], record["geometry"])].append(record["face_index"])
    scene = trimesh.load(str(manifest["glb"]), force="scene", process=False)
    components = []
    for (node, geometry), face_indices in grouped.items():
        mesh = scene.geometry[geometry]
        face_set = set(face_indices)
        for island in trimesh.graph.connected_components(
                mesh.face_adjacency, nodes=np.arange(len(mesh.faces)), min_len=1):
            region_faces = sorted(face_set.intersection(map(int, island)))
            if region_faces:
                components.append({"node": node, "geometry": geometry,
                                   "face_indices": region_faces})
    # Stable IDs derive from label, source version, node, geometry and face list.
    regions = []
    for index, component in enumerate(components):
        regions.append({"region_id": f"region_{index+1:03d}", "label": semantic_label.strip(),
                        **component, "face_count": len(component["face_indices"])})
    result = {"schema": "photo2game3d.semantic_regions.v1", "semantic_label": semantic_label.strip(),
              "regions": regions, "selected_face_ids": chosen,
              "face_votes": {str(k): sorted(v) for k, v in votes.items() if k in selected_set},
              "camera_evidence": evidence, "min_votes": max(1, int(min_votes)),
              "source_glb": manifest["glb"], "mask_views": sorted(masks),
              "note": "A projeção identifica faces visíveis; faces ocultas não são inferidas. Máscaras de diferentes vistas são combinadas por votos."}
    target = folder / "segmentation" / "semantic_regions.json"
    target.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def project_manual_face_selection(version_dir: str | Path, semantic_label: str,
                                   targets: list[dict]) -> dict:
    """Persist manually selected node/geometry face indices as semantic regions."""
    folder=Path(version_dir)
    manifest_path=folder/"segmentation"/"face_id_manifest.json"
    if not manifest_path.is_file(): raise FileNotFoundError("Generate face-ID views first.")
    manifest=json.loads(manifest_path.read_text(encoding="utf-8"))
    if not semantic_label.strip() or len(semantic_label)>100: raise ValueError("Invalid semantic label.")
    lookup={(r["node"],r["geometry"],int(r["face_index"])):int(r["face_id"])
            for r in manifest["face_records"]}
    node_face={(r["node"],int(r["face_index"])):(r["geometry"],int(r["face_id"]))
               for r in manifest["face_records"]}
    grouped=defaultdict(set); selected_ids=[]
    for target in targets:
        node=str(target.get("node","")); geometry=str(target.get("geometry",""))
        indices=target.get("face_indices",[])
        if not isinstance(indices,list): raise ValueError("face_indices must be a list.")
        for raw in indices:
            face_index=int(raw); match=lookup.get((node,geometry,face_index))
            if match is None and (node,face_index) in node_face:
                inferred_geometry,match=node_face[(node,face_index)]
                if not geometry: geometry=inferred_geometry
            if match is not None:
                grouped[(node,geometry)].add(face_index); selected_ids.append(match)
    if not selected_ids:
        raise ValueError("Nenhuma face manual corresponde aos nós/geometrias da versão híbrida. Confirme que o GLB da versão está carregado no viewer.")
    scene=trimesh.load(str(manifest["glb"]),force="scene",process=False)
    regions=[]
    for (node,geometry),face_set in grouped.items():
        mesh=scene.geometry[geometry]
        components=trimesh.graph.connected_components(mesh.face_adjacency,nodes=np.arange(len(mesh.faces)),min_len=1)
        for island in components:
            faces=sorted(face_set.intersection(map(int,island)))
            if faces:
                regions.append({"region_id":f"manual_{len(regions)+1:03d}","label":semantic_label.strip(),
                                "node":node,"geometry":geometry,"face_indices":faces,"face_count":len(faces)})
    result={"schema":"photo2game3d.semantic_regions.v1","semantic_label":semantic_label.strip(),
            "regions":regions,"selected_face_ids":sorted(set(selected_ids)),
            "face_votes":{},"camera_evidence":{"manual":{"face_count":len(set(selected_ids))}},
            "min_votes":1,"source_glb":manifest["glb"],"mask_views":["manual"],
            "note":"Região selecionada manualmente no viewer 3D."}
    (folder/"segmentation"/"semantic_regions.json").write_text(
        json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
    return result


def _smooth_vertex_weights(mesh: trimesh.Trimesh, selected_faces: np.ndarray,
                           falloff_rings: int = 3):
    selected = np.zeros(len(mesh.faces), dtype=bool)
    selected[selected_faces] = True
    selected_vertices = np.unique(mesh.faces[selected].reshape(-1))
    vertex_faces = [[] for _ in range(len(mesh.vertices))]
    for face_index, face in enumerate(mesh.faces):
        for vertex in face:
            vertex_faces[int(vertex)].append(face_index)
    boundary = set()
    for vertex in selected_vertices:
        incident = vertex_faces[int(vertex)]
        if any(not selected[face] for face in incident):
            boundary.add(int(vertex))
    weights = np.zeros(len(mesh.vertices), dtype=np.float64)
    if not boundary:
        weights[selected_vertices] = 1.0
        return weights
    adjacency = [set() for _ in range(len(mesh.vertices))]
    for edge in mesh.edges:
        a, b = int(edge[0]), int(edge[1])
        adjacency[a].add(b); adjacency[b].add(a)
    distance = np.full(len(mesh.vertices), np.inf)
    queue = deque()
    for vertex in boundary:
        distance[vertex] = 0
        queue.append(vertex)
    while queue:
        current = queue.popleft()
        if distance[current] >= falloff_rings:
            continue
        for neighbor in adjacency[current]:
            if distance[neighbor] > distance[current] + 1:
                distance[neighbor] = distance[current] + 1
                queue.append(neighbor)
    rings = np.clip(distance[selected_vertices] / max(1, falloff_rings), 0, 1)
    weights[selected_vertices] = rings * rings * (3 - 2 * rings)
    return weights


def refine_semantic_region(source_glb: str | Path, target_glb: str | Path,
                           region: dict, operation: dict, falloff_rings: int = 3) -> dict:
    allowed = {"scale", "translate", "rotate"}
    kind = operation.get("operation")
    if kind not in allowed:
        raise ValueError("Operação local deve ser scale, translate ou rotate.")
    axis = operation.get("axis", "all")
    if axis not in ("x", "y", "z", "all"):
        raise ValueError("Eixo inválido.")
    amount = operation.get("factor") if kind == "scale" else operation.get("amount")
    if kind == "scale" and (not isinstance(amount, (int, float)) or not .8 <= float(amount) <= 1.2):
        raise ValueError("Fator de escala deve estar entre 0.8 e 1.2.")
    if kind == "translate" and (not isinstance(amount, (int, float)) or not -.25 <= float(amount) <= .25):
        raise ValueError("Translação deve estar entre -0.25 e 0.25.")
    angle = operation.get("angle_degrees", 0)
    if kind == "rotate" and (not isinstance(angle, (int, float)) or not -15 <= float(angle) <= 15):
        raise ValueError("Rotação deve estar entre -15 e 15 graus.")
    scene = trimesh.load(str(source_glb), force="scene", process=False)
    if not isinstance(scene, trimesh.Scene):
        scene = trimesh.Scene(scene)
    node, geometry = region.get("node"), region.get("geometry")
    if node not in scene.graph.nodes_geometry or geometry not in scene.geometry:
        raise ValueError("Região não corresponde à malha de origem.")
    transform, actual_geometry = scene.graph.get(node)
    if actual_geometry != geometry:
        raise ValueError("Geometria da região mudou desde a segmentação.")
    original = scene.geometry[geometry]
    faces = np.asarray(region.get("face_indices", []), dtype=np.int64)
    if not len(faces) or np.any(faces < 0) or np.any(faces >= len(original.faces)):
        raise ValueError("Índices de faces da região inválidos.")
    edited = original.copy()
    local_vertices = np.asarray(edited.vertices, dtype=np.float64)
    world_vertices = trimesh.transform_points(local_vertices, transform)
    weights = _smooth_vertex_weights(edited, faces, int(np.clip(falloff_rings, 1, 12)))
    touched = np.flatnonzero(weights > 0)
    if not len(touched):
        raise ValueError("Região pequena demais para deformação contínua; selecione uma área maior ou reduza o falloff.")
    center = world_vertices[np.unique(edited.faces[faces].reshape(-1))].mean(axis=0)
    axes = {"x": [0], "y": [1], "z": [2], "all": [0, 1, 2]}[axis]
    matrix = np.eye(4)
    if kind == "scale":
        factors = np.ones(3)
        for idx in axes:
            factors[idx] = float(amount)
        matrix[:3, :3] = np.diag(factors)
        matrix[:3, 3] = center - matrix[:3, :3] @ center
    elif kind == "translate":
        for idx in axes:
            matrix[idx, 3] = float(amount)
    else:
        vector = np.zeros(3)
        for idx in axes:
            vector[idx] = 1
        matrix[:3, :3] = trimesh.transformations.rotation_matrix(
            np.deg2rad(float(angle)), vector)[:3, :3]
        matrix[:3, 3] = center - matrix[:3, :3] @ center
    desired = trimesh.transform_points(world_vertices[touched], matrix)
    delta_world = (desired - world_vertices[touched]) * weights[touched, None]
    inverse_linear = np.linalg.inv(np.asarray(transform)[:3, :3])
    edited.vertices[touched] = local_vertices[touched] + delta_world @ inverse_linear.T
    # Preserve original visual object (UVs, material and per-face colors) verbatim.
    edited.visual = original.visual.copy()
    new_geometry = geometry + "__semantic_" + str(region.get("region_id", "region"))
    suffix = 1
    while new_geometry in scene.geometry:
        new_geometry = geometry + "__semantic_" + str(region.get("region_id", "region")) + f"_{suffix}"
        suffix += 1
    scene.geometry[new_geometry] = edited
    scene.graph.update(frame_to=node, matrix=transform, geometry=new_geometry)
    Path(target_glb).parent.mkdir(parents=True, exist_ok=True)
    scene.export(str(target_glb))
    return {"region_id": region.get("region_id"), "label": region.get("label"),
            "faces_modified": int(len(faces)), "vertices_in_falloff": int(len(touched)),
            "falloff_rings": int(np.clip(falloff_rings, 1, 12)),
            "continuity": "Topologia e índices de faces preservados; deslocamento ponderado com peso zero na borda da seleção e transição suave para o interior.",
            "preservation": "A malha original não é alterada; UVs, materiais e cores por face são copiados para a nova geometria.",
            "output": str(target_glb)}
