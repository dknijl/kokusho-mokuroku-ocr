"""Build only the link data used by the Svelte site from the local reconciliation."""
import gzip
import json
import os
import sqlite3
import tempfile
import unicodedata
from collections import defaultdict
from pathlib import Path

from full_snapshot import ROOT, DEST

SOURCE = DEST / 'catalog.sqlite'
CHECKED = ROOT / 'data/work-links.json'
SITE = ROOT / 'data/nijl'


def normalize(title):
    text = ''.join(unicodedata.normalize('NFKC',title).split()).replace('/','')
    return text.translate(str.maketrans('脣國總錄', '唇国総録'))


def save(folder, name, rows):
    payload = json.dumps(rows, ensure_ascii=False, separators=(',', ':')).encode()
    (folder / (name + '.json.gz')).write_bytes(gzip.compress(payload, compresslevel=2, mtime=0))


def generate(db, folder):
    checked = json.loads(CHECKED.read_text())
    by_wid = defaultdict(list)
    for entry, row in checked.items():
        by_wid[row['wid']].append(entry)

    # Only public identifiers and descriptions needed for the links, no source database files.
    related = defaultdict(int)
    candidates = defaultdict(list)
    bucket, group = None, defaultdict(list)
    books = db.execute("""
        SELECT b.wid,b.bid,i.abbr,i.institution,b.form,b.rolls,b.volumes,
               coalesce(nullif(b.copy_year,''),nullif(b.print_year,''),b.publication),
               b.callno,b.state,l.abbr
        FROM book b JOIN institution i ON i.cid=b.cid
        LEFT JOIN location l ON l.best_bid=b.bid AND l.wid=b.wid
        WHERE (b.isdummy=0 OR b.isdummy IS NULL) AND (i.status=1 OR i.status IS NULL)
        ORDER BY b.wid,b.bid""")
    for wid,bid,abbr,inst,form,rolls,volumes,date,callno,state,source in books:
        item = dict(bid=bid, place=abbr or inst, description=' '.join(filter(None, [
            form,rolls,volumes,date,callno])))
        if state in ('有力候補','候補'):
            item.update(rank=state, source=source)
            candidates[wid].append(item)
        else:
            shard = wid // 10000
            if bucket is not None and bucket != shard:
                save(folder, f'b{bucket}', group)
                group.clear()
            bucket = shard
            group[wid].append(item)
            related[wid] += 1
    if group:
        save(folder, f'b{bucket}', group)

    # Group by page so the reader needs one small request even on a densely printed page.
    rows = db.execute("""
        SELECT w.wid,w.title,w.reading,w.authors,w.aliases,w.ocr_volume,w.ocr_page,w.ocr_state,
               w.kshozai,w.extent,w.established,o.band,o.ordinal,o.heading
        FROM work w LEFT JOIN ocr o ON o.wid=w.wid AND o.priority=1
        ORDER BY CASE WHEN w.ocr_state IN ('複数候補','未検出','索引・叢書のみ') THEN 10
                      ELSE w.ocr_volume END,
                 CASE WHEN w.ocr_volume IS NULL OR w.ocr_state='索引・叢書のみ'
                      THEN w.wid ELSE w.ocr_page END,o.band,o.ordinal,w.wid""")
    verified, exact, chunk, search = {}, defaultdict(list), {}, []
    shard = None
    total = 0
    for wid,title,reading,authors,aliases,v,p,state,loc,extent,year,band,line,heading in rows:
        if state in ('複数候補','未検出','索引・叢書のみ'):
            v,p = None,None
        key = f'p{v}-{p//8}' if v else f'u{wid//10000}'
        if key != shard and chunk:
            save(folder, shard, chunk)
            chunk = {}
        shard = key
        work = dict(wid=wid,title=title,volume=v,page=p,reading=reading,author=authors,
                    location=loc,extent=extent,year=year,auto=state!='原本確認済項目あり',
                    matches=candidates.get(wid,[]),other=related.get(wid,0))
        if v:
            work.update(band=band,line=line,heading=heading)
        chunk[wid]=work
        for entry in by_wid.get(wid,[]):
            verified[entry]=work
        normalized = normalize(title)
        code = sum(map(ord,normalized[:2])) % 256
        exact[code].append([normalized,wid,key])
        search.append([wid,title,reading,authors,aliases,v,key])
        total += 1
        if len(search)==20000:
            save(folder, 'search'+str(total//20000-1),search)
            search=[]
    if chunk:
        save(folder, shard, chunk)
    if search:
        save(folder,'search'+str(total//20000),search)
    for code in range(256):
        save(folder,'t'+str(code),exact[code])
    save(folder,'verified',verified)
    for volume,pages in enumerate([749,733,887,807,907,873,976,863,1001],1):
        for n in range(pages//8+1):
            name=f'p{volume}-{n}'
            if not (folder/(name+'.json.gz')).exists():
                save(folder,name,{})
    matched=sum(map(len,candidates.values()))
    if matched!=db.execute('select count(*) from location where best_bid is not null').fetchone()[0]:
        raise ValueError("Missing matched BIDs")
    if total!=db.execute('select count(*) from work').fetchone()[0]:
        raise ValueError("Missing works")
    exported = sum(len(json.loads(gzip.decompress(path.read_bytes())))
                   for path in folder.glob('[pu]*.json.gz'))
    if exported != total:
        raise ValueError(f'Page index incomplete: {exported} / {total}')
    meta=dict(total=total,verified=len(verified),matches=matched,other=sum(related.values()),
              chunks=(total+19999)//20000)
    (folder/'index.json').write_text(json.dumps(meta))
    print(meta)


def main():
    if not SOURCE.is_file():
        print('No full catalog. Keeping the current site index.')
        return
    if (SITE/'index.json').exists() and (SITE/'index.json').stat().st_mtime_ns > max(
            p.stat().st_mtime_ns for p in (SOURCE,CHECKED,Path(__file__))):
        return
    SITE.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=SITE.parent) as tmp:
        folder=Path(tmp)
        db=sqlite3.connect(SOURCE.as_uri()+'?mode=ro',uri=True)
        db.execute('PRAGMA cache_size=-128000')
        try:
            generate(db,folder)
        finally:
            db.close()
        SITE.mkdir(exist_ok=True)
        for f in folder.glob('*.json.gz'):
            os.replace(f,SITE/f.name)
        os.replace(folder/'index.json',SITE/'index.json')


if __name__ == '__main__':
    main()
