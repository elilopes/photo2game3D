"""VLM evaluation engine. API secrets are environment-only."""
from __future__ import annotations
import base64, json, os, time, urllib.request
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
 for item in ops[:12] if isinstance(ops,list) else []:
  if not isinstance(item,dict) or item.get("operation") not in ALLOWED: continue
  axis=item.get("axis","all")
  if axis not in ("x","y","z","all"): continue
  op={"operation":item["operation"],"axis":axis,"reason":str(item.get("reason",""))[:500]}
  if op["operation"] in ("scale_axis","uniform_scale"):
   factor=item.get("factor")
   if not isinstance(factor,(int,float)) or not .8<=float(factor)<=1.2: continue
   op["factor"]=float(factor)
  else:
   amount=item.get("amount")
   if not isinstance(amount,(int,float)) or not -.25<=float(amount)<=.25: continue
   op["amount"]=float(amount)
  clean.append(op)
 return clean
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
def evaluate_visual(project_dir,category,images,reference=None):
 c=get_config(project_dir)
 if c.get("mode")=="geometry_only": return {"available":False,"status":"skipped_geometry_only","scores":None,"note":"Modo somente geométrico."}
 if len(images)!=6 or any(not Path(p).is_file() for p in images): return {"available":False,"status":"render_incomplete","scores":None,"note":"Seis renders reais são obrigatórios."}
 prompt=("Avalie ativo 3D para jogos. Compare seis vistas com referência se houver. Não invente faces ocultas nem alegue validar topologia. Retorne JSON com scores silhouette, proportions, detail, materials, consistency, overall (0..100), issues [{view,issue,description,severity,confidence}], corrections [{operation,axis,factor,amount,reason}], cross_view_consistency [], uncertainties [], confidence 0..1. Correções permitidas: scale_axis, translate_axis, uniform_scale; fatores 0.8..1.2, translações -0.25..0.25.")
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
   data=parse_answer(answer)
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
   data=parse_answer(answer)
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
  data=parse_answer(answer)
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
