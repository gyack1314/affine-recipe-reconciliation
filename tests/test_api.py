"""入口与 CLI 测试。"""
import json
from pathlib import Path
import subprocess
import sys
import unittest

import coordrec as cr

ROOT = Path(__file__).resolve().parents[1]
INPUTS = ROOT / "inputs"


class ApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.views = cr.load_views(INPUTS / "views.json")
        cls.catalog = cr.catalog_from_views(cls.views,
                                            scans=INPUTS / "scans.json")

    def test_views_loaded(self):
        self.assertEqual({r["id"] for r in self.views["requests"]},
                         {"overview", "measure"})
        overview = next(r for r in self.views["requests"]
                        if r["id"] == "overview")
        self.assertEqual(overview["use"], "preview")
        self.assertEqual(overview["tolerance"], 0.75)
        self.assertTrue(overview["allow_ambiguous"])
        self.assertEqual(set(self.views["editions"]),
                         {"published", "recalibrated", "flattened"})
        self.assertEqual(len(self.views["points"]), 5)

    def test_run_request(self):
        req = next(r for r in self.views["requests"] if r["id"] == "measure")
        out = cr.run_request(self.catalog, "published", "mosaic", req,
                             points=self.views["points"])
        self.assertIn("overlay", out)
        self.assertEqual(len(out["points"]), 5)
        statuses = [p["status"] for p in out["points"]]
        self.assertEqual(statuses, ["formal", "preview", "preview",
                                    "formal", "blank"])

    def test_compile_report_contents(self):
        rep = cr.compile_report(self.catalog, "published")
        self.assertEqual(rep["edition"], "published")
        self.assertEqual(len(rep["routes"]), 4)
        kinds = {c["kind"] for c in rep["comparisons"]}
        self.assertEqual(kinds, {"interchangeable", "divergent"})
        self.assertEqual(rep["seams"][0]["kind"], "continuous")
        self.assertTrue(rep["overlaps"])
        # 来源文件带校验和，便于追溯
        self.assertTrue(all(len(s["sha256"]) == 64 for s in rep["sources"]))

    def test_results_json_serializable(self):
        req = next(r for r in self.views["requests"] if r["id"] == "measure")
        objs = [
            cr.query_point(self.catalog, "flattened", "mosaic", (12, 4),
                           tolerance=0.05),
            cr.reverse_lookup(self.catalog, "published", "mosaic", (11, 4)),
            cr.forward_map(self.catalog, "published", "mosaic", "right",
                           pixel=(6, 5)),
            cr.render_overlay(self.catalog, "recalibrated", "mosaic", req),
            cr.assess_impact(self.catalog, "published", "recalibrated",
                             "mosaic", tolerance=0.05),
            cr.inspect_point(self.catalog, ["published", "flattened"],
                             "mosaic", (12, 4)),
            cr.compile_report(self.catalog, "published"),
        ]
        for obj in objs:
            json.dumps(obj)


class CliTest(unittest.TestCase):
    def run_cli(self, *argv):
        return subprocess.run(
            [sys.executable, "-m", "coordrec", *argv],
            capture_output=True, text=True, encoding="utf-8",
            cwd=ROOT, check=True).stdout

    def test_cli_query(self):
        out = self.run_cli("query", "--views", "inputs/views.json",
                           "--scans", "inputs/scans.json",
                           "--edition", "published", "--map", "mosaic",
                           "--point", "12", "4", "--tolerance", "0.05")
        result = json.loads(out)
        self.assertEqual(result["status"], "formal")
        self.assertEqual(result["value"], 46)

    def test_cli_report(self):
        out = self.run_cli("report", "--views", "inputs/views.json",
                           "--edition", "recalibrated")
        report = json.loads(out)
        self.assertEqual(report["seams"][0]["kind"], "conflict")

    def test_cli_overlay_and_impact(self):
        out = self.run_cli("overlay", "--views", "inputs/views.json",
                           "--scans", "inputs/scans.json",
                           "--edition", "published",
                           "--map", "mosaic", "--request", "measure")
        overlay = json.loads(out)
        self.assertEqual(overlay["summary"]["blank"], 30)
        out = self.run_cli("impact", "--views", "inputs/views.json",
                           "--scans", "inputs/scans.json",
                           "--base", "published",
                           "--new", "recalibrated", "--map", "mosaic",
                           "--tolerance", "0.05")
        impact = json.loads(out)
        self.assertIn("downgraded", impact["summary"])

    def test_cli_declarations_mode(self):
        out = self.run_cli("query",
                           "--declarations", "inputs/declarations/mosaic.coords",
                           "--edition", "cli", "--map", "mosaic",
                           "--point", "1", "1")
        result = json.loads(out)
        self.assertEqual(result["status"], "formal")


if __name__ == "__main__":
    unittest.main()
