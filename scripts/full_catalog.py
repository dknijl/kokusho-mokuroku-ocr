"""Reconcile all K/S/X works. Stream one WID at a time into a fresh SQLite database."""
import itertools
import json
import re
import sqlite3
import time
from collections import Counter, defaultdict
from functools import lru_cache

from full_ocr import MARKS, volume
from full_places import Places, key, parse
from full_snapshot import STAGE, DEST, ROOT, read
from holding_links import amounts, name_forms, normal, years

SCHEMA = """
CREATE TABLE work (
 wid INTEGER PRIMARY KEY, code TEXT, title TEXT, reading TEXT, extent TEXT, category TEXT,
 established TEXT, kshozai TEXT, homonym_no INTEGER, authors TEXT, aliases TEXT,
 n_places INTEGER, n_resolved INTEGER, n_books INTEGER, n_compatible INTEGER, n_strong INTEGER,
 source_state TEXT, ocr_state TEXT, ocr_volume INTEGER, ocr_page INTEGER, ocr_evidence TEXT);
CREATE TABLE contributor(wid INTEGER,waid INTEGER,aid INTEGER,name TEXT,alias TEXT,
 raw_name TEXT,role TEXT,attribution TEXT,ordinal INTEGER);
CREATE TABLE institution(cid INTEGER PRIMARY KEY,sid INTEGER,collection TEXT,abbr TEXT,
 other_collection TEXT,status INTEGER,institution TEXT,other_institution TEXT,new_cid INTEGER,new_sid TEXT);
CREATE TABLE book (bid INTEGER PRIMARY KEY,wid INTEGER,cid INTEGER,sid INTEGER,
 title TEXT,top_title TEXT,form TEXT,rolls TEXT,volumes TEXT,year_from TEXT,year_to TEXT,
 callno TEXT,isdummy INTEGER,fragment TEXT,provenance TEXT,parent_bid INTEGER,
 publication TEXT,print_year TEXT,copy_year TEXT,authors TEXT,titles TEXT,
 title_match TEXT,author_match TEXT,extent_match TEXT,state TEXT);
CREATE TABLE location (wid INTEGER,seq INTEGER,offset0 INTEGER,kind TEXT,edition TEXT,abbr TEXT,
 note TEXT,supplement INTEGER,caution TEXT,authority TEXT,extent TEXT,year TEXT,state TEXT,
 best_bid INTEGER,n_compared INTEGER);
CREATE TABLE authority(abbr TEXT PRIMARY KEY,mode TEXT,sids TEXT,cids TEXT,basis TEXT,mentions INTEGER);
CREATE TABLE comparison(wid INTEGER,seq INTEGER,bid INTEGER,place_match TEXT,form_match TEXT,
 extent_match TEXT,year_match TEXT,title_match TEXT,author_match TEXT,decision TEXT,reason TEXT);
CREATE TABLE ocr(wid INTEGER,heading TEXT,volume INTEGER,pdf_page INTEGER,band INTEGER,
 ordinal INTEGER,zone TEXT,context TEXT,evidence TEXT,hits INTEGER,priority INTEGER);
CREATE TABLE checked(entry_id INTEGER PRIMARY KEY,wid INTEGER,volume INTEGER,pdf_page INTEGER,
 title TEXT,kind TEXT,body TEXT,locations TEXT,matching_locations TEXT);
CREATE TABLE metadata (key TEXT PRIMARY KEY,value TEXT);
"""
INDEXES = """
CREATE INDEX work_title ON work(title);
CREATE INDEX work_reading ON work(reading);
CREATE INDEX work_state ON work(source_state);
CREATE UNIQUE INDEX contributor_waid ON contributor(waid);
CREATE INDEX contributor_wid ON contributor(wid);
CREATE INDEX contributor_aid ON contributor(aid);
CREATE INDEX book_wid ON book(wid);
CREATE INDEX book_sid ON book(sid,cid);
CREATE UNIQUE INDEX location_key ON location(wid,seq);
CREATE INDEX location_place ON location(abbr);
CREATE INDEX location_bid ON location(best_bid);
CREATE INDEX comparison_bid ON comparison(bid);
CREATE UNIQUE INDEX comparison_key ON comparison(wid,seq,bid);
CREATE INDEX comparison_status ON comparison(decision);
CREATE INDEX ocr_wid ON ocr(wid);
CREATE INDEX ocr_page ON ocr(volume,pdf_page);
CREATE INDEX checked_wid ON checked(wid);
CREATE VIEW matched AS SELECT c.wid,w.title,w.reading,l.seq,l.kind,l.abbr,l.edition,l.note,
 c.bid,i.sid,b.cid,i.institution,i.collection,b.callno,b.form,b.rolls,b.volumes,b.print_year,
 b.copy_year,b.publication,w.authors AS work_authors,b.authors AS book_authors,
 c.place_match,c.form_match,c.extent_match,c.year_match,c.title_match,c.author_match,
 c.decision,c.reason,'https://kokusho.nijl.ac.jp/biblio/'||b.bid||'/' AS bid_url
 FROM comparison c JOIN work w USING(wid) JOIN location l USING(wid,seq)
 JOIN book b ON b.bid=c.bid JOIN institution i ON i.cid=b.cid;
"""


