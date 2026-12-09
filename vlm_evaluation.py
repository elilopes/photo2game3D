"""VLM evaluation engine. API secrets are environment-only."""
from __future__ import annotations
import base64, json, os, re, time, urllib.request
from pathlib import Path
import numpy as np
import trimesh
PROVIDERS={"qwen_vl_chat":{"label":"Qwen-VL-Chat","kind":"local_or_remote","default_model":"Qwen/Qwen-VL-Chat"},"moondream2":{"label":"Moondream2","kind":"local_or_remote","default_model":"vikhyatk/moondream2"},"deepseek_vl_chat":{"label":"DeepSeek-VL-Chat","kind":"remote","default_model":"deepseek-ai/deepseek-vl-7b-chat"},"llava_1_6_34b":{"label":"LLaVA 1.6 34B","kind":"remote","default_model":"llava-hf/llava-v1.6-34b-hf"},"kosmos2":{"label":"Kosmos-2","kind":"remote","default_model":"microsoft/kosmos-2-patch14-224"},"openai_compatible":{"label":"Endpoint OpenAI-compatible","kind":"remote","default_model":""}}
SCORE_KEYS=("silhouette","proportions","detail","materials","consistency","overall")
ALLOWED={"scale_axis","translate_axis","uniform_scale"}
CACHE={}
def config_path(d): return Path(d)/"hybrid"/"vlm_config.json"
def get_config(d):
 p=config_path(d)
 if p.is_file():
  try:
   raw=json.loads(p.read_text(encoding="utf-8"))
   selected=raw.get("provider_id","qwen_vl_chat")
   selected_config=(raw.get("providers") or {}).get(selected,{})
   return {**raw,**selected_config,"provider_id":selected}
  except Exception: pass
 return {"provider_id":os.getenv("PHOTO2GAME_VLM_PROVIDER","qwen_vl_chat"),"mode":"vlm","endpoint":os.getenv("PHOTO2GAME_VLM_API_URL",os.getenv("PHOTO2GAME_VISION_API_URL","")),"model":os.getenv("PHOTO2GAME_VLM_MODEL",os.getenv("PHOTO2GAME_VISION_MODEL","")),"local_model_path":os.getenv("PHOTO2GAME_VLM_LOCAL_MODEL_PATH","")}
def save_config(d,data):
 provider=data.get("provider_id","qwen_vl_chat")
 if provider not in PROVIDERS: raise ValueError("Provedor VLM desconhecido.")
 mode=data.get("mode","vlm")
 if mode not in ("vlm","geometry_only"): raise ValueError("Modo inválido.")
 endpoint=str(data.get("endpoint","")).strip()
 if endpoint and not endpoint.startswith(("http://","https://")): raise ValueError("Endpoint inválido.")
 p=config_path(d)
 try: existing=json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
 except Exception: existing={}
 provider_configs=dict(existing.get("providers") or {})
 selected_config={"endpoint":endpoint,"model":str(data.get("model","")).strip() or PROVIDERS[provider]["default_model"],"local_model_path":str(data.get("local_model_path","")).strip()}
 provider_configs[provider]=selected_config
 stored={"provider_id":provider,"mode":mode,"providers":provider_configs,"updated_at":time.time()}
 p.parent.mkdir(parents=True,exist_ok=True); p.write_text(json.dumps(stored,ensure_ascii=False,indent=2),encoding="utf-8")
 return {**stored,**selected_config}
def registry(d=None):
 c=get_config(d) if d else {}
 return {"providers":[{"id":k,**v,"selected":k==c.get("provider_id")} for k,v in PROVIDERS.items()],"selected":c.get("provider_id","qwen_vl_chat"),"mode":c.get("mode","vlm"),"config":{k:c.get(k,"") for k in ("endpoint","model","local_model_path")},"provider_configs":c.get("providers",{}),"secret_policy":"Chaves somente em PHOTO2GAME_VLM_API_KEY ou PHOTO2GAME_VISION_API_KEY; nunca salvas no projeto."}
