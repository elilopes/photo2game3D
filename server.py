"""photo2game — servidor local.

    python server.py            ->  http://localhost:5000

Variáveis de ambiente (opcionais):
    BLENDER=/caminho/blender    executável do Blender (para gerar FBX e .blend)
    PORT=5000                   porta
    PHOTO2GAME_DEPTH=heuristic  modo SEM IA, só para testar o sistema (qualidade baixa)

Fluxo: foto -> /api/generate -> viewer testa o ambiente -> botão Exportar -> o VIEWER monta o GLB
a partir da cena ao vivo e envia para /api/export, que apenas converte para os outros formatos.
"""
import glob
import importlib.util
import json
import mimetypes
import os
import pathlib
import re
import shutil
import time
import subprocess
import sys
import uuid
import numpy as np
import trimesh
import zipfile

from flask import Flask, abort, jsonify, request, send_from_directory
from PIL import Image, ImageOps
from werkzeug.exceptions import HTTPException

import depth as depthmod
from mesh_builder import build_relief, sample_colors
from panorama import build_panorama
import scene_assets
import photo_enhance
import ai_reconstruction
import building_reconstruction
import image_to_3d
import model_manager
import reconstruction_pipeline
import model_comparator
import world_models
import open3d_geometry
import open3d_fusion
import geometry_toolchain
import rapier_colliders
import hybrid_asset_pipeline
import mapanything_adapter
import alicevision_adapter
import ai_model_settings
import uv_mapping
import texture_projection
import mask_editor
import mesh_repair
import mesh_optimization
import glb_validator

# No Windows o registro às vezes devolve text/plain para .js e o navegador recusa os módulos.
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/javascript", ".mjs")
mimetypes.add_type("model/gltf-binary", ".glb")

ROOT = pathlib.Path(__file__).resolve().parent
VIEWER = ROOT / "viewer"
PROJECTS = ROOT / "projects"
PID_RE = re.compile(r"^[0-9a-f]{8}$")

PROJECTS.mkdir(exist_ok=True)
app = Flask(__name__, static_folder=str(VIEWER), static_url_path="")
app.config.update(MAX_CONTENT_LENGTH=20 * 1024 * 1024 * 1024, SEND_FILE_MAX_AGE_DEFAULT=0)


@app.errorhandler(Exception)
def on_error(exc):
    if isinstance(exc, HTTPException):
        return jsonify(error=exc.description), exc.code
    app.logger.exception(exc)
    return jsonify(error=f"{type(exc).__name__}: {exc}"), 500


def project_dir(pid: str) -> pathlib.Path:
    if not PID_RE.match(pid):
        abort(404, "Projeto inválido.")
    p = PROJECTS / pid
    if not p.is_dir():
        abort(404, "Projeto não encontrado.")
    return p


def find_blender():
    cands = [os.environ.get("BLENDER"), shutil.which("blender"),
             "/Applications/Blender.app/Contents/MacOS/Blender"]
    cands += sorted(glob.glob(r"C:\Program Files\Blender Foundation\Blender *\blender.exe"), reverse=True)
    return next((c for c in cands if c and os.path.exists(c)), None)


def converter_command(src: pathlib.Path, out: pathlib.Path):
    script = str(ROOT / "convert_export.py")
    exe = find_blender()
    if exe:
        return [exe, "-b", "--factory-startup", "-P", script, "--", str(src), str(out)]
    if importlib.util.find_spec("bpy"):  # módulo bpy instalado via pip
        return [sys.executable, script, "--", str(src), str(out)]
    return None



@app.post("/api/processing/<pid>/uv")
def processing_uv(pid):
    project = project_dir(pid)
    upload = request.files.get("glb")
    if upload is None: abort(400, "Envie o GLB no campo 'glb'.")
    method = request.form.get("method", "auto")
    try:
        scene = trimesh.load(upload.stream, file_type="glb", force="scene", process=False)
        if not isinstance(scene, trimesh.Scene): scene = trimesh.Scene(scene)
        for name, mesh in list(scene.geometry.items()):
            if isinstance(mesh, trimesh.Trimesh):
                scene.geometry[name] = uv_mapping.generate_uv(mesh, method=method)
        out = project / "processing"; out.mkdir(exist_ok=True)
        target = out / f"uv_{uuid.uuid4().hex[:8]}.glb"
        target.write_bytes(scene.export(file_type="glb"))
        return jsonify(ok=True, url=f"/projects/{pid}/processing/{target.name}",
                       report={str(k): uv_mapping.validate_uv(v) for k,v in scene.geometry.items()
                               if isinstance(v,trimesh.Trimesh)})
    except (ValueError, TypeError) as exc: abort(400, str(exc))


@app.post("/api/processing/<pid>/texture-project")
def processing_texture_project(pid):
    project = project_dir(pid)
    glb, image = request.files.get("glb"), request.files.get("image")
    if glb is None or image is None: abort(400, "Envie os arquivos glb e image.")
    try:
        scene = trimesh.load(glb.stream, file_type="glb", force="scene", process=False)
        if not isinstance(scene, trimesh.Scene): scene = trimesh.Scene(scene)
        camera = json.loads(request.form.get("world_to_camera", "null"))
        intrinsics = json.loads(request.form.get("intrinsics", "null"))
        if not isinstance(camera, list) or not isinstance(intrinsics, list):
            abort(400, "Informe world_to_camera e intrinsics como matrizes JSON.")
        img = Image.open(image.stream).convert("RGB")
        projected, reports = [], {}
        for node in sorted(scene.graph.nodes_geometry, key=str):
            transform, geom = scene.graph.get(node)
            mesh = scene.geometry[geom]
            if not isinstance(mesh, trimesh.Trimesh): continue
            # Camera matrices are defined in world space; mesh vertices are transformed to world.
            world_mesh = mesh.copy()
            world_mesh.vertices = trimesh.transform_points(mesh.vertices, transform)
            result = texture_projection.project_texture(world_mesh, img, camera, intrinsics)
            projected.append(result); reports[str(node)] = result["coverage"]
        # Composite by geometry using world-space vertex projections, then map colors back to each node.
        for node in sorted(scene.graph.nodes_geometry, key=str):
            transform, geom = scene.graph.get(node); mesh = scene.geometry[geom]
            if not isinstance(mesh, trimesh.Trimesh): continue
            world_mesh = mesh.copy(); world_mesh.vertices = trimesh.transform_points(mesh.vertices, transform)
            result = texture_projection.project_texture(world_mesh, img, camera, intrinsics)
            colored = texture_projection.composite_vertex_colors(world_mesh, [result])
            colored.vertices = trimesh.transform_points(colored.vertices, np.linalg.inv(transform))
            scene.geometry[geom] = colored
        out = project / "processing"; out.mkdir(exist_ok=True)
        target = out / f"texture_{uuid.uuid4().hex[:8]}.glb"
        target.write_bytes(scene.export(file_type="glb"))
        return jsonify(ok=True,url=f"/projects/{pid}/processing/{target.name}",coverage=reports,
                       note="Projeção calibrada aplicada como vertex colors; não é ainda um bake de atlas UV.")
    except (ValueError, TypeError, json.JSONDecodeError) as exc: abort(400, str(exc))



@app.post("/api/processing/<pid>/texture-bake")
def processing_texture_bake(pid):
    project=project_dir(pid); glb=request.files.get("glb")
    uploads=request.files.getlist("images") or ([request.files.get("image")] if request.files.get("image") else [])
    if glb is None or not uploads: abort(400,"Envie o GLB e uma ou mais imagens.")
    try:
        scene=trimesh.load(glb.stream,file_type="glb",force="scene",process=False)
        if not isinstance(scene,trimesh.Scene): scene=trimesh.Scene(scene)
        cameras_raw=request.form.get("cameras")
        if cameras_raw:
            cameras=json.loads(cameras_raw)
            if not isinstance(cameras,list) or len(cameras)!=len(uploads):
                abort(400,"cameras deve ser uma lista com um registro por imagem.")
        else:
            cameras=[{"world_to_camera":json.loads(request.form.get("world_to_camera","null")),
                      "intrinsics":json.loads(request.form.get("intrinsics","null"))}]
            if len(uploads)!=1: abort(400,"Para múltiplas imagens, envie cameras como lista JSON.")
        source_images=[Image.open(item.stream).convert("RGB") for item in uploads]
        views=[{"image":source_images[i],
                "world_to_camera":np.asarray(camera.get("world_to_camera"),dtype=float),
                "intrinsics":np.asarray(camera.get("intrinsics"),dtype=float)}
               for i,camera in enumerate(cameras)]
        resolution=int(request.form.get("resolution",2048))
        reports={}
        for node in sorted(scene.graph.nodes_geometry,key=str):
            transform,geom=scene.graph.get(node); mesh=scene.geometry[geom]
            if not isinstance(mesh,trimesh.Trimesh): continue
            mapped=uv_mapping.generate_uv(mesh,"preserve" if uv_mapping.validate_uv(mesh)["valid"] else "auto")
            baked=texture_projection.bake_views_to_uv(mapped,views,resolution=resolution,
                    world_transform=transform)
            old=getattr(mesh.visual,"material",None)
            metallic=float(getattr(old,"metallicFactor",0.0) or 0.0)
            roughness=float(getattr(old,"roughnessFactor",1.0) if getattr(old,"roughnessFactor",None) is not None else 1.0)
            material=trimesh.visual.material.PBRMaterial(
                name=str(getattr(old,"name","Photo2Game3D projected material")),
                baseColorTexture=baked["image"],metallicFactor=metallic,roughnessFactor=roughness)
            mapped.visual=trimesh.visual.texture.TextureVisuals(uv=np.asarray(mapped.visual.uv),material=material)
            baked_name=f"{geom}__texture_baked_{uuid.uuid4().hex[:8]}"
            scene.geometry[baked_name]=mapped
            scene.graph.update(frame_to=node,geometry=baked_name)
            reports[str(node)]={"coverage":baked["coverage"],"covered_texels":baked["covered_texels"],
                                "resolution":baked["resolution"],"views":baked["views"]}
        out=project/"processing"; out.mkdir(exist_ok=True)
        target=out/f"texture_bake_{uuid.uuid4().hex[:8]}.glb"
        target.write_bytes(scene.export(file_type="glb"))
        return jsonify(ok=True,url=f"/projects/{pid}/processing/{target.name}",report=reports,
                       note="Multi-view calibrated UV atlas bake; uncovered texels remain black.")
    except (ValueError,TypeError,KeyError,json.JSONDecodeError) as exc: abort(400,str(exc))


