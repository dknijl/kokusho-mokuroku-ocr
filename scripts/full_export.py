"""Audit coverage independently of match yield, then publish local, non-web outputs."""
import base64
import csv
import gzip
import itertools
import json
from pathlib import Path
import sqlite3

from full_snapshot import DEST, ROOT, read


def check(condition, message):
    if not condition:
        raise ValueError(message)


def audit(db):
    totals = next(read('totals'))
    totals.pop('current_database', None)
    totals['now'] = totals['now'][:10]
    def one(sql):
        return db.execute(sql).fetchone()[0]
    def distribution(table, key):
        return dict(db.execute(f'SELECT {key}, count(*) FROM {table} GROUP BY 1 ORDER BY 2 DESC'))
    check(one('PRAGMA quick_check') == 'ok','SQLite integrity')
    for name, table in [('works','work'), ('authors','contributor'), ('books','book')]:
        check(one(f'SELECT count(*) FROM {table}') == totals[name], table)
    check(one('SELECT count(*) FROM work WHERE n_books>0')==totals['linked'],'linked')
    check(one("SELECT count(*) FROM work WHERE trim(kshozai)<>''")==totals['with_location'],'kshozai')
    # Compare every key and every source location field in source order.
    for dbrow, row in itertools.zip_longest(db.execute('SELECT wid,kshozai FROM work ORDER BY wid'),read('works')):
        check(row is not None and dbrow==(row['wid'],row['kshozai']), 'missing or changed work')
    for table in ['contributor','book','location','ocr']:
        check(one(f'SELECT count(*) FROM {table} t LEFT JOIN work w USING(wid) WHERE w.wid IS NULL')==0,table)
    check(one('SELECT count(*) FROM book b LEFT JOIN institution i USING(cid) WHERE i.sid IS NULL OR b.sid<>i.sid')==0,'CID/SID')
    check(one('SELECT count(*) FROM comparison c LEFT JOIN book b USING(bid) LEFT JOIN location l ON l.wid=c.wid AND l.seq=c.seq WHERE b.wid IS NULL OR c.wid<>b.wid OR l.seq IS NULL')==0,'comparison')
    check(one('SELECT count(*) FROM location WHERE substr((SELECT kshozai FROM work w WHERE w.wid=location.wid),offset0+1,length(abbr))<>abbr')==0,'offset')
    check(one('SELECT count(*) FROM location')==one('SELECT sum(n_places) FROM work'),'location totals')
    check(one("SELECT count(*) FROM book WHERE state IN ('候補','有力候補')")==one('SELECT sum(n_compatible) FROM work')==one('SELECT count(distinct best_bid) FROM location')==one('SELECT count(best_bid) FROM location'),'uniqueness')
    check(one("""SELECT count(*) FROM matched m JOIN book b ON m.bid=b.bid
      WHERE m.decision IN ('候補','有力候補') AND
        (b.isdummy IS NOT 0 OR m.form_match!='一致' OR m.year_match='相違' OR m.extent_match='相違'
         OR m.title_match!='一致' OR coalesce(m.reason,'')!='')""")==0,'unsafe candidate')
    stats=dict(snapshot=totals, code=distribution('work','code'),
               work_state=distribution('work','source_state'),ocr=distribution('work','ocr_state'),
               location=distribution('location','state'), mapping=distribution('location','authority'),
               book=distribution('book','state'),comparison=distribution('comparison','decision'),
               author=distribution('book','author_match'),year=distribution('comparison','year_match'))
    for name, sql in {
        'with_author':'SELECT count(distinct wid) FROM contributor',
        'with_places':'SELECT count(*) FROM work WHERE n_places>0',
        'places':'SELECT count(*) FROM location',
        'resolved':'SELECT sum(n_resolved) FROM work',
        'located_unlinked':"SELECT count(*) FROM work WHERE trim(kshozai)<>'' AND n_books=0",
        'works_supported':'SELECT count(*) FROM work WHERE n_compatible>0',
        'books_supported':'SELECT sum(n_compatible) FROM work',
        'strong':'SELECT sum(n_strong) FROM work',
        'strong_dated':"SELECT count(*) FROM comparison WHERE decision='有力候補' AND year_match='一致'",
        'blank_with_bids':"SELECT count(*) FROM work WHERE source_state='所在空欄' AND n_books>0",
        'comparisons':'SELECT count(*) FROM comparison',
        'bids_compared':'SELECT count(distinct bid) FROM comparison',
        'works_compared':'SELECT count(distinct wid) FROM comparison',
        'sids':'SELECT count(distinct sid) FROM book',
        'cids':'SELECT count(distinct cid) FROM book',
        'checked_main':"SELECT count(*) FROM checked WHERE kind!='reference' AND wid IS NOT NULL",
        'ocr_top3_checked':"""SELECT count(*) FROM checked c WHERE c.kind!='reference' AND EXISTS
            (SELECT 1 FROM ocr o WHERE o.wid=c.wid AND o.volume=c.volume AND o.pdf_page=c.pdf_page)""",
        'ocr_top1_checked':"""SELECT count(*) FROM checked c WHERE c.kind!='reference' AND EXISTS
            (SELECT 1 FROM ocr o WHERE o.wid=c.wid AND o.priority=1 AND o.volume=c.volume AND o.pdf_page=c.pdf_page)"""
    }.items():
        stats[name]=one(sql)
    (DEST/'summary.json').write_text(json.dumps(stats,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps(stats,ensure_ascii=False,indent=2),flush=True)
    return stats


def csvfile(db,name,sql,header):
    query=db.execute(sql)
    with gzip.open(DEST/(name+'.csv.gz'),'wt',compresslevel=3,encoding='utf-8-sig',newline='') as f:
        writer=csv.writer(f)
        check(len(header.split())==len(query.description),name)
        writer.writerow(header.split())
        for row in query:
            writer.writerow(["'"+x if isinstance(x,str) and x.startswith(('=', '+', '-', '@')) else x for x in row])
    print(name,flush=True)


def pack(rows):
    raw=json.dumps(rows,ensure_ascii=False,separators=(',',':')).encode()
    return base64.b64encode(gzip.compress(raw,compresslevel=2,mtime=0)).decode()


def html(db,stats):
    shell=(ROOT/'scripts/full_report.html').read_text()
    pre,post=shell.replace('@STATS@',json.dumps(stats,ensure_ascii=False)).split('@ROWS@')
    cursor=db.execute("""SELECT wid,title,source_state,ocr_state,reading,authors,extent,category,
        established,kshozai,n_places,n_books,n_compatible,n_strong,ocr_volume,ocr_page,ocr_evidence,aliases
        FROM work ORDER BY wid""")
    links=iter(db.execute("""SELECT wid,bid,decision,abbr,institution,collection,form,rolls,volumes,
        coalesce(nullif(copy_year,''),nullif(print_year,''),publication),callno
        FROM matched WHERE decision IN ('有力候補','候補') ORDER BY wid,seq"""))
    link=next(links,None)
    with (DEST/'index.html').open('w',encoding='utf-8') as f:
        f.write(pre)
        block=0
        index=[]
        while True:
            batch=cursor.fetchmany(1024)
            if not batch:
                break
            values=[]
            for r in batch:
                index.append(r[:4])
                matches=[]
                while link and link[0]==r[0]:
                    matches.append(link[1:])
                    link=next(links,None)
                values.append([*r[4:],matches])
            f.write(f'<script type="application/octet-stream" id="d{block}">{pack(values)}</script>\n')
            block+=1
        check(link is None and len(index)==stats['snapshot']['works'],'report count')
        f.write(f'<script type="application/octet-stream" id="idx">{pack(index)}</script>\n')
        f.write(post)


if __name__=='__main__':
    connection=sqlite3.connect((DEST/'catalog.sqlite').as_uri()+'?mode=ro',uri=True)
    connection.execute('PRAGMA cache_size=-160000')
    stats=audit(connection)
    csvfile(connection,'works','SELECT * FROM work ORDER BY wid',
        'WID 区分 統一書名 読み 巻冊 分類 成立 国書所在原文 同名書番号 著者 別書名 写版所在数 対応略称数 BID数 候補数 うち有力 所在照合 原本照合 巻 PDFページ 根拠')
    csvfile(connection,'locations','''SELECT l.wid,w.title,l.seq,l.offset0,l.kind,l.edition,l.abbr,l.note,l.supplement,
        l.caution,l.authority,a.sids,a.cids,l.extent,l.year,l.state,l.best_bid,l.n_compared
        FROM location l JOIN work w USING(wid) JOIN authority a USING(abbr)''',
        'WID 統一書名 所在連番 原文位置 区分 版 所在略称 注記 補遺 注意 略称判定 SID候補 CID候補 比較巻冊 比較和暦 判定 候補BID 比較件数')
    csvfile(connection,'books','''SELECT b.wid,b.bid,w.title,b.title,b.top_title,b.sid,i.institution,b.cid,i.collection,
        i.abbr,b.callno,b.isdummy,b.form,b.rolls,b.volumes,b.year_from,b.year_to,b.publication,b.print_year,b.copy_year,
        b.authors,b.title_match,b.author_match,b.extent_match,b.state
        FROM book b JOIN institution i USING(cid) JOIN work w USING(wid) ORDER BY b.wid,b.bid''',
        'WID BID 統一書名 標目書名 代表書名 SID 機関 CID コレクション 略称 請求記号 isdummy 刊写 巻数 冊数 西暦始 西暦終 出版等 刊年 書写年 記載著者 書名比較 著者比較 著作巻冊比較 判定')
    csvfile(connection,'matches',"SELECT * FROM matched WHERE decision IN ('有力候補','候補') ORDER BY wid,seq",
        'WID 統一書名 読み 所在連番 区分 目録所在 版 注記 BID SID CID 機関 文庫 請求記号 刊写 巻数 冊数 刊年 書写年 出版等 著作著者 記載著者 所蔵判定 刊写判定 巻冊判定 年判定 書名判定 著者判定 判定 注意 URL')
    csvfile(connection,'authors','SELECT * FROM contributor ORDER BY wid,ordinal',
        'WID 著作著者関係ID AID 著者 別称 原記載 役割 伝 順序')
    html(connection,stats)
    connection.close()
