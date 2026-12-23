"""Compare printed catalog holdings with NIJL copies within a previously matched work."""
import csv
import json
import re
import unicodedata
from collections import Counter, defaultdict

from connections import catalog_db, work_db
from holding_report import write_report
from work_links import ROOT, OUTPUT, query

ENTRIES = """
SELECT e.id, e.heading_raw AS title, e.raw_entry_text AS body, e.kind,
       p.volume, p.pdf_page, p.printed_page_label AS label,
       ARRAY(SELECT name_raw FROM kokusho.entry_contributor WHERE entry_id=e.id ORDER BY ordinal) AS authors,
       ARRAY(SELECT raw_extent FROM kokusho.extent WHERE entry_id=e.id ORDER BY ordinal,id) AS extent,
       ARRAY(SELECT date_raw FROM kokusho.entry_event WHERE entry_id=e.id AND event_kind='first_print') AS first_print,
       ARRAY(SELECT json_build_object('id', h.id, 'loc',h.location_raw,'sub',h.subcollection_raw,
               'note',h.item_note_raw,'inst',i.full_name_raw,'kind',m.kind,'desc',m.raw_description,
               'edition',m.edition_raw,'date',m.date_raw,'copied',m.copying_date_raw)
             FROM kokusho.holding h LEFT JOIN kokusho.manifestation m ON m.id=h.manifestation_id
             LEFT JOIN kokusho.institution i ON i.id=h.institution_id
             WHERE h.entry_id=e.id ORDER BY h.id) AS holdings
FROM kokusho.image_checked_active_entries e JOIN kokusho.source_page p ON p.id=e.first_page_id
ORDER BY e.id
"""

AUTHORS = """
SELECT w.wid, w.tshomeih AS title, w.kansatsu AS extent, w.seiritsu,
       ARRAY(SELECT bshomeh FROM public.bshomei_t WHERE wid=w.wid ORDER BY bshomeino) AS aliases,
       ARRAY(SELECT json_build_object('aid',wa.aid,'name',a.tchoshah,'alias',al.beshoh,
                                      'raw',wa.chosah)
             FROM public.work_auth_t wa LEFT JOIN public.auth_t a USING(aid)
             LEFT JOIN public.alias_t al USING(aid,beshono)
             WHERE wa.wid=w.wid ORDER BY wa.wano) AS authors
FROM public.work_t w WHERE w.status=1 AND w.wid=ANY(:'ids'::int[])
"""

COPIES = """
WITH selected AS MATERIALIZED (
    SELECT * FROM public.biblio_t WHERE status=1 AND wid=ANY(:'ids'::int[])
), dates AS (
    SELECT p.bid, array_agg(p.pubdate ORDER BY p.num) AS pubdates
    FROM public.bpublish_t p JOIN selected USING(bid)
    WHERE p.pubdate IS NOT NULL GROUP BY p.bid
)
SELECT b.wid,b.bid,b.isdummy,b.kansha,b.kansu,b.satsusu,b.fromyear,b.toyear,
       b.hshomeih,b.top_shomeih,b.callno,b.zanketsu,b.bchuki,b.denrai,
       substring(b.bbiko FROM 'Ｋ書誌ＩＤ：([０-９0-9]+)') AS related_bid,b.cid,c.sid,c.status AS cstatus,
       c.cmeishoh AS collection, c.cryakushoh AS abbr,
       s.smeishoh AS institution,
       ARRAY(SELECT shoshanen FROM public.shosha_t WHERE bid=b.bid AND shoshanen IS NOT NULL ORDER BY num) AS copied,
       ARRAY(SELECT kannen FROM public.shuppan_t WHERE bid=b.bid AND kannen IS NOT NULL ORDER BY num) AS published,
       coalesce(d.pubdates,'{}') AS pubdates,
       ARRAY(SELECT kchoshah FROM public.kchosha_t WHERE bid=b.bid AND kchoshah IS NOT NULL ORDER BY num) AS authors,
       ARRAY(SELECT kshomeih FROM public.kshomei_t WHERE bid=b.bid AND kshomeih IS NOT NULL ORDER BY num) AS titles
FROM selected b LEFT JOIN dates d ON d.bid=b.bid
LEFT JOIN public.collect_t c ON c.cid=b.cid
LEFT JOIN public.shozo_t s ON s.sid=c.sid
ORDER BY b.wid,b.bid
"""


