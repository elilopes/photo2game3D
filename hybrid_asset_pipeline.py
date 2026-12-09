"""Hybrid procedural + image-to-3D asset pipeline.

Candidates are immutable, versioned artifacts. Visual review is optional and only
reported as available when a configured vision endpoint returns a valid response.
"""
from __future__ import annotations

import base64
import io
import json
import os
import re
import time
import urllib.request
from pathlib import Path
from typing import Any

import numpy as np
import trimesh

ROOT = Path(__file__).resolve().parent
MAX_IMAGE_BYTES = 20 * 1024 * 1024
VIEWS = ("front", "back", "left", "right", "top", "front_three_quarter")


def status() -> dict[str, Any]:
    endpoint = os.getenv("PHOTO2GAME_VISION_API_URL", "").strip()
    key = os.getenv("PHOTO2GAME_VISION_API_KEY", "").strip()
    return {
        "procedural": True,
        "image_to_3d": True,
        "multi_view_renderer": _renderer_available(),
        "visual_critic": bool(endpoint and key),
        "critic_provider": os.getenv("PHOTO2GAME_VISION_MODEL", "") if endpoint and key else None,
        "critic_note": "A crítica perceptual requer endpoint compatível com OpenAI, chave e modelo configurados."
        if not (endpoint and key) else "Endpoint configurado; disponibilidade é confirmada somente durante a avaliação.",
    }


def _renderer_available() -> bool:
    try:
        import pyglet  # noqa: F401
        return True
    except Exception:
        return False


def _material(color: tuple[int, int, int, int], name: str) -> trimesh.visual.material.PBRMaterial:
    return trimesh.visual.material.PBRMaterial(
        name=name, baseColorFactor=color, metallicFactor=0.0, roughnessFactor=0.78
    )


def _add_box(scene: trimesh.Scene, name: str, extents, translation, color, material_name):
    mesh = trimesh.creation.box(extents=extents)
    mesh.visual.material = _material(color, material_name)
    mesh.visual.face_colors = color
    mesh.apply_translation(translation)
    scene.add_geometry(mesh, node_name=name, geom_name=name)


def _add_cylinder(scene: trimesh.Scene, name: str, radius, height, translation, color, sections=32):
    mesh = trimesh.creation.cylinder(radius=radius, height=height, sections=sections)
    mesh.visual.material = _material(color, name + "_pbr")
    mesh.visual.face_colors = color
    mesh.apply_translation(translation)
    scene.add_geometry(mesh, node_name=name, geom_name=name)


