"""批量叠图测试：与逐点查询一致、空白标记、分块行为。"""
from pathlib import Path
import unittest

import coordrec as cr

ROOT = Path(__file__).resolve().parents[1]
INPUTS = ROOT / "inputs"


def make_catalog():
    views = cr.load_views(INPUTS / "views.json")
    return cr.catalog_from_views(views, scans=INPUTS / "scans.json"), views


class OverlayTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog, cls.views = make_catalog()

    def test_batch_matches_point_queries_everywhere(self):
        # 核心不变量：每个像元的批量判定与逐点查询一致
        for edition in self.catalog.editions:
            for req in self.views["requests"]:
                ov = cr.render_overlay(self.catalog, edition, "mosaic", req)
                grid = ov["grid"]
                for j in range(grid["ny"]):
                    for i in range(grid["nx"]):
                        x = grid["x0"] + i * grid["resolution"]
                        y = grid["y0"] + j * grid["resolution"]
                        q = cr.query_point(
                            self.catalog, edition, "mosaic", (x, y),
                            use=req["use"], tolerance=req["tolerance"],
                            allow_ambiguous=req["allow_ambiguous"])
                        cell = ov["cells"][j][i]
                        chosen = q["chosen"] or {}
                        self.assertEqual(cell["status"], q["status"],
                                         f"{edition}/{req['id']} @({x},{y})")
                        self.assertEqual(cell["value"], q["value"])
                        self.assertEqual(cell["source"], chosen.get("source"))
                        self.assertEqual(cell["pixel"], chosen.get("pixel"))
                        self.assertEqual(cell["candidates"],
                                         len(q["candidates"]))
                        self.assertEqual(cell["admissible"], q["admissible"])
                        self.assertEqual(cell["hint"], q["hint"])

    def test_blank_cells_beyond_coverage(self):
        req = next(r for r in self.views["requests"] if r["id"] == "measure")
        ov = cr.render_overlay(self.catalog, "published", "mosaic", req)
        # 显示坐标 x>=14 无任何覆盖：整列空白
        for j in range(ov["grid"]["ny"]):
            for i in (14, 15, 16):
                self.assertEqual(ov["cells"][j][i]["status"], "blank")
                self.assertIsNone(ov["cells"][j][i]["value"])
        self.assertEqual(ov["summary"]["blank"], 30)

    def test_tiling_does_not_hide_discontinuity(self):
        req = next(r for r in self.views["requests"] if r["id"] == "overview")
        ov = cr.render_overlay(self.catalog, "recalibrated", "mosaic", req)
        # 存在跨接缝/边界的混合块，且混合块逐像元判定（未被整块平滑）
        modes = {t["mode"] for t in ov["tiles"]}
        self.assertIn("mixed", modes)
        # 接缝两侧像元判定不同：x=12 列在冲突缝的像上
        seam_col = [ov["cells"][j][12] for j in range(9)]
        self.assertTrue(all(c["status"] == "preview" for c in seam_col))
        interior = [ov["cells"][j][13] for j in range(9)]
        self.assertTrue(any(c["status"] == "preview" for c in interior))

    def test_tiling_does_not_expand_valid_region(self):
        req = next(r for r in self.views["requests"] if r["id"] == "measure")
        ov = cr.render_overlay(self.catalog, "published", "mosaic", req)
        # Rlow 覆盖显示 x∈[7,12)：x=6 列的右片候选不得出现
        for j in range(ov["grid"]["ny"]):
            cell = ov["cells"][j][6]
            self.assertNotEqual(cell["source"], "right")
        # y=9 行以上（含）右片无覆盖
        cell = ov["cells"][9][8]
        right_candidates = cell["source"] == "right"
        self.assertFalse(right_candidates)

    def test_preview_overlay_marks_dashed_hints(self):
        req = next(r for r in self.views["requests"] if r["id"] == "overview")
        ov = cr.render_overlay(self.catalog, "published", "mosaic", req)
        dashed = [c for row in ov["cells"] for c in row if c["hint"] == "dashed"]
        self.assertTrue(dashed)
        # 正式套准请求下没有虚线提示，且歧义像元不可采信
        req2 = next(r for r in self.views["requests"] if r["id"] == "measure")
        ov2 = cr.render_overlay(self.catalog, "published", "mosaic", req2)
        for row in ov2["cells"]:
            for cell in row:
                self.assertIsNone(cell["hint"])
                if cell["candidates"] > 1:
                    self.assertFalse(cell["admissible"])

    def test_overlay_grid_covers_target_bounds(self):
        req = next(r for r in self.views["requests"] if r["id"] == "measure")
        ov = cr.render_overlay(self.catalog, "published", "mosaic", req)
        self.assertEqual((ov["grid"]["nx"], ov["grid"]["ny"]), (17, 10))
        tiles = ov["tiles"]
        self.assertTrue(tiles)
        self.assertEqual(len(tiles), 6 * 2)  # tile [3,7] -> 6x2 块


if __name__ == "__main__":
    unittest.main()
