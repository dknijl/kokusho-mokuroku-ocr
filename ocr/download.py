"""Download the nine complete volumes linked by NIJL and verify their hashes."""
import hashlib
import json
import shutil
import tempfile
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from urllib.request import urlopen

PAGE = "https://kokusho.nijl.ac.jp/page/kokusho.html"
HERE = Path(__file__).resolve().parent
PDF = HERE.parent / "pdf"
VOLUMES = json.loads((HERE / "sources.json").read_text(encoding="utf-8"))["volumes"]
EXPECTED = {f"kokusho{v['volume']}.pdf": v["sha256"] for v in VOLUMES}


class VolumeLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = {}

    def handle_starttag(self, tag, attrs):
        if tag != "a":
            return
        url = urljoin(PAGE, dict(attrs).get("href") or "")
        parts = urlsplit(url)
        name = Path(parts.path).name
        if parts.scheme == "https" and parts.netloc == urlsplit(PAGE).netloc and name in EXPECTED:
            self.links[name] = url


def verify(path):
    with path.open("rb") as file:
        if hashlib.file_digest(file, "sha256").hexdigest() != EXPECTED[path.name]:
            raise ValueError(f"SHA-256 mismatch: {path.name}")


def main():
    PDF.mkdir(exist_ok=True)
    missing = []
    for name in EXPECTED:
        if (PDF / name).exists():
            verify(PDF / name)
        else:
            missing.append(name)
    if missing:
        parser = VolumeLinks()
        with urlopen(PAGE, timeout=30) as response:
            parser.feed(response.read().decode("utf-8"))
        for name in missing:
            if name not in parser.links:
                raise ValueError(f"{name} not found on {PAGE}")
            print(parser.links[name], flush=True)
            with tempfile.TemporaryDirectory(dir=PDF) as temp:
                path = Path(temp) / name
                with urlopen(parser.links[name], timeout=120) as response, path.open("wb") as out:
                    shutil.copyfileobj(response, out)
                verify(path)
                path.replace(PDF / name)
    print(f"{len(EXPECTED)} PDFs verified")


if __name__ == "__main__":
    main()
