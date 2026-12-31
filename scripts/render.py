"""Single offline entry point. All paths belong to the current job."""
import sys
sys.dont_write_bytecode=True
import argparse
import json
import math
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import re
import unicodedata
from PIL import Image, ImageOps
import effect
from check_font_glyphs import check_text_coverage

ASSETS=Path(__file__).resolve().parents[1]/'assets'
RULES=json.loads((ASSETS/'config.json').read_text(encoding='utf-8'))
BASE=Path.cwd().resolve()
class Problem(Exception):
    def __init__(self,code,message,remedy,**details):
        self.data=dict(code=code,message=message,remedy=remedy,details=details)

def ensure(ok,msg,fix='核对参数及输入文件。',**data):
    if not ok: raise Problem('bad_request',msg,fix,**data)

def local(v,write=False):
    ensure(isinstance(v,str) and v.strip() and '\\' not in v,'请提供工作区相对路径。')
    p=Path(v)
    ensure(not p.is_absolute() and '..' not in p.parts and ':' not in v,'仅接受工作区内的相对路径。')
    p=(BASE/p).resolve()
    ensure(p!=BASE and BASE in p.parents,'文件不在本次工作区内。')
    if write:
        ensure(ASSETS.parent not in p.parents and p!=ASSETS.parent,'请选择独立的输出目录。')
        p.mkdir(exist_ok=True,parents=True)
    else:ensure(p.is_file(),'缺少输入。','请重新投放素材后再运行。')
    return p

def decoded_photo(p):
    with Image.open(p) as im:
        ensure(im.width*im.height<60000000,'输入图片过大。','请使用不超过六千万像素的照片。')
        im.draft('RGB',(1920,1920))
        im=ImageOps.exif_transpose(im)
        im.thumbnail((2400,2400),Image.Resampling.LANCZOS)
        return im.convert('RGB')

def numeric(x,lo=0,hi=1):
    return type(x) in (int,float) and lo<=x<=hi

def vector(x,n,lo=0,hi=1):
    return isinstance(x,list) and len(x)==n and all(numeric(a,lo,hi) for a in x)

