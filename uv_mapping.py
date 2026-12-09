"""UV generation, validation and atlas packing helpers for arbitrary triangle meshes."""
from __future__ import annotations
import numpy as np
import trimesh

def validate_uv(mesh: trimesh.Trimesh) -> dict:
    uv = getattr(mesh.visual, "uv", None)
    valid = uv is not None and np.asarray(uv).shape == (len(mesh.vertices), 2)
    finite = bool(valid and np.isfinite(uv).all())
    return {"has_uv": bool(valid), "finite": finite,
            "vertex_count": int(len(mesh.vertices)),
            "uv_count": int(len(uv)) if valid else 0,
            "in_unit_square": bool(finite and np.all((uv >= 0) & (uv <= 1))),
            "valid": bool(valid and finite)}

def generate_uv(mesh: trimesh.Trimesh, method: str = "auto", padding: float = 0.01) -> trimesh.Trimesh:
    """Generate deterministic per-vertex planar/box UVs. Existing UVs are preserved by default."""
    if not isinstance(mesh, trimesh.Trimesh) or not len(mesh.faces):
        raise ValueError("A mesh with triangular faces is required.")
    if not 0 <= padding < .25: raise ValueError("padding must be in [0, .25).")
    out = mesh.copy()
    if method == "preserve" and validate_uv(out)["valid"]: return out
    if method not in ("auto", "planar", "box", "preserve"):
        raise ValueError("method must be auto, planar, box or preserve.")
    v = np.asarray(out.vertices, dtype=float)
    ext = np.ptp(v, axis=0)
    axes = np.argsort(ext)[::-1]
    if method == "auto": method = "box" if ext[axes[2]] > max(ext[axes[0]], 1e-12)*.08 else "planar"
    if method == "planar":
        dims = axes[:2]
        uv = v[:, dims].copy()
        lo, span = uv.min(axis=0), np.ptp(uv, axis=0)
        uv = (uv-lo)/np.maximum(span, 1e-12)
    else:
        # Dominant-axis projection per vertex; avoids primitive-specific assumptions.
        normals = np.asarray(out.vertex_normals)
        dominant = np.argmax(np.abs(normals), axis=1)
        uv = np.zeros((len(v),2), dtype=float)
        for axis in range(3):
            idx = np.flatnonzero(dominant == axis)
            dims = [d for d in range(3) if d != axis]
            if len(idx):
                part = v[idx][:,dims]
                lo, span = part.min(axis=0), np.ptp(part,axis=0)
                uv[idx] = (part-lo)/np.maximum(span,1e-12)
    uv = padding + uv*(1-2*padding)
    out.visual = trimesh.visual.texture.TextureVisuals(uv=uv, material=getattr(out.visual,"material",None))
    return out

def normalize_uv(mesh: trimesh.Trimesh, padding: float = 0.01) -> trimesh.Trimesh:
    if not validate_uv(mesh)["valid"]: return generate_uv(mesh, "auto", padding)
    out=mesh.copy(); uv=np.asarray(out.visual.uv,dtype=float)
    lo=uv.min(axis=0); span=np.ptp(uv,axis=0)
    uv=(uv-lo)/np.maximum(span,1e-12)
    out.visual.uv=padding+uv*(1-2*padding)
    return out

def atlas_report(meshes) -> dict:
    reports=[validate_uv(m) for m in meshes]
    return {"mesh_count":len(reports),"valid_meshes":sum(r["valid"] for r in reports),
            "invalid_meshes":[i for i,r in enumerate(reports) if not r["valid"]],
            "note":"Per-mesh UV validation; this does not perform cross-mesh texture-atlas packing."}
