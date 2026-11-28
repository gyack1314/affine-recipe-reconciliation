"""版次管理测试：已发表版次不可变、影响评估、跨版次点击。"""
from pathlib import Path
import unittest

import coordrec as cr
from coordrec import RecipeError

ROOT = Path(__file__).resolve().parents[1]
INPUTS = ROOT / "inputs"


def make_catalog():
    views = cr.load_views(INPUTS / "views.json")
    return cr.catalog_from_views(views, scans=INPUTS / "scans.json"), views


class EditionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog, cls.views = make_catalog()

    def test_published_edition_stays_queryable(self):
        # 加载新校准后，已发表版次仍按当时实际对应关系回答
        r = cr.query_point(self.catalog, "published", "mosaic", (16.5, 8),
                           tolerance=0.05)
        self.assertEqual(r["status"], "blank")
        r2 = cr.query_point(self.catalog, "recalibrated", "mosaic", (16.5, 8),
                            tolerance=0.05)
        self.assertEqual(r2["status"], "formal")
        self.assertEqual(r2["chosen"]["pixel"], [9, 1])
        # published 的 Rhigh 仍是原矩阵
        recipe = self.catalog.recipe("published")
        zone = recipe.transforms["Rhigh"].zones[0]
        self.assertEqual(zone.matrix.tx, 17.0)

    def test_edition_names_unique(self):
        with self.assertRaisesRegex(RecipeError, "不可变"):
            cr.load_recipe(self.catalog, self.views["editions"]["published"],
                           "published")

    def test_impact_regions_classified(self):
        imp = cr.assess_impact(self.catalog, "published", "recalibrated",
                               "mosaic", tolerance=0.05)
        by_change = {}
        for region in imp["regions"]:
            by_change.setdefault(region["change"], []).append(region)
        # [12.2,14) 从正式降为预览（Rdirect 与新 Rhigh 分歧 0.2mm）
        down = by_change["downgraded"]
        self.assertEqual(len(down), 1)
        self.assertEqual(down[0]["rect"], [12.2, 14.0, 0.0, 9.0])
        self.assertEqual((down[0]["before"], down[0]["after"]),
                         ("formal", "preview"))
        # [14,17) 新增覆盖
        appeared = by_change["appeared"]
        self.assertEqual(appeared[0]["rect"], [14.0, 17.0, 0.0, 9.0])
        # 左片独占区不受影响
        unchanged = by_change["unchanged"]
        self.assertTrue(any(r["rect"][0] == 0.0 and r["rect"][2] == 0.0
                            for r in unchanged))
        # 起因声明可追溯到修订文件
        causes = {c["file"].split("/")[-1] for r in imp["regions"]
                  for c in r["causes"]}
        self.assertIn("revised.coords", causes)

    def test_impact_causes_name_override_and_original(self):
        imp = cr.assess_impact(self.catalog, "published", "recalibrated",
                               "mosaic", tolerance=0.05)
        down = next(r for r in imp["regions"] if r["change"] == "downgraded")
        ids = {(c["id"], c["file"].split("/")[-1]) for c in down["causes"]}
        self.assertIn(("override Rhigh", "revised.coords"), ids)
        self.assertIn(("Rhigh", "mosaic.coords"), ids)

    def test_inspect_point_lists_options_and_causes(self):
        insp = cr.inspect_point(self.catalog, ["published", "recalibrated"],
                                "mosaic", (12, 4), tolerance=0.05)
        self.assertFalse(insp["consistent"])
        for edition in ("published", "recalibrated"):
            options = insp["options"][edition]
            self.assertEqual(len(options), 1)
            self.assertEqual(options[0]["pixel"], [5, 5])
        cause_files = {c["file"].split("/")[-1]
                       for c in insp["divergence_causes"]}
        self.assertIn("revised.coords", cause_files)

    def test_inspect_point_flattened_gives_range(self):
        insp = cr.inspect_point(self.catalog, ["published", "flattened"],
                                "mosaic", (12, 4), tolerance=0.05)
        flat_opts = insp["options"]["flattened"]
        ranges = [o["pixel_range"] for o in flat_opts if o["pixel_range"]]
        self.assertEqual(ranges, [[[5, 9], [5, 5]]])

    def test_new_scan_plugs_in(self):
        # 新片与新坐标规则直接接入：追加空间+变换+地图即可编译查询
        import tempfile
        with tempfile.NamedTemporaryFile(
                "w", suffix=".coords", delete=False, encoding="utf-8") as f:
            f.write(
                "space left axes(+x,+y) unit px origin center "
                "bounds [0,10) x [0,10)\n"
                "space fixture axes(+x,+y) unit mm origin mark "
                "bounds [0,17) x [0,10)\n"
                "space display axes(+x,+y) unit mm origin mark "
                "bounds [0,17) x [0,10)\n"
                "space third axes(+x,+y) unit px origin corner "
                "bounds [0,4) x [0,4)\n"
                "transform L: left -> fixture affine [1,0,0;0,1,0] error 0.01\n"
                "transform T: third -> fixture affine [1,0,13;0,1,6] "
                "error 0.03\n"
                "transform flat: fixture -> display affine [1,0,0;0,1,0] "
                "error 0\n"
                "map combo from left,third to display\n")
            path = f.name
        catalog = cr.compile_recipe([path], edition="trial")
        r = cr.query_point(catalog, "trial", "combo", (14, 7),
                           tolerance=0.05)
        self.assertEqual(r["status"], "formal")
        self.assertEqual(r["chosen"]["source"], "third")
        self.assertEqual(r["chosen"]["pixel"], [1, 1])


if __name__ == "__main__":
    unittest.main()
