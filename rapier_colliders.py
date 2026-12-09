"""CoACD convex decomposition artifacts for static Rapier colliders."""
from __future__ import annotations
import importlib.util, json, math
from pathlib import Path

MAX_HULLS=64
MAX_VERTICES_PER_HULL=256
MAX_TOTAL_VERTICES=8192
MAX_SOURCE_TRIANGLES=1_500_000

def status():
    try: available=importlib.util.find_spec("coacd") is not None
    except (ImportError, ValueError): available=False
    return {"available":available,"engine":"CoACD","role":"decomposição convexa aproximada para colliders estáticos Rapier",
            "limits":{"max_hulls":MAX_HULLS,"max_vertices_per_hull":MAX_VERTICES_PER_HULL,
                      "max_total_vertices":MAX_TOTAL_VERTICES,"max_source_triangles":MAX_SOURCE_TRIANGLES}}

def validate_options(max_hulls=32, threshold=0.05):
    if not isinstance(max_hulls,int) or not 1<=max_hulls<=MAX_HULLS: raise ValueError(f"max_hulls deve estar entre 1 e {MAX_HULLS}.")
    if not isinstance(threshold,(int,float)) or not math.isfinite(float(threshold)) or not 0.001<=float(threshold)<=0.2:
        raise ValueError("threshold deve estar entre 0.001 e 0.2.")
    return max_hulls,float(threshold)

def generate(source_path, output_dir, *, max_hulls=32, threshold=0.05):
    max_hulls,threshold=validate_options(max_hulls,threshold)
    try: import coacd
    except ImportError as exc: raise RuntimeError("CoACD não instalado. Instale com: pip install coacd") from exc
    import numpy as np, trimesh
    from geometry_toolchain import _load_as_mesh,_mesh_metrics
    source=Path(source_path).resolve()
    if not source.is_file(): raise FileNotFoundError("Malha de origem não encontrada.")
    mesh=_load_as_mesh(source); metrics=_mesh_metrics(mesh)
    if metrics["triangles"]<4 or metrics["triangles"]>MAX_SOURCE_TRIANGLES: raise ValueError(f"A malha precisa ter de 4 a {MAX_SOURCE_TRIANGLES} triângulos.")
    vertices=np.asarray(mesh.vertices,dtype=np.float32); faces=np.asarray(mesh.faces,dtype=np.int32)
    result=coacd.run_coacd(coacd.Mesh(vertices,faces),threshold=threshold,max_convex_hull=max_hulls,
        max_ch_vertex=MAX_VERTICES_PER_HULL,preprocess_mode="auto",resolution=2000,mcts_nodes=20,
        mcts_iterations=100,mcts_max_depth=3,merge=True,decimate=True)
    parts=[]; debug_meshes=[]; total=0
    for index,(hv,hf) in enumerate(result):
        hv=np.asarray(hv,dtype=np.float32); hf=np.asarray(hf,dtype=np.int64)
        if hv.ndim!=2 or hv.shape[1]!=3 or len(hv)<4 or len(hv)>MAX_VERTICES_PER_HULL or not np.isfinite(hv).all(): continue
        if hf.ndim!=2 or hf.shape[1]!=3 or len(hf)<4: continue
        hull=trimesh.Trimesh(vertices=hv,faces=hf,process=True).convex_hull
        if len(hull.vertices)<4 or not np.isfinite(hull.vertices).all() or hull.volume<=1e-10: continue
        points=np.asarray(hull.vertices,dtype=float).tolist(); total+=len(points)
        if total>MAX_TOTAL_VERTICES: raise RuntimeError("A decomposição excedeu o limite total de vértices.")
        parts.append({"id":index,"vertices":points,"vertex_count":len(points),"triangles":int(len(hull.faces)),"volume":float(hull.volume)})
        debug_meshes.append(hull)
    if not parts: raise RuntimeError("CoACD não produziu nenhum collider convexo válido.")
    out=Path(output_dir).resolve(); out.mkdir(parents=True,exist_ok=True)
    artifact=out/"colliders_rapier.json"
    payload={"schema_version":1,"engine":"CoACD","source_file":source.name,"source_metrics":metrics,
        "parameters":{"max_hulls":max_hulls,"threshold":threshold},"parts":parts,"hull_count":len(parts),
        "total_vertices":total,"source_preserved":True,"approved":False,
        "coordinate_space":"GLB scene local coordinates (transforms baked by Trimesh)"}
    artifact.write_text(json.dumps(payload,ensure_ascii=False,indent=2),encoding="utf-8")
    trimesh.util.concatenate(debug_meshes).export(str(out/"colliders_preview.glb"),file_type="glb")
    return {"engine":"CoACD","status":"generated","artifact_file":artifact.name,"preview_file":"colliders_preview.glb",
        "source_file":source.name,"source_preserved":True,"hull_count":len(parts),"total_vertices":total,
        "source_metrics":metrics,"warning":"Decomposição aproximada; revise a prévia e aprove explicitamente antes de integrar."}
