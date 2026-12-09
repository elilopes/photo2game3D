"""Conservative mesh repair with explicit reports; source meshes are never mutated."""
from __future__ import annotations
import numpy as np
import trimesh

def repair_mesh(mesh: trimesh.Trimesh, fill_holes=False, merge_vertices=True,
                remove_degenerate=True, fix_normals=True) -> tuple[trimesh.Trimesh,dict]:
    if not isinstance(mesh,trimesh.Trimesh): raise TypeError("Expected trimesh.Trimesh.")
    out=mesh.copy()
    before={"vertices":len(out.vertices),"faces":len(out.faces),"watertight":bool(out.is_watertight)}
    if merge_vertices: out.merge_vertices()
    if remove_degenerate:
        out.update_faces(out.nondegenerate_faces())
        out.update_faces(out.unique_faces())
    out.remove_unreferenced_vertices()
    holes_filled=bool(trimesh.repair.fill_holes(out)) if fill_holes else False
    if fix_normals: trimesh.repair.fix_normals(out,multibody=True)
    report={"before":before,"after":{"vertices":len(out.vertices),"faces":len(out.faces),
            "watertight":bool(out.is_watertight),"winding_consistent":bool(out.is_winding_consistent)},
            "holes_filled":holes_filled,"volume_valid":bool(out.is_volume),
            "operations":{"merge_vertices":merge_vertices,"remove_degenerate":remove_degenerate,
                          "fill_holes":fill_holes,"fix_normals":fix_normals},
            "warning":"Hole filling is heuristic and may close intentional openings."}
    return out,report

def inspect_mesh(mesh: trimesh.Trimesh) -> dict:
    return {"vertices":len(mesh.vertices),"faces":len(mesh.faces),
            "watertight":bool(mesh.is_watertight),"winding_consistent":bool(mesh.is_winding_consistent),
            "euler_number":int(mesh.euler_number),"bounds":np.asarray(mesh.bounds).tolist(),
            "degenerate_faces":int((~mesh.nondegenerate_faces()).sum())}
