"""Parse the transcription in work_t.kshozai. Keep offsets in the unmodified source."""
import csv
import re
from collections import defaultdict
from typing import NamedTuple

from full_snapshot import ROOT, read
from holding_links import normal, read_places


class Holding(NamedTuple):
    pos: int
    kind: str
    edition: str
    location: str
    note: str
    extra: bool
    caution: str


SECTION = re.compile(r'【([写版複])】')
EDITION = re.compile(r'＜([^＜＞]*)＞')
BREAKS = re.compile(r'[（），＃＆]')
SPECIAL = re.compile(r'［能[^］]*一括項目[^］]*］|《旧書名の国書所在》')
QUALIFIER = re.compile(r'^(?:［[^］]*］|\[[^\]]*\]|（[^（）]+）|〔[^〕]+〕|\s)+')
BAD = re.compile(r'[＜＞【】＃＆「」［］・○⇒→、／，〜]|の内$|の付$|^なお|^旧蔵|^不明$')


def blocks(segment):
    start = depth = 0
    for match in BREAKS.finditer(segment):
        char = match[0]
        if char == '（':
            depth += 1
        elif char == '）':
            depth = max(0, depth - 1)
        elif not depth:
            yield start, segment[start:match.start()]
            if char in '＃＆':
                return
            start = match.end()
    yield start, segment[start:]


def parse(text):
    if not text:
        return
    sections = list(SECTION.finditer(text))
    warning = ''
    for i, section in enumerate(sections):
        if section[1] == '複':
            continue
        if SPECIAL.search(text, 0, section.start()):
            warning = '一括・旧書名'
        stop = sections[i+1].start() if i+1 < len(sections) else len(text)
        end_marker = SPECIAL.search(text, section.end(), stop)
        if end_marker:
            stop = end_marker.start()
        start = section.end()
        edition = ''
        for marker in [*EDITION.finditer(text, start, stop), None]:
            end = marker.start() if marker else stop
            extra = False
            for offset, fragment in blocks(text[start:end]):
                if '［補遺］' in fragment:
                    extra = True
                raw = QUALIFIER.sub('', fragment).strip()
                if not raw:
                    continue
                place, paren, note = raw.partition('（')
                place = place.strip()
                alert = warning
                if (not place or BAD.search(place) or len(place)>28
                        or raw.count('（') != raw.count('）') or (paren and not raw.endswith('）'))):
                    alert = '構文要確認'
                yield Holding(start+offset+fragment.index(raw), section[1], edition, place,
                              paren+note, extra, alert)
            if marker:
                start, edition = marker.end(), marker[1]


def key(text):
    return normal(text).replace('繩','縄').replace('頴','潁').replace('衞','衛').replace('ヶ','ケ')


class Places:
    def __init__(self):
        self.collections = {r['cid']: r for r in read('places')}
        self.rules = {key(name):r for name,r in read_places().items()}
        with (ROOT/'scripts/full_places.tsv').open(encoding='utf8') as f:
            self.rules.update({key(r["略称"]):r for r in csv.DictReader(f,delimiter="\t")})
        self.exact = defaultdict(set)
        self.inst = defaultdict(set)
        for cid, c in self.collections.items():
            if c['status'] != 1 or not c['sid']:
                continue
            if c['cryakushoh']:
                self.exact[key(c['cryakushoh'])].add(cid)
            if c['smeishoh']:
                self.inst[key(c['smeishoh'])].add(c['sid'])

    def resolve(self, loc):
        k = key(loc)
        rule = self.rules.get(k)
        if rule:
            ids = rule['CID限定']
            sids = set(map(int,rule['SID'].split(',')))
            cids = set(map(int,ids.split(','))) if ids not in ('','-') else set()
            mode = '機関' if not ids else '文庫' if cids else '部門不明'
            if rule['根拠'].startswith('要確認'):
                mode = '移管等要確認'
            if loc == '乾々':
                mode = '旧蔵'
            return mode,sids,cids,rule['根拠']
        hits = self.exact.get(k)
        if hits:
            sids = {self.collections[cid]['sid'] for cid in hits}
            if len(sids)==1:
                return '略称',sids,hits,'国書DB略称一致'
            return '同名要確認',sids,hits,'複数機関の同名略称'
        if len(self.inst.get(k,())) == 1:
            return '機関',self.inst[k],set(),'機関正式名一致'
        return '未対応',set(),set(),''


if __name__ == '__main__':
    from collections import Counter
    aliases = Counter()
    for w in read('works'):
        aliases.update(h.location for h in parse(w['kshozai']) if h.caution != '構文要確認')
    resolver = Places()
    print('all places',len(aliases),sum(aliases.values()))
    print('unresolved', ' '.join(f'{s}:{n}' for s,n in aliases.most_common()
                                if not resolver.resolve(s)[1] and n>=650))
