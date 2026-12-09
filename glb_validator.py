"""Structural and visual-asset validation for GLB files using Trimesh and Pillow."""
from __future__ import annotations
from pathlib import Path
import json
import numpy as np
import trimesh
from PIL import Image

def validate_glb(path, strict=False) -> dict:
    source=Path(path)
    if not source.is_file(): raise FileNotFoundError(str(source))
    raw=source.read_bytes()
    errors=[]; warnings=[]
    if len(raw)<20 or raw[:4]!=b"glTF": errors.append("Invalid GLB magic/header.")
    scene=None
    try: scene=trimesh.load(str(source),force="scene",process=False)
    except Exception as exc: errors.append(f"Trimesh load failed: {type(exc).__name__}: {exc}")
    geometry=[]; texture_count=0; material_count=0
    if scene is not None:
        if not isinstance(scene,trimesh.Scene): scene=trimesh.Scene(scene)
        for name,mesh in scene.geometry.items():
            if not isinstance(mesh,trimesh.Trimesh): continue
            uv=getattr(mesh.visual,"uv",None)
            material=getattr(mesh.visual,"material",None)
            if material is not None: material_count+=1
            if uv is not None and (np.asarray(uv).shape!=(len(mesh.vertices),2) or not np.isfinite(uv).all()):
                errors.append(f"{name}: invalid UV coordinates.")
            if not np.isfinite(mesh.vertices).all(): errors.append(f"{name}: non-finite vertex coordinates.")
            if not np.isfinite(mesh.faces).all(): errors.append(f"{name}: invalid face indices.")
            if len(mesh.faces) and (mesh.faces.min()<0 or mesh.faces.max()>=len(mesh.vertices)):
                errors.append(f"{name}: face index out of bounds.")
            geometry.append({"name":str(name),"vertices":len(mesh.vertices),"triangles":len(mesh.faces),
                "watertight":bool(mesh.is_watertight),"has_uv":uv is not None,
                "materials":int(material is not None)})
            image=getattr(material,"baseColorTexture",None) if material is not None else None
            if image is not None: texture_count+=1
        if not geometry: errors.append("GLB contains no triangle meshes.")
        if not scene.graph.nodes_geometry: warnings.append("Scene has no geometry nodes.")
    if strict and warnings: errors.extend(warnings)
    return {"valid":not errors,"path":str(source),"bytes":len(raw),"errors":errors,"warnings":warnings,
            "mesh_count":len(geometry),"geometry":geometry,"material_count":material_count,
            "embedded_texture_count":texture_count,
            "checks":{"glb_header":raw[:4]==b"glTF","reimported_with_trimesh":scene is not None,
                      "finite_geometry":not any("non-finite" in e for e in errors)},
            "note":"Structural validation does not guarantee pixel-identical rendering in every engine."}
