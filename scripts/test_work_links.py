import unittest
from collections import defaultdict

from work_links import build_links, fingerprint, match


class WorkLinks(unittest.TestCase):
    def setUp(self):
        self.entry = dict(id=7, title="伊勢千句", kind="aggregate", body="伊勢千句 二冊", locations=[])
        self.other = dict(wid=92228, title="伊勢千句", category="連歌", extent="一冊",
                          formed=None, authors=[], holdings="", notes="")
        self.correct = dict(self.other, wid=92239, extent="二冊")
        self.target = dict(wid=357335, title="大神宮法楽千句", aliases=["伊勢千句"])
        self.works = {w["wid"]: w for w in (self.other, self.correct, self.target)}
        self.titles = defaultdict(list)
        for work in self.works.values():
            self.titles[work["title"]].append(work)

    def test_ambiguous_and_stale(self):
        self.assertIsNone(match(self.entry, self.titles, self.works, {}))
        reviewed = {7: dict(heading="伊勢千句", text_sha256=fingerprint(self.entry), wid=92239)}
        self.assertEqual(match(self.entry, self.titles, self.works, reviewed), self.correct)
        self.entry["body"] = "伊勢千句 一冊"
        self.assertIsNone(match(self.entry, self.titles, self.works, reviewed))

    def test_reference_uses_target_and_alias(self):
        ref = dict(self.entry, id=8, kind="reference", targets=["大神宮法楽千句"])
        self.assertEqual(match(ref, self.titles, self.works, {}), self.target)
        self.target["aliases"] = []
        self.assertIsNone(match(ref, self.titles, self.works, {}))

    def test_title_alone_does_not_match(self):
        self.titles["伊勢千句"] = [self.other]
        self.assertIsNone(match(self.entry, self.titles, self.works, {}))

    def test_duplicate_primary_works(self):
        with self.assertRaisesRegex(ValueError, "92239"):
            build_links([self.entry, dict(self.entry, id=9)], {92239: self.correct}, {})


if __name__ == "__main__":
    unittest.main()
