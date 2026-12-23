import sqlite3,json,subprocess,hashlib,sys,unicodedata,time
from pathlib import Path
ROOT=Path(__file__).resolve().parent
DB=ROOT/'kokusho-search.sqlite3'
MANIFEST=json.loads((ROOT/'sources.json').read_text())
SOURCES=MANIFEST['volumes']
for source in SOURCES:
    path = ROOT.parent / 'pdf' / f"kokusho{source['volume']}.pdf"
    source['path'] = str(path)
    source['mtime_ns'] = path.stat().st_mtime_ns
def normalize(text):
    return ''.join(unicodedata.normalize('NFKC',text).split())
def connect():
    c=sqlite3.connect(DB,timeout=20)
    c.execute('PRAGMA foreign_keys=ON')
    c.execute('PRAGMA busy_timeout=20000')
    c.executescript("""
CREATE TABLE IF NOT EXISTS volumes(volume INTEGER PRIMARY KEY, source_path TEXT NOT NULL, sha256 TEXT NOT NULL, pdf_pages INTEGER NOT NULL, bytes INTEGER NOT NULL, mtime_ns INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS pages(id INTEGER PRIMARY KEY, volume INTEGER NOT NULL REFERENCES volumes(volume), pdf_page INTEGER NOT NULL CHECK(pdf_page>0), embedded_text TEXT NOT NULL, embedded_normalized TEXT NOT NULL, mediabox_json TEXT NOT NULL, rotation INTEGER NOT NULL, UNIQUE(volume,pdf_page));
CREATE VIRTUAL TABLE IF NOT EXISTS embedded_fts USING fts5(normalized, tokenize='trigram');
CREATE TABLE IF NOT EXISTS ndl_pages(page_id INTEGER PRIMARY KEY REFERENCES pages(id), raster_sha256 TEXT NOT NULL, width INTEGER NOT NULL,height INTEGER NOT NULL, engine_json TEXT NOT NULL, layout_json TEXT NOT NULL, review_status TEXT NOT NULL CHECK(review_status IN ('unreviewed','needs_layout_review','sample_reviewed')), candidate_rows INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS ndl_lines(id INTEGER PRIMARY KEY, page_id INTEGER NOT NULL REFERENCES ndl_pages(page_id),band INTEGER NOT NULL,line INTEGER NOT NULL,label TEXT NOT NULL,x0 INTEGER NOT NULL,y0 INTEGER NOT NULL,x1 INTEGER NOT NULL,y1 INTEGER NOT NULL,text TEXT NOT NULL,normalized TEXT NOT NULL,confidence REAL NOT NULL,model_length INTEGER NOT NULL, UNIQUE(page_id,band,line), CHECK(x1>x0 AND y1>y0));
CREATE VIRTUAL TABLE IF NOT EXISTS ndl_fts USING fts5(normalized, tokenize='trigram');
""")
    return c
def import_embedded(c,s):
    p=Path(s['path']);st=p.stat()
    assert (st.st_size,st.st_mtime_ns)==(s['bytes'],s['mtime_ns']),f'PDF changed: {p.name}'
    row=c.execute('SELECT sha256,pdf_pages FROM volumes WHERE volume=?',(s['volume'],)).fetchone()
    if row:
        assert row==(s['sha256'],s['pages'])
        n=c.execute('SELECT count(*) FROM pages WHERE volume=?',(s['volume'],)).fetchone()[0]
        if n==s['pages']:return n
        raise ValueError('partial import, investigate before rerun')
    n=0
    with c:
        c.execute('INSERT INTO volumes VALUES(?,?,?,?,?,?)',(s['volume'],p.relative_to(ROOT.parent).as_posix(),s['sha256'],s['pages'],s['bytes'],s['mtime_ns']))
        with subprocess.Popen([str(ROOT/'extract-volume'),str(p)],stdout=subprocess.PIPE,text=True,encoding='utf-8') as proc:
            for line in proc.stdout:
                r=json.loads(line); n+=1
                assert r['page']==n
                q=normalize(r['text'])
                cur=c.execute('INSERT INTO pages(volume,pdf_page,embedded_text,embedded_normalized,mediabox_json,rotation) VALUES(?,?,?,?,?,?)',(s['volume'],n,r['text'],q,json.dumps(r['mediabox']),r['rotation']))
                c.execute('INSERT INTO embedded_fts(rowid,normalized) VALUES(?,?)',(cur.lastrowid,q))
            assert proc.wait()==0 and n==s['pages']
        st=p.stat();assert (st.st_size,st.st_mtime_ns)==(s['bytes'],s['mtime_ns'])
    return n