def joined(values):
    return '・'.join(dict.fromkeys(str(v) for v in values if v and v != 'null'))


def stream(table):
    groups = itertools.groupby(read(table),lambda r:r['wid'])
    current = next(groups, None)
    def take(wid):
        nonlocal current
        if not current or current[0] > wid:
            return []
        if current[0] != wid:
            raise ValueError(f'{table}: unordered/missing WID {current[0]}')
        rows = list(current[1])
        current = next(groups,None)
        return rows
    return take


def write(db, table, rows):
    if rows:
        db.executemany(f"INSERT INTO {table} VALUES ({','.join('?' * len(rows[0]))})", rows)


def as_ids(ids):
    return ','.join(map(str,sorted(ids)))


@lru_cache(maxsize=100000)
def quantity(text):
    # Whole-work counts only. Do not use a range, a volume index, or a count inside a title.
    text = re.sub(r'（[^（）]*）','',text or '')
    return amounts(text) if re.fullmatch(r'[０-９0-9〇零一二三四五六七八九十百千巻冊軸帖編 ]+',text) else {}


def unit_result(expected,actual):
    common = expected.keys() & actual.keys()
    if not common:
        return '不明'
    if any(expected[k] != actual[k] for k in common):
        return '相違'
    return '一致' if len(common)==len(expected) else '部分'


def individual_counts(note):
    # e.g. （二巻一冊） overrides a general 一冊. Multiple descriptions may represent different copies.
    matches = re.findall(r'(?:[０-９0-9〇零一二三四五六七八九十百千]+[巻冊軸帖編])+',note)
    return amounts(matches[0]) if len(matches)==1 else {}


def location_year(h):
    if h.kind=='版':
        return years(h.edition.split('（')[0]) if '版' in h.edition else set()
    tokens = re.findall(r'[^（）、，]*?写',h.note)
    return set().union(*(years(s) for s in tokens if not re.search('版写|刊写|本写|蔵写|奥書|刊本',s)))


def prepare_book(b,work_names,people,extent,places):
    col = places.collections.get(b['cid'],{})
    b['sid'] = col.get('sid')
    b['active'] = col.get('status')==1 and bool(col.get('smeishoh'))
    b['size'] = {**quantity(b['kansu']),**quantity(b['satsusu'])}
    b['extent_match'] = unit_result(extent,b['size'])
    b['dates'] = set().union(*(years(s) for s in (b['publication'] or []) +
                               ((b['copied'] if b['kansha']=='写' else b['printed']) or [])))
    forms = [name_forms(author) for author in (b['authors'] or [])]
    if not any(forms) or not any(people):
        b['author_match']='不明'
    else:
        hit = sum(any(names & f for f in forms) for names in people)
        b['author_match'] = '一致' if hit==len(people) else '部分' if hit else '要確認'
    titles = {key(re.sub(r'\s+[０-９0-9]+巻$', '', t)) for t in
              [b['hshomeih'],b['top_shomeih'],*(b['titles'] or [])] if t}
    b['title_match']='一致' if work_names & titles else '要確認' if titles else '不明'


