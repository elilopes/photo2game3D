"""Optional local GroundingDINO + SAM2 text-prompt segmentation adapter.

Install the upstream GroundingDINO and SAM2 packages and provide local checkpoints.
No silent model substitution or fabricated masks is performed.
"""
from __future__ import annotations
import os
from pathlib import Path
import cv2
import numpy as np
from PIL import Image

_MODEL_CACHE = None

def status():
    config=os.getenv("PHOTO2GAME_GROUNDINGDINO_CONFIG")
    checkpoint=os.getenv("PHOTO2GAME_GROUNDINGDINO_CHECKPOINT")
    sam_config=os.getenv("PHOTO2GAME_SAM2_CONFIG")
    sam_checkpoint=os.getenv("PHOTO2GAME_SAM2_CHECKPOINT")
    configured=[
        ("PHOTO2GAME_GROUNDINGDINO_CONFIG",config),
        ("PHOTO2GAME_GROUNDINGDINO_CHECKPOINT",checkpoint),
        ("PHOTO2GAME_SAM2_CONFIG",sam_config),
        ("PHOTO2GAME_SAM2_CHECKPOINT",sam_checkpoint)]
    missing=[name for name,value in configured if not value]
    invalid=[name for name,value in configured if value and not Path(value).is_file()]
    try:
        import groundingdino
        import sam2
        packages=True
    except Exception:
        packages=False
    return {"available":not missing and not invalid and packages,"packages_available":packages,
            "missing_configuration":missing,"invalid_paths":invalid,
            "models":{"groundingdino":os.getenv("PHOTO2GAME_GROUNDINGDINO_MODEL","GroundingDINO"),
                      "sam2":os.getenv("PHOTO2GAME_SAM2_MODEL","SAM2")},
            "install_hint":"Install the official IDEA-Research/GroundingDINO and facebookresearch/sam2 packages, then configure local config/checkpoint paths."}

def _load_models():
    global _MODEL_CACHE
    if _MODEL_CACHE is not None:return _MODEL_CACHE
    info=status()
    if not info["available"]:
        raise RuntimeError("GroundingDINO + SAM2 indisponíveis. " + info["install_hint"] +
                           " Configuração ausente: " + ", ".join(info["missing_configuration"]))
    import torch
    from groundingdino.util.inference import load_model
    from sam2.build_sam import build_sam2
    from sam2.sam2_image_predictor import SAM2ImagePredictor
    device="cuda" if torch.cuda.is_available() else "cpu"
    gd=load_model(os.environ["PHOTO2GAME_GROUNDINGDINO_CONFIG"],
                  os.environ["PHOTO2GAME_GROUNDINGDINO_CHECKPOINT"],device=device)
    sam=build_sam2(os.environ["PHOTO2GAME_SAM2_CONFIG"],
                   os.environ["PHOTO2GAME_SAM2_CHECKPOINT"],device=device)
    _MODEL_CACHE=(gd,SAM2ImagePredictor(sam),device)
    return _MODEL_CACHE

def segment_image(image: Image.Image, prompt: str, box_threshold: float=.30,
                  text_threshold: float=.25) -> dict:
    """Detect prompt boxes with GroundingDINO and segment each box with SAM2."""
    from groundingdino.util.inference import predict
    from groundingdino.datasets import transforms as T
    gd,predictor,device=_load_models()
    rgb=np.asarray(image.convert("RGB"))
    transform=T.Compose([T.RandomResize([800],max_size=1333),T.ToTensor(),
                         T.Normalize([0.485,0.456,0.406],[0.229,0.224,0.225])])
    transformed,_=transform(rgb,None)
    boxes,logits,phrases=predict(model=gd,image=transformed,caption=prompt.strip().lower(),
        box_threshold=float(box_threshold),text_threshold=float(text_threshold),device=device)
    h,w=rgb.shape[:2]
    if hasattr(boxes,"detach"):boxes=boxes.detach().cpu().numpy()
    if hasattr(logits,"detach"):logits=logits.detach().cpu().numpy()
    predictor.set_image(rgb)
    masks=[]; detections=[]
    for box,score,phrase in zip(boxes,logits,phrases):
        cx,cy,bw,bh=[float(x) for x in box]
        xyxy=np.array([[(cx-bw/2)*w,(cy-bh/2)*h,(cx+bw/2)*w,(cy+bh/2)*h]],dtype=np.float32)
        xyxy[:,[0,2]]=np.clip(xyxy[:,[0,2]],0,w-1)
        xyxy[:,[1,3]]=np.clip(xyxy[:,[1,3]],0,h-1)
        masks_out,scores,_=predictor.predict(box=xyxy,multimask_output=False)
        mask=np.asarray(masks_out[0]).astype(bool)
        if mask.shape!=(h,w):raise RuntimeError("SAM2 retornou máscara com dimensão inesperada.")
        masks.append(mask)
        detections.append({"phrase":str(phrase),"score":float(score),
                           "box":[float(v) for v in xyxy[0]],
                           "mask_pixels":int(mask.sum())})
    combined=np.logical_or.reduce(masks) if masks else np.zeros((h,w),dtype=bool)
    return {"mask":combined,"detections":detections,"device":device}

def segment_six_views(images: dict[str, Image.Image], prompt: str, output_dir: str|Path):
    from semantic_surface_segmentation import VIEWS
    if set(images)!=set(VIEWS):raise ValueError("Envie imagens para as seis vistas semânticas.")
    out=Path(output_dir);out.mkdir(parents=True,exist_ok=True)
    reports={};paths={}
    for view in VIEWS:
        result=segment_image(images[view],prompt)
        path=out/f"{view}_text_mask.png"
        Image.fromarray(result["mask"].astype(np.uint8)*255,"L").save(path)
        paths[view]=str(path)
        reports[view]={"detections":result["detections"],"mask_pixels":int(result["mask"].sum()),
                       "device":result["device"]}
    return paths,reports