def build_procedural(category: str, params: dict | None = None) -> trimesh.Scene:
    """Create a detailed parametric base asset in metres; +Z is the front."""
    p = params or {}
    category = str(category or "crate").lower()
    scene = trimesh.Scene()
    wood = (104, 67, 42, 255)
    stone = (112, 116, 119, 255)
    trim = (190, 174, 145, 255)
    if category in {"house", "building", "house_facade"}:
        w = float(p.get("width", 6.0)); d = float(p.get("depth", 5.0)); h = float(p.get("height", 3.2))
        roof_h = float(p.get("roof_height", 1.8))
        _add_box(scene, "walls", (w, h, d), (0, h/2, 0), (164, 143, 119, 255), "plaster")
        _add_box(scene, "foundation", (w+0.16, .22, d+.16), (0, .11, 0), stone, "stone")
        # Gable roof assembled from two thick sloped panels, not a solid wedge.
        panel = trimesh.creation.box(extents=(w*.54, .14, d+.35))
        angle = np.arctan2(roof_h, w/2)
        for side in (-1, 1):
            m = panel.copy()
            rot = trimesh.transformations.rotation_matrix(side*angle, [0,0,1])
            m.apply_transform(rot)
            m.apply_translation((side*w/4, h+roof_h/2, 0))
            m.visual.material = _material((91, 47, 39, 255), "roof_tile")
            m.visual.face_colors = (91, 47, 39, 255)
            scene.add_geometry(m, node_name=f"roof_{side}", geom_name=f"roof_{side}")
        _add_box(scene, "front_door", (.95, 2.05, .09), (w*.18, 1.025, d/2+.055), wood, "door_wood")
        for side in (-1, 1):
            _add_box(scene, f"window_frame_{side}", (1.18, 1.08, .12), (side*w*.29, h*.61, d/2+.06), trim, "window_frame")
            _add_box(scene, f"window_glass_{side}", (.91, .82, .035), (side*w*.29, h*.61, d/2+.13), (56, 91, 111, 255), "glass")
        _add_box(scene, "door_lintel", (1.18, .12, .18), (w*.18, 2.12, d/2+.08), trim, "stone_trim")
        _add_box(scene, "chimney", (.42, 1.25, .48), (-w*.28, h+roof_h*.65, -d*.2), stone, "chimney_stone")
    elif category in {"tree", "pine"}:
        height = float(p.get("height", 6.0)); radius = float(p.get("crown_radius", 1.7))
        _add_cylinder(scene, "trunk", .24, height*.42, (0,height*.21,0), (91,58,35,255), 24)
        if category == "pine":
            for i in range(4):
                r = radius*(1-i*.19)
                cone = trimesh.creation.cone(radius=r, height=height*.30, sections=24)
                cone.apply_translation((0,height*.38+i*height*.14,0))
                cone.visual.material = _material((42,91,57,255), "pine_needles")
                cone.visual.face_colors = (42,91,57,255)
                scene.add_geometry(cone, node_name=f"foliage_{i}", geom_name=f"foliage_{i}")
        else:
            for i, pos in enumerate(((0,height*.68,0),(-radius*.38,height*.62,.1),(radius*.35,height*.72,-.1))):
                crown = trimesh.creation.icosphere(subdivisions=3, radius=radius*(.72 if i==0 else .52))
                crown.apply_translation(pos)
                crown.visual.material = _material((57,111,61,255), "foliage")
                crown.visual.face_colors = (57,111,61,255)
                scene.add_geometry(crown, node_name=f"crown_{i}", geom_name=f"crown_{i}")
    elif category in {"rock", "boulder"}:
        mesh = trimesh.creation.icosphere(subdivisions=3, radius=1)
        rng = np.random.default_rng(int(p.get("seed", 17)))
        mesh.vertices *= rng.uniform(.78,1.22,size=(len(mesh.vertices),1))
        mesh.vertices *= np.array([1.25,.72,1.0])
        mesh.apply_translation((0,.68,0))
        mesh.visual.material = _material(stone, "weathered_stone")
        mesh.visual.face_colors = stone
        scene.add_geometry(mesh, node_name="rock_body", geom_name="rock_body")
    elif category in {"barrel", "column"}:
        h = float(p.get("height", 1.2)); r = float(p.get("radius", .42))
        _add_cylinder(scene,"body",r,h,(0,h/2,0),wood if category=="barrel" else stone,48)
        for y in (.12,h-.12):
            _add_cylinder(scene,f"band_{y}",r*1.035,.07,(0,y,0),stone,48)
        if category == "column":
            _add_box(scene,"capital",(r*2.5,.18,r*2.5),(0,h+.09,0),trim,"capital")
            _add_box(scene,"base",(r*2.5,.18,r*2.5),(0,.09,0),trim,"base")
    else:
        w=float(p.get("width",1.2)); h=float(p.get("height",1.0)); d=float(p.get("depth",1.0))
        _add_box(scene,"body",(w,h,d),(0,h/2,0),wood,"wood_body")
        for y in (.12,h-.12):
            _add_box(scene,f"front_rail_{y}",(w+.04,.07,.07),(0,y,d/2+.02),trim,"wood_trim")
        for x in (-w*.32,w*.32):
            _add_box(scene,f"brace_{x}",(.07,h*.9,.08),(x,h/2,d/2+.03),trim,"wood_trim")
    scene.metadata.update({"generator":"photo2game3d_procedural_v1","category":category,"units":"metres"})
    return scene


def _load_scene(path: Path) -> trimesh.Scene:
    loaded = trimesh.load(str(path), force="scene", process=False)
    if isinstance(loaded, trimesh.Trimesh):
        loaded = trimesh.Scene(loaded)
    if not loaded.geometry:
        raise ValueError("GLB de entrada não contém geometria.")
    return loaded