def compare(wid,seq,h,rule,b,expected,dates):
    mode,_,cids,_ = rule
    reason = []
    if mode=='旧蔵':
        if '乾々斎文庫' not in normal(b['denrai']):
            return None
        place = '旧蔵一致'
    elif mode in ('移管等要確認','同名要確認'):
        place = mode
        reason.append(mode)
    elif cids and b['cid'] in cids:
        place = '文庫一致' if mode=='文庫' else '略称一致'
    elif mode=='機関':
        place = '機関一致'
    else:
        place = '機関のみ'
        reason.append('文庫未確認')
    form = '一致' if {'写':'写','版':'刊'}[h.kind]==b['kansha'] else '相違' if b['kansha'] in ('写','刊') else '不明'
    size = unit_result(expected,b['size'])
    date = ('一致' if dates==b['dates'] else '相違') if (
        form=='一致' and len(dates)==len(b['dates'])==1) else '不明'
    if h.caution:
        reason.append(h.caution)
    if b['isdummy']!=0:
        reason.append('isdummy='+str(b['isdummy'] if b['isdummy'] is not None else 'NULL'))
    if not b['active']:
        reason.append('機関・文庫状態')
    if h.note.count('（') > 1 or re.search('欠|合冊|合[一二三四五六七八九〇]+冊|部本|抜書|抄本|二部|三部',h.note):
        reason.append('複数本・部分等')
    if b['zanketsu']:
        reason.append('残欠注記')
    if form!='一致':
        reason.append('刊写'+form)
    if size=='相違':
        reason.append('巻冊相違')
    if date=='相違':
        reason.append('年相違')
    if b['title_match']!='一致':
        reason.append('書名'+b['title_match'])
    if b['author_match']=='要確認':
        reason.append('著者要確認')
    if b['isdummy'] not in (0,None):
        decision='対象外'
    elif '相違' in (form,size,date):
        decision='条件相違'
    elif reason:
        decision='要確認'
    elif size=='一致' and (date=='一致' or (
            place in ('文庫一致','旧蔵一致') and b['author_match']=='一致')):
        decision='有力候補'
    elif size in ('一致','部分') or date=='一致' or b['author_match'] in ('一致','部分'):
        decision='候補'
    else:
        decision='要確認'
        reason.append('個別根拠不足')
    return [wid,seq,b['bid'],place,form,size,date,b['title_match'],b['author_match'],decision,joined(reason)]


RANK = ('有力候補','候補','要確認','条件相違','対象外')


def disambiguate(rows):
    active = [r for r in rows if r[9] in RANK[:3]]
    counts = Counter(r[1] for r in active)
    bids = Counter(r[2] for r in active)
    for r in active:
        flags = [r[10]]
        if counts[r[1]]>1:
            flags.append('複数BID')
        if bids[r[2]]>1:
            flags.append('複数所在')
        if len(flags)>1:
            r[9],r[10] = '要確認',joined(flags)


def match_locations(w,holdings,books,extent,resolve):
    by_sid = defaultdict(list)
    for b in books:
        by_sid[b['sid']].append(b)
    locations, comparisons = [], []
    for seq,h in enumerate(holdings,1):
        rule = resolve(h.location)
        expected = {**extent,**individual_counts(h.edition),**individual_counts(h.note)}
        dates = location_year(h)
        if h.caution=='構文要確認':
            state='構文要確認'
        elif not rule[1]:
            state='略称未対応'
        elif not books:
            state='同一WIDのBIDなし'
        else:
            state='機関候補なし'
            for sid in sorted(rule[1]):
                for b in by_sid[sid]:
                    row=compare(w['wid'],seq,h,rule,b,expected,dates)
                    if row:
                        comparisons.append(row)
        locations.append([w['wid'],seq,h.pos,h.kind,h.edition,h.location,h.note,int(h.extra),
                          h.caution,rule[0],joined(str(n)+u for u,n in expected.items()),
                          joined(sorted(dates)),state,None,0])
    disambiguate(comparisons)
    by_bid=defaultdict(list)
    for r in sorted(comparisons,key=lambda r:RANK.index(r[9])):
        loc=locations[r[1]-1]
        if loc[-1]==0:
            loc[-3]=r[9]
            if r[9] in RANK[:2]:
                loc[-2]=r[2]
        loc[-1]+=1
        by_bid[r[2]].append(r[9])
    for b in books:
        b['state']=by_bid[b['bid']][0] if by_bid[b['bid']] else '所在候補なし' if holdings else '写版所在なし'
    return locations,comparisons


def book_row(b):
    return (b['bid'],b['wid'],b['cid'],b['sid'],b['hshomeih'],b['top_shomeih'],b['kansha'],
            b['kansu'],b['satsusu'],b['fromyear'],b['toyear'],b['callno'],b['isdummy'],
            b['zanketsu'],b['denrai'],b['parent_bid'],*(joined(b[k] or []) for k in
            ('publication','printed','copied','authors','titles')),b['title_match'],
            b['author_match'],b['extent_match'],b['state'])


