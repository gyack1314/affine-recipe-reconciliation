"""配方编译测试：空间/区域核对、override、路径比对、接缝。"""
from pathlib import Path
import unittest

import coordrec as cr
from coordrec import RecipeError
from coordrec.compiler import compile_edition

ROOT = Path(__file__).resolve().parents[1]
DECL = ROOT / "inputs" / "declarations"
MOSAIC = str(DECL / "mosaic.coords")
REVISED = str(DECL / "revised.coords")
SINGULAR = str(DECL / "singular.coords")


def compile_mosaic(extra=()):
    return compile_edition("test", [MOSAIC, *extra])


class CompileTest(unittest.TestCase):
    def test_routes_enumerated(self):
        recipe = compile_mosaic()
        routes = recipe.routes["mosaic"]
        chains = {r.key for r in routes}
        self.assertEqual(chains, {("L", "flat"), ("Rlow", "flat"),
                                  ("Rhigh", "flat"), ("Rdirect",)})
        by_chain = {r.key: r for r in routes}
        # 组合误差上界：局部上界沿路径传播
        self.assertAlmostEqual(by_chain[("L", "flat")].error, 0.01)
        self.assertAlmostEqual(by_chain[("Rlow", "flat")].error, 0.02)
        self.assertAlmostEqual(by_chain[("Rdirect",)].error, 0.02)

    def test_unknown_space_rejected(self):
        # 构造一个引用未声明空间的文件
        import tempfile
        with tempfile.NamedTemporaryFile(
                "w", suffix=".coords", delete=False, encoding="utf-8") as f:
            f.write("space a axes(+x,+y) unit px origin corner "
                    "bounds [0,1) x [0,1)\n"
                    "transform t: a -> ghost affine [1,0,0;0,1,0] error 0\n")
            path = f.name
        with self.assertRaisesRegex(RecipeError, "未声明的空间"):
            compile_edition("bad", [path])

    def test_override_replaces_zone_and_keeps_provenance(self):
        recipe = compile_mosaic([REVISED])
        tf = recipe.transforms["Rhigh"]
        self.assertEqual(len(tf.zones), 1)
        zone = tf.zones[0]
        self.assertEqual(zone.matrix.tx, 7.2)
        self.assertIn("revised.coords", zone.provenance.file)
        self.assertEqual(len(zone.replaced), 1)
        self.assertIn("mosaic.coords", zone.replaced[0].file)

    def test_override_unknown_transform_rejected(self):
        import tempfile
        with tempfile.NamedTemporaryFile(
                "w", suffix=".coords", delete=False, encoding="utf-8") as f:
            f.write("override Nope for right -> fixture where x in [0,1)\n"
                    "   affine [1,0,0;0,1,0] error 0\n")
            path = f.name
        with self.assertRaisesRegex(RecipeError, "找不到目标变换"):
            compile_edition("bad", [MOSAIC, path])

    def test_override_space_mismatch_rejected(self):
        import tempfile
        with tempfile.NamedTemporaryFile(
                "w", suffix=".coords", delete=False, encoding="utf-8") as f:
            f.write("override Rhigh for left -> fixture where x in [5,10)\n"
                    "   affine [1,0,0;0,1,0] error 0\n")
            path = f.name
        with self.assertRaisesRegex(RecipeError, "不一致"):
            compile_edition("bad", [MOSAIC, path])

    def test_path_interchangeability_whole_region(self):
        recipe = compile_mosaic()
        comps = {(tuple(c["routes"][0]), tuple(c["routes"][1])): c
                 for c in recipe.comparisons}
        # Rdirect 与 Rlow+flat 在源区域 [4,5) 上矩阵恒等：整段可互换
        key1 = (("Rlow", "flat"), ("Rdirect",))
        self.assertEqual(comps[key1]["kind"], "interchangeable")
        self.assertEqual(comps[key1]["region"], [4.0, 5.0, 0.0, 9.0])
        # Rdirect 与 Rhigh+flat 在 [5,7) 上分歧：不能按角点接近认定等价
        key2 = (("Rhigh", "flat"), ("Rdirect",))
        self.assertEqual(comps[key2]["kind"], "divergent")
        self.assertEqual(comps[key2]["region"], [5.0, 7.0, 0.0, 9.0])
        self.assertAlmostEqual(comps[key2]["max_discrepancy"], 4.0)

    def test_seam_continuous_vs_conflict(self):
        published = compile_mosaic()
        seam = published.seams[0]
        self.assertEqual(seam["kind"], "continuous")
        self.assertAlmostEqual(seam["gap"], 0.0)
        recal = compile_mosaic([REVISED])
        seam = recal.seams[0]
        self.assertEqual(seam["kind"], "conflict")
        self.assertAlmostEqual(seam["gap"], 0.2)
        self.assertTrue(seam["target_segments"])

    def test_singular_zone_marked(self):
        recipe = compile_mosaic([SINGULAR])
        tf = recipe.transforms["Rhigh"]
        self.assertIsNone(tf.zones[0].matrix.inverse())
        route = next(r for r in recipe.routes["mosaic"]
                     if r.key == ("Rhigh", "flat"))
        self.assertIsNone(route.matrix.inverse())
        # 奇异路径的目标有效区退化为线，且标记为不精确
        self.assertFalse(route.target_region.has_area)
        self.assertFalse(route.region_exact)

    def test_zone_region_clipped_not_expanded(self):
        import tempfile
        with tempfile.NamedTemporaryFile(
                "w", suffix=".coords", delete=False, encoding="utf-8") as f:
            f.write("space a axes(+x,+y) unit px origin corner "
                    "bounds [0,4) x [0,4)\n"
                    "space b axes(+x,+y) unit mm origin mark "
                    "bounds [0,4) x [0,4)\n"
                    "transform t: a -> b where x in [-2,10) "
                    "affine [1,0,0;0,1,0] error 0\n"
                    "map m from a to b\n")
            path = f.name
        recipe = compile_edition("clip", [path])
        route = recipe.routes["m"][0]
        # 有效区被裁剪到空间边界，绝不扩大
        self.assertEqual(route.source_region.to_list(), [0.0, 4.0, 0.0, 4.0])
        self.assertTrue(any("裁剪" in d for d in recipe.diagnostics))

    def test_coverage_overlaps_recorded(self):
        recipe = compile_mosaic()
        self.assertTrue(recipe.overlaps)
        # 折叠变换在显示空间产生同源重叠（重复坐标）
        sources = {tuple(o["sources"]) for o in recipe.overlaps}
        self.assertIn(("right", "right"), sources)


if __name__ == "__main__":
    unittest.main()
