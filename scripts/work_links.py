"""Refresh the local catalog's NIJL links without changing either database."""

import csv
import hashlib
import json
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

from connections import catalog_db, work_db

ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "data/work-links.json"
REVIEWED = ROOT / "scripts/reviewed.tsv"

ENTRIES = """
SELECT e.id, e.kind, e.heading_raw AS title, e.raw_entry_text AS body,
       ARRAY(SELECT target_heading_raw FROM kokusho.entry_relation WHERE entry_id=e.id) AS targets,
       ARRAY(SELECT location_raw FROM kokusho.holding WHERE entry_id=e.id) AS locations
FROM kokusho.image_checked_active_entries e ORDER BY e.id
"""

WORKS = """
WITH wanted AS (SELECT json_array_elements_text(:'titles'::json) AS title)
SELECT w.wid, w.tshomeih AS title, w.kansatsu AS extent, w.keyword AS category,
       w.kshozai AS holdings, w.seiritsu AS formed, w.wchuki AS notes,
       ARRAY(SELECT bshomeh FROM public.bshomei_t WHERE wid=w.wid) AS aliases,
       ARRAY(SELECT a.tchoshah FROM public.work_auth_t wa JOIN public.auth_t a USING(aid)
             WHERE wa.wid=w.wid) AS authors
FROM public.work_t w
WHERE w.status=1 AND (w.wid = ANY(:'reviewed'::int[]) OR
      (w.kokusho IN ('K','S','X') AND w.tshomeih IN (SELECT title FROM wanted)))
"""


def query(connection, sql, **variables):
    args = ["psql", "-XqAt", "-v", "ON_ERROR_STOP=1", "-d", connection]
    for name, value in variables.items():
        args.extend(["-v", f"{name}={value}"])
    statement = f"BEGIN READ ONLY;\nSELECT row_to_json(r) FROM ({sql}) r;\nCOMMIT;\n"
    rows = subprocess.check_output(args, input=statement, text=True)
    return [json.loads(row) for row in rows.splitlines()]


def fingerprint(entry):
    return hashlib.sha256(entry["body"].encode()).hexdigest()[:16]


def corroborated(entry, work):
    body = entry["body"].replace(entry["title"], "", 1)
    fields = [work["category"], work["formed"], work["extent"], *work["authors"]]
    if any(value and value.replace("／", "") in body for value in fields):
        return True
    if any(loc and loc in (work["holdings"] or "") for loc in entry["locations"]):
        return True
    notes = (work["notes"] or "").removeprefix("〈般〉").rstrip("。")
    return len(notes) >= 5 and notes in body


def match(entry, titles, works, reviewed):
    decision = reviewed.get(entry["id"])
    if decision:
        if decision["heading"] != entry["title"] or decision["text_sha256"] != fingerprint(entry):
            return None  # Changed after manual review.
        return works.get(int(decision["wid"]))

    if entry["kind"] == "reference":
        if len(entry["targets"]) != 1:
            return None
        candidates = [w for w in titles[entry["targets"][0]] if entry["title"] in w["aliases"]]
        return candidates[0] if len(candidates) == 1 else None

    candidates = titles[entry["title"]]
    if len(candidates) == 1 and corroborated(entry, candidates[0]):
        return candidates[0]
    return None


def build_links(entries, works, reviewed):
    titles = defaultdict(list)
    for work in works.values():
        titles[work["title"]].append(work)

    links = {}
    primary = {}
    for entry in entries:
        work = match(entry, titles, works, reviewed)
        if not work:
            print("要確認", entry["id"], entry["title"], fingerprint(entry), file=sys.stderr)
            continue
        wid = work["wid"]
        if entry["kind"] != "reference":
            if wid in primary:
                raise ValueError(f"WID {wid} 重複。項目 {primary[wid]} と {entry['id']} を再確認してください")
            primary[wid] = entry["id"]
        links[entry["id"]] = dict(title=entry["title"], wid=wid, workTitle=work["title"])
    return links


def main():
    with REVIEWED.open(encoding="utf-8") as source:
        rows = list(csv.DictReader(source, delimiter="\t"))
    reviewed = {int(row["entry_id"]): row for row in rows}
    if len(reviewed) != len(rows):
        raise ValueError("duplicate manual decision")

    entries = query(catalog_db(), ENTRIES)
    names = {s for e in entries for s in [e["title"], *e["targets"]] if s}
    candidates = query(work_db(), WORKS,
                       titles=json.dumps(sorted(names), ensure_ascii=False),
                       reviewed="{" + ",".join(r["wid"] for r in rows) + "}")
    links = build_links(entries, {w["wid"]: w for w in candidates}, reviewed)

    if not links:
        raise ValueError("no matching works")
    lines = [f'  "{key}": ' + json.dumps(value, ensure_ascii=False) for key, value in links.items()]
    OUTPUT.write_text("{\n" + ",\n".join(lines) + "\n}\n", encoding="utf-8")
    print(f"{len(links)}/{len(entries)} 項目、{len({w['wid'] for w in links.values()})} WID")


if __name__ == "__main__":
    main()