def import_ndl(c,r,volume,pdf_page,review_status):
    pg=c.execute('SELECT id FROM pages WHERE volume=? AND pdf_page=?',(volume,pdf_page)).fetchone()
    if not pg:raise ValueError('embedded page missing')
    page_id=pg[0]
    if c.execute('SELECT 1 FROM ndl_pages WHERE page_id=?',(page_id,)).fetchone():raise ValueError('NDL page already exists: refusing overwrite')
    w,h=r['raster_size'];rows=r['rows']
    identities=set()
    for x in rows:
        a,b,z,t=x['bbox'];assert 0<=a<z<=w and 0<=b<t<=h
        k=(x['band'],x['line']);assert k not in identities;identities.add(k)
    with c:
        c.execute('INSERT INTO ndl_pages VALUES(?,?,?,?,?,?,?,?)',(page_id,r['raster_sha256'],w,h,json.dumps(r['engine'],ensure_ascii=False),json.dumps(r['layout'],ensure_ascii=False),review_status,len(rows)))
        for x in rows:
            a,b,z,t=x['bbox'];q=normalize(x['text'])
            cur=c.execute('INSERT INTO ndl_lines(page_id,band,line,label,x0,y0,x1,y1,text,normalized,confidence,model_length) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',(page_id,x['band'],x['line'],x['label'],a,b,z,t,x['text'],q,x['conf'],x['model_length']))
            c.execute('INSERT INTO ndl_fts(rowid,normalized) VALUES(?,?)',(cur.lastrowid,q))
def search(c,query,limit=20):
    q=normalize(query)
    if not q:raise ValueError('empty query')
    literal='"'+q.replace('"','""')+'"'
    where='ndl_fts MATCH ? AND instr(l.normalized,?)>0' if len(q)>=3 else 'instr(l.normalized,?)>0'
    params=(literal,q) if len(q)>=3 else (q,)
    rows=c.execute(f'''SELECT p.volume,p.pdf_page,l.band,l.line,l.label,l.x0,l.y0,l.x1,l.y1,l.text,n.review_status,n.width,n.height FROM ndl_fts JOIN ndl_lines l ON l.id=ndl_fts.rowid JOIN pages p ON l.page_id=p.id JOIN ndl_pages n ON n.page_id=p.id WHERE {where} ORDER BY p.volume,p.pdf_page,l.band,l.line LIMIT ?''',(*params,limit)).fetchall()
    ew='embedded_fts MATCH ? AND instr(p.embedded_normalized,?)>0' if len(q)>=3 else 'instr(p.embedded_normalized,?)>0'
    emb=c.execute(f'''SELECT p.volume,p.pdf_page,substr(p.embedded_normalized,max(1,instr(p.embedded_normalized,?)-30),100) FROM embedded_fts JOIN pages p ON p.id=embedded_fts.rowid WHERE {ew} ORDER BY p.volume,p.pdf_page LIMIT ?''',(q,*params,limit)).fetchall()
    return {'query':query,'ndl_lines':rows,'embedded_pages':emb}
if __name__=='__main__':
    c=connect()
    if sys.argv[1]=='embedded':
        for s in SOURCES:
            st=time.monotonic();n=import_embedded(c,s);print(s['volume'],n,round(time.monotonic()-st,2),flush=True)
    elif sys.argv[1]=='search':
        print(json.dumps(search(c,sys.argv[2]),ensure_ascii=False,indent=2))
    else:raise SystemExit('embedded|search TERM')