@app.post("/api/processing/<pid>/mask")
def processing_mask(pid):
    project = project_dir(pid)
    first = request.files.get("mask")
    if first is None: abort(400, "Envie uma máscara PNG.")
    try:
        mask = mask_editor.load_mask(first.stream)
        operation = request.form.get("operation", "paint")
        if operation == "combine":
            second = request.files.get("mask2")
            if second is None: abort(400, "A operação combine exige mask2.")
            mask = mask_editor.combine(mask, mask_editor.load_mask(second.stream),
                                       request.form.get("mode", "add"))
        elif operation in ("dilate", "erode"):
            mask = mask_editor.morphology(mask, operation, int(request.form.get("radius", 2)))
        elif operation == "feather":
            mask = mask_editor.feather(mask, int(request.form.get("radius", 2)))
        elif operation == "paint":
            points = json.loads(request.form.get("points", "[]"))
            mask = mask_editor.paint(mask, points, int(request.form.get("radius", 12)),
                                     int(request.form.get("value", 255)))
        else: abort(400, "Operação de máscara desconhecida.")
        out = project / "processing"; out.mkdir(exist_ok=True)
        target = out / f"mask_{uuid.uuid4().hex[:8]}.png"
        mask_editor.save_mask(mask, target)
        return jsonify(ok=True,url=f"/projects/{pid}/processing/{target.name}",
                       width=mask.width,height=mask.height)
    except (ValueError, TypeError, json.JSONDecodeError) as exc: abort(400, str(exc))


@app.post("/api/processing/<pid>/repair")
def processing_repair(pid):
    project = project_dir(pid); upload=request.files.get("glb")
    if upload is None: abort(400,"Envie o GLB no campo 'glb'.")
    try:
        scene=trimesh.load(upload.stream,file_type="glb",force="scene",process=False)
        if not isinstance(scene,trimesh.Scene): scene=trimesh.Scene(scene)
        report={}
        for name,mesh in list(scene.geometry.items()):
            if isinstance(mesh,trimesh.Trimesh):
                repaired,details=mesh_repair.repair_mesh(mesh,
                    fill_holes=request.form.get("fill_holes","false").lower()=="true")
                scene.geometry[name]=repaired; report[str(name)]=details
        out=project/"processing"; out.mkdir(exist_ok=True)
        target=out/f"repaired_{uuid.uuid4().hex[:8]}.glb"; target.write_bytes(scene.export(file_type="glb"))
        return jsonify(ok=True,url=f"/projects/{pid}/processing/{target.name}",report=report)
    except (ValueError,TypeError) as exc: abort(400,str(exc))


@app.post("/api/processing/<pid>/optimize")
def processing_optimize(pid):
    project=project_dir(pid); upload=request.files.get("glb")
    if upload is None: abort(400,"Envie o GLB no campo 'glb'.")
    try:
        mode=request.form.get("mode","decimate")
        target_faces=int(request.form.get("target_faces","50000"))
        scene=trimesh.load(upload.stream,file_type="glb",force="scene",process=False)
        if not isinstance(scene,trimesh.Scene): scene=trimesh.Scene(scene)
        report={}
        for name,mesh in list(scene.geometry.items()):
            if not isinstance(mesh,trimesh.Trimesh): continue
            if mode=="decimate" and len(mesh.faces)>target_faces:
                optimized,details=mesh_optimization.simplify_mesh(mesh,target_faces)
            elif mode=="voxel_remesh":
                optimized,details=mesh_optimization.voxel_remesh(mesh,float(request.form.get("pitch","0.05")))
            elif mode=="decimate":
                optimized,details=mesh.copy(),{"input_faces":len(mesh.faces),"output_faces":len(mesh.faces),"simplified":False}
            else:
                abort(400,"mode deve ser decimate ou voxel_remesh.")
            scene.geometry[name]=optimized; report[str(name)]=details
        out=project/"processing"; out.mkdir(exist_ok=True)
        target=out/f"optimized_{uuid.uuid4().hex[:8]}.glb"; target.write_bytes(scene.export(file_type="glb"))
        return jsonify(ok=True,url=f"/projects/{pid}/processing/{target.name}",mode=mode,report=report)
    except (ValueError,TypeError,RuntimeError) as exc: abort(400,str(exc))


@app.post("/api/processing/<pid>/validate-glb")
def processing_validate_glb(pid):
    project_dir(pid)
    upload=request.files.get("glb")
    if upload is None: abort(400,"Envie o GLB no campo 'glb'.")
    target=project_dir(pid)/f".validate_{uuid.uuid4().hex[:8]}.glb"
    try:
        upload.save(target)
        report=glb_validator.validate_glb(target,strict=request.form.get("strict","false").lower()=="true")
        return jsonify(ok=report["valid"],report=report), (200 if report["valid"] else 422)
    finally:
        target.unlink(missing_ok=True)


@app.get("/")
def index():
    return send_from_directory(VIEWER, "index.html")


@app.get("/api/models")
def models_status():
    return jsonify(models=model_manager.model_status(), settings=ai_model_settings.get_settings())


@app.get("/api/models/settings")
def get_model_settings():
    return jsonify(settings=ai_model_settings.get_settings())


@app.post("/api/models/settings")
def save_model_settings():
    data=request.get_json(silent=True) or {}
    try:
        settings=ai_model_settings.update_settings(data.get("settings",{}))
        return jsonify(ok=True,settings=settings)
    except ValueError as exc:
        abort(400,str(exc))


@app.post("/api/models/download")
def download_model():
    data = request.get_json(silent=True) or {}
    name = data.get("model", "")
    try:
        result = model_manager.download_model(name)
        return jsonify(ok=True, model=result)
    except Exception as exc:
        app.logger.exception("Falha ao baixar modelo %s", name)
        return jsonify(error=f"{type(exc).__name__}: {exc}"), 500


@app.post("/api/models/import")
def import_model():
    name = request.form.get("model", "")
    files = request.files.getlist("files")
    if not files:
        abort(400, "Selecione a pasta do modelo para importar.")
    try:
        return jsonify(ok=True, **model_manager.import_model_files(name, files))
    except ValueError as exc:
        abort(400, str(exc))


@app.get("/api/dependencies")
def dependencies_status():
    """Check required Python packages, optional integrations and bundled viewer assets."""
    checks = []

    def package(label, module, required=True, note=""):
        try:
            available = importlib.util.find_spec(module) is not None
        except (ImportError, ValueError):
            available = False
        checks.append({
            "name": label, "available": available,
            "required": required, "detail": note or (f"Módulo Python: {module}"),
        })

    package("Flask", "flask", True, "Servidor web e API")
    package("NumPy", "numpy", True, "Operações numéricas")
    package("Pillow", "PIL", True, "Leitura e processamento de imagens")
    package("Trimesh", "trimesh", True, "Geração e exportação de malhas 3D")
    package("OpenCV", "cv2", True, "Processamento e segmentação de imagens")
    package("PyTorch", "torch", True, "Modelo de profundidade e inferência IA")
    package("Transformers", "transformers", True, "Pipeline de profundidade")
    package("Hugging Face Hub", "huggingface_hub", False, "Download automático dos pesos")
    package("Requests", "requests", False, "Integração com serviços Image-to-3D remotos")
    package("Open3D", "open3d", False, "Limpeza geométrica e geração opcional de proxy de colisão")
    map_status = mapanything_adapter.status()
    checks.append({"name": "MapAnything (ambiente isolado)", "available": map_status["available"],
                   "required": False, "detail": map_status["detail"]})

    git_path = shutil.which("git")
    checks.append({"name": "Git", "available": bool(git_path), "required": False,
                   "detail": git_path or "Necessário para clonar repositórios oficiais."})
    blender = find_blender()
    checks.append({"name": "Blender", "available": bool(blender) or importlib.util.find_spec("bpy") is not None,
                   "required": False, "detail": blender or ("Módulo bpy disponível" if importlib.util.find_spec("bpy") else "Exportação FBX/.blend; GLB continua disponível.")})

    for label, rel in [
        ("Three.js", "vendor/three.module.js"),
        ("Rapier", "vendor/rapier.es.js"),
        ("Visualizador principal", "viewer/index.html"),
    ]:
        asset = ROOT / rel
        checks.append({"name": label, "available": asset.is_file(), "required": True,
                       "detail": str(asset)})

    try:
        import torch
        cuda = bool(torch.cuda.is_available())
        gpu_name = torch.cuda.get_device_name(0) if cuda else "CUDA indisponível; inferência pode usar CPU"
        checks.append({"name": "GPU CUDA", "available": cuda, "required": False, "detail": gpu_name})
    except Exception as exc:
        checks.append({"name": "GPU CUDA", "available": False, "required": False, "detail": str(exc)})

    required_missing = sum(1 for item in checks if item["required"] and not item["available"])
    optional_missing = sum(1 for item in checks if not item["required"] and not item["available"])
    return jsonify(
        python_version=sys.version.split()[0],
        checks=checks,
        required_missing=required_missing,
        optional_missing=optional_missing,
        ok=required_missing == 0,
    )


