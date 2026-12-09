"""Mesh simplification, voxel remeshing and LOD generation with optional backends."""
from __future__ import annotations
import numpy as np
import trimesh

def simplify_mesh(mesh: trimesh.Trimesh, target_faces: int) -> tuple[trimesh.Trimesh,dict]:
    if target_faces<4: raise ValueError("target_faces must be >= 4.")
    out=mesh.copy(); original=len(out.faces)
    if original<=target_faces: return out,{"input_faces":original,"output_faces":original,"simplified":False}
    if not hasattr(out,"simplify_quadric_decimation"):
        raise RuntimeError("Installed Trimesh lacks quadric decimation; install a supported simplification backend.")
    simplified=out.simplify_quadric_decimation(face_count=int(target_faces))
    if simplified is None or not len(simplified.faces): raise RuntimeError("Decimation produced an empty mesh.")
    return simplified,{"input_faces":original,"output_faces":len(simplified.faces),
                       "reduction":1-len(simplified.faces)/original,"simplified":True}

def voxel_remesh(mesh: trimesh.Trimesh, pitch: float) -> tuple[trimesh.Trimesh,dict]:
    if not np.isfinite(pitch) or pitch<=0: raise ValueError("pitch must be positive.")
    vox=mesh.voxelized(pitch=pitch).fill()
    try:
        out=vox.marching_cubes
    except ImportError as exc:
        raise RuntimeError("Voxel remeshing requires scikit-image: pip install scikit-image") from exc
    if out is None or not len(out.faces): raise RuntimeError("Voxel remesh produced no surface.")
    return out,{"pitch":float(pitch),"input_faces":len(mesh.faces),"output_faces":len(out.faces),
                "method":"voxel_fill_marching_cubes",
                "warning":"Voxel filling may close openings and alter thin structures."}

def generate_lods(mesh: trimesh.Trimesh, ratios=(1.0,.5,.25)) -> list[dict]:
    if not ratios or any(r<=0 or r>1 for r in ratios): raise ValueError("LOD ratios must be in (0,1].")
    result=[]
    for index,ratio in enumerate(ratios):
        target=max(4,int(round(len(mesh.faces)*float(ratio))))
        lod,report=(mesh.copy(),{"input_faces":len(mesh.faces),"output_faces":len(mesh.faces),"simplified":False}) if ratio>=.999 else simplify_mesh(mesh,target)
        result.append({"level":index,"ratio":float(ratio),"mesh":lod,"report":report})
    return result
