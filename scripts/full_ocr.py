"""Build a heading index once. Keep OCR hits separate from BID identifications."""
import itertools
import re
import sqlite3
import unicodedata
from collections import defaultdict

from full_places import key
from full_snapshot import STAGE, read


RANGES = ("あいうえお", "かきく", "けこさ", "し", "すせそたちつて",
          "となにぬねのはひ", "ふへほまみむめもやゆよ", "らりるれろわゐゑをん")
VOLUME = {char: i for i, chars in enumerate(RANGES, 1) for char in chars}
MARKS = re.compile(r'^[\s○〇◎●※＊*×△▲▽◇◆・☆★・＋\-―【】『』「」]+')


def volume(reading):
    return VOLUME.get(unicodedata.normalize("NFD", reading or " ")[:1], 0)


def zone(v, p):
    if v == 9:
        return '著者索引'
    if v == 8 and 501 <= p <= 845:
        return '補遺'
    if v == 8 and 267 <= p <= 498:
        return '叢書'
    if p < (25 if v == 1 else 5) or (v == 6 and p >= 861) or (v == 8 and p > 845):
        return 'その他'
    return '本文'


def index():
    names = {key(w["tshomeih"]) for w in read("works")}
    names.update(key(a["bshomeh"]) for a in read("aliases"))
    names.discard("")
    lengths = defaultdict(set)
    for name in names:
        lengths[name[:2]].add(len(name))
    sizes = {prefix: sorted(group, reverse=True) for prefix, group in lengths.items()}
    db = sqlite3.connect(STAGE / "ocr.sqlite")
    db.executescript("""PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF; PRAGMA cache_size=-131072;
       DROP TABLE IF EXISTS hit;
       CREATE TABLE hit(name TEXT, volume INT, page INT, band INT, line INT, zone TEXT, context TEXT);""")
    for page in read("pages"):
        v, p = page["volume"], page["pdf_page"]
        area = zone(v, p)
        if area == 'その他':
            continue
        chunk = []
        for band, group in itertools.groupby(page["lines"] or [], lambda x:x[0]):
            lines = list(group)
            normalized = [key(MARKS.sub('', x[2] or '')) for x in lines]
            for i, (_, line, raw) in enumerate(lines):
                if not normalized[i]:
                    continue
                raw_start = normalized[i]
                front = raw_start[:2]
                if len(front)==2 and front not in sizes and front[0] not in names:
                    continue
                text = ''.join(normalized[i:i+4])
                # Prefer the longest catalog heading, including those broken over columns.
                hit = next((text[:n] for n in sizes.get(text[:2], ()) if n <= len(text) and text[:n] in names), None)
                if not hit and text[0] in names and (len(raw_start)==1 or re.match(r'^.\s', raw)):
                    hit = text[0]
                if hit:
                    context = '｜'.join((x[2] or '') for x in lines[i:i+5])[:180]
                    chunk.append((hit,v,p,band,line,area,context))
        db.executemany("INSERT INTO hit VALUES (?,?,?,?,?,?,?)",chunk)
    db.execute('CREATE INDEX by_name ON hit(name)')
    db.commit()
    print('OCR rows:',db.execute('SELECT zone,count(*),count(distinct name) FROM hit GROUP BY zone').fetchall())
    db.close()


if __name__ == "__main__":
    index()