def geometry_metrics(path):
 try:
  scene=trimesh.load(str(path),force="scene",process=False); meshes=[g for g in scene.geometry.values() if isinstance(g,trimesh.Trimesh) and len(g.faces)]
  if not meshes: return {"valid":False,"error":"GLB sem malhas trianguladas."}
  faces=sum(len(m.faces) for m in meshes); vertices=sum(len(m.vertices) for m in meshes); degenerate=sum(int(np.count_nonzero(m.area_faces<=1e-12)) for m in meshes)
  duplicate=nonfinite=open_count=components=winding=0
  for m in meshes:
   sf=np.sort(m.faces,axis=1); duplicate+=len(sf)-len(np.unique(sf,axis=0)); nonfinite+=int(np.size(m.vertices)-np.count_nonzero(np.isfinite(m.vertices))); open_count+=int(not m.is_watertight); components+=len(m.split(only_watertight=False)); winding+=int(not m.is_winding_consistent)
  ext=(scene.bounds[1]-scene.bounds[0]).astype(float); finite=bool(np.all(np.isfinite(ext)) and np.all(ext>1e-7)); valid=finite and degenerate==0 and nonfinite==0
  score=max(0,100-min(35,open_count/max(1,len(meshes))*35)-min(20,degenerate/max(1,faces)*2000)-min(15,duplicate/max(1,faces)*1500)-min(15,winding/max(1,len(meshes))*15)-min(15,max(0,components-len(meshes))*1.5))
  result={"valid":valid,"score":round(score,2),"vertices":vertices,"faces":faces,"mesh_count":len(meshes),"components":components,"bounds":[float(x) for x in ext],"degenerate_faces":degenerate,"duplicate_faces":duplicate,"non_finite_vertices":nonfinite,"open_meshes":open_count,"winding_inconsistent_meshes":winding,"metrics_kind":"trimesh_geometry_integrity","warning":"Integridade topológica não mede fidelidade visual nem garante ausência de auto-interseções."}
  try:
   import open3d as o3d
   checks=[]
   for m in meshes[:64]:
    o=o3d.geometry.TriangleMesh(o3d.utility.Vector3dVector(np.asarray(m.vertices,dtype=np.float64)),o3d.utility.Vector3iVector(np.asarray(m.faces,dtype=np.int32)))
    checks.append({"edge_manifold":bool(o.is_edge_manifold(allow_boundary_edges=True)),"vertex_manifold":bool(o.is_vertex_manifold()),"self_intersecting":bool(o.is_self_intersecting())})
   result["open3d_available"]=True; result["open3d_mesh_checks"]=checks
  except Exception as exc: result["open3d_available"]=False; result["open3d_note"]=str(exc)
  return result
 except Exception as exc: return {"valid":False,"error":str(exc),"metrics_kind":"trimesh_geometry_integrity"}
def validate_operations(ops):
 clean=[]
 allowed=ALLOWED|{"scale_component","translate_component","rotate_component"}
 for item in ops[:12] if isinstance(ops,list) else []:
  if not isinstance(item,dict) or item.get("operation") not in allowed: continue
  operation=item["operation"]; axis=item.get("axis","all")
  if axis not in ("x","y","z","all"): continue
  op={"operation":operation,"axis":axis,"reason":str(item.get("reason",""))[:500]}
  if operation in ("scale_axis","uniform_scale","scale_component"):
   factor=item.get("factor")
   if not isinstance(factor,(int,float)) or not .8<=float(factor)<=1.2: continue
   op["factor"]=float(factor)
  elif operation in ("translate_axis","translate_component"):
   amount=item.get("amount")
   if not isinstance(amount,(int,float)) or not -.25<=float(amount)<=.25: continue
   op["amount"]=float(amount)
  elif operation=="rotate_component":
   angle=item.get("angle_degrees")
   if not isinstance(angle,(int,float)) or not -15<=float(angle)<=15: continue
   op["angle_degrees"]=float(angle)
  if operation.endswith("_component"):
   node=item.get("target_node"); component=item.get("component_id")
   if not isinstance(node,str) or not node.strip() or not isinstance(component,str) or not component.strip(): continue
   op["target_node"]=node[:256]; op["component_id"]=component[:300]
   geometry=item.get("target_geometry")
   if isinstance(geometry,str): op["target_geometry"]=geometry[:256]
  clean.append(op)
 return clean

def _face_islands(mesh):
 groups=trimesh.graph.connected_components(mesh.face_adjacency,nodes=np.arange(len(mesh.faces)),min_len=1)
 return sorted((np.asarray(group,dtype=np.int64) for group in groups),key=lambda group:int(group.min()) if len(group) else -1)

