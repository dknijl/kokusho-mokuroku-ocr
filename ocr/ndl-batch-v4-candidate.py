import sys,json,hashlib,time,subprocess,importlib.util,os,fcntl,math,itertools
from pathlib import Path
import numpy as np,cv2,yaml
from PIL import Image,ImageDraw
ROOT=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location('kokusho_db',ROOT/'kokusho-db.py')
db=importlib.util.module_from_spec(spec);spec.loader.exec_module(db)
SRC=ROOT.parent / '.tools' / 'ndlocr-lite' / 'src'
sys.path.insert(0,str(SRC))
from deim import DEIM
from parseq import PARSEQ
def sha(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def raw_groups(g,gray=165,frac=.45,close=1):
 h,w=g.shape;d=(g<gray).astype('uint8')*255
 if close>1:d=cv2.morphologyEx(d,cv2.MORPH_CLOSE,cv2.getStructuringElement(cv2.MORPH_RECT,(close,1)))
 lines=cv2.HoughLines(d,1,np.pi/1800,threshold=int(w*frac),min_theta=np.pi/2-.025,max_theta=np.pi/2+.025)
 candidates=[]
 if lines is not None:
  for rho,theta in np.asarray(lines).reshape(-1,2):
   cy=(float(rho)-w/2*np.cos(theta))/np.sin(theta)
   if h*.15<cy<h*.88:candidates.append(float(cy))
 groups=[]
 for y in sorted(candidates):
  if groups and abs(y-groups[-1][-1])<h*.012:groups[-1].append(y)
  else:groups.append([y])
 return [round(float(np.median(x))) for x in groups]
def good(sep,h):
 if not 3<=len(sep)<=4:return False
 dist=np.diff(sep)
 return bool(all(.12*h<=d<=.27*h for d in dist) and max(dist)/min(dist)<1.15)
def recover(g,raw):
 h,w=g.shape
 if good(raw,h):return raw,'original'
 if len(raw)!=2:return [],'unresolved'
 # A third weak line must have its own Hough evidence in the original.
 # Do not infer it by spacing alone. Require two confirmed strong anchors.
 for t in [200,225,240]:
  weak=raw_groups(g,t,.4,9)
  valid=[]
  for seq in itertools.combinations(weak,3):
   if not good(seq,h):continue
   matches=[min(abs(z-x) for x in seq) for z in raw]
   if max(matches)>.005*h:continue
   valid.append(seq)
  if len(valid)==1:return list(valid[0]),f'weak-ink-{t}'
  if len(valid)>1:return [],'ambiguous'
 return [],'unresolved'
def line_boundaries(im):
    g=cv2.cvtColor(im,cv2.COLOR_RGB2GRAY);h,w=g.shape
    # Find long, nearly horizontal printed rules even on a slightly skewed scan.
    d=(g<165).astype('uint8')*255
    lines=cv2.HoughLines(d,1,np.pi/1800,threshold=int(w*.45),min_theta=np.pi/2-.025,max_theta=np.pi/2+.025)
    candidates=[]
    if lines is not None:
        for rho,theta in np.asarray(lines).reshape(-1,2):
            cy=(float(rho)-w/2*np.cos(theta))/np.sin(theta)
            if h*.15<cy<h*.88:candidates.append(float(cy))
    groups=[]
    for y in sorted(candidates):
        if groups and abs(y-groups[-1][-1])<h*.012:groups[-1].append(y)
        else:groups.append([y])
    sep=[round(float(np.median(gg))) for gg in groups]
    # Only accept the regular multi-band layout if inferred periods agree.
    good=3<=len(sep)<=4 and all(.12*h<=b-a<=.27*h for a,b in zip(sep,sep[1:]))
    if good and len(sep)>2:
        distances=np.diff(sep)
        good=float(max(distances)/min(distances))<1.15
    if good:return sep,sep
    recovered,_=recover(g,sep)
    return recovered,sep
def transform_boxes(detections,crop):
    x,y,X,Y=crop;rows=[]
    for d in detections:
        a,b,c,e=map(int,d['box']);a=max(0,min(X-x,a));c=max(0,min(X-x,c));b=max(0,min(Y-y,b));e=max(0,min(Y-y,e))
        if c>a and e>b:rows.append(dict(bbox=[x+a,y+b,x+c,y+e],label=d['class_name'],conf=float(d['confidence']),pred_char_count=float(d['pred_char_count'])))
    return rows
def order_lines(lines):
    # Establish approximate columns from main-line horizontal interval overlap.
    # Notes are separate records. Do not concatenate notes into titles.
    main=[r for r in lines if r['label']!='line_note' and r['label']!='block_rubi']
    notes=[r for r in lines if r['label']=='line_note' or r['label']=='block_rubi']
    main.sort(key=lambda r:-(r['bbox'][0]+r['bbox'][2])/2)
    columns=[]
    for r in main:
        a,b,c,d=r['bbox']; cx=(a+c)/2
        # Horizontal headings are independent lines, not vertical columns.
        match=None
        if d-b>1.25*(c-a):
            for col in columns:
                if col['vertical'] and abs(cx-col['cx'])<.55*max(c-a,col['width']):
                    match=col;break
        if match is None:
            match=dict(cx=cx,width=c-a,vertical=d-b>1.25*(c-a),rows=[]);columns.append(match)
        match['rows'].append(r)
    ordered=[]
    for col in sorted(columns,key=lambda x:-x['cx']):
        ordered.extend(sorted(col['rows'],key=lambda r:r['bbox'][1]))
    # Notes are indexed independently; source locations permit later attachment.
    return ordered+sorted(notes,key=lambda r:(-r['bbox'][0],r['bbox'][1]))
class Engine:
    def __init__(self):
        paths={l:next((SRC/'model').glob(f'parseq-*-{l}-tiny-*.onnx')) for l in (30,50,100)}
        dd=next((SRC/'model').glob('deim-*.onnx'))
        cfg=SRC/'config/NDLmoji.yaml'
        cc=yaml.safe_load(cfg.read_bytes())['model']['charset_train']
        self.det=DEIM(str(dd),str(SRC/'config/ndl.yaml'),score_threshold=.2,conf_threshold=.25,device='cpu')
        self.rec={l:PARSEQ(str(p),list(cc),device='cpu') for l,p in paths.items()}
        self.identity={'engine':'NDLOCR-Lite DEIM/PARSEQ direct inference','provider':'CPUExecutionProvider','model_sha256':{p.name:sha(p) for p in [dd,*paths.values()]},'charset_sha256':sha(cfg),'layout_class_sha256':sha(SRC/'config/ndl.yaml'),'deim_py_sha256':sha(SRC/'deim.py'),'parseq_py_sha256':sha(SRC/'parseq.py'),'pipeline_sha256':sha(Path(__file__)),'opencv':cv2.__version__}
    def process(self,path):
        im=np.asarray(Image.open(path).convert('RGB'));h,w=im.shape[:2]
        sep,raw_sep=line_boundaries(im)
        # Keep page headers and folios separate, and avoid wasting detector resolution on blank margins.
        # Use a measured band period; no pixels are rescaled beyond official detector preprocessing.
        if len(sep)>=2:
            period=int(round(float(np.median(np.diff(sep)))))
            first=max(0,sep[0]-period);last=min(h,sep[-1]+period)
            bounds=sorted(set([0,first,*sep,last,h]))
        else:bounds=[0,h]
        crops=[]
        for y,Y in zip(bounds,bounds[1:]):
            if Y-y<2:continue
            g=cv2.cvtColor(im[y:Y],cv2.COLOR_RGB2GRAY)
            ink=np.count_nonzero(g<160,axis=0)
            active=np.flatnonzero(ink>max(2,(Y-y)*.01))
            if len(active):
                pad=round(.025*w);x=max(0,int(active[0])-pad);X=min(w,int(active[-1])+pad+1)
            else:x,X=0,w
            crops.append((x,y,X,Y))
        out=[];raw=[]
        for i,crop in enumerate(crops,1):
            x,y,X,Y=crop
            rr=transform_boxes(self.det.detect(im[y:Y,x:X]),crop);raw.append(rr)
            lines=[r for r in rr if r['label'].startswith('line_') or r['label'] in ('block_rubi','block_pillar','block_folio')]
            for j,r in enumerate(order_lines(lines),1):
                a,b,c,d=r['bbox']; mode=30 if r['pred_char_count']<28 else 50 if r['pred_char_count']<48 else 100
                text=self.rec[mode].read(im[b:d,a:c])
                if len(text)>=mode and mode<100:text=self.rec[100].read(im[b:d,a:c]);mode=100
                out.append(dict(band=i,line=j,text=text,model_length=mode,**r))
        return dict(raster_size=[w,h],raster_sha256=sha(path),engine=self.identity,layout=dict(separators=sep,raw_separators=raw_sep,crops=crops,detections=raw),rows=out)
def source(volume):return next(x for x in db.SOURCES if x['volume']==volume)
def render(s,n,path):
    p=Path(s['path']);st=p.stat();assert (st.st_size,st.st_mtime_ns)==(s['bytes'],s['mtime_ns'])
    meta=json.loads(subprocess.check_output([str(ROOT/'page-extract'),str(p),str(n),'3200',str(path)]))
    assert meta['pdf_page']==n and meta['pdf_pages']==s['pages']
    return meta
def page(e,c,s,n,keep=False):
    p=ROOT/f"work-v{s['volume']}-p{n}-{os.getpid()}.png"
    try:
        meta=render(s,n,p); r=e.process(p)
        assert r['raster_size']==[meta['width'],meta['height']]
        # The embedded receipt should preserve the exact PDFKit text (not just a normalized match).
        assert c.execute('SELECT embedded_text FROM pages WHERE volume=? AND pdf_page=?',(s['volume'],n)).fetchone()[0]==meta['text']
        review='unreviewed' if r['layout']['separators'] else 'needs_layout_review'
        if not r['rows']:review='needs_layout_review'
        db.import_ndl(c,r,s['volume'],n,review)
        if keep:
            with (ROOT/f"v{s['volume']}-p{n}-adaptive-receipt.json").open('x') as f:json.dump(r,f,ensure_ascii=False,indent=2)
            im=Image.open(p).convert('RGB');dr=ImageDraw.Draw(im)
            for x in r['rows']:dr.rectangle(x['bbox'],outline=(20,180,60),width=2)
            for y in r['layout']['separators']:dr.line((0,y,im.width,y),fill=(230,0,0),width=4)
            im.thumbnail((1100,1600));im.save(ROOT/f"v{s['volume']}-p{n}-adaptive-boxes.png")
        return len(r['rows']),review,r['layout']['separators']
    finally:
        if p.exists():p.unlink()
if __name__=='__main__':
    c=db.connect()
    with (ROOT/'ndl-batch.lock').open('a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise SystemExit('another NDL batch running')
        args=sys.argv[1:];e=Engine()
        if args and args[0]=='samples':
            targets=[(i,100) for i in range(1,10)]
            keep=True
        else:
            limit=int(args[0]) if args else 10
            seconds=float(args[1]) if len(args)>1 else 150
            targets=c.execute('SELECT p.volume,p.pdf_page FROM pages p LEFT JOIN ndl_pages n ON p.id=n.page_id WHERE n.page_id IS NULL ORDER BY p.volume,p.pdf_page LIMIT ?',(limit,)).fetchall()
            keep=False
        start=time.monotonic()
        for v,n in targets:
            if not keep and time.monotonic()-start>seconds:break
            if c.execute('SELECT 1 FROM ndl_pages n JOIN pages p ON n.page_id=p.id WHERE p.volume=? AND p.pdf_page=?',(v,n)).fetchone():continue
            if not c.execute('SELECT 1 FROM pages WHERE volume=? AND pdf_page=?',(v,n)).fetchone():continue
            st=time.monotonic(); count,review,seps=page(e,c,source(v),n,keep)
            print(v,n,count,review,seps,round(time.monotonic()-st,2),flush=True)
