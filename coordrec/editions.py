"""版次管理：已发表版次不可变；替换校准后评估各区域的可信级别变化。

- Catalog 按名称保存编译后的版次；新增版次不影响已有版次，
  已发表的图始终可按当时实际对应关系查询。
- assess_impact 把目标空间切成基本区域，逐区域用逐点查询判定
  两个版次的状态，给出“仍可正式测量 / 降为预览 / 新增覆盖 / 失去覆盖”
  的分类，并列出导致分歧的配方声明（含替换声明与其替换掉的原文）。
- inspect_point 对应观察台点击：给出各版次下可选的原片、原像素
  （或范围）以及导致分歧的声明。
"""
from __future__ import annotations

from .engine import query_point
from .model import RecipeError, Rect


class Catalog:
    """一组命名版次 + 共享的扫描数据。"""

    def __init__(self, scans=None):
        self._recipes = {}
        self.scans = scans

    @property
    def editions(self):
        return list(self._recipes)

    def add(self, recipe):
        if recipe.edition in self._recipes:
            raise RecipeError(f"版次 {recipe.edition} 已存在（版次不可变）")
        self._recipes[recipe.edition] = recipe
        return recipe

    def recipe(self, edition):
        if edition not in self._recipes:
            raise RecipeError(f"未知版次 {edition}（现有：{sorted(self._recipes)}）")
        return self._recipes[edition]


def _query_marks(result):
    """查询结果中实际用到的声明标识。"""
    marks = set()
    for cand in result["candidates"]:
        for d in cand["declarations"]:
            marks.add((d["id"], d["file"], d["line"]))
    return marks


def _route_marks(recipe, map_id, rect):
    """有效区触及 rect 的路径所涉及的声明标识。"""
    marks = set()
    for route in recipe.routes.get(map_id, []):
        if route.target_region.touches(rect):
            for p in route.declarations:
                marks.add((p.label, p.file, p.line))
    return marks


def _cause_dicts(recipes, marks):
    """把声明标识还原为带来源的字典，并闭包上替换关系。

    若某分区的原声明在起因集中，则替换它的 override 也是起因；反之亦然。
    """
    closure = set(marks)
    changed = True
    while changed:
        changed = False
        for recipe in recipes:
            for tf in recipe.transforms.values():
                for zone in tf.zones:
                    own = (zone.provenance.label, zone.provenance.file,
                           zone.provenance.line)
                    old = {(p.label, p.file, p.line) for p in zone.replaced}
                    if (own in closure or old & closure) and not own in closure:
                        closure.add(own)
                        changed = True
                    closure |= old
    out = {}
    for recipe in recipes:
        for tf in recipe.transforms.values():
            for zone in tf.zones:
                for p in (zone.provenance,) + tuple(zone.replaced):
                    mark = (p.label, p.file, p.line)
                    if mark in closure:
                        out[mark] = p.to_dict()
    return sorted(out.values(), key=lambda d: (d["file"], d["line"]))


def _status_change(before, after):
    if before == after:
        return "unchanged"
    if before == "blank":
        return "appeared"
    if after == "blank":
        return "vanished"
    order = {"blank": 0, "preview": 1, "formal": 2}
    return "downgraded" if order[after] < order[before] else "upgraded"


def _signature(result):
    """查询结果的对应关系签名：状态 + 全部候选（原片、像素或范围）。"""
    return (result["status"],
            tuple((c["source"],
                   tuple(c["pixel"]) if c["pixel"] is not None else None,
                   (tuple(c["pixel_range"][0]), tuple(c["pixel_range"][1]))
                   if c["pixel_range"] is not None else None)
                  for c in result["candidates"]))