def load_data():
    source = catalog_db()
    target = work_db()
    links = json.loads(OUTPUT.read_text(encoding="utf-8"))
    entries = query(source, ENTRIES)
    for entry in entries:
        link = links.get(str(entry["id"]))
        entry["wid"] = link["wid"] if link and link["title"] == entry["title"] else None
    ids = "{" + ",".join(map(str, sorted({e["wid"] for e in entries if e["wid"]}))) + "}"
    works = query(target, AUTHORS, ids=ids)
    copies = query(target, COPIES, ids=ids)
    return entries, works, copies


def read_places():
    with (ROOT / "scripts/holding_places.tsv").open(encoding="utf8") as f:
        return {r["略称"]: r for r in csv.DictReader(f, delimiter="\t")}


def location(h):
    return h["loc"].split("（")[0].strip() + (h["sub"] or "")


def institution(place, b, places):
    rule = places.get(place)
    if not rule or str(b["sid"]) not in rule["SID"].split(","):
        return ""
    if place == "乾々":
        return "旧蔵一致" if "乾々斎文庫" in normal(b["denrai"]) else ""
    if rule["根拠"].startswith("要確認"):
        return "移管等要確認"
    if not rule["CID限定"]:
        return "機関一致"
    if str(b["cid"]) in rule["CID限定"].split(","):
        return "文庫一致"
    return "機関のみ・文庫等未確認"


VARIANTS = str.maketrans("廣國學藝獻峯圖會實德萬舊臺櫻傳錄總寶續發為樂圓釋經藥殘脣筝冰數辨齋晉爲涉聲藥醫藏壽寫譯讀嚴",
                         "広国学芸献峰図会実徳万旧台桜伝録総宝続発為楽円釈経薬残唇箏氷数弁斎晋為渉声薬医蔵寿写訳読厳")


def normal(text):
    return re.sub(r"[\s/・]", "", unicodedata.normalize("NFKC", text or "")).translate(VARIANTS)


def name_forms(name):
    text = normal(name).strip("[]").removesuffix("等")
    if not text or text.lower() == "null":
        return set()
    base = re.sub(r"\([^)]*\)", "", text)
    names = {re.sub(r"^(初|[一二三四五六七八九十]+)世(.+)$", r"\2\1世", base).replace("初世", "一世")}
    names.update(re.findall(r"\(([^()]+)\)", text))
    # Retain surname + given name for names with an intervening style/courtesy name.
    parts = (name or "").split("／")
    if len(parts) >= 3 and not parts[2].endswith("世") and all("（" not in s for s in parts[:3]):
        names.add(normal(parts[0] + parts[2]))
    return {s for s in names if len(s) >= 2}


def author_sets(work):
    return [set().union(*(name_forms(a[k]) for k in ("name", "alias", "raw")))
            for a in work["authors"]]


def author_result(source, target):
    if not source:
        return "目録記載なし"
    if not any(target):
        return "DB記載なし"
    n = sum(any(name_forms(s) & names for names in target) for s in source)
    return "一致" if n == len(source) else "一部一致" if n else "表記要確認"


def copy_author(source, work, b):
    # Expand an author only through the authority record tied to the extracted name.
    if not source:
        return "目録記載なし"
    names = set().union(*(name_forms(a) for a in b["authors"]))
    if not names:
        return "DB記載なし"
    n = 0
    for author in source:
        forms = name_forms(author)
        if forms & names or any(forms & group and names & group for group in author_sets(work)):
            n += 1
    return "一致" if n == len(source) else "一部一致" if n else "表記要確認"


NUM = r"[0-9〇零一二三四五六七八九十百千元]+"
DIGITS = str.maketrans("〇零一二三四五六七八九元", "001234567891")


def number(value):
    digits = value.translate(DIGITS)
    total, part = 0, ""
    for ch in digits:
        if ch.isdigit():
            part += ch
        else:
            total += int(part or 1) * {"十": 10, "百": 100, "千": 1000}[ch]
            part = ""
    return total + int(part or 0)


def amounts(text):
    # Do not turn a volume index or a series number into a physical count.
    found = {}
    for raw, unit in re.findall(f"({NUM})([巻冊軸帖編])", normal(text)):
        if unit not in found:
            found[unit] = number(raw)
        else:
            found[unit] = None
    return {k: v for k, v in found.items() if v is not None}


def compare_extent(source, b):
    target = {}
    for raw in (b["kansu"], b["satsusu"]):
        if raw and re.fullmatch(f"(?:{NUM}[巻冊軸帖編])+", normal(raw)):
            target.update(amounts(raw))
    shared = sorted(source.keys() & target.keys())
    if any(source[u] != target[u] for u in shared):
        return "相違"
    if not shared:
        return "比較不可"
    return "一致" if len(shared) == len(source) else "一部一致"