def render(out,cfg,tmp):
    s=RULES
    ensure(isinstance(cfg,dict),'配置必须是 JSON 对象。')
    ensure(set(cfg)<=set(s['keys']),'存在未定义的选项。','按输入说明删除不支持的字段。')
    raw=cfg.get('inputs')
    ensure(isinstance(raw,list) and 0<len(raw)<=s['slots'],'输入数量不正确。','请按模板槽位数量传入素材。',slots=s['slots'])
    source=local(raw[0])
    ensure(source.suffix.lower() in {'.jpg','.jpeg','.png','.webp','.bmp','.tif','.tiff'},'只接受静态照片。')
    words=cfg.get('words',s['words'])
    ensure(isinstance(words,list) and len(words)==1 and isinstance(words[0],str),'words 需要包含一句短文案。')
    letters=unicodedata.normalize('NFC',''.join(words[0].upper().split()))
    ensure(1<=len(letters)<=48,'去掉空格后请保留 1 至 48 个字符。')
    style=cfg.get('font','Arimo')
    ensure(style in ('Arimo','Oswald'),'请选择 Arimo 或 Oswald。')
    ensure(numeric(cfg.get('scale',1),.6,1.6),'大小倍数应在 0.6 到 1.6 之间。')
    color=cfg.get('color','#efc9e5')
    ensure(isinstance(color,str) and re.fullmatch('#[a-fA-F0-9]{6}',color),'字色需使用十六进制 RGB 色值。')
    ensure(vector(cfg.get('offset',[0,0]),2,-120,120),'落点偏移需要两个介于 -120 和 120 之间的数值。')
    ensure(vector(cfg.get('focus',[.5,.5]),2),'焦点需要一组归一化坐标。')
    boxes=cfg.get('avoid',[])
    ensure(isinstance(boxes,list) and len(boxes)<=8 and all(vector(v,4) and v[0]<v[2] and v[1]<v[3] for v in boxes),'避让区域最多 8 组，按左、上、右、下边界给出原图归一化坐标。')
    western=effect.LATIN[style]
    missing=check_text_coverage(letters,[western,effect.HAN])
    if missing:
        raise Problem('glyph_missing','字体缺少部分字符。','请使用常用中英文字，去掉生僻符号。',missing=missing)
    fallback=set(check_text_coverage(letters,[western]))
    cfg['letters']=letters
    cfg['faces']={ch:effect.HAN if ch in fallback else western for ch in letters}
    scene=effect.prepare(decoded_photo(source),cfg)
    ensure(scene[1],'避让范围占满画面。','将避让范围缩到面部，或选择一张上方留白较多的照片。')
    ensure(len(scene[1])==len(letters),'部分字符缺少下落空间。','请尽量只框住面部，或缩小字号。')
    audio=local(cfg['audio']) if cfg.get('audio') else None
    if audio:ensure(audio.suffix.lower() in {'.aac','.mp3','.m4a','.wav','.flac','.ogg','.mp4','.mov'},'不支持的音轨格式。')
    w,h=s['size'];fps=s['fps'];n=s['frames']
    qa=out/'qa_keyframes.png';mp4=out/'result.mp4'
    final=tmp/'result.mp4'
    cmd=['ffmpeg','-loglevel','error','-nostdin','-f','rawvideo','-pix_fmt','rgb24','-s',f'{w}x{h}','-r',str(fps),'-i','pipe:0']
    if audio:cmd+=['-protocol_whitelist','file,pipe','-i',str(audio),'-map','0:v:0','-map','1:a:0','-af','apad','-c:a','aac','-b:a','192k']
    else:cmd+=['-an']
    cmd+=['-t',str(n/fps),'-c:v','libx264','-pix_fmt','yuv420p','-threads','2','-preset','veryfast','-crf','18','-movflags','+faststart',str(final)]
    key=s['qa'];bw,bh=(300,math.ceil(300*h/w)) if w>=h else (math.ceil(300*w/h),300)
    sheet=Image.new('RGB',(bw*3,bh*2),'#191919')
    with (tmp/'encode.log').open('wb') as log:
        proc=subprocess.Popen(cmd,shell=False,stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,stderr=log)
        try:
            for f in range(n):
                im=effect.render(f,scene)
                ensure(im.size==(w,h),'画布尺寸异常。')
                if im.mode!='RGB':im=im.convert('RGB')
                if f in key:
                    i=key.index(f);sheet.paste(im.resize((bw,bh),Image.Resampling.LANCZOS),((i%3)*bw,(i//3)*bh))
                proc.stdin.write(im.tobytes())
            proc.stdin.close()
            if proc.wait()!=0:raise RuntimeError('encode')
        finally:
            if proc.poll() is None:proc.kill();proc.wait()
    ensure(final.stat().st_size>500,'导出失败。')
    sheet.save(tmp/'qa.png')
    (tmp/'qa.png').replace(qa)
    final.replace(mp4)
    return dict(status='success',artifact=dict(relative_path=str(mp4.relative_to(BASE)),mime_type='video/mp4'),qa=dict(keyframes_relative_path=str(qa.relative_to(BASE))),
        checks=dict(glyph_coverage='ok',external_network_urls=0,frames=n,fps=fps,size=[w,h],audio=bool(audio),inputs=len(raw),slots=1,characters=len(letters),protected_regions=len(boxes)),visual_review='not_performed')

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--out',required=True);p.add_argument('--config-json',required=True)
    try:
        opts=p.parse_args();cfg=json.loads(opts.config_json);out=local(opts.out,True)
        with TemporaryDirectory(dir=out) as t:report=render(out,cfg,Path(t))
    except Problem as e:report=dict(status='failed',error=e.data)
    except (json.JSONDecodeError,SystemExit):
        report=dict(status='failed',error=dict(code='config',message='命令或 JSON 格式错误。',remedy='检查引号和字段。',details={}))
    except Exception as e:
        report=dict(status='failed',error=dict(code='render',message='无法解码或完成合成。',remedy='核对本地素材可读性、音轨和编码环境。',details={'type':type(e).__name__}))
    print(json.dumps(report,ensure_ascii=False))
    return 0 if report['status']=='success' else 1
if __name__=='__main__':sys.exit(main())