def component_inventory(glb_path):
 scene=trimesh.load(str(glb_path),force="scene",process=False)
 if not isinstance(scene,trimesh.Scene): scene=trimesh.Scene(scene)
 inventory=[]
 for node in sorted(scene.graph.nodes_geometry,key=str):
  transform,geometry_name=scene.graph.get(node)
  mesh=scene.geometry[geometry_name]
  if not isinstance(mesh,trimesh.Trimesh) or not len(mesh.faces): continue
  islands=_face_islands(mesh)
  for island_index,face_ids in enumerate(islands):
   part=mesh.submesh([face_ids],append=True,repair=False) if len(islands)>1 else mesh
   vertices=trimesh.transform_points(np.asarray(part.vertices),transform)
   bounds=np.array([vertices.min(axis=0),vertices.max(axis=0)])
   component_id=("node:"+str(node)) if len(islands)==1 else ("node:"+str(node)+"#island:"+str(island_index))
   inventory.append({"component_id":component_id,"target_node":str(node),"target_geometry":str(geometry_name),
    "component_index":island_index if len(islands)>1 else None,"component_count":len(islands),
    "bounds_min":[round(float(x),6) for x in bounds[0]],"bounds_max":[round(float(x),6) for x in bounds[1]],
    "center":[round(float(x),6) for x in vertices.mean(axis=0)],
    "dimensions":[round(float(x),6) for x in bounds[1]-bounds[0]],
    "vertices":int(len(part.vertices)),"faces":int(len(part.faces)),
    "watertight":bool(part.is_watertight),"addressable":"connected_face_island" if len(islands)>1 else "scene_node",
    "visual_kind":type(part.visual).__name__,
    "has_uv":bool(getattr(part.visual,"uv",None) is not None),
    "material_name":getattr(getattr(part.visual,"material",None),"name",None)})
 return inventory

def apply_semantic_operations(source_glb,target_glb,operations,inventory):
 ops=validate_operations(operations)
 by_id={x["component_id"]:x for x in inventory}
 if not ops: raise ValueError("Nenhuma operação semântica válida foi fornecida.")
 scene=trimesh.load(str(source_glb),force="scene",process=False)
 if not isinstance(scene,trimesh.Scene): scene=trimesh.Scene(scene)
 applied=[]
 for op in ops:
  item=by_id.get(op.get("component_id"))
  if not item or item["target_node"]!=op.get("target_node"):
   raise ValueError("Componente alvo não pertence ao inventário desta versão: "+str(op.get("component_id")))
  if op.get("target_geometry") and op["target_geometry"]!=item["target_geometry"]:
   raise ValueError("Geometria alvo não corresponde ao nó informado.")
  node=item["target_node"]
  if node not in scene.graph.nodes_geometry: raise ValueError("Nó alvo não existe no GLB.")
  transform,geometry_name=scene.graph.get(node)
  if geometry_name!=item["target_geometry"]: raise ValueError("A geometria do nó mudou desde a avaliação.")
  target_node=node; target_geometry=geometry_name
  if item.get("component_index") is not None:
   mesh=scene.geometry[geometry_name]
   islands=_face_islands(mesh); index=int(item["component_index"])
   if index<0 or index>=len(islands) or len(islands)!=int(item["component_count"]):
    raise ValueError("A segmentação de ilhas conectadas mudou desde a avaliação.")
   selected_faces=islands[index]
   remaining_faces=np.setdiff1d(np.arange(len(mesh.faces)),selected_faces,assume_unique=True)
   if not len(remaining_faces): raise ValueError("A ilha selecionada ocupa toda a malha; use a operação no nó.")
   selected_mesh=mesh.submesh([selected_faces],append=True,repair=False)
   remaining_mesh=mesh.submesh([remaining_faces],append=True,repair=False)
   token=re.sub(r"[^A-Za-z0-9_]+","_",node)[:48]
   target_geometry=f"{geometry_name}__remainder__{token}__{index}"
   while target_geometry in scene.geometry: target_geometry+="_"
   scene.geometry[target_geometry]=remaining_mesh
   scene.graph.update(frame_to=node,matrix=transform,geometry=target_geometry)
   target_geometry=f"{geometry_name}__island__{token}__{index}"
   while target_geometry in scene.geometry: target_geometry+="_"
   target_node=f"{node}__semantic_island_{index}"
   while target_node in scene.graph.nodes: target_node+="_"
   scene.add_geometry(selected_mesh,node_name=target_node,geom_name=target_geometry,transform=transform)
  transform,geometry_name=scene.graph.get(target_node)
  center=np.asarray(item["center"],dtype=float)
  axes={"x":[0],"y":[1],"z":[2],"all":[0,1,2]}[op["axis"]]
  matrix=np.eye(4)
  if op["operation"] in ("scale_component","scale_axis","uniform_scale"):
   factors=np.ones(3)
   for axis in axes: factors[axis]=op["factor"]
   matrix[:3,:3]=np.diag(factors)
  elif op["operation"] in ("translate_component","translate_axis"):
   for axis in axes: matrix[axis,3]=op["amount"]
  elif op["operation"]=="rotate_component":
   axis_vector=np.zeros(3)
   for axis in axes: axis_vector[axis]=1
   if np.linalg.norm(axis_vector)==0: raise ValueError("Eixo de rotação inválido.")
   matrix[:3,:3]=trimesh.transformations.rotation_matrix(np.deg2rad(op["angle_degrees"]),axis_vector)[:3,:3]
  matrix[:3,3]+=center-matrix[:3,:3]@center
  scene.graph.update(frame_to=target_node,matrix=matrix@transform)
  applied.append({**op,"geometry":geometry_name,"result_node":target_node,
   "scope":"connected_face_island" if item.get("component_index") is not None else "single_scene_node"})
 Path(target_glb).parent.mkdir(parents=True,exist_ok=True)
 scene.export(target_glb)
 return {"operations_applied":applied,"components_modified":sorted({x["component_id"] for x in applied}),
  "preservation":"Somente a transformação do nó/ilha selecionada foi alterada. Ilhas conectadas foram separadas com submesh; UVs e visuais são copiados pelo Trimesh. Nós não selecionados permanecem inalterados."}