@app.get("/api/status")
def status():
    return jsonify(depth=depthmod.available_backend(),
                   ai=ai_reconstruction.status(),
                   image_to_3d=image_to_3d.status(),
                   geometry={"open3d": open3d_geometry.status(), "fusion": open3d_fusion.status(), "toolchain": geometry_toolchain.status()},
                   mapanything=mapanything_adapter.status(),
                   alicevision={**alicevision_adapter.status(), "enabled": ai_model_settings.is_enabled("alicevision")},
                   converter=converter_command(ROOT, ROOT) is not None,
                   enhance=photo_enhance.available_enhancements())


@app.get("/projects/<pid>/<path:name>")
def project_file(pid, name):
    return send_from_directory(project_dir(pid), name)


@app.post("/api/generate")
def generate():
    t_inicio = time.perf_counter()
    f = request.files.get("image")
    if f is None:
        abort(400, "Envie a foto no campo 'image'.")
    try:
        img = ImageOps.exif_transpose(Image.open(f.stream)).convert("RGB")
    except Exception:
        abort(400, "Não consegui abrir esse arquivo como imagem.")
    img.thumbnail((2048, 2048))
    img = photo_enhance.preprocess(img)   # super-resolução + melhora de luz (fallback automático)

    pid = uuid.uuid4().hex[:8]
    proj = PROJECTS / pid
    proj.mkdir(parents=True)
    t_ref = [time.perf_counter()]

    def marca(nome):   # imprime o tempo da etapa e o acumulado no terminal
        agora = time.perf_counter()
        print(f"[geração {pid}] {nome}: {agora - t_ref[0]:.1f} s (total {agora - t_inicio:.1f} s)", flush=True)
        t_ref[0] = agora

    try:
        marca("pré-processamento da foto (super-resolução e luz)")
        photo = proj / "foto.jpg"
        img.save(photo, quality=92)
        depth = depthmod.estimate_depth(str(photo))
        marca("profundidade (modelo de IA)")

        semantic = None
        try:
            semantic = ai_reconstruction.analyze(img, str(proj / "semantica"))
            meta_semantic = semantic
            marca("segmentação semântica concluída")
        except Exception as exc:
            app.logger.warning("segmentação IA indisponível; usando fallback OpenCV: %s", exc)
            meta_semantic = {"available": False, "error": str(exc), "requested_mode": ai_reconstruction.mode()}
        scene, info = build_relief(img, depth)
        (proj / "cenario.glb").write_bytes(scene.export(file_type="glb"))
        marca("relevo e exportação do GLB")
        suggest = sample_colors(img)
        pano_info = build_panorama(img, suggest, str(proj / "panorama.jpg"))
        marca("cores e panorama")
        meta = dict(id=pid, relief=info, suggest=suggest, depth_backend=depthmod.available_backend(),
                    ai_scene=meta_semantic, panorama=f"/projects/{pid}/panorama.jpg", panorama_info=pano_info)

        # Contexto da foto (rural/urban/beach/snow/mixed) — ajusta objetos no viewer
        try:
            context = scene_assets.sample_context(img)
        except Exception:
            context = 'mixed'
        meta['context'] = context
        marca("classificação do contexto")

        # Piso retificado e árvores recortadas da foto
        fov = 55.0
        try:
            gl = scene_assets.detect_ground_row(img)
        except Exception:
            gl = None

        if gl is not None:
            try:
                tile_img, wm, dm = scene_assets.floor_tile(img, gl, fov=fov)
                tile_path = proj / "piso.jpg"
                tile_img.save(tile_path, quality=90)
                meta["floor"] = dict(url=f"/projects/{pid}/piso.jpg", width_m=wm, depth_m=dm)
            except Exception as exc:
                app.logger.warning("floor_tile falhou: %s", exc)

        try:
            tree_list = []
            if context not in ("urban", "alpine", "indoor", "cave"):
                tree_list = ai_reconstruction.extract_trees(
                    img, semantic, str(proj / "semantica"), fov=fov
                ) if semantic else []
            trees_meta = []
            max_trees = int(os.getenv("PHOTO2GAME_MAX_INSTANTMESH_TREES", "4"))
            for idx, tree in enumerate(tree_list[:max_trees]):
                sprite_path = proj / "semantica" / "trees" / tree["file"]
                try:
                    with Image.open(sprite_path) as tree_image:
                        result = reconstruction_pipeline.reconstruct(
                            tree_image, "object", str(proj / "candidates" / "trees" / str(idx)), f"tree_{idx}"
                        )
                    winner = result["winner"]
                    if not winner: raise RuntimeError(f"Nenhum motor produziu malha válida: {result['failures']}")
                    trees_meta.append(dict(
                        model_url=winner["url"], width_m=tree["width_m"], height_m=tree["height_m"],
                        x_m=tree["x_m"], z_m=tree["z_m"], bbox=tree["bbox"],
                        reconstruction=winner["engine"], candidates=result["candidates"],
                        selection_method=result["selection_method"]
                    ))
                    marca(f"InstantMesh árvore {idx + 1}/{min(len(tree_list), max_trees)}")
                except Exception as exc:
                    app.logger.warning("InstantMesh falhou para árvore %s; usando billboard: %s", idx, exc)
                    trees_meta.append(dict(
                        url=f"/projects/{pid}/semantica/trees/{tree['file']}",
                        width_m=tree["width_m"], height_m=tree["height_m"],
                        x_m=tree["x_m"], z_m=tree["z_m"], bbox=tree["bbox"],
                        reconstruction="billboard_fallback"
                    ))

            if trees_meta:
                meta["trees"] = trees_meta
            else:
                gl_veg = gl if gl is not None else int(img.size[1] * 0.60)
                fallback_trees = scene_assets.extract_trees(img, gl_veg, str(proj / "arvores"), fov=fov)
                meta["trees"] = [
                    dict(url=f"/projects/{pid}/arvores/{t['file']}",
                         width_m=t["width_m"], height_m=t["height_m"],
                         reconstruction="opencv_billboard")
                    for t in fallback_trees
                ]
        except Exception as exc:
            app.logger.warning("extração/reconstrução de árvores falhou: %s", exc)

        # Outros objetos segmentados (mobiliário, veículos, animais etc.) também viram malhas.
        try:
            object_list = ai_reconstruction.extract_objects(
                img, semantic, str(proj / "semantica"), fov=fov,
                max_objects=int(os.getenv("PHOTO2GAME_MAX_INSTANTMESH_OBJECTS", "4"))
            ) if semantic else []
            object_meta = []
            for idx, obj in enumerate(object_list):
                sprite_path = proj / "semantica" / "objects" / obj["file"]
                try:
                    with Image.open(sprite_path) as object_image:
                        result = reconstruction_pipeline.reconstruct(
                            object_image, "object", str(proj / "candidates" / "objects" / str(idx)),
                            f"object_{idx}_{re.sub(r'[^a-z0-9]+', '_', obj['label'].lower())[:24]}"
                        )
                    winner = result["winner"]
                    if not winner: raise RuntimeError(f"Nenhum motor produziu malha válida: {result['failures']}")
                    object_meta.append(dict(
                        model_url=winner["url"], width_m=obj["width_m"], height_m=obj["height_m"],
                        x_m=obj["x_m"], z_m=obj["z_m"], bbox=obj["bbox"],
                        label=obj["label"], reconstruction=winner["engine"],
                        candidates=result["candidates"], selection_method=result["selection_method"]
                    ))
                except Exception as exc:
                    app.logger.warning("InstantMesh falhou para objeto %s: %s", obj["label"], exc)
                    object_meta.append(dict(
                        url=f"/projects/{pid}/semantica/objects/{obj['file']}",
                        width_m=obj["width_m"], height_m=obj["height_m"],
                        x_m=obj["x_m"], z_m=obj["z_m"], bbox=obj["bbox"],
                        label=obj["label"], reconstruction="billboard_fallback"
                    ))
            if object_meta:
                meta["photo_objects"] = object_meta
        except Exception as exc:
            app.logger.warning("extração/reconstrução de objetos falhou: %s", exc)

        marca("árvores e objetos 3D")

        # Hunyuan3D gera a malha da edificação; o modelo procedural é fallback.
        try:
            facade = ai_reconstruction.extract_house(
                img, semantic, str(proj / "semantica"), fov=fov
            ) if semantic else None
            if facade:
                facade_path = proj / "semantica" / facade["file"]
                try:
                    with Image.open(facade_path) as facade_image:
                        result = reconstruction_pipeline.reconstruct(
                            facade_image, "building", str(proj / "candidates" / "building"), "edificacao"
                        )
                    winner = result["winner"]
                    if winner:
                        meta["house"] = dict(
                            model_url=winner["url"], width_m=facade["width_m"], height_m=facade["height_m"],
                            depth_m=float(max(facade["width_m"] * 0.55, 2.5)),
                            dist=facade["dist"], x_m=facade["x_m"], bbox=facade["bbox"],
                            reconstruction=winner["engine"], candidates=result["candidates"],
                            selection_method=result["selection_method"], texture=True
                        )
                        marca("Comparação Hunyuan3D-2.1/TRELLIS.2 concluída")
                except Exception as exc:
                    app.logger.warning("Hunyuan3D indisponível; usando reconstrução procedural: %s", exc)

            if "house" not in meta:
                building = building_reconstruction.build_building(
                    img, semantic, str(proj / "semantica"), fov=fov
                ) if semantic else None
                if building:
                    meta["house"] = dict(
                        model_url=f"/projects/{pid}/semantica/{building['file']}",
                        width_m=building["width_m"], height_m=building["height_m"],
                        depth_m=building["depth_m"], dist=building["dist"], x_m=building["x_m"],
                        bbox=building["bbox"], reconstruction=building["type"],
                        components=building["components"], door_detected=building["door_detected"],
                        windows_detected=building["windows_detected"]
                    )
                else:
                    gl_house = gl if gl is not None else int(img.size[1] * 0.73)
                    house = scene_assets.extract_house(img, gl_house, str(proj / "casa"), fov=fov)
                    if house:
                        meta["house"] = dict(
                            url=f"/projects/{pid}/casa/{house['file']}",
                            width_m=house["width_m"], height_m=house["height_m"],
                            dist=house["dist"], x_m=house["x_m"],
                            segmentation="opencv", reconstruction="facade_proxy"
                        )
        except Exception as exc:
            app.logger.warning("reconstrução da edificação falhou: %s", exc)

        marca("casa")
        (proj / "meta.json").write_text(json.dumps(meta))
    except depthmod.DepthBackendMissing as exc:
        shutil.rmtree(proj, ignore_errors=True)
        abort(503, str(exc))
    except Exception:
        shutil.rmtree(proj, ignore_errors=True)
        raise
    return jsonify(id=pid, relief_url=f"/projects/{pid}/cenario.glb", meta=meta)




