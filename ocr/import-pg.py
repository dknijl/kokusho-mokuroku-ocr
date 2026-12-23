"""Load the complete SQLite OCR result into a new PostgreSQL schema."""
import argparse
import hashlib
import json
import sqlite3
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
ESCAPE = str.maketrans({"\\": "\\\\", "\n": "\\n", "\r": "\\r", "\t": "\\t"})


def copy(stream, target, rows):
    stream.write(f"COPY {target} FROM STDIN;\n")
    for row in rows:
        stream.write("\t".join(str(value).translate(ESCAPE) for value in row) + "\n")
    stream.write("\\.\n")


def load(db, stream):
    volumes = json.loads((HERE / "sources.json").read_text())["volumes"]
    expected = [(v["volume"], v["sha256"], v["pages"], v["pages"]) for v in volumes]
    actual = db.execute("""
        SELECT volume, sha256, pdf_pages, count(n.page_id)
        FROM volumes JOIN pages USING(volume)
        LEFT JOIN ndl_pages n ON n.page_id=pages.id GROUP BY volume ORDER BY volume
    """).fetchall()
    if expected != actual or db.execute("""
        SELECT 1 FROM ndl_pages n WHERE candidate_rows <>
        (SELECT count(*) FROM ndl_lines l WHERE l.page_id=n.page_id) LIMIT 1
    """).fetchone():
        raise ValueError("Incomplete OCR database or mismatched sources")

    stream.write("BEGIN;\n")
    stream.write((HERE / "schema.sql").read_text(encoding="utf-8"))
    copy(stream, "source_volume", (
        (v, "author_index" if v == 9 else "main_catalog", f"pdf/kokusho{v}.pdf", sha, n, size, mt)
        for v, _, sha, n, size, mt in db.execute("SELECT * FROM volumes ORDER BY volume")
    ))
    copy(stream, "source_page(id,volume,pdf_page,embedded_text,embedded_search,media_box,rotation)",
         db.execute("SELECT * FROM pages ORDER BY id"))

    runs = {}
    pages = []
    for page, sha, w, h, engine, status in db.execute("""
        SELECT page_id,raster_sha256,width,height,engine_json,review_status
        FROM ndl_pages ORDER BY page_id
    """):
        config = json.loads(engine)
        identity = json.dumps(config, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        digest = hashlib.sha256(identity.encode()).hexdigest()
        run = runs.setdefault(digest, (len(runs) + 1, config["engine"], identity, digest))
        state = "needs_review" if status == "needs_layout_review" else "ocr_candidate"
        pages.append((page, page, run[0], sha, w, h, state))
    copy(stream, "ocr_run(id,engine,identity,identity_sha256)", runs.values())
    # SQLite stores one OCR result per page. Preserve that ID for line references.
    layouts = db.execute("SELECT layout_json FROM ndl_pages ORDER BY page_id")
    copy(stream, "page_ocr(id,page_id,run_id,raster_sha256,raster_width,raster_height,state,layout)",
         (row + layout for row, layout in zip(pages, layouts, strict=True)))
    copy(stream, "ocr_line(page_ocr_id,band,ordinal,label,x0,y0,x1,y1,raw_text,search_text,"
         "detector_confidence,model_length)", db.execute("""
        SELECT page_id,band,line,label,x0,y0,x1,y1,text,normalized,confidence,model_length
        FROM ndl_lines ORDER BY id
    """))
    for table in ("source_page", "ocr_run", "page_ocr"):
        stream.write(f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), max(id)) FROM {table};\n")
    stream.write("COMMIT;\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database")
    args = parser.parse_args()
    path = HERE / "kokusho-search.sqlite3"
    db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    db.execute("BEGIN")
    with subprocess.Popen(["psql", "-X", "-v", "ON_ERROR_STOP=1", "-d", args.database],
                          stdin=subprocess.PIPE, encoding="utf-8") as proc:
        load(db, proc.stdin)
    raise SystemExit(proc.returncode)
