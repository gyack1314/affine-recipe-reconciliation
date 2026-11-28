"""声明解析测试。"""
from pathlib import Path
import unittest

from coordrec import RecipeError
from coordrec.decls import parse_file, parse_text

ROOT = Path(__file__).resolve().parents[1]
DECL = ROOT / "inputs" / "declarations"


class ParserTest(unittest.TestCase):
    def test_parse_mosaic(self):
        parsed = parse_file(DECL / "mosaic.coords")
        self.assertEqual(len(parsed.spaces), 4)
        self.assertEqual(len(parsed.transforms), 5)
        self.assertEqual(len(parsed.maps), 1)
        left = next(s for s in parsed.spaces if s.id == "left")
        self.assertEqual(left.axes, ("+x", "+y"))
        self.assertEqual(left.origin, "center")
        self.assertEqual(left.bounds.to_list(), [0.0, 10.0, 0.0, 10.0])
        rlow = next(t for t in parsed.transforms if t.id == "Rlow")
        self.assertEqual(rlow.where, ((0.0, 5.0), None))
        self.assertEqual(rlow.matrix.a, 1.0)
        self.assertEqual(rlow.matrix.d, -1.0)
        self.assertEqual(rlow.error, 0.02)
        self.assertEqual(rlow.provenance.line, 6)

    def test_parse_multiline_override(self):
        parsed = parse_file(DECL / "revised.coords")
        self.assertEqual(len(parsed.overrides), 1)
        od = parsed.overrides[0]
        self.assertEqual(od.id, "Rhigh")
        self.assertEqual((od.src, od.dst), ("right", "fixture"))
        self.assertEqual(od.where, ((5.0, 10.0), None))
        self.assertEqual(od.matrix.tx, 7.2)
        self.assertEqual(od.provenance.line, 1)

    def test_where_with_two_axes(self):
        parsed = parse_text(
            "transform t: a -> b where x in [1,2) and y in [3,4.5) "
            "affine [1,0,0;0,1,0] error 0.1", "test")
        self.assertEqual(parsed.transforms[0].where, ((1.0, 2.0), (3.0, 4.5)))

    def test_comments_and_blank_lines(self):
        parsed = parse_text(
            "# 注释\n\nspace s axes(+x,+y) unit px origin corner "
            "bounds [0,1) x [0,1)  # 行尾注释\n", "test")
        self.assertEqual(len(parsed.spaces), 1)

    def test_rejects_garbage(self):
        with self.assertRaises(RecipeError):
            parse_text("hello world", "test")

    def test_rejects_bad_axes(self):
        with self.assertRaises(RecipeError):
            parse_text("space s axes(+x,+x) unit px origin corner "
                       "bounds [0,1) x [0,1)", "test")

    def test_rejects_bad_matrix(self):
        with self.assertRaises(RecipeError):
            parse_text("transform t: a -> b affine [1,0;0,1] error 0", "test")


if __name__ == "__main__":
    unittest.main()