@app.post("/api/geometry/process/<pid>")
def process_project_geometry(pid):
    """Create an optional Open3D collision proxy without changing the visual GLB."""
    folder = project_dir(pid)
    data = request.get_json(silent=True) or {}
    relative_path = data.get("path", "cenario.glb")
    target_triangles = data.get("target_triangles", 50000)
    try:
        source = open3d_geometry.resolve_project_file(pid, relative_path)
        result = open3d_geometry.process_mesh(
            pid, source, folder / "geometry" / "open3d",
            target_triangles=target_triangles,
        )
        result["url"] = f"/projects/{pid}/geometry/open3d/{result['artifact_file']}"
        meta_path = folder / "meta.json"
        if meta_path.is_file():
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            meta["geometry_processing"] = result
            meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        return jsonify(ok=True, result=result)
    except FileNotFoundError as exc:
        return jsonify(error=str(exc)), 404
    except (ValueError, TypeError) as exc:
        return jsonify(error=str(exc)), 400
    except RuntimeError as exc:
        return jsonify(error=str(exc)), 503
    except Exception as exc:
        app.logger.exception("Processamento Open3D falhou")
        return jsonify(error=f"{type(exc).__name__}: {exc}"), 500






@app.post("/api/geometry/clean/<pid>")
def clean_project_geometry(pid):
    folder = project_dir(pid)
    data = request.get_json(silent=True) or {}
    try:
        relative_path = data.get("path", "geometry/fusion/geometria_unificada_open3d.glb")
        source = open3d_geometry.resolve_project_file(pid, relative_path)
        engine = str(data.get("engine", "trimesh")).lower()
        target_triangles = data.get("target_triangles", 180000)
        output_dir = folder / "geometry" / "cleaning"
        if engine == "trimesh":
            result = geometry_toolchain.clean_with_trimesh(source, output_dir, target_triangles)
        elif engine == "meshlab":
            result = geometry_toolchain.clean_with_meshlab(source, output_dir, target_triangles)
        else:
            raise ValueError("Motor de limpeza inválido. Use trimesh ou meshlab.")
        result["url"] = f"/projects/{pid}/geometry/cleaning/{result['artifact_file']}"
        meta_path = folder / "meta.json"
        if meta_path.is_file():
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            meta["geometry_cleaning"] = result
            meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        return jsonify(ok=True, result=result)
    except FileNotFoundError as exc:
        return jsonify(error=str(exc)), 404
    except (ValueError, TypeError) as exc:
        return jsonify(error=str(exc)), 400
    except RuntimeError as exc:
        return jsonify(error=str(exc)), 503
    except Exception as exc:
        app.logger.exception("Limpeza geométrica falhou")
        return jsonify(error=f"{type(exc).__name__}: {exc}"), 500


@app.post("/api/geometry/pcl-filter/<pid>")
def filter_project_pointcloud_pcl(pid):
    folder = project_dir(pid)
    data = request.get_json(silent=True) or {}
    try:
        relative_path = data.get("path", "")
        if not isinstance(relative_path, str) or not relative_path.lower().endswith((".ply", ".pcd", ".xyz", ".pts")):
            raise ValueError("Informe uma nuvem PLY, PCD, XYZ ou PTS.")
        project = (folder / relative_path).resolve()
        if folder.resolve() not in project.parents or not project.is_file():
            raise FileNotFoundError("Nuvem não encontrada dentro do projeto.")
        result = geometry_toolchain.filter_with_pcl(
            project, folder / "geometry" / "pcl",
            mean_k=data.get("mean_k", 30),
            std_ratio=data.get("std_ratio", 1.5),
        )
        result["url"] = f"/projects/{pid}/geometry/pcl/{result['artifact_file']}"
        meta_path = folder / "meta.json"
        if meta_path.is_file():
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            meta["geometry_pcl_filter"] = result
            meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        return jsonify(ok=True, result=result)
    except FileNotFoundError as exc:
        return jsonify(error=str(exc)), 404
    except (ValueError, TypeError) as exc:
        return jsonify(error=str(exc)), 400
    except RuntimeError as exc:
        return jsonify(error=str(exc)), 503
    except Exception as exc:
        app.logger.exception("Filtragem PCL falhou")
        return jsonify(error=f"{type(exc).__name__}: {exc}"), 500


@app.get("/api/geometry/toolchain/status")
def geometry_toolchain_status():
    return jsonify(geometry={**geometry_toolchain.status(), "rapier_colliders": rapier_colliders.status()})


@app.post("/api/geometry/validate/<pid>")
def validate_project_geometry(pid):
    folder = project_dir(pid)
    data = request.get_json(silent=True) or {}
    try:
        relative_path = data.get("path", "geometry/fusion/geometria_unificada_open3d.glb")
        source = open3d_geometry.resolve_project_file(pid, relative_path)
        result = geometry_toolchain.validate_toolchain(
            source, folder / "geometry" / "validation",
            run_meshlab=bool(data.get("meshlab", False)),
            run_cloudcompare=bool(data.get("cloudcompare", False)),
            target_triangles=data.get("target_triangles", 180000),
        )
        result["source_path"] = relative_path
        result["artifacts"] = [
            {**item, "url": f"/projects/{pid}/geometry/validation/{item['artifact_file']}"}
            for item in result.get("artifacts", [])
        ]
        meta_path = folder / "meta.json"
        if meta_path.is_file():
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            meta["geometry_validation"] = result
            meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        return jsonify(ok=True, result=result)
    except FileNotFoundError as exc:
        return jsonify(error=str(exc)), 404
    except (ValueError, TypeError) as exc:
        return jsonify(error=str(exc)), 400
    except RuntimeError as exc:
        return jsonify(error=str(exc)), 503
    except Exception as exc:
        app.logger.exception("Validação geométrica falhou")
        return jsonify(error=f"{type(exc).__name__}: {exc}"), 500