def parse_answer(answer):
 text=str(answer).strip().strip(chr(96)).strip()
 if text.lower().startswith("json"): text=text[4:].strip()
 try: data=json.loads(text)
 except json.JSONDecodeError:
  a,b=text.find("{"),text.rfind("}")
  if a<0 or b<=a: raise ValueError("VLM não retornou JSON.")
  data=json.loads(text[a:b+1])
 scores=data.get("scores") if isinstance(data,dict) else None
 if not isinstance(scores,dict) or not all(isinstance(scores.get(k),(int,float)) and 0<=scores[k]<=100 for k in SCORE_KEYS): raise ValueError("JSON VLM sem todos os scores válidos.")
 for k in ("issues","corrections","cross_view_consistency","uncertainties"):
  if not isinstance(data.get(k,[]),list): raise ValueError("Campo inválido: "+k)
  data.setdefault(k,[])
 data["corrections"]=validate_operations(data["corrections"]); return data
def bind_component_targets(data,components):
 known={x["component_id"]:x for x in (components or [])}
 corrections=[]
 for op in data.get("corrections",[]):
  if op.get("operation","").endswith("_component"):
   target=known.get(op.get("component_id"))
   if not target or target["target_node"]!=op.get("target_node") or (op.get("target_geometry") and op["target_geometry"]!=target["target_geometry"]):
    continue
   op["target_geometry"]=target["target_geometry"]
  corrections.append(op)
 data["corrections"]=corrections
 issues=[]
 for issue in data.get("issues",[]):
  if not isinstance(issue,dict): continue
  component_id=issue.get("component_id")
  if component_id:
   target=known.get(component_id)
   if not target or (issue.get("target_node") and issue["target_node"]!=target["target_node"]):
    issue={**issue,"component_id":None,"target_node":None,"component_binding":"unresolved"}
   else:
    issue={**issue,"target_node":target["target_node"],"target_geometry":target["target_geometry"],"component_binding":"verified"}
  issues.append(issue)
 data["issues"]=issues
 return data

