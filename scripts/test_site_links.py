"""Check the generated NIJL destinations against the source, without network calls."""
import gzip
import json
import sqlite3
import unittest
from site_links import ROOT, SOURCE, CHECKED, normalize


ASSETS = ROOT / "data/nijl"


def read(name):
    with gzip.open(ASSETS / (name + ".json.gz"), "rt", encoding="utf8") as stream:
        return json.load(stream)


@unittest.skipUnless(SOURCE.is_file() and (ASSETS / "index.json").exists(), "full catalog not built")
class SiteLinks(unittest.TestCase):
    def test_destinations(self):
        db = sqlite3.connect(SOURCE.as_uri()+"?mode=ro", uri=True)
        self.addCleanup(db.close)
        expected = {wid: title for wid,title in db.execute("SELECT wid,title FROM work")}
        books = {bid: (wid,state) for bid,wid,state in db.execute("""
            SELECT b.bid,b.wid,b.state FROM book b JOIN institution i USING(cid)
            WHERE (b.isdummy=0 OR b.isdummy IS NULL) AND (i.status=1 OR i.status IS NULL)
        """)}
        index = json.loads((ASSETS / "index.json").read_text())
        parts = {}
        for n in range(index["chunks"]):
            for wid,title,_,_,_,_,key in read("search"+str(n)):
                self.assertEqual(expected[wid],title)
                self.assertNotIn(wid,parts)
                parts[wid]=key
        self.assertEqual(len(parts),len(expected))
        for code in range(256):
            for name,wid,key in read("t"+str(code)):
                self.assertEqual(normalize(expected[wid]),name)
                self.assertEqual(parts[wid],key)
                self.assertEqual(sum(map(ord,name[:2]))%256,code)
        other = {}
        for key in set(parts.values()):
            for raw,work in read(key).items():
                wid = int(raw)
                self.assertEqual(parts.pop(wid),key)
                self.assertEqual(expected[wid],work["title"])
                for item in work["matches"]:
                    self.assertEqual(books.pop(item["bid"]), (wid,item["rank"]))
                if work["other"]:
                    other[wid] = work["other"]
        self.assertFalse(parts)
        for n in {wid//10000 for wid in other}:
            for raw,items in read("b"+str(n)).items():
                wid=int(raw)
                self.assertEqual(other.pop(wid),len(items))
                for item in items:
                    work_id,state=books.pop(item["bid"])
                    self.assertEqual(work_id,wid)
                    self.assertNotIn(state,("候補","有力候補"))
        self.assertFalse(books)
        self.assertFalse(other)
        verified = read("verified")
        for entry,link in json.loads(CHECKED.read_text()).items():
            if link["wid"] in expected:
                self.assertEqual(verified[entry]["wid"],link["wid"])


if __name__=="__main__":
    unittest.main()
