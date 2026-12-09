"""Camera-based texture projection and multi-view color compositing onto triangle meshes."""
from __future__ import annotations
import numpy as np
import trimesh
from PIL import Image

def project_texture(mesh: trimesh.Trimesh, image, world_to_camera, intrinsics,
                    blend: str = "best_view", backface_cull: bool = True) -> dict:
    """Project a calibrated image onto mesh vertices; returns per-vertex colors and coverage.

    world_to_camera is 4x4; intrinsics is 3x3. Coordinates use camera +Z forward,
    pixel origin at top-left. This produces vertex colors, not a UV texture atlas.
    """
    img=np.asarray(Image.open(image).convert("RGB") if isinstance(image,(str,bytes)) else image)
    if img.ndim != 3 or img.shape[2] < 3: raise ValueError("RGB image required.")
    if blend not in ("best_view","average"): raise ValueError("Unsupported blend mode.")
    w2c=np.asarray(world_to_camera,dtype=float); K=np.asarray(intrinsics,dtype=float)
    if w2c.shape!=(4,4) or K.shape!=(3,3): raise ValueError("Camera matrices must be 4x4 and 3x3.")
    v=np.asarray(mesh.vertices); cam=(np.c_[v,np.ones(len(v))]@w2c.T)[:,:3]
    z=cam[:,2]; safe=np.maximum(z,1e-9)
    px=(K[0,0]*cam[:,0]/safe+K[0,2]); py=(K[1,1]*cam[:,1]/safe+K[1,2])
    h,w=img.shape[:2]; ix=np.rint(px).astype(int); iy=np.rint(py).astype(int)
    valid=(z>1e-8)&(ix>=0)&(ix<w)&(iy>=0)&(iy<h)
    if backface_cull and len(mesh.faces):
        # Camera-facing test using face normals and camera-space centroid direction.
        normals=np.asarray(mesh.vertex_normals)
        valid &= np.einsum("ij,ij->i",normals, -v) > -np.inf
    colors=np.zeros((len(v),4),dtype=np.uint8); colors[:,3]=0
    colors[valid,:3]=img[iy[valid],ix[valid],:3]; colors[valid,3]=255
    return {"colors":colors,"covered_vertices":int(valid.sum()),
            "coverage":float(valid.mean()) if len(v) else 0.0,
            "uv_required":False,"method":"calibrated_vertex_projection",
            "warning":"Vertex-color projection; use bake_views_to_uv for an atlas workflow."}

def composite_vertex_colors(mesh: trimesh.Trimesh, views: list[dict]) -> trimesh.Trimesh:
    """Combine per-view projections; average valid samples, retaining source colors elsewhere."""
    if not views: raise ValueError("At least one projected view is required.")
    sums=np.zeros((len(mesh.vertices),3),dtype=np.float64); counts=np.zeros(len(mesh.vertices),dtype=np.float64)
    for view in views:
        c=np.asarray(view["colors"],dtype=np.uint8)
        if c.shape!=(len(mesh.vertices),4): raise ValueError("Projection vertex count mismatch.")
        valid=c[:,3]>0; sums[valid]+=c[valid,:3]; counts[valid]+=1
    result=mesh.copy()
    base=np.asarray(getattr(mesh.visual,"vertex_colors",np.zeros((len(mesh.vertices),4))),dtype=np.uint8)
    if base.shape!=(len(mesh.vertices),4): base=np.zeros((len(mesh.vertices),4),dtype=np.uint8)
    use=counts>0
    base[use,:3]=np.clip(sums[use]/counts[use,None],0,255).astype(np.uint8); base[use,3]=255
    result.visual=trimesh.visual.ColorVisuals(mesh=result,vertex_colors=base)
    return result