# Compare exact era years only. A preface date, a period or a range is not a printing date.
ERA = ("永正|大永|天文|弘治|永禄|元亀|天正|文禄|慶長|元和|寛永|正保|慶安|承応|明暦|万治|"
       "寛文|延宝|天和|貞享|元禄|宝永|正徳|享保|元文|寛保|延享|寛延|宝暦|明和|安永|天明|"
       "寛政|享和|文化|文政|天保|弘化|嘉永|安政|万延|文久|元治|慶応|明治|大正|昭和")
YEAR = re.compile(f"({ERA})({NUM})")


def years(text):
    result = set()
    text = normal(text)
    if re.search(r"[〜~ー―–—‐-]", text):
        return result
    for m in YEAR.finditer(text):
        after = text[m.end():].removeprefix("年")
        if not re.match(r"(?:頃|代|間|以前|以後|序|跋|刊記なし|[?？])", after):
            result.add(m[1] + str(number(m[2])))
    return result


def source_details(e, h):
    place = location(h)
    # Some extracted holdings keep the note inside the location or only in the source line.
    desc = h["desc"] or ""
    text = desc if place in desc else e["body"]
    if "所蔵は詳細原文" in desc:
        text = e["body"]
    notes = re.findall(re.escape(place) + r"（([^（）]+)）", text)
    if not notes and text != e["body"] and e["body"].count(place) == 1:
        notes = re.findall(re.escape(place) + r"（([^（）]+)）", e["body"])
    note = h["note"] or (notes[0] if len(notes) == 1 else "")
    if note in {"活", "版", "複", "写"}:
        note = ""
    extent = amounts("".join(e["extent"]))
    individual = amounts(note)
    extent.update(individual)
    date, date_type = "", ""
    if h["kind"] == "manuscript":
        date = h["copied"] or next((s for s in note.split("、") if "写" in s and YEAR.search(s)), "")
        if date:
            date_type = "書写"
    elif h["kind"] == "printed":
        date = h["edition"] or h["date"] or ""
        if not date:
            unannotated = re.sub(r"（[^（）]*）", "", text)
            groups = re.findall(r"([^、]+?版)[―—ー－]([^、]+)", unannotated)
            matches = [d for d, locs in groups if place in [s.split("（")[0] for s in locs.split("・")]]
            if len(matches) == 1:
                date = matches[0]
        if date:
            date_type = "版"
        elif "刊年不明" not in text:
            first = re.search(r"（成）([^（、 *＊]+刊)", e["body"])
            date = next(iter(e["first_print"]), "") or (first[1] if first else "")
            if date:
                date_type = "初刊参考"
    if (e["id"], e["title"], date, e["volume"], e["pdf_page"]) == (596, "辨太宰氏辨道書", "元文一刊", 7, 230):
        date = "元文二刊"  # 第7巻 PDF 230、原本を再確認。抽出本文は保存する。
    return note, extent, individual, date_type, date


def compare_year(date, b):
    raw = (b["copied"] if b["kansha"] == "写" else b["published"]) + b["pubdates"]
    candidates = set().union(*(years(s) for s in raw))
    wanted = years(date)
    if len(wanted) != 1 or len(candidates) != 1:
        return "比較不可"
    return "一致" if wanted == candidates else "相違"


def join(items):
    return "・".join(dict.fromkeys(str(s) for s in items if s and s != "null"))


