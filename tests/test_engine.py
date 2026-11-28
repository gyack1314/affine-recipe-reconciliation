"""逐点查询、反查与正向映射测试。"""
from pathlib import Path
import unittest

import coordrec as cr

ROOT = Path(__file__).resolve().parents[1]
INPUTS = ROOT / "inputs"


def make_catalog():
    views = cr.load_views(INPUTS / "views.json")
    return cr.catalog_from_views(views, scans=INPUTS / "scans.json"), views


class QueryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog, cls.views = make_catalog()

    def query(self, edition, point, **kw):
        kw.setdefault("tolerance", 0.05)
        return cr.query_point(self.catalog, edition, "mosaic", point, **kw)

    def test_unique_formal_hit(self):
        r = self.query("published", (12, 4))
        self.assertEqual(r["status"], "formal")
        self.assertTrue(r["admissible"])
        self.assertEqual(r["value"], 46)
        chosen = r["chosen"]
        self.assertEqual((chosen["source"], chosen["pixel"]), ("right", [5, 5]))
        # 两条路径（Rhigh+flat 与 Rdirect）把同一像素映到同一位置
        self.assertEqual(len(chosen["routes"]), 2)
        files = {d["file"].split("/")[-1] for d in chosen["declarations"]}
        self.assertEqual(files, {"mosaic.coords"})

    def test_missing_measurement(self):
        r = self.query("published", (1, 1))
        self.assertEqual(r["status"], "formal")
        self.assertIsNone(r["value"])
        self.assertEqual(r["value_status"], "missing")
        self.assertTrue(any("缺测" in x for x in r["reasons"]))

    def test_duplicate_coordinates_not_sole_evidence(self):
        # (8,4)：左片 (8,4)=22 与右片两个像素同时对应——重复坐标
        r = self.query("published", (8, 4))
        self.assertEqual(r["status"], "preview")
        self.assertFalse(r["admissible"])
        self.assertEqual(len(r["candidates"]), 3)
        sources = {(c["source"], tuple(c["pixel"])) for c in r["candidates"]}
        self.assertEqual(sources, {("left", (8, 4)), ("right", (1, 5)),
                                   ("right", (9, 5))})
        self.assertTrue(any("重复坐标" in x for x in r["reasons"]))

    def test_fold_duplicate_same_scan(self):
        # (11,4)：右片折叠，两个原像素对应同一目标
        r = self.query("published", (11, 4))
        self.assertEqual(r["status"], "preview")
        self.assertFalse(r["admissible"])
        pixels = {tuple(c["pixel"]) for c in r["candidates"]}
        self.assertEqual(pixels, {(4, 5), (6, 5)})
        self.assertTrue(any("折叠" in x for x in r["reasons"]))
        # 分歧声明可追溯到具体配方行
        divergent = r["divergence"]
        self.assertTrue(any(c["kind"] == "divergent" for c in divergent))

    def test_blank_beyond_coverage(self):
        r = self.query("published", (16.5, 8))
        self.assertEqual(r["status"], "blank")
        self.assertIsNone(r["value"])
        self.assertFalse(r["admissible"])

    def test_preview_use_allows_dashed_hint(self):
        r = self.query("published", (8, 4), use="preview",
                       tolerance=0.75, allow_ambiguous=True)
        self.assertEqual(r["status"], "preview")
        self.assertEqual(r["hint"], "dashed")
        self.assertEqual(r["value"], 22)  # 预览继续显示，但带虚线提示

    def test_registration_never_admits_ambiguous(self):
        r = self.query("published", (8, 4), use="registration",
                       allow_ambiguous=False)
        self.assertFalse(r["admissible"])
        self.assertIsNone(r["hint"])

    def test_singular_inverse_gives_pixel_range(self):
        r = self.query("flattened", (12, 4))
        self.assertEqual(r["status"], "preview")
        self.assertFalse(r["admissible"])
        ranges = [c["pixel_range"] for c in r["candidates"]
                  if c["pixel_range"] is not None]
        self.assertEqual(ranges, [[[5, 9], [5, 5]]])
        pixels = [c["pixel"] for c in r["candidates"] if c["pixel"] is not None]
        self.assertEqual(pixels, [[5, 5]])
        self.assertTrue(any("无逆" in x for x in r["reasons"]))
        # 像素范围内的取值逐点列出
        ranged = next(c for c in r["candidates"] if c["pixel_range"])
        listed = {(tuple(v["pixel"]), v["value"]) for v in ranged["values"]}
        self.assertIn(((5, 5), 46), listed)
        self.assertIn(((7, 5), 16), listed)

    def test_seam_point_downgraded_after_recalibration(self):
        # 重新校准在 rx=5 引入 0.2mm 接缝冲突；缝上的点只能预览
        r = self.query("recalibrated", (12, 4))
        self.assertEqual(r["status"], "preview")
        self.assertFalse(r["admissible"])
        self.assertTrue(any("接缝" in x for x in r["reasons"]))
        # 同一位置在 published 版次是连续的，仍可正式使用
        r0 = self.query("published", (12, 4))
        self.assertEqual(r0["status"], "formal")

    def test_error_bound_gates_formal(self):
        # 容差小于组合误差上界时降级
        r = self.query("published", (12, 4), tolerance=0.005)
        self.assertEqual(r["status"], "preview")
        self.assertTrue(any("误差" in x for x in r["reasons"]))

    def test_reverse_lookup_lists_all_candidates(self):
        r = cr.reverse_lookup(self.catalog, "published", "mosaic", (11, 4))
        self.assertEqual(len(r["candidates"]), 2)
        for cand in r["candidates"]:
            self.assertEqual(cand["source"], "right")
            self.assertTrue(cand["declarations"])

    def test_forward_map_divergent_positions(self):
        # 右片像素 (6,5)：Rhigh 与 Rdirect 给出不同目标位置
        r = cr.forward_map(self.catalog, "published", "mosaic", "right",
                           pixel=(6, 5))
        self.assertFalse(r["consistent"])
        points = {tuple(p["point"]) for p in r["positions"]}
        self.assertEqual(points, {(10.5, 3.5), (13.5, 3.5)})
        self.assertTrue(any("分歧" in x for x in r["notes"]))

    def test_forward_map_uncovered(self):
        r = cr.forward_map(self.catalog, "published", "mosaic", "right",
                           pixel=(9, 9))
        self.assertEqual(r["positions"], [])
        self.assertTrue(any("无覆盖" in x for x in r["notes"]))

    def test_forward_map_left_pixel(self):
        r = cr.forward_map(self.catalog, "published", "mosaic", "left",
                           pixel=(8, 4))
        self.assertTrue(r["consistent"])
        self.assertEqual(r["positions"][0]["point"], [8.0, 4.0])
        self.assertEqual(r["value"], 22)


if __name__ == "__main__":
    unittest.main()