@app.post("/api/geometry/rapier/decompose/<pid>")
def decompose_project_rapier_colliders(pid):
    folder = project_dir(pid)
    data = request.get_json(silent=True) or {}
    try:
        relative_path = data.get("path", "geometry/fusion/geometria_unificada_open3d.glb")
        source = open3d_geometry.resolve_project_file(pid, relative_path)
        rapier_dir = folder / "geometry" / "rapier"
        previous_approval = rapier_dir / "approved.json"
        if previous_approval.is_file():
            previous_approval.unlink()
        result = rapier_colliders.generate(source, rapier_dir,
            max_hulls=data.get("max_hulls", 32), threshold=data.get("threshold", 0.05))
        result["source_path"] = relative_path
        candidate_path = folder / "geometry" / "rapier" / result["artifact_file"]
        candidate_data = json.loads(candidate_path.read_text(encoding="utf-8"))
        candidate_data["source_path"] = relative_path
        candidate_path.write_text(json.dumps(candidate_data, ensure_ascii=False, indent=2), encoding="utf-8")
        result["url"] = f"/projects/{pid}/geometry/rapier/{result['artifact_file']}"
        result["preview_url"] = f"/projects/{pid}/geometry/rapier/{result['preview_file']}"
        meta_path = folder / "meta.json"
        if meta_path.is_file():
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            meta.pop("approved_rapier_geometry", None)
            meta["rapier_collider_candidate"] = result
            meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        return jsonify(ok=True, result=result)
    except FileNotFoundError as exc:
        return jsonify(error=str(exc)), 404
    except (ValueError, TypeError) as exc:
        return jsonify(error=str(exc)), 400
    except RuntimeError as exc:
        return jsonify(error=str(exc)), 503
    except Exception as exc:
        app.logger.exception("Decomposição convexa Rapier falhou")
        return jsonify(error=f"{type(exc).__name__}: {exc}"), 500


@app.post("/api/geometry/rapier/approve/<pid>")
def approve_project_rapier_geometry(pid):
    folder = project_dir(pid)
    data = request.get_json(silent=True) or {}
    try:
        if data.get("approved") is not True:
            raise ValueError("A aprovação explícita é obrigatória.")
        source_path = data.get("path", "")
        source = open3d_geometry.resolve_project_file(pid, source_path)
        candidate_path = folder / "geometry" / "rapier" / "colliders_rapier.json"
        if not candidate_path.is_file():
            raise FileNotFoundError("Gere a decomposição convexa antes de aprovar.")
        candidate = json.loads(candidate_path.read_text(encoding="utf-8"))
        if candidate.get("source_file") != source.name or candidate.get("source_path") != source_path or not candidate.get("parts"):
            raise ValueError("O candidato de colisão não corresponde à malha selecionada.")
        manifest = {"approved": True, "source_path": source_path,
            "model_url": f"/projects/{pid}/{source_path}",
            "colliders_url": f"/projects/{pid}/geometry/rapier/colliders_rapier.json",
            "engine": candidate.get("engine"), "hull_count": candidate.get("hull_count"),
            "approved_at": time.time(), "source_preserved": True}
        approval_path = folder / "geometry" / "rapier" / "approved.json"
        approval_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        candidate["approved"] = True
        candidate_path.write_text(json.dumps(candidate, ensure_ascii=False, indent=2), encoding="utf-8")
        meta_path = folder / "meta.json"
        if meta_path.is_file():
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            meta["approved_rapier_geometry"] = manifest
            meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        return jsonify(ok=True, manifest=manifest)
    except FileNotFoundError as exc:
        return jsonify(error=str(exc)), 404
    except (ValueError, TypeError) as exc:
        return jsonify(error=str(exc)), 400


@app.get("/api/geometry/rapier/approved/<pid>")
def get_approved_rapier_geometry(pid):
    folder = project_dir(pid)
    path = folder / "geometry" / "rapier" / "approved.json"
    if not path.is_file():
        return jsonify(approved=False)
    manifest = json.loads(path.read_text(encoding="utf-8"))
    if manifest.get("approved") is not True:
        return jsonify(approved=False)
    return jsonify(**manifest)


@app.post("/api/geometry/fuse/<pid>")
def fuse_project_candidates(pid):
    """Align and fuse completed MapAnything and Meshroom candidates into a new GLB."""
    folder = project_dir(pid)
    data = request.get_json(silent=True) or {}
    try:
        map_job_id = open3d_fusion.validate_job_id(data.get("mapanything_job_id"))
        alice_job_id = open3d_fusion.validate_job_id(data.get("alicevision_job_id"))
        map_root = (folder / "mapanything" / map_job_id / "output").resolve()
        alice_root = (folder / "alicevision" / alice_job_id / "output").resolve()
        if folder.resolve() not in map_root.parents or folder.resolve() not in alice_root.parents:
            raise ValueError("Tarefa fora da pasta do projeto.")
        map_mesh = map_root / "mapanything_scene.glb"
        alice_mesh = alice_root / "alicevision_scene.glb"
        if not map_mesh.is_file():
            raise FileNotFoundError("GLB concluído do MapAnything não encontrado.")
        if not alice_mesh.is_file():
            raise FileNotFoundError("GLB concluído do Meshroom/AliceVision não encontrado.")
        voxel_size = data.get("voxel_size", 0.025)
        target_triangles = data.get("target_triangles", 180000)
        result = open3d_fusion.fuse_candidates(
            map_mesh, alice_mesh, folder / "geometry" / "fusion",
            voxel_size=voxel_size, target_triangles=target_triangles,
        )
        fused_path = folder / "geometry" / "fusion" / result["artifact_file"]
        result["mesh_validation"] = geometry_toolchain.validate_mesh_file(fused_path)
        result["url"] = f"/projects/{pid}/geometry/fusion/{result['artifact_file']}"
        meta_path = folder / "meta.json"
        if meta_path.is_file():
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            meta["geometry_fusion"] = result
            meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        return jsonify(ok=True, result=result)
    except FileNotFoundError as exc:
        return jsonify(error=str(exc)), 404
    except (ValueError, TypeError) as exc:
        return jsonify(error=str(exc)), 400
    except RuntimeError as exc:
        return jsonify(error=str(exc)), 422
    except Exception as exc:
        app.logger.exception("Fusão geométrica Open3D falhou")
        return jsonify(error=f"{type(exc).__name__}: {exc}"), 500


@app.get("/api/mapanything/status")
def mapanything_status():
    result = mapanything_adapter.status()
    result["enabled"] = ai_model_settings.is_enabled("mapanything")
    return jsonify(result)


@app.post("/api/mapanything/reconstruct/<pid>")
def mapanything_reconstruct(pid):
    """Queue a MapAnything metric reconstruction from 2-30 photos of one scene."""
    folder = project_dir(pid)
    if not ai_model_settings.is_enabled("mapanything"):
        abort(400, "MapAnything está desativado em Gerenciar IA.")
    uploads = request.files.getlist("images")
    if len(uploads) < 2 or len(uploads) > 30:
        abort(400, "Envie de 2 a 30 fotografias do mesmo ambiente.")
    incoming = folder / "mapanything" / ("incoming_" + uuid.uuid4().hex[:12])
    incoming.mkdir(parents=True, exist_ok=False)
    saved = []
    try:
        total_upload_bytes = 0
        for index, upload in enumerate(uploads, start=1):
            try:
                upload.stream.seek(0, os.SEEK_END)
                upload_bytes = upload.stream.tell()
                upload.stream.seek(0)
                total_upload_bytes += upload_bytes
                if upload_bytes > 50 * 1024 * 1024 or total_upload_bytes > 500 * 1024 * 1024:
                    raise ValueError("Limite de upload excedido (50 MB por foto e 500 MB por tarefa).")
                image = ImageOps.exif_transpose(Image.open(upload.stream)).convert("RGB")
                if image.width < 64 or image.height < 64:
                    raise ValueError("Imagem muito pequena.")
                image.thumbnail((4096, 4096))
                target = incoming / f"view_{index:03d}.jpg"
                image.save(target, format="JPEG", quality=94, optimize=True)
                saved.append(target)
            except Exception as exc:
                raise ValueError(f"Fotografia {index} inválida: {exc}") from exc
        result = mapanything_adapter.start_job(pid, folder, saved)
        return jsonify(ok=True, engine="MapAnything", **result), 202
    except FileNotFoundError as exc:
        return jsonify(error=str(exc)), 404
    except (ValueError, TypeError) as exc:
        return jsonify(error=str(exc)), 400
    except RuntimeError as exc:
        return jsonify(error=str(exc)), 503
    except Exception as exc:
        app.logger.exception("Falha ao iniciar MapAnything")
        return jsonify(error=f"{type(exc).__name__}: {exc}"), 500
    finally:
        shutil.rmtree(incoming, ignore_errors=True)