def assess_impact(catalog, base, new, map_id, use="registration",
                  tolerance=None, allow_ambiguous=False):
    """对比两个版次在目标空间各区域的可信级别。"""
    rb = catalog.recipe(base)
    rn = catalog.recipe(new)
    if map_id not in rb.maps or map_id not in rn.maps:
        raise RecipeError(f"两个版次都必须声明地图 {map_id}")
    bounds = rb.spaces[rb.maps[map_id].target].bounds

    xs, ys = {bounds.x0, bounds.x1}, {bounds.y0, bounds.y1}
    for recipe in (rb, rn):
        for route in recipe.routes.get(map_id, []):
            r = route.target_region
            xs.update(v for v in (r.x0, r.x1) if bounds.x0 < v < bounds.x1)
            ys.update(v for v in (r.y0, r.y1) if bounds.y0 < v < bounds.y1)
    xs, ys = sorted(xs), sorted(ys)

    # 逐基本区域分类（区域中心用逐点查询判定，与点击约定一致）
    grid = {}
    for iy in range(len(ys) - 1):
        for ix in range(len(xs) - 1):
            rect = Rect(xs[ix], xs[ix + 1], ys[iy], ys[iy + 1])
            cx, cy = rect.center()
            qb = query_point(rb, map_id, (cx, cy), use, tolerance,
                             allow_ambiguous, catalog.scans)
            qn = query_point(rn, map_id, (cx, cy), use, tolerance,
                             allow_ambiguous, catalog.scans)
            change = _status_change(qb["status"], qn["status"])
            if change == "unchanged" and _signature(qb) != _signature(qn):
                change = "changed"
            marks_b = _route_marks(rb, map_id, rect)
            marks_n = _route_marks(rn, map_id, rect)
            causes = tuple(sorted(marks_b ^ marks_n))
            grid[(ix, iy)] = (qb["status"], qn["status"], change, causes)

    regions = _merge_regions(grid, xs, ys)
    for region in regions:
        region["causes"] = _cause_dicts((rb, rn), set(region.pop("cause_marks")))
    summary = {}
    for region in regions:
        summary[region["change"]] = summary.get(region["change"], 0) + 1
    return {
        "base": base, "new": new, "map": map_id,
        "use": use, "tolerance": tolerance,
        "regions": regions,
        "summary": summary,
    }


def _merge_regions(grid, xs, ys):
    """把基本区域按 (前状态, 后状态, 变化, 起因) 合并为大矩形。"""
    nx, ny = len(xs) - 1, len(ys) - 1
    runs = []
    for iy in range(ny):
        ix = 0
        while ix < nx:
            key = grid[(ix, iy)]
            jx = ix + 1
            while jx < nx and grid[(jx, iy)] == key:
                jx += 1
            runs.append([ix, jx, iy, iy + 1, key])
            ix = jx
    merged = True
    while merged:
        merged = False
        for a in list(runs):
            for b in list(runs):
                if (a[0], a[1], a[4]) == (b[0], b[1], b[4]) and a[3] == b[2]:
                    a[3] = b[3]
                    runs.remove(b)
                    merged = True
                    break
            if merged:
                break
    regions = []
    for ix0, ix1, iy0, iy1, (before, after, change, causes) in runs:
        regions.append({
            "rect": [xs[ix0], xs[ix1], ys[iy0], ys[iy1]],
            "before": before,
            "after": after,
            "change": change,
            "cause_marks": set(causes),
        })
    return regions


def inspect_point(catalog, editions, map_id, point, use="registration",
                  tolerance=None, allow_ambiguous=False):
    """观察台点击：给出各版次下可选的原片、原像素范围与分歧声明。"""
    results = {}
    options = {}
    for edition in editions:
        recipe = catalog.recipe(edition)
        res = query_point(recipe, map_id, point, use, tolerance,
                          allow_ambiguous, catalog.scans)
        results[edition] = res
        options[edition] = [{
            "source": c["source"],
            "pixel": c["pixel"],
            "pixel_range": c["pixel_range"],
            "value": c["value"],
            "value_status": c["value_status"],
            "inverse": c["inverse"],
        } for c in res["candidates"]]

    marks = {ed: _query_marks(res) for ed, res in results.items()}
    all_marks = set().union(*marks.values()) if marks else set()
    common = set.intersection(*marks.values()) if marks else set()
    divergent = all_marks - common
    signatures = {ed: _signature(res) for ed, res in results.items()}
    consistent = len(set(signatures.values())) <= 1
    return {
        "map": map_id,
        "point": [float(point[0]), float(point[1])],
        "use": use,
        "tolerance": tolerance,
        "consistent": consistent,
        "options": options,
        "results": results,
        "divergence_causes": _cause_dicts(
            [catalog.recipe(ed) for ed in editions], divergent),
    }