def _add_scene_copy(target: trimesh.Scene, source: trimesh.Scene, prefix: str):
    for node in source.graph.nodes_geometry:
        transform, geometry_name = source.graph.get(node)
        geom = source.geometry[geometry_name].copy()
        target.add_geometry(geom, node_name=f"{prefix}_{node}", geom_name=f"{prefix}_{geometry_name}",
                            transform=transform)


def _render_views(glb_path: Path, output: Path) -> dict:
    output.mkdir(parents=True, exist_ok=True)
    try:
        scene = _load_scene(glb_path)
        # trimesh's off-screen renderer uses pyglet; absence is reported, never faked.
        for view in VIEWS:
            camera = _camera_for(scene, view)
            png = scene.save_image(resolution=(768,768), visible=True, **camera)
            if not png:
                raise RuntimeError("Renderer não retornou imagem.")
            (output/f"{view}.png").write_bytes(png)
        return {"available":True,"views":[f"{v}.png" for v in VIEWS],"renderer":"trimesh/pyglet"}
    except Exception as exc:
        return {"available":False,"views":[],"error":f"{type(exc).__name__}: {exc}",
                "required_dependency":"pyglet ou renderer off-screen compatível"}


def _camera_for(scene: trimesh.Scene, view: str) -> dict:
    bounds=scene.bounds
    center=(bounds[0]+bounds[1])/2
    radius=max(float(np.linalg.norm(bounds[1]-bounds[0]))*.85,.5)
    directions={"front":[0,0,1],"back":[0,0,-1],"left":[-1,0,0],"right":[1,0,0],
                "top":[0,1,0],"front_three_quarter":[1,.65,1]}
    direction=np.asarray(directions[view],dtype=float); direction/=np.linalg.norm(direction)
    camera=trimesh.scene.cameras.look_at([center+direction*radius], [center], [0,1,0] if view!="top" else [0,0,-1])
    return {"camera":camera}


def _critic_request(images: list[Path], reference: Path | None, rubric: dict) -> dict:
    endpoint=os.getenv("PHOTO2GAME_VISION_API_URL","").strip()
    key=os.getenv("PHOTO2GAME_VISION_API_KEY","").strip()
    model=os.getenv("PHOTO2GAME_VISION_MODEL","").strip()
    if not (endpoint and key and model):
        return {"available":False,"status":"not_configured","scores":None,
                "note":"Crítica visual não executada: configure endpoint, chave e modelo."}
    if not images:
        return {"available":False,"status":"render_unavailable","scores":None,
                "note":"Não há imagens renderizadas para avaliar."}
    content=[{"type":"text","text":"Avalie criticamente este ativo 3D pelas vistas fornecidas. Não presuma lados ocultos da referência. Retorne JSON com scores de 0 a 100 para silhouette, proportions, detail, materials, consistency e overall; issues (lista), corrections (lista), confidence (0 a 1). Rubrica: "+json.dumps(rubric,ensure_ascii=False)}]
    for path in images[:6]:
        content.append({"type":"image_url","image_url":{"url":"data:image/png;base64,"+base64.b64encode(path.read_bytes()).decode("ascii")}})
    if reference:
        mime="image/png" if reference.suffix.lower()==".png" else "image/jpeg"
        content.append({"type":"text","text":"Imagem de referência (uma vista; não representa faces ocultas)."})
        content.append({"type":"image_url","image_url":{"url":f"data:{mime};base64,"+base64.b64encode(reference.read_bytes()).decode("ascii")}})
    payload=json.dumps({"model":model,"temperature":0,"response_format":{"type":"json_object"},
                        "messages":[{"role":"user","content":content}]}).encode()
    req=urllib.request.Request(endpoint,data=payload,headers={"Authorization":"Bearer "+key,"Content-Type":"application/json"})
    try:
        with urllib.request.urlopen(req,timeout=int(os.getenv("PHOTO2GAME_VISION_TIMEOUT","120"))) as response:
            result=json.loads(response.read().decode())
        text=result["choices"][0]["message"]["content"]
        parsed=json.loads(text)
        required=("silhouette","proportions","detail","materials","consistency","overall")
        if not all(isinstance(parsed.get(k),(int,float)) and 0<=parsed[k]<=100 for k in required):
            raise ValueError("Resposta do avaliador sem scores válidos.")
        return {"available":True,"status":"completed","provider":model,"scores":{k:parsed[k] for k in required},
                "issues":parsed.get("issues",[]),"corrections":parsed.get("corrections",[]),
                "confidence":parsed.get("confidence"),"raw":parsed}
    except Exception as exc:
        return {"available":False,"status":"failed","scores":None,"error":f"{type(exc).__name__}: {exc}"}


