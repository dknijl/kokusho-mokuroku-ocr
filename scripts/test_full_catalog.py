import unittest

from full_catalog import disambiguate, individual_counts, location_year, quantity, unit_result
from full_ocr import volume, zone
from full_places import parse


class FullCatalog(unittest.TestCase):
    def test_supplements_and_versions(self):
        text = ("【写】神宮（万延元写），京大（付，写）【版】＜天保五版＞学士院，［補遺］九大，東大"
                "＜天保八版＞九大＆別書の付【複】〔活〕別書")
        locations = list(parse(text))
        self.assertEqual([r.location for r in locations], ["神宮", "京大", "学士院", "九大", "東大", "九大"])
        self.assertEqual([r.extra for r in locations], [False, False, False, True, True, False])
        self.assertEqual(location_year(locations[0]), {"万延1"})
        self.assertEqual(location_year(locations[2]), {"天保5"})
        self.assertEqual(location_year(locations[-1]), {"天保8"})
        for r in locations:
            self.assertTrue(text.startswith(r.location, r.pos))

    def test_no_false_location(self):
        for text in [None,"", "【複】〔活〕日本古典全集", "【写】＃歌集の内", "【版】＆別録"]:
            self.assertEqual(list(parse(text)), [])
        self.assertTrue(next(parse("【写】京大（他と合")).caution)
        self.assertEqual(next(parse("［能の本一括項目］【写】（番外謡本）鴻山")).caution, "一括・旧書名")

    def test_distinguish_edition_from_copy_date(self):
        self.assertFalse(location_year(next(parse("【写】神宮（安永七版写）"))))
        self.assertFalse(location_year(next(parse("【版】＜刊年不明＞京大"))))
        self.assertEqual(location_year(next(parse("【写】京大富士川（天保一二写）"))), {"天保12"})
        self.assertEqual(individual_counts('（四巻一冊）'), {'巻':4,'冊':1})
        self.assertEqual(individual_counts('（三冊）（二冊）'), {})
        self.assertEqual(unit_result(quantity("二巻二冊"),quantity("２巻１冊")), "相違")
        self.assertEqual(unit_result(quantity("二巻二冊"),quantity("２巻")), "部分")

    def test_one_to_one_only(self):
        rows = [[1,1,10,*['']*6,'候補',''], [1,1,11,*['']*6,'有力候補',''],
                [1,2,11,*['']*6,'候補',''], [1,3,12,*['']*6,'有力候補',''],
                [1,3,13,*['']*6,'条件相違','']]
        disambiguate(rows)
        self.assertEqual([r[9] for r in rows], ['要確認','要確認','要確認','有力候補','条件相違'])

    def test_index_is_not_body(self):
        self.assertEqual(volume("じんごぞくだんしゅう"), 4)
        self.assertEqual(zone(8,235), "本文")
        self.assertEqual(zone(8,300), "叢書")
        self.assertEqual(zone(8,510), "補遺")
        self.assertEqual(zone(9,100), "著者索引")


if __name__=="__main__":
    unittest.main()