def compare(e, work, h, b, strength, details):
    note, extent, individual, date_type, date = details
    form = {"printed": "刊", "manuscript": "写"}.get(h["kind"], "不明")
    form_match = ("比較不可" if form == "不明" or b["kansha"] not in ("写", "刊")
                  else "一致" if form == b["kansha"] else "相違")
    size = compare_extent(extent, b)
    year = compare_year(date, b) if form_match == "一致" else "比較不可"
    author = copy_author(e["authors"], work, b)
    names = {normal(s) for s in (e["title"], work["title"], *work["aliases"]) if s}
    titles = {normal(s) for s in (b["hshomeih"], b["top_shomeih"], *b["titles"]) if s}
    for s in (b["hshomeih"], b["top_shomeih"]):
        if s:
            titles.add(normal(re.sub(r"\s+[０-９0-9]+巻$", "", s)))
    for prefix in re.findall(r"（角）([^（ ]+)", e["body"]):
        names.add(normal(prefix + e["title"]))
    title = "一致" if names & titles else "表記要確認" if titles else "比較不可"
    flags = []
    if b["isdummy"] != 0:
        flags.append("isdummy=" + str(b["isdummy"] if b["isdummy"] is not None else "NULL"))
    if b["cstatus"] != 1:
        flags.append("コレクション状態要確認")
    if b["zanketsu"]:
        flags.append("残欠等の注記あり")
    if strength not in ("機関一致", "文庫一致", "旧蔵一致"):
        flags.append(strength)
    if not b["institution"]:
        flags.append("所蔵機関名未登録")
    if form_match != "一致":
        flags.append("刊写" + form_match)
    if size == "相違":
        flags.append("巻冊数相違")
    if year == "相違":
        flags.append("初刊年と相違" if date_type == "初刊参考" else date_type + "年相違")
    if author == "表記要確認":
        flags.append("記載著者要確認")
    if author_result(e["authors"], author_sets(work)) == "表記要確認":
        flags.append("著作著者要確認")
    if title != "一致":
        flags.append("書名要確認")
    return {
        "BID": b["bid"], "判定": "", "留意点": join(flags), "所蔵判定": strength,
        "書名判定": title, "刊写判定": form_match, "巻冊判定": size,
        "年判定": year, "記載著者判定": author, "所蔵注記": note,
        "所蔵個別の数量": join(f"{n}{u}" for u,n in individual.items()),
        "目録年種別": date_type, "目録年": date,
        "SID": b["sid"], "所蔵機関": b["institution"], "CID": b["cid"],
        "コレクション": b["collection"], "略称": b["abbr"], "請求記号": b["callno"],
        "標目書名": b["hshomeih"] or b["top_shomeih"], "記載書名": join(b["titles"]),
        "刊写": b["kansha"], "巻数": b["kansu"], "冊数": b["satsusu"],
        "書写年": join(b["copied"] + (b["pubdates"] if b["kansha"] == "写" else [])),
        "刊年": join(b["published"] + (b["pubdates"] if b["kansha"] == "刊" else [])),
        "西暦開始": b["fromyear"], "西暦終了": b["toyear"],
        "記載著者": join(b["authors"]), "残欠": b["zanketsu"],
        "書誌注記": b["bchuki"], "伝来": b["denrai"], "関連BID": normal(b["related_bid"]), "isdummy": b["isdummy"], "文庫status": b["cstatus"],
        "書誌URL": f"https://kokusho.nijl.ac.jp/biblio/{b['bid']}/",
    }


def grade(row):
    if row["isdummy"] not in (0, None) or row["文庫status"] == 0:
        return "対象外"
    if "相違" in (row["刊写判定"], row["巻冊判定"]) or (
        row["年判定"] == "相違" and row["目録年種別"] in ("書写", "版")
    ):
        return "条件相違"
    if row["留意点"] or row["著者判定"] == "表記要確認":
        return "要確認"
    # A work's author or first edition is not evidence for a particular copy on its own.
    dated = row["年判定"] == "一致" and row["目録年種別"] in ("書写", "版")
    specific = row["所蔵判定"] in ("文庫一致", "旧蔵一致")
    named = row["記載著者判定"] == "一致"
    if row["巻冊判定"] == "一致" and (dated or (specific and (named or row["所蔵個別の数量"]))):
        return "有力候補"
    if row["巻冊判定"] != "比較不可" or named or dated:
        return "候補"
    return "要確認"


ORDER = ("有力候補", "候補", "要確認", "条件相違", "対象外")


def classify(rows):
    per_holding = Counter()
    per_bid = Counter()
    for row in rows:
        row["判定"] = grade(row)
        if row["判定"] in ("有力候補", "候補", "要確認"):
            per_holding[row["所蔵ID"]] += 1
            per_bid[row["BID"]] += 1
    for row in rows:
        if row["判定"] in ("有力候補", "候補", "要確認"):
            notes = [row["留意点"]]
            if per_holding[row["所蔵ID"]] > 1:
                notes.append("複数BID")
            if per_bid[row["BID"]] > 1:
                notes.append("複数の所蔵記載に該当")
            if len(notes) > 1:
                row["留意点"] = join(notes)
                row["判定"] = "要確認"