def generate_candidate(project_dir: str | Path, category: str, params: dict | None = None,
                       reference_image: Path | None = None) -> dict:
    """Generate procedural and (when reference supplied) AI candidates, plus a hybrid GLB."""
    folder=Path(project_dir); root=folder/"hybrid"; root.mkdir(parents=True,exist_ok=True)
    version=f"v{int(time.time()*1000)}"
    version_dir=root/version; version_dir.mkdir()
    procedural=build_procedural(category,params)
    procedural_path=version_dir/"procedural.glb"; procedural.export(procedural_path)
    candidates=[{"engine":"procedural","path":procedural_path,"url":f"{version}/procedural.glb"}]
    ai_result=None; ai_error=None
    if reference_image:
        try:
            from PIL import Image
            import reconstruction_pipeline
            with Image.open(reference_image) as im:
                ai_result=reconstruction_pipeline.reconstruct(im.convert("RGB"),"object",str(version_dir/"ai"),"ai_asset")
            winner=ai_result.get("winner")
            if winner:
                ai_path=Path(winner["path"])
                candidates.append({"engine":winner["engine"],"path":ai_path,"url":str(ai_path.relative_to(root))})
            else:
                ai_error=ai_result.get("failures") or "Nenhum motor Image-to-3D produziu candidato válido."
        except Exception as exc:
            ai_error=f"{type(exc).__name__}: {exc}"
    # Hybrid keeps the AI mesh and adds authored procedural detail/base; it never merges or overwrites originals.
    hybrid=trimesh.Scene()
    if len(candidates)>1:
        ai_scene=_load_scene(candidates[1]["path"])
        _add_scene_copy(hybrid,ai_scene,"ai")
        bounds=ai_scene.bounds
        extent=bounds[1]-bounds[0]
        # Add a restrained plinth below the AI asset, scaled from its measured bounds.
        if np.all(np.isfinite(extent)) and np.all(extent>1e-5):
            base_h=max(float(extent[1])*.035,.01)
            base=trimesh.creation.box(extents=(float(extent[0])*1.04,base_h,float(extent[2])*1.04))
            base.apply_translation(((bounds[0][0]+bounds[1][0])/2,bounds[0][1]-base_h/2,(bounds[0][2]+bounds[1][2])/2))
            base.visual.material=_material((75,68,61,255),"procedural_base_pbr")
            base.visual.face_colors=(75,68,61,255)
            hybrid.add_geometry(base,node_name="procedural_base",geom_name="procedural_base")
    else:
        _add_scene_copy(hybrid,procedural,"procedural")
    hybrid.metadata.update({"pipeline":"hybrid_v1","category":category,"version":version,"units":"source_units"})
    hybrid_path=version_dir/"hybrid.glb"; hybrid.export(hybrid_path)
    report={"version":version,"category":category,"candidates":[{"engine":c["engine"],"url":c["url"]} for c in candidates],
            "ai_error":ai_error,"procedural_url":f"/projects/{folder.name}/hybrid/{version}/procedural.glb",
            "hybrid_url":f"/projects/{folder.name}/hybrid/{version}/hybrid.glb",
            "hybrid_path":str(hybrid_path),"created_at":time.time(),
            "reference_path":str(reference_image) if reference_image else None,
            "note":"Composição híbrida inicial: malha IA preservada com base procedural. Não equivale a fusão semântica completa."}
    (version_dir/"manifest.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    return report


def review_candidate(project_dir: str | Path, version: str, reference_image: Path | None = None) -> dict:
    folder=Path(project_dir); version_dir=folder/"hybrid"/version
    manifest_path=version_dir/"manifest.json"
    if not manifest_path.is_file(): raise FileNotFoundError("Versão híbrida não encontrada.")
    manifest=json.loads(manifest_path.read_text(encoding="utf-8"))
    glb=version_dir/"hybrid.glb"
    from model_comparator import evaluate_glb
    geometry=evaluate_glb(glb)
    render=_render_views(glb,version_dir/"views")
    images=[version_dir/"views"/name for name in render["views"]]
    critic=_critic_request(images,reference_image,{"category":manifest["category"],"target":"fidelidade visual e coerência multi-vista"})
    report={"version":version,"geometry":geometry,"rendering":render,"visual_critic":critic,
            "approval_ready":bool(geometry.get("valid") and render.get("available") and critic.get("available")
                                  and critic.get("scores",{}).get("overall",0)>=70),
            "limitations":["A pontuação geométrica mede integridade, não fidelidade perceptual.",
                           "Uma única foto não comprova a aparência das faces ocultas.",
                           "A aprovação não cria automaticamente colliders Rapier."]}
    manifest["review"]=report
    manifest_path.write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding="utf-8")
    return report


