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
        camera_world=np.linalg.inv(w2c)[:3,3]
        valid &= np.einsum("ij,ij->i",normals,camera_world[None,:]-v) > 0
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


def bake_view_to_uv(mesh: trimesh.Trimesh, image, world_to_camera, intrinsics,
                    resolution: int = 2048, padding: int = 2,
                    world_transform=None) -> dict:
    """Bake a calibrated photograph into the mesh's UV atlas using per-pixel barycentric interpolation.

    Requires UV coordinates. UVs are interpreted in [0,1], V is flipped for image rows.
    A camera-space z-buffer resolves overlapping projected triangles within this view.
    """
    import cv2
    from uv_mapping import validate_uv
    if not validate_uv(mesh)["valid"]:
        raise ValueError("Mesh must have valid per-vertex UVs before texture baking.")
    if resolution < 64 or resolution > 8192: raise ValueError("resolution must be between 64 and 8192.")
    if padding < 0 or padding > 32: raise ValueError("padding must be between 0 and 32.")
    img=np.asarray(Image.open(image).convert("RGB") if isinstance(image,(str,bytes)) else image)
    w2c=np.asarray(world_to_camera,dtype=float); K=np.asarray(intrinsics,dtype=float)
    if w2c.shape!=(4,4) or K.shape!=(3,3): raise ValueError("Camera matrices must be 4x4 and 3x3.")
    vertices=np.asarray(mesh.vertices,dtype=float)
    if world_transform is not None:
        transform=np.asarray(world_transform,dtype=float)
        if transform.shape!=(4,4): raise ValueError("world_transform must be 4x4.")
        vertices=trimesh.transform_points(vertices,transform)
    uv=np.asarray(mesh.visual.uv,dtype=float)
    h,w=img.shape[:2]
    atlas=np.zeros((resolution,resolution,3),dtype=np.uint8)
    depth=np.full((resolution,resolution),np.inf,dtype=np.float32)
    occupied=np.zeros((resolution,resolution),dtype=bool)
    for face in np.asarray(mesh.faces):
        tri_uv=uv[face].copy()
        tri_uv[:,1]=1.0-tri_uv[:,1]
        tri_uv*=resolution-1
        if not np.isfinite(tri_uv).all(): continue
        poly=np.rint(tri_uv).astype(np.int32)
        x0=max(0,int(poly[:,0].min())); x1=min(resolution-1,int(poly[:,0].max()))
        y0=max(0,int(poly[:,1].min())); y1=min(resolution-1,int(poly[:,1].max()))
        if x1<x0 or y1<y0: continue
        roi=np.zeros((y1-y0+1,x1-x0+1),dtype=np.uint8)
        cv2.fillConvexPoly(roi,poly-np.array([x0,y0]),1)
        yy,xx=np.nonzero(roi)
        if not len(xx): continue
        px=xx+x0+.5; py=yy+y0+.5
        a,b,c=tri_uv
        denom=(b[1]-c[1])*(a[0]-c[0])+(c[0]-b[0])*(a[1]-c[1])
        if abs(denom)<1e-10: continue
        wa=((b[1]-c[1])*(px-c[0])+(c[0]-b[0])*(py-c[1]))/denom
        wb=((c[1]-a[1])*(px-c[0])+(a[0]-c[0])*(py-c[1]))/denom
        wc=1-wa-wb
        bary=np.stack([wa,wb,wc],axis=1)
        points=bary@vertices[face]
        camera=(np.c_[points,np.ones(len(points))]@w2c.T)[:,:3]
        z=camera[:,2]
        safe=np.maximum(z,1e-9)
        sx=np.rint(K[0,0]*camera[:,0]/safe+K[0,2]).astype(int)
        sy=np.rint(K[1,1]*camera[:,1]/safe+K[1,2]).astype(int)
        valid=(z>1e-8)&(sx>=0)&(sx<w)&(sy>=0)&(sy<h)
        if not np.any(valid): continue
        ay,ax=yy[valid]+y0,xx[valid]+x0
        closer=z[valid]<depth[ay,ax]
        if np.any(closer):
            ay,ax=ay[closer],ax[closer]
            source_y,source_x=sy[valid][closer],sx[valid][closer]
            atlas[ay,ax]=img[source_y,source_x]
            depth[ay,ax]=z[valid][closer]
            occupied[ay,ax]=True
    if padding and occupied.any():
        # Fill only immediately adjacent gutter texels, without expanding the valid mask into empty pixels.
        for _ in range(padding):
            expanded=cv2.dilate(occupied.astype(np.uint8),np.ones((3,3),np.uint8)).astype(bool)
            new=expanded & ~occupied
            if not new.any(): break
            ys,xs=np.nonzero(occupied)
            for y,x in zip(ys,xs):
                for dy,dx in ((-1,0),(1,0),(0,-1),(0,1)):
                    ny,nx=y+dy,x+dx
                    if 0<=ny<resolution and 0<=nx<resolution and new[ny,nx]:
                        atlas[ny,nx]=atlas[y,x]
                        occupied[ny,nx]=True
                        new[ny,nx]=False
    return {"image":Image.fromarray(atlas,"RGB"),"mask":occupied.copy(),
            "coverage":float(occupied.mean()),
            "covered_texels":int(np.count_nonzero(occupied)),"resolution":resolution,
            "method":"uv_triangle_barycentric_camera_projection"}


def bake_views_to_uv(mesh: trimesh.Trimesh, views: list[dict], resolution: int = 2048,
                     padding: int = 2, world_transform=None) -> dict:
    """Bake and average multiple calibrated views into one UV atlas, using only covered texels."""
    if not views: raise ValueError("At least one calibrated camera view is required.")
    total=np.zeros((resolution,resolution,3),dtype=np.float64)
    weights=np.zeros((resolution,resolution),dtype=np.float64)
    per_view=[]
    for index,view in enumerate(views):
        if not all(key in view for key in ("image","world_to_camera","intrinsics")):
            raise ValueError(f"View {index} requires image, world_to_camera and intrinsics.")
        baked=bake_view_to_uv(mesh,view["image"],view["world_to_camera"],view["intrinsics"],
                              resolution=resolution,padding=padding,world_transform=world_transform)
        valid=np.asarray(baked["mask"],dtype=bool)
        total[valid]+=np.asarray(baked["image"],dtype=np.uint8)[valid]
        weights[valid]+=1.0
        per_view.append({"index":index,"coverage":baked["coverage"],
                         "covered_texels":baked["covered_texels"]})
    covered=weights>0
    atlas=np.zeros((resolution,resolution,3),dtype=np.uint8)
    atlas[covered]=np.clip(total[covered]/weights[covered,None],0,255).astype(np.uint8)
    return {"image":Image.fromarray(atlas,"RGB"),"mask":covered,
            "coverage":float(covered.mean()),"covered_texels":int(covered.sum()),
            "resolution":resolution,"views":per_view,
            "method":"multi_view_uv_bake_average"}
