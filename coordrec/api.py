"""对外可调用入口：编译、加载新配方、逐点查询、批量叠图、版次评估。

典型用法：

    import coordrec as cr

    catalog = cr.compile_recipe(["declarations/mosaic.coords"],
                                scans="scans.json", edition="published")
    cr.load_recipe(catalog, ["declarations/mosaic.coords",
                             "declarations/revised.coords"],
                   edition="recalibrated")

    cr.query_point(catalog, "published", "mosaic", (11, 4),
                   use="registration", tolerance=0.05)
    cr.reverse_lookup(catalog, "flattened", "mosaic", (12, 4))
    cr.render_overlay(catalog, "recalibrated", "mosaic", request)
    cr.assess_impact(catalog, "published", "recalibrated", "mosaic",
                     tolerance=0.05)
"""
from __future__ import annotations

import json
from pathlib import Path

from . import engine as _engine
from . import overlay as _overlay
from .compiler import compile_edition
from .editions import Catalog, assess_impact, inspect_point
from .model import RecipeError, ScanStore

__all__ = [
    "Catalog", "RecipeError", "ScanStore",
    "compile_recipe", "load_recipe", "load_scans", "load_views",
    "catalog_from_views", "query_point", "reverse_lookup", "forward_map",
    "render_overlay", "assess_impact", "inspect_point", "compile_report",
    "run_request",
]


def load_scans(path):
    """加载扫描片栅格数据（稀疏三元组 JSON）。"""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return ScanStore.from_dict(data)


def compile_recipe(files, scans=None, edition="base"):
    """编译一组声明文件为一个版次，返回 Catalog。

    files: 声明文件路径列表（按叠加顺序）；scans: 扫描数据路径或 ScanStore。
    """
    store = scans if isinstance(scans, ScanStore) else (
        load_scans(scans) if scans else None)
    catalog = Catalog(scans=store)
    catalog.add(compile_edition(edition, [str(f) for f in files]))
    return catalog


def load_recipe(catalog, files, edition):
    """把新配方（声明文件列表）作为新版次加入目录；已有版次不受影响。"""
    return catalog.add(compile_edition(edition, [str(f) for f in files]))


def load_views(path):
    """加载视图请求文件（requests / points / editions）。"""
    path = Path(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    base = path.parent
    requests = []
    for req in data.get("requests", []):
        use = req.get("use")
        if use not in ("preview", "registration"):
            raise RecipeError(f"视图请求 {req.get('id')!r} 的用途非法：{use!r}")
        tile = req.get("tile")
        if tile is not None and (len(tile) != 2 or tile[0] <= 0 or tile[1] <= 0):
            raise RecipeError(f"视图请求 {req.get('id')!r} 的 tile 非法：{tile}")
        requests.append({
            "id": req["id"],
            "use": use,
            "tolerance": req.get("tolerance_mm"),
            "allow_ambiguous": bool(req.get("allow_ambiguous", False)),
            "tile": list(tile) if tile else None,
        })
    points = [tuple(map(float, p)) for p in data.get("points", [])]
    editions = {name: [str(base / f) for f in files]
                for name, files in data.get("editions", {}).items()}
    return {"requests": requests, "points": points, "editions": editions}


def catalog_from_views(views, scans=None):
    """按视图文件中的 editions 定义编译全部版次。"""
    store = scans if isinstance(scans, ScanStore) else (
        load_scans(scans) if scans else None)
    catalog = Catalog(scans=store)
    for name, files in views["editions"].items():
        load_recipe(catalog, files, name)
    return catalog


def query_point(catalog, edition, map_id, point, use="registration",
                tolerance=None, allow_ambiguous=False):
    """逐点查询（观察台点击定位）。"""
    recipe = catalog.recipe(edition)
    return _engine.query_point(recipe, map_id, point, use, tolerance,
                               allow_ambiguous, catalog.scans)


def reverse_lookup(catalog, edition, map_id, point):
    """反查：目标坐标 -> 全部候选原片与原像素（含范围）。"""
    recipe = catalog.recipe(edition)
    return _engine.reverse_lookup(recipe, map_id, point, catalog.scans)


def forward_map(catalog, edition, map_id, source, pixel=None, coord=None):
    """正向映射：原片像素/坐标 -> 各路径给出的目标位置。"""
    recipe = catalog.recipe(edition)
    return _engine.forward_map(recipe, map_id, source, pixel, coord,
                               catalog.scans)


def render_overlay(catalog, edition, map_id, request):
    """批量生成叠图（工作站整片栅格映射）。"""
    recipe = catalog.recipe(edition)
    return _overlay.render_overlay(recipe, map_id, request, catalog.scans)


def run_request(catalog, edition, map_id, request, points=None):
    """按一个视图请求出图并对给定点逐点查询。"""
    out = {"overlay": render_overlay(catalog, edition, map_id, request)}
    if points is not None:
        out["points"] = [
            query_point(catalog, edition, map_id, p,
                        use=request.get("use", "registration"),
                        tolerance=request.get("tolerance"),
                        allow_ambiguous=request.get("allow_ambiguous", False))
            for p in points
        ]
    return out


def compile_report(catalog, edition, map_id=None):
    """编译报告：路径、整段比对、接缝、覆盖重叠与诊断。"""
    recipe = catalog.recipe(edition)
    routes = []
    for mid, rs in recipe.routes.items():
        if map_id and mid != map_id:
            continue
        for r in rs:
            routes.append({
                "map": mid,
                "source": r.source,
                "chain": list(r.key),
                "source_region": r.source_region.to_list(),
                "target_region": r.target_region.to_list(),
                "region_exact": r.region_exact,
                "error": r.error,
                "declarations": [p.to_dict() for p in r.declarations],
            })
    filt = (lambda items: [x for x in items if not map_id or x.get("map") == map_id])
    return {
        "edition": recipe.edition,
        "sources": [{"file": f, "sha256": h} for f, h in recipe.sources],
        "spaces": {sid: {
            "axes": list(s.axes), "unit": s.unit, "origin": s.origin,
            "bounds": s.bounds.to_list(),
            "declared_at": str(s.provenance),
        } for sid, s in recipe.spaces.items()},
        "routes": routes,
        "comparisons": filt(recipe.comparisons),
        "seams": filt(recipe.seams),
        "overlaps": filt(recipe.overlaps),
        "diagnostics": list(recipe.diagnostics),
    }
