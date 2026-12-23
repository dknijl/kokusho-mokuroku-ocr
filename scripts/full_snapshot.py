"""Read the two PostgreSQL sources into bounded, local, ordered streams."""
import json
from pathlib import Path
import subprocess

from connections import catalog_db, work_db

ROOT = Path(__file__).resolve().parents[1]
STAGE = ROOT / ".tools/full-snapshot"
DEST = ROOT / "reports/full"
WORK = "SELECT * FROM public.work_t WHERE status=1 AND kokusho IN ('K','S','X')"
BIB = f"SELECT b.* FROM public.biblio_t b JOIN ({WORK}) w USING(wid) WHERE b.status=1"

DATABASE = {
    "totals": f"""SELECT CURRENT_DATE AS now,(SELECT count(*) FROM public.work_t) all_works,
       (SELECT count(*) FROM public.biblio_t) all_books,(SELECT count(*) FROM ({WORK}) w) works,
       (SELECT count(*) FROM ({BIB}) b) books,
       (SELECT count(*) FROM public.work_auth_t JOIN ({WORK}) w USING(wid)) authors,
       (SELECT count(DISTINCT wid) FROM ({BIB}) b) linked,
       (SELECT count(*) FROM ({WORK}) w WHERE nullif(btrim(kshozai),'') IS NOT NULL) with_location""",
    "works": f"""SELECT wid,kokusho,tshomeih,tshomeiy,kansatsu,keyword,seiritsu,kshozai,domeishono
       FROM ({WORK}) w ORDER BY wid""",
    "places": """SELECT c.cid,c.sid,c.cmeishoh,c.cryakushoh,c.cbetsumeih,c.status,
       s.smeishoh,s.sbetsumeih,c.new_cid,s.new_sid
       FROM public.collect_t c LEFT JOIN public.shozo_t s USING(sid) ORDER BY c.cid""",
    "authors": f"""SELECT wa.wid,wa.waid,wa.aid,a.tchoshah,al.beshoh,nullif(wa.chosah,'null') AS raw,
      wa.yakuwari,wa.den,wa.wano
      FROM public.work_auth_t wa JOIN ({WORK}) w USING(wid)
      LEFT JOIN public.auth_t a USING(aid) LEFT JOIN public.alias_t al USING(aid,beshono)
      ORDER BY wa.wid,wa.wano,wa.waid""",
    "aliases": f"""SELECT b.wid,b.bshomeh FROM public.bshomei_t b JOIN ({WORK}) w USING(wid)
       WHERE b.bshomeh IS NOT NULL ORDER BY b.wid,b.bshomeino""",
    "books": f"""WITH selected AS MATERIALIZED (
        SELECT b.wid,b.bid,b.cid,b.hshomeih,b.top_shomeih,b.kansha,b.kansu,b.satsusu,
               b.fromyear,b.toyear,b.callno,b.isdummy,b.zanketsu,b.denrai,b.parent_bid
        FROM ({BIB}) b
      )
      SELECT s.*,p.dates AS publication,u.dates AS printed,h.dates AS copied,a.names AS authors,t.names AS titles
      FROM selected s
      LEFT JOIN (SELECT bid, array_agg(pubdate ORDER BY num) dates FROM public.bpublish_t
                 WHERE pubdate IS NOT NULL GROUP BY bid) p USING(bid)
      LEFT JOIN (SELECT bid, array_agg(kannen ORDER BY num) dates FROM public.shuppan_t
                 WHERE kannen IS NOT NULL GROUP BY bid) u USING(bid)
      LEFT JOIN (SELECT bid, array_agg(shoshanen ORDER BY num) dates FROM public.shosha_t
                 WHERE shoshanen IS NOT NULL GROUP BY bid) h USING(bid)
      LEFT JOIN (SELECT bid, array_agg(kchoshah ORDER BY num) names FROM public.kchosha_t
                 WHERE kchoshah IS NOT NULL GROUP BY bid) a USING(bid)
      LEFT JOIN (SELECT bid, array_agg(kshomeih ORDER BY num) names FROM public.kshomei_t
                 WHERE kshomeih IS NOT NULL GROUP BY bid) t USING(bid)
      ORDER BY s.wid,s.bid""",
}

CATALOG = {
    "pages": """SELECT p.volume,p.pdf_page,p.printed_page_label,
        json_agg(json_build_array(o.band,o.ordinal,o.raw_text) ORDER BY o.band,o.ordinal)
          FILTER (WHERE o.line_id IS NOT NULL) AS lines
        FROM kokusho.source_page p LEFT JOIN kokusho.ocr_search o ON o.page_id=p.id
        GROUP BY p.id ORDER BY p.volume,p.pdf_page""",
    "checked": """SELECT e.id,p.volume,p.pdf_page,e.heading_raw,e.raw_entry_text,e.kind,
        ARRAY(SELECT h.location_raw FROM kokusho.holding h WHERE h.entry_id=e.id ORDER BY h.id) AS locations
        FROM kokusho.image_checked_active_entries e JOIN kokusho.source_page p ON p.id=e.first_page_id
        ORDER BY e.id""",
}


def read(name):
    with (STAGE / (name + ".jsonl")).open(encoding="utf-8") as stream:
        for row in stream:
            yield json.loads(row)


def capture(connection, queries):
    statements = ["BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;", "SET LOCAL max_parallel_workers_per_gather=2;"]
    for name, sql in queries.items():
        statements += [r"\o " + name + ".part", f"SELECT row_to_json(x) FROM ({sql}) x;", r"\o"]
    statements.append("COMMIT;")
    subprocess.run(["psql", "-XqAt", "-v", "ON_ERROR_STOP=1", "-v", "FETCH_COUNT=5000",
                    "-d", connection], input="\n".join(statements)+"\n", text=True, cwd=STAGE, check=True)
    for name in queries:
        (STAGE / (name + ".part")).replace(STAGE / (name + ".jsonl"))


if __name__ == "__main__":
    STAGE.mkdir(parents=True, exist_ok=True)
    capture(work_db(), DATABASE)
    print(next(read("totals")), flush=True)
    capture(catalog_db(), CATALOG)
    print("Snapshot ready")
