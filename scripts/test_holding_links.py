import unittest

from holding_links import (amounts, classify, compare_extent, compare_year, copy_author,
                           institution, name_forms, read_places, source_details, years)


class HoldingLinks(unittest.TestCase):
    def test_era(self):
        self.assertEqual(years("万延元写"), years("万延１"))
        self.assertEqual(years("天保一二写"), {"天保12"})
        self.assertEqual(years("天保十二年"), {"天保12"})
        for uncertain in ["天保年間", "寛政３年序", "天保５～安政２", "享保７年頃"]:
            self.assertFalse(years(uncertain))
        b = dict(kansha="写", copied=["享保１２"], pubdates=[], published=["享保１３"])
        self.assertEqual(compare_year("享保一三写", b), "相違")

    def test_copy_note_and_extent(self):
        e = dict(body="料理献立集 一冊（版）国会・東北大狩野（二巻一冊）", extent=["一冊"],
                 id=3, volume=8, pdf_page=100, title="料理献立集", first_print=[])
        h = dict(loc="東北大", sub="狩野", kind="printed", desc="", note=None, edition=None, date=None)
        _, extent, individual, _, _ = source_details(e, h)
        self.assertEqual(individual, {"巻": 2, "冊": 1})
        self.assertEqual(compare_extent(extent, dict(kansu="２巻", satsusu="１冊")), "一致")
        self.assertEqual(compare_extent(amounts("二巻二冊"), dict(kansu="２巻", satsusu="１冊")), "相違")
        self.assertEqual(compare_extent(extent, dict(kansu="巻之上下", satsusu="１冊")), "一部一致")

    def test_location_and_provenance(self):
        places = read_places()
        self.assertEqual(institution("東北大狩野", dict(sid=125,cid=125002), places), "文庫一致")
        self.assertNotEqual(institution("東北大狩野", dict(sid=125,cid=125010), places), "文庫一致")
        self.assertFalse(institution("福井", dict(sid=804,cid=804000), places))
        self.assertFalse(institution("乾々", dict(sid=1275,denrai=""), places))
        self.assertEqual(institution("乾々", dict(sid=1275,denrai="藤浪氏乾々齋文庫。"), places), "旧蔵一致")

    def test_author_scope(self):
        w = dict(authors=[dict(name="鳥山／香軒",alias="鳥山／輔門",raw=None)])
        self.assertEqual(copy_author(["鳥山輔門"], w, dict(authors=["鳥山／香軒"])), "一致")
        self.assertEqual(copy_author(["鳥山輔門"], w, dict(authors=[])), "DB記載なし")
        self.assertEqual(name_forms("初世増山金八"), name_forms("増山／金八／一世"))

    def test_uncertainty(self):
        r = dict(所蔵ID=1, BID=5, isdummy=0, 文庫status=1, 刊写判定="一致", 巻冊判定="一致",
                 年判定="一致", 目録年種別="書写", 所蔵判定="機関一致", 記載著者判定="一致",
                 著者判定="一致", 留意点="", 所蔵個別の数量="")
        rows = [r.copy(),dict(r,BID=6),dict(r,BID=7,所蔵ID=2,目録年種別="初刊参考"),
                dict(r,BID=8,所蔵ID=3),dict(r,BID=9,所蔵ID=4,isdummy=1)]
        classify(rows)
        self.assertEqual([x["判定"] for x in rows], ["要確認","要確認","候補","有力候補","対象外"])
        shared = [dict(r,所蔵ID=i) for i in [1,2]]
        classify(shared)
        self.assertTrue(all(row["判定"] == "要確認" for row in shared))


if __name__ == "__main__":
    unittest.main()
