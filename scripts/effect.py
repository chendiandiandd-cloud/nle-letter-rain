"""Draw an editable letter shower in a 720 x 960 portrait frame."""
from functools import lru_cache
from pathlib import Path
import json
import math
import numpy as np
from PIL import Image, ImageColor, ImageDraw, ImageFilter, ImageFont, ImageOps

ASSETS = Path(__file__).resolve().parents[1] / 'assets'
RULES = json.loads((ASSETS / 'config.json').read_text(encoding='utf-8'))
W, H = RULES['size']
LATIN = {name: ASSETS / (name + '-Regular.ttf') for name in ('Arimo', 'Oswald')}
HAN = ASSETS / 'font.ttf'
S = 4

def crop_origin(length, target, center, ranges):
    lo, hi = 0, length - target
    for left, right in ranges:
        lo, hi = max(lo, right - target), min(hi, left)
    return None if lo > hi + 1e-4 else max(lo, min(hi, center - target / 2))

def backdrop(photo, cfg):
    w, h = photo.size
    fx, fy = cfg.get('focus', [0.5, 0.5])
    boxes = [(a*w, b*h, c*w, d*h) for a,b,c,d in cfg.get('avoid', [])]
    s = max(W/w, H/h)
    x = crop_origin(w, W/s, fx*w, [(a,c) for a,b,c,d in boxes])
    y = crop_origin(h, H/s, fy*h, [(b,d) for a,b,c,d in boxes])
    if x is None or y is None:
        # A cover crop would cut one of the supplied faces.
        image = ImageOps.fit(photo, (W,H), method=Image.Resampling.LANCZOS)
        image = image.filter(ImageFilter.GaussianBlur(36))
        s = min(W/w, H/h)
        fit = photo.resize((max(1,round(w*s)),max(1,round(h*s))),Image.Resampling.LANCZOS)
        left, top = (W-fit.width)//2, (H-fit.height)//2
        image.paste(fit, (left,top))
        x, y = -left/s, -top/s
    else:
        image = photo.resize((W,H), Image.Resampling.LANCZOS,
                             box=(max(0,x),max(0,y),min(w,x+W/s),min(h,y+H/s)))
    mapped = [((a-x)*s,(b-y)*s,(c-x)*s,(d-y)*s) for a,b,c,d in boxes]
    ramp = (0.2 * np.clip(1 - (np.arange(H) + .5)/550,0,1))[:,None,None]
    dark = np.asarray(image,dtype=np.float32) * .74
    pixels = np.rint(dark * (1-ramp) + np.array([10,8,16])*ramp)
    return Image.fromarray(pixels.astype(np.uint8)), mapped

@lru_cache(maxsize=40)
def font(file, size):
    return ImageFont.truetype(str(file), size)

def make_glyph(char, size, file, color):
    face = font(file, size*S)
    stroke = max(1,round(size*S*(.035 if file != HAN else .025)))
    tile = Image.new('L',(size*S*3,size*S*3))
    center = tile.width//2
    # Preserve the letter baseline, including punctuation.
    ImageDraw.Draw(tile).text((center,center),char,font=face,fill=255,
                              anchor='mm',stroke_width=stroke,stroke_fill=255)
    cap = .175 if char in 'I1.,' else .77 if char in 'WM' else 1 if ord(char)>255 else .50
    ratio = min(1, size*S*cap/max(1,face.getlength(char)))
    width = round((tile.width / S)*ratio/2)*2
    tile = tile.resize((max(2,width),round(size*1.5)*2),Image.Resampling.LANCZOS)
    result = Image.new('RGB',tile.size,color)
    return result, tile

def landing(x, y, size, boxes, index):
    """Stop above each protected region. Reroute drops when clearance is too low."""
    if not boxes:
        return x,y
    pad = size*.67+3
    def stop(px):
        return min([y]+[t-pad for l,t,r,b in boxes if l-pad <= px <= r+pad])
    if stop(x) >= 145:
        return x,stop(x)
    choices = [q for q in range(math.ceil(pad), int(W-pad), 9) if stop(q)>=145]
    if choices:
        rank = (index*.61803399+.25)%1
        x = min(choices,key=lambda q: abs(q-x)*.4+abs(q-choices[int(rank*len(choices))]))
    return x,stop(x)

def prepare(image,cfg):
    bg, boxes = backdrop(image,cfg)
    chars = cfg['letters']
    n = len(chars)
    tracks = RULES['tracks']
    size = round(39 * min(1,math.sqrt(23/n)) * cfg.get('scale',1))
    dx,dy = cfg.get('offset',[0,0])
    ink = ImageColor.getrgb(cfg.get('color','#efc9e5'))
    glyphs, paths = {}, []
    for i,char in enumerate(chars):
        start,x,duration,stop = tracks[i%len(tracks)]
        if n != len(tracks):
            start = min(.24 + i/max(n-1,1)*3.09, (RULES["frames"]-1)/RULES["fps"] - duration)
        x = min(W-size*.6,max(size*.6,x+dx))
        x,stop = landing(x,stop+dy,size,boxes,i)
        if stop < max(18, size*.7):
            continue
        if char not in glyphs:
            glyphs[char] = make_glyph(char,size,cfg['faces'][char],ink)
        paths.append((start,x,duration,stop,glyphs[char]))
    return bg, paths

def render(frame, scene):
    image, paths = scene
    result = image.copy()
    for start,x,duration,stop,(tile,mask) in paths:
        u = (frame/RULES['fps']-start)/duration
        if not 0 <= u < 1:
            continue
        y = -21+(stop+21)*u*(.67+.33*u)
        alpha = min(1,(1-u)*16)
        if alpha < 1:
            mask = mask.point(lambda v: round(v*alpha))
        result.paste(tile,(round(x)-tile.width//2,round(y-.7)-tile.height//2),mask)
    return result

