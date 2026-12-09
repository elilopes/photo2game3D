"""Non-destructive raster mask editing primitives used by the semantic mask editor UI."""
from __future__ import annotations
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw, ImageFilter

def load_mask(source, expected_size=None) -> Image.Image:
    im=Image.open(source).convert("L")
    if expected_size and im.size != tuple(expected_size): raise ValueError(f"Mask size must be {tuple(expected_size)}.")
    return im

def paint(mask, points, radius=12, value=255) -> Image.Image:
    if radius<1 or radius>512 or value not in (0,255): raise ValueError("Invalid brush settings.")
    out=mask.convert("L").copy(); draw=ImageDraw.Draw(out)
    pts=[(int(x),int(y)) for x,y in points]
    if len(pts)==1: x,y=pts[0]; draw.ellipse((x-radius,y-radius,x+radius,y+radius),fill=value)
    elif pts: draw.line(pts,fill=value,width=radius*2); 
    if len(pts)>1:
        for x,y in pts: draw.ellipse((x-radius,y-radius,x+radius,y+radius),fill=value)
    return out

def combine(a,b,mode="add") -> Image.Image:
    aa=np.asarray(a.convert("L"))>=128; bb=np.asarray(b.convert("L"))>=128
    if aa.shape!=bb.shape: raise ValueError("Mask dimensions must match.")
    if mode=="add": result=aa|bb
    elif mode=="subtract": result=aa&~bb
    elif mode=="intersect": result=aa&bb
    elif mode=="replace": result=bb
    else: raise ValueError("mode must be add, subtract, intersect or replace.")
    return Image.fromarray((result*255).astype(np.uint8),"L")

def morphology(mask, operation="dilate", radius=2) -> Image.Image:
    if radius<1 or radius>64: raise ValueError("radius must be between 1 and 64.")
    filters={"dilate":ImageFilter.MaxFilter,"erode":ImageFilter.MinFilter}
    if operation not in filters: raise ValueError("operation must be dilate or erode.")
    size=radius*2+1
    return mask.convert("L").filter(filters[operation](size=size))

def feather(mask, radius=2) -> Image.Image:
    if radius<0 or radius>64: raise ValueError("Invalid feather radius.")
    return mask.convert("L").filter(ImageFilter.GaussianBlur(radius)) if radius else mask.convert("L")

def save_mask(mask, path) -> str:
    target=Path(path); target.parent.mkdir(parents=True,exist_ok=True)
    mask.convert("L").save(target,format="PNG"); return str(target)