def work_row(e, work, copies):
    people = work["authors"] if work else []
    return {
        "項目ID": e["id"], "巻": e["volume"], "PDFページ": e["pdf_page"], "本誌頁": e["label"],
        "目録見出し": e["title"], "区分": {"main":"本項", "aggregate":"一括", "reference":"参照"}[e["kind"]],
        "WID": e["wid"], "統一書名": work["title"] if work else "",
        "目録著者": join(e["authors"]), "著者ID": join(a["aid"] for a in people),
        "著作著者": join(a["name"] for a in people), "別称等": join(a["alias"] or a["raw"] for a in people),
        "著者判定": author_result(e["authors"], author_sets(work)) if work else "WID未特定",
        "目録巻冊": "".join(e["extent"]), "著作巻冊": work["extent"] if work else "",
        "著作成立": work["seiritsu"] if work else "", "所蔵記載数": len(e["holdings"]),
        "同一WIDのBID数": len(copies), "抽出本文": e["body"],
        "著作URL": f"https://kokusho.nijl.ac.jp/work/{e['wid']}" if e["wid"] else "",
    }


def reconcile(entries, works, copies):
    places = read_places()
    by_work = {w["wid"]: w for w in works}
    by_wid = defaultdict(list)
    for b in copies:
        by_wid[b["wid"]].append(b)
    catalog, holdings, pairs = [], [], []
    for e in entries:
        work = by_work.get(e["wid"])
        if e["wid"] and not work:
            raise ValueError(f"有効な著作が見つかりません。WID {e['wid']}")
        pool = by_wid[e["wid"]]
        base = work_row(e, work, pool)
        catalog.append(base)
        for h in e["holdings"]:
            loc = location(h)
            details = source_details(e, h)
            note, _, _, dt, date = details
            row = {**base, "所蔵ID": h["id"], "目録所在": loc, "目録所蔵者名": h["inst"],
                   "所蔵対応の根拠": places.get(loc, {}).get("根拠", ""),
                   "目録刊写": {"printed":"刊","manuscript":"写"}.get(h["kind"], "不明"),
                   "所蔵注記": note, "目録年種別": dt, "目録年": date,
                   "原本確認": "第7巻PDF 230 原本は元文二刊。抽出値は元文一刊" if
                       e["id"] == 596 and date == "元文二刊" and "元文一刊" in e["body"] else ""}
            holdings.append(row)
            for b in pool:
                strength = institution(loc, b, places)
                if strength:
                    pairs.append({**row, **compare(e, work, h, b, strength, details)})

    classify(pairs)
    pairs.sort(key=lambda r: (ORDER.index(r["判定"]), r["所蔵ID"], r["BID"]))
    grouped = defaultdict(list)
    for pair in pairs:
        grouped[pair["所蔵ID"]].append(pair)
    for row in holdings:
        matches = grouped[row["所蔵ID"]]
        if matches:
            status = matches[0]["判定"]
        elif not row["WID"]:
            status = "WID未特定"
        elif not row["同一WIDのBID数"]:
            status = "同一WIDのBIDなし"
        elif not row["所蔵対応の根拠"]:
            status = "略称未対応"
        else:
            status = "該当所蔵先なし"
        row.update(判定=status, 比較BID数=len(matches), 比較BID=join(m["BID"] for m in matches))
    return catalog, holdings, pairs


def write_csv(path, rows, first):
    fields = first + [key for key in rows[0] if key not in first] if rows else first
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: "'" + v if isinstance(v, str) and v.startswith(("=", "+", "-", "@")) else v
                             for k, v in row.items()})


def export(entries, works, copies):
    catalog, holdings, pairs = reconcile(entries, works, copies)
    directory = ROOT / "reports"
    directory.mkdir(exist_ok=True)
    write_csv(directory / "works.csv", catalog, ["項目ID", "目録見出し", "WID", "統一書名", "著者判定"])
    head = ["判定", "所蔵ID", "目録見出し", "目録所在", "WID"]
    write_csv(directory / "holdings.csv", holdings, head + ["比較BID数", "比較BID"])
    write_csv(directory / "candidates.csv", pairs, head + [
        "BID", "所蔵機関", "コレクション", "所蔵判定", "書名判定", "刊写判定", "巻冊判定",
        "年判定", "著者判定", "記載著者判定", "留意点", "書誌URL"])
    write_report(directory, catalog, holdings, pairs, len(works), len(copies))
    print("著作・参照項目", len(catalog), "WID", len(works), "BID", len(copies))
    print("所蔵記載", len(holdings), dict(Counter(h["判定"] for h in holdings)))
    print("比較組数", len(pairs), dict(Counter(p["判定"] for p in pairs)))


if __name__ == "__main__":
    export(*load_data())
