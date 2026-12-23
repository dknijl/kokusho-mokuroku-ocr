"""Write a self-contained, local review report. No source data is sent to a server."""
import json
from datetime import date
from pathlib import Path


def write_report(directory, catalog, holdings, pairs, works, copies):
    data = {"比較": pairs, "所在": holdings, "著作": catalog}
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", r"\u003c")
    page = Path(__file__).with_name("holding_report.html").read_text(encoding="utf-8")
    page = page.replace("@DATE@", date.today().isoformat()).replace("@WORKS@", f"{works:,}")
    page = page.replace("@COPIES@", f"{copies:,}").replace("@DATA@", payload)
    (directory / "index.html").write_text(page, encoding="utf-8")