def refine_candidate(project_dir: str | Path, version: str, corrections: dict) -> dict:
    """Create a new procedural revision; previous versions remain immutable."""
    folder=Path(project_dir); source=folder/"hybrid"/version/"manifest.json"
    if not source.is_file(): raise FileNotFoundError("Versão de origem não encontrada.")
    manifest=json.loads(source.read_text(encoding="utf-8"))
    params=corrections.get("parameters") or {}
    allowed={"width","depth","height","roof_height","crown_radius","radius","seed"}
    params={k:v for k,v in params.items() if k in allowed and isinstance(v,(int,float))}
    category=manifest["category"]
    new=generate_candidate(folder,category,params,None)
    new["refined_from"]=version
    new["corrections"]=corrections.get("notes","")
    new_dir=folder/"hybrid"/new["version"]
    new_manifest=json.loads((new_dir/"manifest.json").read_text(encoding="utf-8"))
    new_manifest.update(refined_from=version,corrections=new["corrections"])
    (new_dir/"manifest.json").write_text(json.dumps(new_manifest,ensure_ascii=False,indent=2),encoding="utf-8")
    return new_manifest


# VLM Evaluation Engine integration. Kept here to preserve the existing pipeline API.
def review_candidate(project_dir: str | Path, version: str, reference_image: Path | None = None) -> dict:
    import vlm_evaluation
    folder = Path(project_dir)
    version_dir = folder / "hybrid" / version
    manifest_path = version_dir / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError("Versão híbrida não encontrada.")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if reference_image is None and manifest.get("reference_path"):
        stored_reference = Path(manifest["reference_path"])
        if stored_reference.is_file():
            reference_image = stored_reference
    glb = version_dir / "hybrid.glb"
    if not glb.is_file():
        raise FileNotFoundError("GLB da versão não encontrado.")
    geometry = vlm_evaluation.geometry_metrics(glb)
    components = vlm_evaluation.component_inventory(glb)
    render = _render_views(glb, version_dir / "views")
    images = [version_dir / "views" / (name + ".png") for name in VIEWS] if render.get("available") else []
    visual = vlm_evaluation.evaluate_visual(folder, manifest.get("category", "unknown"), images, reference_image, components)
    config = vlm_evaluation.get_config(folder)
    mode = config.get("mode", "vlm")
    geometry_ready = bool(geometry.get("valid") and geometry.get("score", 0) >= 70)
    if mode == "geometry_only":
        approval_ready = bool(geometry_ready and render.get("available"))
    else:
        approval_ready = bool(geometry_ready and render.get("available") and visual.get("available")
                              and visual.get("scores", {}).get("overall", 0) >= 70)
    comparison = None
    previous_version = manifest.get("refined_from")
    if previous_version:
        previous_manifest_path = folder / "hybrid" / previous_version / "manifest.json"
        if previous_manifest_path.is_file():
            previous_manifest = json.loads(previous_manifest_path.read_text(encoding="utf-8"))
            previous_review = previous_manifest.get("review") or {}
            previous_geometry = (previous_review.get("geometry") or {}).get("score")
            previous_visual = ((previous_review.get("visual_critic") or {}).get("scores") or {}).get("overall")
            current_visual = (visual.get("scores") or {}).get("overall")
            comparison = {
                "previous_version": previous_version,
                "geometry_score_delta": round(geometry["score"] - previous_geometry, 2)
                    if isinstance(previous_geometry, (int, float)) else None,
                "visual_score_delta": round(current_visual - previous_visual, 2)
                    if isinstance(current_visual, (int, float)) and isinstance(previous_visual, (int, float)) else None,
                "previous_review_available": bool(previous_review),
            }
    if reference_image is not None:
        manifest["reference_path"] = str(reference_image)
    report = {
        "version": version, "mode": mode, "geometry": geometry, "rendering": render,
        "visual_critic": visual, "component_inventory": components,
        "semantic_refinement_available": bool(components),
        "comparison": comparison, "approval_ready": approval_ready,
        "evaluated_at": time.time(),
        "limitations": [
            "Métricas geométricas não substituem inspeção visual nem validam todos os defeitos topológicos.",
            "Uma única foto não comprova a aparência das faces ocultas.",
            "A aprovação visual não aprova automaticamente os colliders Rapier.",
        ],
    }
    (version_dir / "review.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    manifest["review"] = report
    manifest["review_history"] = (manifest.get("review_history") or []) + [{
        "evaluated_at": report["evaluated_at"], "mode": mode, "approval_ready": approval_ready,
        "visual_status": visual.get("status"), "geometry_valid": geometry.get("valid"),
    }]
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def refine_candidate(project_dir: str | Path, version: str, corrections: dict) -> dict:
    """Create an immutable revision changing only explicitly targeted scene nodes."""
    import shutil
    import vlm_evaluation
    folder=Path(project_dir); source_dir=folder/"hybrid"/version
    source_manifest=source_dir/"manifest.json"
    if not source_manifest.is_file(): raise FileNotFoundError("Versão de origem não encontrada.")
    manifest=json.loads(source_manifest.read_text(encoding="utf-8"))
    source_glb=source_dir/"hybrid.glb"
    if not source_glb.is_file(): raise FileNotFoundError("GLB da versão de origem não encontrado.")
    operations=corrections.get("operations")
    if operations is None: operations=((manifest.get("review") or {}).get("visual_critic") or {}).get("corrections",[])
    operations=vlm_evaluation.validate_operations(operations)
    if not operations: raise ValueError("Nenhuma operação de refinamento válida foi fornecida.")
    inventory=vlm_evaluation.component_inventory(source_glb)
    semantic=[x for x in operations if x["operation"].endswith("_component")]
    global_ops=[x for x in operations if not x["operation"].endswith("_component")]
    if semantic and global_ops:
        raise ValueError("Não misture operações globais e locais na mesma revisão. Execute uma revisão por escopo.")
    target_dir=folder/"hybrid"/f"v{int(time.time()*1000)}"
    suffix=1
    while target_dir.exists():
        target_dir=folder/"hybrid"/f"v{int(time.time()*1000)+suffix}"; suffix+=1
    version_id=target_dir.name; target_dir.mkdir(parents=True,exist_ok=False)
    refined_glb=target_dir/"hybrid.glb"
    if semantic:
        result=vlm_evaluation.apply_semantic_operations(source_glb,refined_glb,semantic,inventory)
    else:
        result=vlm_evaluation.apply_operations(source_glb,refined_glb,global_ops)
    for name in ("procedural.glb","ai.glb"):
        if (source_dir/name).is_file(): shutil.copy2(source_dir/name,target_dir/name)
    reference_path=manifest.get("reference_path")
    refined={
        "version":version_id,"category":manifest.get("category","unknown"),"refined_from":version,
        "created_at":time.time(),"reference_path":reference_path,
        "hybrid_url":f"/projects/{folder.name}/hybrid/{version_id}/hybrid.glb",
        "hybrid_path":str(refined_glb),"candidates":manifest.get("candidates",[]),
        "refinement":result,"refinement_scope":"component_nodes" if semantic else "global",
        "component_inventory_before":inventory,"corrections":corrections.get("notes",""),
        "note":"Nova versão imutável. Somente os nós selecionados foram transformados; execute nova crítica e aprovação.",
    }
    (target_dir/"manifest.json").write_text(json.dumps(refined,ensure_ascii=False,indent=2),encoding="utf-8")
    return refined


# Optional EGL/off-screen renderer. The original Trimesh renderer remains a fallback.
_render_views_legacy = _render_views

def _render_views(glb_path: Path, output: Path) -> dict:
    output.mkdir(parents=True, exist_ok=True)
    try:
        os.environ.setdefault("PYOPENGL_PLATFORM", "egl")
        import pyrender
        scene_mesh = _load_scene(glb_path)
        bounds = scene_mesh.bounds
        center = (bounds[0] + bounds[1]) / 2
        radius = max(float(np.linalg.norm(bounds[1] - bounds[0])) * 1.8, 1.0)
        renderer = pyrender.OffscreenRenderer(viewport_width=768, viewport_height=768, point_size=2.0)
        directions = {
            "front": [0, 0, 1], "back": [0, 0, -1], "left": [-1, 0, 0],
            "right": [1, 0, 0], "top": [0, 1, 0], "front_three_quarter": [1, .65, 1],
        }
        saved = []
        try:
            for view, vector in directions.items():
                render_scene = pyrender.Scene(
                    bg_color=np.array([0.055, 0.065, 0.08, 1.0]),
                    ambient_light=np.array([0.42, 0.42, 0.42]),
                )
                for node in scene_mesh.graph.nodes_geometry:
                    transform, geometry_name = scene_mesh.graph.get(node)
                    geometry = scene_mesh.geometry[geometry_name]
                    if isinstance(geometry, trimesh.Trimesh):
                        render_scene.add(pyrender.Mesh.from_trimesh(geometry, smooth=False), pose=transform)
                direction = np.asarray(vector, dtype=float)
                direction /= np.linalg.norm(direction)
                eye = center + direction * radius
                up = np.array([0.0, 0.0, -1.0]) if view == "top" else np.array([0.0, 1.0, 0.0])
                forward = center - eye
                forward /= np.linalg.norm(forward)
                right = np.cross(forward, up)
                right /= max(np.linalg.norm(right), 1e-9)
                camera_up = np.cross(right, forward)
                pose = np.eye(4)
                pose[:3, 0] = right
                pose[:3, 1] = camera_up
                pose[:3, 2] = -forward
                pose[:3, 3] = eye
                camera = pyrender.PerspectiveCamera(yfov=np.pi / 3.0, znear=0.01, zfar=radius * 8)
                render_scene.add(camera, pose=pose)
                light = pyrender.DirectionalLight(color=np.ones(3), intensity=2.5)
                render_scene.add(light, pose=pose)
                color, _ = renderer.render(render_scene)
                from PIL import Image
                Image.fromarray(color).save(output / f"{view}.png")
                saved.append(f"{view}.png")
        finally:
            renderer.delete()
        return {"available": len(saved) == 6, "views": saved, "renderer": "pyrender/EGL",
                "resolution": [768, 768], "camera_views": list(directions)}
    except Exception as pyrender_error:
        fallback = _render_views_legacy(glb_path, output)
        if fallback.get("available"):
            fallback["fallback_reason"] = f"pyrender indisponível: {type(pyrender_error).__name__}: {pyrender_error}"
        else:
            fallback["pyrender_error"] = f"{type(pyrender_error).__name__}: {pyrender_error}"
        return fallback


def _renderer_available() -> bool:
    try:
        import vlm_evaluation
        return vlm_evaluation.renderer_available()
    except Exception:
        return False