@app.get("/api/mapanything/jobs/<pid>/<job_id>")
def mapanything_job_status(pid, job_id):
    folder = project_dir(pid)
    try:
        result = mapanything_adapter.get_job(folder, job_id)
        if result.get("status") == "completed":
            meta_path = folder / "meta.json"
            if meta_path.is_file():
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                jobs = meta.setdefault("mapanything_reconstructions", [])
                if not any(item.get("job_id") == job_id for item in jobs):
                    jobs.append({
                        "job_id": job_id, "engine": "MapAnything",
                        "artifact_url": result.get("artifact_url"),
                        "metadata_url": result.get("metadata_url"),
                        "meshroom_project_url": result.get("meshroom_project_url"),
                        "meshroom_log_url": result.get("meshroom_log_url"),
                        "report": result.get("report"),
                    })
                    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        return jsonify(result)
    except FileNotFoundError as exc:
        return jsonify(error=str(exc)), 404
    except ValueError as exc:
        return jsonify(error=str(exc)), 400


@app.get("/api/meshroom/status")
@app.get("/api/alicevision/status")
def alicevision_status():
    result = alicevision_adapter.status()
    result["enabled"] = ai_model_settings.is_enabled("alicevision")
    return jsonify(result)


@app.post("/api/meshroom/reconstruct/<pid>")
@app.post("/api/alicevision/reconstruct/<pid>")
def alicevision_reconstruct(pid):
    """Queue an AliceVision/Meshroom photogrammetry reconstruction from 2-100 photos."""
    folder = project_dir(pid)
    if not ai_model_settings.is_enabled("alicevision"):
        abort(400, "AliceVision está desativado em Gerenciar IA.")
    uploads = request.files.getlist("images")
    if len(uploads) < 2 or len(uploads) > 100:
        abort(400, "Envie de 2 a 100 fotografias do mesmo ambiente.")
    incoming = folder / "alicevision" / ("incoming_" + uuid.uuid4().hex[:12])
    incoming.mkdir(parents=True, exist_ok=False)
    saved = []
    try:
        total_upload_bytes = 0
        for index, upload in enumerate(uploads, start=1):
            try:
                upload.stream.seek(0, os.SEEK_END)
                upload_bytes = upload.stream.tell()
                upload.stream.seek(0)
                total_upload_bytes += upload_bytes
                if upload_bytes > 50 * 1024 * 1024 or total_upload_bytes > 1024 * 1024 * 1024:
                    raise ValueError("Limite excedido: 50 MB por foto e 1 GB por tarefa.")
                image = ImageOps.exif_transpose(Image.open(upload.stream)).convert("RGB")
                if image.width < 128 or image.height < 128:
                    raise ValueError("Imagem muito pequena para fotogrametria.")
                image.thumbnail((6000, 6000))
                target = incoming / f"view_{index:03d}.jpg"
                image.save(target, format="JPEG", quality=95, optimize=True)
                saved.append(target)
            except Exception as exc:
                raise ValueError(f"Fotografia {index} inválida: {exc}") from exc
        result = alicevision_adapter.start_job(folder, saved)
        return jsonify(ok=True, engine="AliceVision / Meshroom", **result), 202
    except FileNotFoundError as exc:
        return jsonify(error=str(exc)), 404
    except (ValueError, TypeError) as exc:
        return jsonify(error=str(exc)), 400
    except RuntimeError as exc:
        return jsonify(error=str(exc)), 503
    except Exception as exc:
        app.logger.exception("Falha ao iniciar AliceVision")
        return jsonify(error=f"{type(exc).__name__}: {exc}"), 500
    finally:
        shutil.rmtree(incoming, ignore_errors=True)


@app.get("/api/meshroom/jobs/<pid>/<job_id>")
@app.get("/api/alicevision/jobs/<pid>/<job_id>")
def alicevision_job_status(pid, job_id):
    folder = project_dir(pid)
    try:
        result = alicevision_adapter.get_job(folder, job_id)
        if result.get("status") == "completed":
            meta_path = folder / "meta.json"
            if meta_path.is_file():
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                jobs = meta.setdefault("alicevision_reconstructions", [])
                if not any(item.get("job_id") == job_id for item in jobs):
                    jobs.append({
                        "job_id": job_id, "engine": "Meshroom / AliceVision",
                        "artifact_url": result.get("artifact_url"),
                        "metadata_url": result.get("metadata_url"),
                        "report": result.get("report"),
                    })
                    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        return jsonify(result)
    except FileNotFoundError as exc:
        return jsonify(error=str(exc)), 404
    except ValueError as exc:
        return jsonify(error=str(exc)), 400

@app.post("/api/reconstruct/multiview/<pid>")
def reconstruct_multiview(pid):
    """Build an object mesh from two or more supplied views using Hunyuan3D-2mv."""
    folder=project_dir(pid)
    uploads=request.files.getlist("images")
    if len(uploads)<2: abort(400,"Envie pelo menos duas fotografias do mesmo objeto.")
    if not ai_model_settings.is_enabled("hunyuan3d2mv"): abort(400,"Hunyuan3D-2mv está desativado nas configurações.")
    images=[]
    for upload in uploads:
        try: images.append(ImageOps.exif_transpose(Image.open(upload.stream)).convert("RGB"))
        except Exception: abort(400,"Uma das fotografias não pôde ser aberta.")
    try:
        output=image_to_3d.generate_hunyuan3d2mv(images,str(folder/"candidates"/"hunyuan3d2mv"),"multiview_object")
        relative=output.resolve().relative_to(folder.resolve())
        return jsonify(ok=True,engine="hunyuan3d2mv",url=f"/projects/{pid}/{relative.as_posix()}")
    except Exception as exc:
        app.logger.exception("Hunyuan3D-2mv falhou")
        return jsonify(error=f"{type(exc).__name__}: {exc}"),500


@app.post("/api/world/reconstruct/<pid>")
def reconstruct_world(pid):
    """Run Lyra/VGGT scene services on the original project photograph."""
    folder=project_dir(pid); photo=folder/"foto.jpg"
    if not photo.is_file(): abort(404,"Foto original do projeto não encontrada.")
    results=[]; failures={}
    for key in ("hunyuanworld1","lyra2","vggt"):
        if not ai_model_settings.is_enabled(key): continue
        try: results.append(world_models.run_engine(key,str(photo),str(folder/"world"/key)))
        except Exception as exc: failures[key]=f"{type(exc).__name__}: {exc}"
    meta_path=folder/"meta.json"; meta=json.loads(meta_path.read_text())
    meta["world_reconstructions"]=results; meta["world_reconstruction_failures"]=failures
    meta_path.write_text(json.dumps(meta))
    return jsonify(results=results,failures=failures,message="HunyuanWorld-1/Lyra produzem mundos exploráveis; VGGT estima geometria e câmeras. Esses artefatos não são pontuados como malhas GLB de objetos.")

@app.post("/api/reconstruction/select/<pid>")
def select_reconstruction(pid):
    """Persist a user's manual candidate choice for a house/tree/object."""
    data=request.get_json(silent=True) or {}
    kind=data.get("kind"); index=data.get("index"); engine=data.get("engine")
    if kind not in {"house","photo_objects","trees"} or not isinstance(engine,str):
        abort(400,"Seleção inválida.")
    folder=project_dir(pid); path=folder/"meta.json"
    if not path.is_file(): abort(404,"Metadados do projeto não encontrados.")
    meta=json.loads(path.read_text())
    if kind=="house": item=meta.get("house")
    else:
        items=meta.get(kind) or []
        if not isinstance(index,int) or index<0 or index>=len(items): abort(404,"Objeto não encontrado.")
        item=items[index]
    if not item: abort(404,"Elemento não encontrado.")
    candidate=next((c for c in item.get("candidates",[]) if c.get("engine")==engine and c.get("evaluation",{}).get("valid")),None)
    if not candidate: abort(404,"Candidato válido não encontrado.")
    item["model_url"]=candidate["url"]; item.pop("url",None)
    item["reconstruction"]=engine; item["manual_selection"]=True
    path.write_text(json.dumps(meta))
    return jsonify(ok=True,selected=engine,meta=meta)

@app.get("/api/hybrid/status")
def hybrid_status():
    return jsonify(hybrid_asset_pipeline.status())

@app.post("/api/hybrid/generate/<pid>")
def hybrid_generate(pid):
    folder = project_dir(pid)
    category = (request.form.get("category") or "crate").strip().lower()
    allowed = {"house", "building", "house_facade", "tree", "pine", "rock", "boulder", "barrel", "column", "crate"}
    if category not in allowed: abort(400, "Categoria procedural inválida.")
    try:
        params = json.loads(request.form.get("parameters", "{}"))
        if not isinstance(params, dict): abort(400, "Parâmetros devem ser um objeto JSON.")
        upload = request.files.get("reference"); reference = None
        if upload and upload.filename:
            upload.stream.seek(0, os.SEEK_END); size = upload.stream.tell(); upload.stream.seek(0)
            if size > 20 * 1024 * 1024: abort(413, "Referência excede 20 MB.")
            image = ImageOps.exif_transpose(Image.open(upload.stream)).convert("RGB")
            if image.width < 64 or image.height < 64: abort(400, "Imagem de referência muito pequena.")
            reference = folder / "hybrid" / ("reference_" + uuid.uuid4().hex[:12] + ".jpg")
            reference.parent.mkdir(parents=True, exist_ok=True); image.save(reference, "JPEG", quality=94)
        result = hybrid_asset_pipeline.generate_candidate(folder, category, params, reference)
        return jsonify(ok=True, result=result, status=hybrid_asset_pipeline.status()), 201
    except (ValueError, TypeError) as exc: return jsonify(error=str(exc)), 400
    except Exception as exc:
        app.logger.exception("Geração híbrida falhou")
        return jsonify(error=f"{type(exc).__name__}: {exc}"), 500