def checked_rows():
    links=json.loads((ROOT/'data/work-links.json').read_text())
    for e in read('checked'):
        link=links.get(str(e['id']))
        e['wid']=link['wid'] if link and link['title']==e['heading_raw'] else None
        yield e


class OCR:
    def __init__(self):
        self.db=sqlite3.connect((STAGE/'ocr.sqlite').as_uri()+'?mode=ro',uri=True)
        self.db.execute('PRAGMA cache_size=-131072')
        self.freq=Counter(key(w['tshomeih']) for w in read('works'))

    @lru_cache(maxsize=2048)
    def hits(self, name):
        return list(self.db.execute('SELECT * FROM hit WHERE name=?', (name,)))

    @lru_cache(maxsize=120000)
    def window(self,context,name):
        lines=context.split('｜')
        text=key(MARKS.sub('', lines[0]))
        for line in lines[1:4]:
            more=key(MARKS.sub('',line))
            if len(text)>=len(name) and (line.startswith(('○','◎','×','●')) or
                    any(more[:n] in self.freq for n in range(3,min(len(more),14)+1))):
                break
            text+=more
        return text[len(name):]

    def lookup(self,w,names,people,holdings,checked):
        vol=volume(w['tshomeiy'])
        main=key(w['tshomeih'])
        tags={key(h.location) for h in holdings if len(h.location)>=2 and not h.caution}
        authors={a for group in people for a in group if len(a)>=2}
        size=key(w['kansatsu'])
        hits=[]
        for name in sorted(names):
            for heading,v,p,band,line,area,context in self.hits(name):
                if area=='本文' and v!=vol:
                    continue
                if area in ('著者索引','叢書') and len(name)<3:
                    continue
                # Only a short window; this is corroboration, never proof of copy identity.
                before,_,_=context.partition('｜')
                head=key(MARKS.sub('',before))
                after=self.window(context,name)
                if after.startswith(('→','↓','⇒','⇩')):
                    continue
                places=sorted({s for s in tags if s in after},key=lambda s:(-len(s),s))
                places=[s for s in places if not any(s!=other and s in other for other in places)]
                author=next((a for a in sorted(authors) if a in after),'')
                quantity_hit=bool(size and len(size)>=2 and size in after)
                short=len(name)<=2
                same=heading==main
                evidence=[]
                if places:
                    evidence.append("所在="+joined(places[:3]))
                if author:
                    evidence.append("著者="+author)
                if quantity_hit:
                    evidence.append("巻冊="+size)
                if short and not evidence:
                    continue
                # Common, duplicated, and alternate titles need additional discriminators.
                score=(bool(places)*3 + bool(author)*3 + quantity_hit + (head==name) + same)
                supported=(area in ('本文','補遺') and same and bool(places) and
                           (bool(author) or quantity_hit or (len(name)>=5 and self.freq[main]==1 and (len(places[0])>=3 or len(places)>=2)))
                           and (not short or bool(author))
                           and (self.freq[main]==1 or bool(author) or (quantity_hit and len(places[0])>2)))
                hits.append(((supported,area in ('本文','補遺'),same,score,area=='本文'),
                             [w['wid'],heading,v,p,band,line,area,context,joined(evidence)]))
        hits.sort(key=lambda hit:hit[0],reverse=True)
        if checked:
            status='原本確認済項目あり'
            v,p=checked[0]['volume'],checked[0]['pdf_page']
            note='項目ID='+joined(e['id'] for e in checked)
        elif hits:
            best,data=hits[0]
            tied=len(hits)>1 and best==hits[1][0]
            status=('所在等一致候補' if best[0] and not tied else '複数候補' if tied
                    else '見出し候補' if best[1] else '索引・叢書のみ')
            v,p,note=data[2],data[3],data[-1]
            if tied:
                v,p,note=None,None,'同順位が複数'
        else:
            status,v,p,note='未検出',None,None,''
        return (status,v,p,note),[r+[len(hits),i] for i,(_,r) in enumerate(hits[:3],1)]