def evaluate_visual(project_dir,category,images,reference=None,components=None):
 c=get_config(project_dir)
 if c.get("mode")=="geometry_only": return {"available":False,"status":"skipped_geometry_only","scores":None,"note":"Modo somente geométrico."}
 if len(images)!=6 or any(not Path(p).is_file() for p in images): return {"available":False,"status":"render_incomplete","scores":None,"note":"Seis renders reais são obrigatórios."}
 prompt=("Avalie ativo 3D para jogos. Compare seis vistas com referência se houver. Não invente faces ocultas nem alegue validar topologia. Inventário de componentes endereçáveis do GLB: "+json.dumps(components or [],ensure_ascii=False)+". Retorne JSON com scores silhouette, proportions, detail, materials, consistency, overall (0..100), issues [{view,issue,description,severity,confidence,component_id,target_node,target_geometry}], corrections [{operation,axis,factor,amount,angle_degrees,component_id,target_node,target_geometry,reason}], cross_view_consistency [], uncertainties [], confidence 0..1. Para corrigir localmente use scale_component, translate_component ou rotate_component e copie EXATAMENTE component_id, target_node e target_geometry do inventário. Não invente alvos. Use scale_axis/translate_axis/uniform_scale somente se a correção global for realmente necessária. Escala 0.8..1.2, translação -0.25..0.25 e rotação -15..15 graus.")
 provider=c.get("provider_id","qwen_vl_chat")
 try:
  endpoint=c.get("endpoint") or os.getenv("PHOTO2GAME_VLM_API_URL") or os.getenv("PHOTO2GAME_VISION_API_URL",""); model=c.get("model") or os.getenv("PHOTO2GAME_VLM_MODEL") or os.getenv("PHOTO2GAME_VISION_MODEL",""); key=os.getenv("PHOTO2GAME_VLM_API_KEY") or os.getenv("PHOTO2GAME_VISION_API_KEY","")
  if provider=="moondream2" and not endpoint:
   from PIL import Image, ImageDraw
   from transformers import AutoModelForCausalLM,AutoTokenizer
   model_id=c.get("local_model_path") or model or PROVIDERS[provider]["default_model"]; cache="moondream:"+model_id
   if cache not in CACHE: CACHE[cache]=(AutoModelForCausalLM.from_pretrained(model_id,trust_remote_code=True,device_map=os.getenv("PHOTO2GAME_VLM_DEVICE","auto")),AutoTokenizer.from_pretrained(model_id,trust_remote_code=True))
   m,t=CACHE[cache]
   # Build a labeled contact sheet so the compact local model can compare all six views in one call.
   tile=(320,320); sheet=Image.new("RGB",(tile[0]*4,tile[1]*2),(28,30,34)); draw=ImageDraw.Draw(sheet)
   for index,p in enumerate(images):
    with Image.open(p) as im:
     im=im.convert("RGB"); im.thumbnail((tile[0]-12,tile[1]-38))
     x=(index%4)*tile[0]+(tile[0]-im.width)//2; y=(index//4)*tile[1]+28
     sheet.paste(im,(x,y)); draw.text(((index%4)*tile[0]+8,(index//4)*tile[1]+7),Path(p).stem,fill=(255,255,255))
   if reference and Path(reference).is_file():
    with Image.open(reference) as ref:
     ref=ref.convert("RGB"); ref.thumbnail((tile[0]-12,tile[1]-38))
     x=2*tile[0]+(tile[0]-ref.width)//2; y=tile[1]+28; sheet.paste(ref,(x,y)); draw.text((2*tile[0]+8,tile[1]+7),"reference",fill=(255,255,255))
   answer=m.answer_question(sheet,prompt,t)
   data=bind_component_targets(parse_answer(answer),components)
   return {"available":True,"status":"completed","provider":model_id,"provider_id":provider,
    "scores":data["scores"],"issues":data["issues"],"corrections":data["corrections"],
    "cross_view_consistency":data["cross_view_consistency"],"uncertainties":data["uncertainties"],
    "confidence":data.get("confidence"),"raw":data,"input":"six_view_contact_sheet",
    "note":"Scores foram produzidos pelo VLM local; ainda não são métricas calibradas."}
  if provider=="qwen_vl_chat" and not endpoint:
   from transformers import AutoModelForCausalLM,AutoTokenizer
   model_id=c.get("local_model_path") or model or PROVIDERS[provider]["default_model"]; cache="qwen:"+model_id
   if cache not in CACHE:
    CACHE[cache]=(AutoModelForCausalLM.from_pretrained(model_id,trust_remote_code=True,device_map=os.getenv("PHOTO2GAME_VLM_DEVICE","auto"),torch_dtype="auto"),AutoTokenizer.from_pretrained(model_id,trust_remote_code=True))
   m,t=CACHE[cache]
   query_items=[{"image":str(p)} for p in images]
   if reference and Path(reference).is_file(): query_items.append({"image":str(reference)})
   query_items.append({"text":prompt+" Categoria: "+category})
   query=t.from_list_format(query_items)
   answer,_=m.chat(t,query=query,history=None)
   data=bind_component_targets(parse_answer(answer),components)
   return {"available":True,"status":"completed","provider":model_id,"provider_id":provider,
    "scores":data["scores"],"issues":data["issues"],"corrections":data["corrections"],
    "cross_view_consistency":data["cross_view_consistency"],"uncertainties":data["uncertainties"],
    "confidence":data.get("confidence"),"raw":data,"input":"six_views"}

  if not endpoint or not model: return {"available":False,"status":"not_configured","scores":None,"note":"Configure endpoint/modelo; chave em PHOTO2GAME_VLM_API_KEY. Moondream local requer local_model_path."}
  content=[{"type":"text","text":prompt+" Categoria: "+category}]
  for p in images:
   p=Path(p); content.append({"type":"text","text":"Vista: "+p.stem}); content.append({"type":"image_url","image_url":{"url":"data:image/png;base64,"+base64.b64encode(p.read_bytes()).decode("ascii")}})
  if reference and Path(reference).is_file():
   p=Path(reference); mime="image/png" if p.suffix.lower()==".png" else "image/jpeg"; content.extend([{"type":"text","text":"Imagem de referência; representa apenas uma vista."},{"type":"image_url","image_url":{"url":"data:"+mime+";base64,"+base64.b64encode(p.read_bytes()).decode("ascii")}}])
  payload={"model":model,"temperature":0,"response_format":{"type":"json_object"},"messages":[{"role":"user","content":content}]}; headers={"Content-Type":"application/json"}
  if key: headers["Authorization"]="Bearer "+key
  req=urllib.request.Request(endpoint,data=json.dumps(payload).encode(),headers=headers)
  with urllib.request.urlopen(req,timeout=int(os.getenv("PHOTO2GAME_VLM_TIMEOUT","180"))) as res: body=json.loads(res.read().decode())
  answer=body["choices"][0]["message"]["content"]
  if isinstance(answer,list): answer="".join(x.get("text","") for x in answer if isinstance(x,dict))
  data=bind_component_targets(parse_answer(answer),components)
  return {"available":True,"status":"completed","provider":model,"provider_id":provider,"scores":data["scores"],"issues":data["issues"],"corrections":data["corrections"],"cross_view_consistency":data["cross_view_consistency"],"uncertainties":data["uncertainties"],"confidence":data.get("confidence"),"raw":data}
 except Exception as exc: return {"available":False,"status":"failed","scores":None,"provider_id":provider,"error":type(exc).__name__+": "+str(exc)}
def apply_operations(source_glb,target_glb,operations):
 ops=validate_operations(operations); scene=trimesh.load(str(source_glb),force="scene",process=False)
 if not isinstance(scene,trimesh.Scene): scene=trimesh.Scene(scene)
 center=(scene.bounds[0]+scene.bounds[1])/2
 for op in ops:
  axes={"x":[0],"y":[1],"z":[2],"all":[0,1,2]}[op["axis"]]; matrix=np.eye(4)
  if op["operation"] in ("scale_axis","uniform_scale"):
   factors=np.ones(3)
   for i in axes: factors[i]=op["factor"]
   matrix[:3,:3]=np.diag(factors); matrix[:3,3]=center-factors*center
  else:
   for i in axes: matrix[i,3]=op["amount"]
  for node in list(scene.graph.nodes_geometry):
   transform,_=scene.graph.get(node); scene.graph.update(frame_to=node,matrix=matrix@transform)
 Path(target_glb).parent.mkdir(parents=True,exist_ok=True); scene.export(target_glb); return {"operations_applied":ops}


def renderer_available() -> bool:
    try:
        import pyrender  # noqa: F401
        return True
    except Exception:
        try:
            import pyglet  # noqa: F401
            return True
        except Exception:
            return False