@app.post("/api/hybrid/review/<pid>/<version>")
def hybrid_review(pid, version):
    folder = project_dir(pid)
    if not re.fullmatch(r"v[0-9]{13}", version): abort(400, "Versão inválida.")
    try:
        upload = request.files.get("reference"); reference = None
        if upload and upload.filename:
            upload.stream.seek(0, os.SEEK_END); size = upload.stream.tell(); upload.stream.seek(0)
            if size > 20 * 1024 * 1024: abort(413, "Referência excede 20 MB.")
            image = ImageOps.exif_transpose(Image.open(upload.stream)).convert("RGB")
            reference = folder / "hybrid" / f"{version}_review_reference.jpg"
            reference.parent.mkdir(parents=True, exist_ok=True); image.save(reference, "JPEG", quality=94)
        return jsonify(ok=True, result=hybrid_asset_pipeline.review_candidate(folder, version, reference))
    except FileNotFoundError as exc: return jsonify(error=str(exc)), 404
    except Exception as exc:
        app.logger.exception("Avaliação híbrida falhou")
        return jsonify(error=f"{type(exc).__name__}: {exc}"), 500

@app.post("/api/hybrid/refine/<pid>/<version>")
def hybrid_refine(pid, version):
    folder = project_dir(pid)
    if not re.fullmatch(r"v[0-9]{13}", version): abort(400, "Versão inválida.")
    data = request.get_json(silent=True) or {}
    try: return jsonify(ok=True, result=hybrid_asset_pipeline.refine_candidate(folder, version, data))
    except FileNotFoundError as exc: return jsonify(error=str(exc)), 404
    except (ValueError, TypeError) as exc: return jsonify(error=str(exc)), 400
    except Exception as exc:
        app.logger.exception("Refinamento híbrido falhou")
        return jsonify(error=f"{type(exc).__name__}: {exc}"), 500


@app.get("/api/hybrid/segmentation/status")
def hybrid_semantic_ai_status():
    try:
        import grounding_sam2
        return jsonify(ok=True, result=grounding_sam2.status())
    except Exception as exc:
        return jsonify(ok=True, result={"available":False,"error":str(exc)})


@app.post("/api/hybrid/segmentation/<pid>/<version>/text-prompt")
def hybrid_semantic_text_prompt(pid, version):
    """Run GroundingDINO detection and SAM2 masks on six viewer-rendered, camera-aligned views."""
    if not re.fullmatch(r"v[0-9]{13}", version): abort(400, "Versão inválida.")
    version_dir=project_dir(pid)/"hybrid"/version
    manifest=version_dir/"segmentation"/"face_id_manifest.json"
    if not manifest.is_file(): abort(409,"Gere primeiro os mapas de IDs das seis câmeras.")
    prompt=(request.form.get("prompt") or "").strip()
    if not prompt or len(prompt)>160: abort(400,"Informe um comando de texto com até 160 caracteres.")
    try:
        import grounding_sam2
        import semantic_surface_segmentation as semantic
        ai_status=grounding_sam2.status()
        if not ai_status["available"]:
            return jsonify(error="GroundingDINO + SAM2 não configurados.",details=ai_status),503
        images={}
        expected=int(json.loads(manifest.read_text(encoding="utf-8"))["resolution"])
        for view in semantic.VIEWS:
            upload=request.files.get("image_"+view)
            if upload is None:abort(400,"Imagem ausente para a vista "+view)
            upload.stream.seek(0,os.SEEK_END);size=upload.stream.tell();upload.stream.seek(0)
            if size>16*1024*1024:abort(413,"Imagem excede 16 MB: "+view)
            with Image.open(upload.stream) as source:
                if source.format!="PNG" or source.size!=(expected,expected):
                    abort(400,f"A vista {view} deve ser PNG {expected}x{expected}, alinhada aos mapas de faces.")
                images[view]=source.convert("RGB").copy()
        mask_dir=version_dir/"segmentation"/"masks"
        paths,reports=grounding_sam2.segment_six_views(images,prompt,mask_dir)
        result=semantic.project_semantic_masks(version_dir,request.form.get("label",prompt),paths,
                                                int(request.form.get("min_votes","1")))
        return jsonify(ok=True,result={"regions":result["regions"],"semantic_label":result["semantic_label"],
                                       "detections":reports,"mask_views":result["mask_views"],
                                       "note":result["note"]})
    except HTTPException:raise
    except (ValueError,TypeError,RuntimeError) as exc:return jsonify(error=str(exc)),400
    except Exception as exc:
        app.logger.exception("GroundingDINO + SAM2 text selection failed")
        return jsonify(error=f"{type(exc).__name__}: {exc}"),500


@app.post("/api/hybrid/segmentation/<pid>/<version>/manual")
def hybrid_semantic_manual(pid, version):
    if not re.fullmatch(r"v[0-9]{13}",version): abort(400,"Versão inválida.")
    payload=request.get_json(silent=True) or {}
    try:
        import semantic_surface_segmentation as semantic
        result=semantic.project_manual_face_selection(
            project_dir(pid)/"hybrid"/version,
            str(payload.get("label","Seleção manual")),
            payload.get("targets",[]))
        return jsonify(ok=True,result={"regions":result["regions"],"selected_face_ids":result["selected_face_ids"]})
    except FileNotFoundError as exc: return jsonify(error=str(exc)),404
    except (ValueError,TypeError) as exc: return jsonify(error=str(exc)),400


@app.post("/api/hybrid/segmentation/<pid>/<version>/views")
def hybrid_semantic_views(pid, version):
    """Create six camera-aligned triangle-ID/depth maps for semantic mask projection."""
    if not re.fullmatch(r"v[0-9]{13}", version): abort(400, "Versão inválida.")
    folder = project_dir(pid); version_dir = folder / "hybrid" / version
    glb = version_dir / "hybrid.glb"
    if not glb.is_file(): abort(404, "GLB da versão não encontrado.")
    try:
        import semantic_surface_segmentation as semantic
        result = semantic.build_face_id_views(glb, version_dir / "segmentation")
        result["maps"] = {name: f"/projects/{pid}/hybrid/{version}/segmentation/{name}_face_ids.png"
                          for name in semantic.VIEWS}
        return jsonify(ok=True, result=result)
    except (ValueError, TypeError) as exc: return jsonify(error=str(exc)), 400
    except Exception as exc:
        app.logger.exception("Geração de mapas de faces falhou")
        return jsonify(error=f"{type(exc).__name__}: {exc}"), 500


@app.post("/api/hybrid/segmentation/<pid>/<version>/project")
def hybrid_semantic_project(pid, version):
    """Project six externally generated binary semantic masks onto visible triangle IDs."""
    if not re.fullmatch(r"v[0-9]{13}", version): abort(400, "Versão inválida.")
    folder = project_dir(pid); version_dir = folder / "hybrid" / version
    manifest = version_dir / "segmentation" / "face_id_manifest.json"
    if not manifest.is_file(): abort(409, "Gere primeiro os seis mapas de identificação de faces.")
    try:
        import semantic_surface_segmentation as semantic
        label = (request.form.get("label") or "").strip()
        masks = {}
        mask_dir = version_dir / "segmentation" / "masks"
        mask_dir.mkdir(parents=True, exist_ok=True)
        for view in semantic.VIEWS:
            upload = request.files.get("mask_" + view)
            if upload is None or not upload.filename:
                abort(400, "Envie uma máscara PNG para cada uma das seis vistas. Ausente: " + view)
            upload.stream.seek(0, os.SEEK_END); size = upload.stream.tell(); upload.stream.seek(0)
            if size > 12 * 1024 * 1024: abort(413, "Máscara excede 12 MB: " + view)
            expected = int(json.loads(manifest.read_text(encoding="utf-8"))["resolution"])
            try:
                with Image.open(upload.stream) as source_mask:
                    if source_mask.format != "PNG" or source_mask.size != (expected, expected):
                        abort(400, f"Máscara {view} deve ser PNG de {expected}x{expected} pixels.")
                    image = source_mask.convert("L")
            except HTTPException:
                raise
            except Exception:
                abort(400, "Máscara inválida: " + view)
            path = mask_dir / f"{view}.png"; image.save(path, "PNG"); masks[view] = path
        min_votes = int(request.form.get("min_votes", "1"))
        if min_votes < 1 or min_votes > 6:
            abort(400, "Votos mínimos deve estar entre 1 e 6.")
        result = semantic.project_semantic_masks(version_dir, label, masks, min_votes=min_votes)
        return jsonify(ok=True, result=result)
    except HTTPException:
        raise
    except (ValueError, TypeError) as exc: return jsonify(error=str(exc)), 400
    except Exception as exc:
        app.logger.exception("Projeção de máscaras semânticas falhou")
        return jsonify(error=f"{type(exc).__name__}: {exc}"), 500