def build(path):
    started=time.monotonic()
    totals=next(read("totals"))
    places=Places()
    resolve=lru_cache(maxsize=None)(places.resolve)
    counts=Counter()
    ocr=OCR()
    checked=defaultdict(list)
    for e in checked_rows():
        checked[e['wid']].append(e)
    books=stream('books')
    authors=stream('authors')
    aliases=stream('aliases')
    db=sqlite3.connect(path)
    db.executescript('PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF; PRAGMA cache_size=-196608;'+SCHEMA)
    write(db,'metadata',list(totals.items()))
    write(db,'institution',[tuple(c.values()) for c in places.collections.values()])
    batch=defaultdict(list)
    def flush():
        for table,rows in batch.items():
            write(db,table,rows)
        batch.clear()
        db.commit()
    for num,w in enumerate(read('works'),1):
        wid=w['wid']
        location_text=w['kshozai'] or ''
        holdings=list(parse(location_text))
        counts.update(h.location for h in holdings)
        extent=quantity(w['kansatsu'])
        auth=authors(wid)
        batch['contributor'].extend(tuple(a.values()) for a in auth)
        people=[set().union(*(name_forms(a[k]) for k in ('tchoshah','beshoh','raw'))) for a in auth]
        name_list=joined(a['beshoh'] or a['raw'] or a['tchoshah'] for a in auth)
        other=[a['bshomeh'] for a in aliases(wid)]
        names={key(s) for s in [w['tshomeih'],*other]}-{''}
        copies=books(wid)
        for b in copies:
            prepare_book(b,names,people,extent,places)
        locs,comparisons=match_locations(w,holdings,copies,extent,resolve)
        batch['location'].extend(locs)
        batch['comparison'].extend(comparisons)
        batch['book'].extend(book_row(b) for b in copies)
        anchors=checked.get(wid,[])
        if anchors:
            original={key(h.location) for h in holdings}
            for e in anchors:
                agreement=joined(s for s in e['locations'] if s and key(s.split('（')[0]) in original)
                batch['checked'].append((e['id'],wid,e['volume'],e['pdf_page'],e['heading_raw'],
                                         e['kind'],e['raw_entry_text'],joined(e['locations']),agreement))
        top,details=ocr.lookup(w,names,people,holdings,[e for e in anchors if e['kind']!='reference'])
        batch['ocr'].extend(details)
        n_strong=sum(r[9]=='有力候補' for r in comparisons)
        n_compatible=sum(r[9] in RANK[:2] for r in comparisons)
        n_resolved=sum(r[9] in ('機関','文庫','略称') and not r[8] for r in locs)
        state=('所在空欄' if not location_text.strip() else
               '写版記載なし' if '【写】' not in location_text and '【版】' not in location_text else
               '所在分解保留' if not locs else 'BIDなし' if not copies else
               '有力候補あり' if n_strong else '候補あり' if n_compatible else
               '要確認・相違等' if comparisons else '対応先未検出')
        batch['work'].append((*w.values(),name_list,joined(other),len(locs),n_resolved,
                              len(copies),n_compatible,n_strong,state,*top))
        if num%2000==0:
            flush()
        if num%50000==0:
            print(f"{num:,} WID / {time.monotonic()-started:.1f}s",flush=True)
    for e in checked[None]:
        batch['checked'].append((e['id'],None,e['volume'],e['pdf_page'],e['heading_raw'],
                                 e['kind'],e['raw_entry_text'],joined(e['locations']),''))
    for raw,n in counts.items():
        mode,sids,cids,why=resolve(raw)
        batch['authority'].append((raw,mode,as_ids(sids),as_ids(cids),why,n))
    flush()
    ocr.db.close()
    print('Creating indexes',flush=True)
    db.executescript(INDEXES)
    db.executescript("""
       UPDATE work SET ocr_state='複数候補',ocr_volume=NULL,ocr_page=NULL,ocr_evidence='同じOCR位置に複数WID'
       WHERE ocr_state='所在等一致候補' AND wid IN (
         SELECT wid FROM (
           SELECT o.wid, count(*) OVER (PARTITION BY o.volume,o.pdf_page,o.band,o.ordinal) AS n
           FROM ocr o JOIN work w ON w.wid=o.wid
           WHERE o.priority=1 AND w.ocr_state='所在等一致候補'
         ) WHERE n>1
       );
    """)
    db.close()
    print(f"Built in {time.monotonic()-started:.1f}s",flush=True)


if __name__=='__main__':
    import tempfile
    DEST.mkdir(exist_ok=True,parents=True)
    with tempfile.TemporaryDirectory(dir=DEST) as tmp:
        path=ROOT / tmp / 'catalog.sqlite'
        build(path)
        path.replace(DEST/'catalog.sqlite')
