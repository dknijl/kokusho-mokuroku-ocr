"""Replay the recorded OCR pipelines for one JSON sample or the SQLite database."""
import argparse
import functools
import hashlib
import importlib.util
import json
import tempfile
from contextlib import contextmanager
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parent
MANIFEST = json.loads((HERE / "sources.json").read_text(encoding="utf-8"))
LAYOUTS = {(r["volume"], r["page"]): r for r in
           json.loads((HERE / "layouts.json").read_text(encoding="utf-8"))}


def verify_file(path, expected):
    with path.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != expected:
            raise ValueError(f"SHA-256 mismatch: {path.name}")


def verify_source(source):
    volume = source["volume"]
    verify_file(PROJECT / "pdf" / f"kokusho{volume}.pdf", source["sha256"])
    first = 1
    for start, end, script in source["runs"]:
        if start != first or end < start or script not in MANIFEST["pipelines"]:
            raise ValueError(f"Invalid OCR range in volume {volume}: {start}-{end}")
        first = end + 1
    if first != source["pages"] + 1:
        raise ValueError(f"Missing pages in volume {volume}")


@functools.cache
def load_pipeline(script):
    verify_file(HERE / script, MANIFEST["pipelines"][script])
    spec = importlib.util.spec_from_file_location("pipeline", HERE / script)
    pipeline = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pipeline)
    return pipeline, pipeline.Engine()


@contextmanager
def processor(script, volume, page):
    pipeline, engine = load_pipeline(script)
    layout = LAYOUTS.get((volume, page))
    if not layout:
        yield pipeline, engine
        return

    # Replay reviewed boundaries on this page only. Keep the detector's raw peaks.
    detect = pipeline.line_boundaries
    identity = engine.identity
    correction = layout["correction"]
    separators = next(iter(correction.values()))["separators"]

    def reviewed(image):
        if list(image.shape[1::-1]) != layout["size"]:
            raise ValueError(f"Unexpected raster size for volume {volume}, page {page}")
        return separators, detect(image)[1]

    try:
        pipeline.line_boundaries = reviewed
        engine.identity = {**identity, **correction}
        yield pipeline, engine
    finally:
        pipeline.line_boundaries = detect
        engine.identity = identity


def batch():
    first = MANIFEST["volumes"][0]["runs"][0][2]
    pipeline, _ = load_pipeline(first)
    db = pipeline.db.connect()
    try:
        for source in MANIFEST["volumes"]:
            v = source["volume"]
            pipeline.db.import_embedded(db, pipeline.source(v))
            pending = {p for p, in db.execute(
                "SELECT pdf_page FROM pages LEFT JOIN ndl_pages ON page_id=pages.id "
                "WHERE volume=? AND page_id IS NULL", (v,))}
            for start, end, name in source["runs"]:
                for page in range(start, end + 1):
                    if page not in pending:
                        continue
                    with processor(name, v, page) as (pipeline, engine):
                        count, review, _ = pipeline.page(engine, db, pipeline.source(v), page)
                        print(v, page, count, review, flush=True)
    finally:
        db.close()


def recognize(source, page):
    verify_source(source)
    volume = source["volume"]
    script = next(name for start, end, name in source["runs"] if start <= page <= end)
    out = PROJECT / "output"
    out.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        raster = Path(tmp) / "page.png"
        with processor(script, volume, page) as (pipeline, engine):
            meta = pipeline.render(pipeline.source(volume), page, raster)
            result = engine.process(raster)
        if result["raster_size"] != [meta["width"], meta["height"]]:
            raise ValueError("Unexpected OCR raster dimensions")
        result.update(volume=volume, pdf_page=page, pdf_sha256=source["sha256"])
        path = out / f"v{volume}-p{page}.json"
        temp = Path(tmp) / path.name
        temp.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(path)
        print(f"{path.relative_to(PROJECT)}: {len(result['rows'])} lines ({script})")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--all", action="store_true")
    parser.add_argument("volume", nargs="?", type=int)
    parser.add_argument("page", nargs="?", type=int)
    args = parser.parse_args()
    volumes = {v["volume"]: v for v in MANIFEST["volumes"]}
    if args.check or args.all:
        if args.volume is not None or args.page is not None:
            parser.error("Page arguments are for single-page OCR only")
        for name, digest in MANIFEST["pipelines"].items():
            verify_file(HERE / name, digest)
        for source in volumes.values():
            verify_source(source)
        print(f"{len(volumes)} volumes, {sum(v['pages'] for v in volumes.values())} pages verified")
        if args.all:
            batch()
    elif args.volume not in volumes or not args.page or not 1 <= args.page <= volumes[args.volume]["pages"]:
        parser.error("Specify a valid volume and PDF page (both start at 1)")
    else:
        recognize(volumes[args.volume], args.page)