@app.post("/api/hybrid/segmentation/<pid>/<version>/refine")
def hybrid_semantic_refine(pid, version):
    """Create a new immutable GLB revision by smoothly editing a face-level semantic region."""
    if not re.fullmatch(r"v[0-9]{13}", version): abort(400, "Versão inválida.")
    folder = project_dir(pid); source_dir = folder / "hybrid" / version
    source_manifest = source_dir / "manifest.json"
    regions_path = source_dir / "segmentation" / "semantic_regions.json"
    if not source_manifest.is_file() or not regions_path.is_file():
        abort(409, "Gere as máscaras e projete-as sobre a malha antes de editar.")
    data = request.get_json(silent=True) or {}
    try:
        import semantic_surface_segmentation as semantic
        regions = json.loads(regions_path.read_text(encoding="utf-8"))
        region = next((item for item in regions.get("regions", [])
                       if item.get("region_id") == data.get("region_id")), None)
        if region is None: abort(404, "Região semântica não encontrada.")
        target_dir = folder / "hybrid" / f"v{int(time.time() * 1000)}"
        suffix = 1
        while target_dir.exists():
            target_dir = folder / "hybrid" / f"v{int(time.time() * 1000) + suffix}"; suffix += 1
        target_dir.mkdir(parents=True, exist_ok=False)
        result = semantic.refine_semantic_region(
            source_dir / "hybrid.glb", target_dir / "hybrid.glb", region,
            data.get("operation") or {}, int(data.get("falloff_rings", 3)))
        source = json.loads(source_manifest.read_text(encoding="utf-8"))
        refined = {**source, "version": target_dir.name, "refined_from": version,
                   "hybrid_path": str(target_dir / "hybrid.glb"),
                   "hybrid_url": f"/projects/{pid}/hybrid/{target_dir.name}/hybrid.glb",
                   "review": None, "review_history": [],
                   "approved_visual": False, "approved_at": None,
                   "semantic_refinement": result,
                   "semantic_region": {"region_id": region["region_id"], "label": region["label"],
                                       "face_count": region["face_count"]},
                   "note": "Revisão semântica imutável; exige nova renderização, avaliação e aprovação visual."}
        (target_dir / "manifest.json").write_text(
            json.dumps(refined, ensure_ascii=False, indent=2), encoding="utf-8")
        return jsonify(ok=True, result=refined)
    except HTTPException:
        raise
    except FileNotFoundError as exc: return jsonify(error=str(exc)), 404
    except (ValueError, TypeError) as exc: return jsonify(error=str(exc)), 400
    except Exception as exc:
        app.logger.exception("Refinamento de região semântica falhou")
        return jsonify(error=f"{type(exc).__name__}: {exc}"), 500


@app.post("/api/hybrid/approve/<pid>/<version>")
def hybrid_approve(pid, version):
    folder = project_dir(pid)
    if not re.fullmatch(r"v[0-9]{13}", version): abort(400, "Versão inválida.")
    path = folder / "hybrid" / version / "manifest.json"
    if not path.is_file(): abort(404, "Versão híbrida não encontrada.")
    manifest = json.loads(path.read_text(encoding="utf-8")); review = manifest.get("review") or {}
    if not review.get("approval_ready"): abort(409, "Requer geometria válida, seis vistas renderizadas e crítica visual real aprovada.")
    import shutil
    approved_dir = folder / "hybrid"
    approved_dir.mkdir(parents=True, exist_ok=True)
    approved_glb = approved_dir / "approved_visual.glb"
    source_glb = folder / "hybrid" / version / "hybrid.glb"
    if not source_glb.is_file(): abort(404, "GLB aprovado não encontrado.")
    shutil.copy2(source_glb, approved_glb)
    manifest["approved_visual"] = True; manifest["approved_at"] = time.time()
    manifest["approved_visual_path"] = "hybrid/approved_visual.glb"
    manifest["approved_visual_url"] = f"/projects/{pid}/hybrid/approved_visual.glb"
    (approved_dir / "approved_visual_manifest.json").write_text(
        json.dumps({"version": version, "approved_at": manifest["approved_at"]}, indent=2), encoding="utf-8")
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return jsonify(ok=True, version=version, approved_visual=True,
                   approved_visual_url=manifest["approved_visual_url"],
                   note="Malha visual aprovada e publicada para o viewer/export. A aprovação Rapier continua independente.")


@app.get("/api/hybrid/vlm/providers/<pid>")
def hybrid_vlm_providers(pid):
    import vlm_evaluation
    return jsonify(vlm_evaluation.registry(project_dir(pid)))

@app.put("/api/hybrid/vlm/config/<pid>")
def hybrid_vlm_config(pid):
    import vlm_evaluation
    data = request.get_json(silent=True)
    if not isinstance(data, dict): abort(400, "Configuração JSON inválida.")
    try:
        config = vlm_evaluation.save_config(project_dir(pid), data)
        return jsonify(ok=True, config=config, registry=vlm_evaluation.registry(project_dir(pid)))
    except ValueError as exc: return jsonify(error=str(exc)), 400

@app.get("/api/hybrid/approved/<pid>")
def hybrid_approved_visual(pid):
    folder = project_dir(pid)
    manifest_path = folder / "hybrid" / "approved_visual_manifest.json"
    approved_path = folder / "hybrid" / "approved_visual.glb"
    if not approved_path.is_file():
        return jsonify(approved=False)
    meta = {}
    if manifest_path.is_file():
        try: meta = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception: meta = {}
    return jsonify(approved=True, model_url=f"/projects/{pid}/hybrid/approved_visual.glb",
                   version=meta.get("version"))

@app.route("/api/scene/<pid>", methods=["GET", "PUT"])
def scene_state(pid):
    """Ajustes do usuário (scene.json). O viewer salva sozinho e reabre com ?projeto=<id>."""
    path = project_dir(pid) / "scene.json"
    if request.method == "PUT":
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            abort(400, "JSON inválido.")
        path.write_text(json.dumps(data))
        return jsonify(ok=True)
    if not path.exists():
        return jsonify(scene=None, meta=json.loads((project_dir(pid) / "meta.json").read_text())
                       if (project_dir(pid) / "meta.json").exists() else None)
    meta = project_dir(pid) / "meta.json"
    return jsonify(scene=json.loads(path.read_text()), meta=json.loads(meta.read_text()) if meta.exists() else None)


def obj_fallback(glb: pathlib.Path, out: pathlib.Path):
    """Sem Blender: gera o OBJ (estático) direto pelo trimesh."""
    import trimesh

    loaded = trimesh.load(str(glb), force="scene")
    loaded.export(str(out / "cenario_completo.obj"))


@app.post("/api/export/<pid>")
def export(pid):
    # 'novo' = cena que não veio de uma foto (ex.: GLB carregado para teste)
    if pid == "novo":
        pid = uuid.uuid4().hex[:8]
        (PROJECTS / pid).mkdir(parents=True)
    proj = project_dir(pid)

    glb = request.files.get("glb")
    if glb is None:
        abort(400, "O viewer não enviou o GLB da cena.")
    try:
        scene_json = json.loads(request.form.get("scene", "{}"))
    except ValueError:
        abort(400, "scene inválido.")

    out = proj / "export"
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir()
    glb_path = out / "cenario_completo.glb"
    glb.save(glb_path)
    (out / "cena.json").write_text(json.dumps(scene_json, indent=2, ensure_ascii=False))
    (proj / "scene.json").write_text(json.dumps(scene_json))

    warnings = []
    cmd = converter_command(glb_path, out)
    done = set()
    if cmd is None:
        warnings.append("Blender não encontrado: FBX e .blend não foram gerados. Instale o Blender e defina "
                        "BLENDER=/caminho/blender (ou pip install bpy) e exporte de novo.")
    else:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
        for line in proc.stdout.splitlines():
            if line.startswith("P2G_OK "):
                done.add(line.split()[1])
            elif line.startswith("P2G_FAIL "):
                warnings.append("Falha ao gerar " + line[len("P2G_FAIL "):])
        if proc.returncode != 0 and not done:
            warnings.append("O Blender terminou com erro: " + (proc.stderr or proc.stdout)[-400:])
    if "obj" not in done:
        try:
            obj_fallback(glb_path, out)
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"Não consegui gerar o OBJ: {exc}")

    with zipfile.ZipFile(out / "photo2game_exportacao.zip", "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(out.iterdir()):
            if p.name != "photo2game_exportacao.zip":
                z.write(p, p.name)

    files = [dict(name=p.name, size=p.stat().st_size, url=f"/projects/{pid}/export/{p.name}")
             for p in sorted(out.iterdir())]
    return jsonify(id=pid, files=files, warnings=warnings)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5000"))
    print(f"photo2game em http://localhost:{port}  (profundidade: {depthmod.available_backend()}, "
          f"conversor: {'ok' if converter_command(ROOT, ROOT) else 'sem Blender'})")
    app.run(host="127.0.0.1", port=port, debug=False, threaded=True)

