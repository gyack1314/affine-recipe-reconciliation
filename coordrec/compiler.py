"""配方编译：核对空间与区域、叠加替换声明、枚举路径并做整段比对。

编译期保证：
- 变换引用的空间必须已声明；分区区域裁剪到空间边界（绝不扩大有效区）。
- override 必须指明已存在的变换与一致的空间对；被替换区域的来源保留在
  对应分区的 replaced 字段中。
- 同一地图同一源空间存在多条路径时，按源空间重叠区域整段比对：
  组合矩阵恒等才判定“可互换”；否则报告分歧区域与最大偏差
  （偏差的度量用角点极值，但等价的认定绝不依赖角点数值接近）。
- 相邻分区共用一条边时，检查两侧矩阵在整条共享边上的位置差：
  不相容则记为冲突缝，绝不生成平均点。
"""
from __future__ import annotations

from dataclasses import replace
import itertools

from .decls import parse_file
from .model import (Affine, EPS, MapDecl, Recipe, RecipeError, Rect,
                    Route, RouteStep, Space, Transform, Zone)


def _zone_region(where, bounds, prov, diagnostics):
    """把 where 子句落成源空间中的区域；裁剪到空间边界并记录。"""
    (xx, yy) = where
    declared = Rect(xx[0] if xx else bounds.x0, xx[1] if xx else bounds.x1,
                    yy[0] if yy else bounds.y0, yy[1] if yy else bounds.y1)
    region = declared.intersect(bounds)
    if region is None or not region.has_area:
        diagnostics.append(f"{prov}: 分区区域与空间边界无交，已忽略")
        return None
    if region != declared:
        diagnostics.append(f"{prov}: 分区区域已裁剪到空间边界（不扩大有效区）")
    return region


def build_recipe(edition, parsed_files):
    """把有序的声明文件编译为一个版次的配方。"""
    spaces = {}
    transforms = {}
    maps = {}
    diagnostics = []

    for pf in parsed_files:
        for sd in pf.spaces:
            old = spaces.get(sd.id)
            if old is not None:
                if (old.axes, old.unit, old.origin, old.bounds) != (
                        sd.axes, sd.unit, sd.origin, sd.bounds):
                    raise RecipeError(
                        f"{sd.provenance}: 空间 {sd.id} 与 "
                        f"{old.provenance} 的声明不一致")
                diagnostics.append(f"{sd.provenance}: 空间 {sd.id} 重复声明（内容一致，忽略）")
                continue
            spaces[sd.id] = Space(sd.id, sd.axes, sd.unit, sd.origin,
                                  sd.bounds, sd.provenance)
        for td in pf.transforms:
            src = spaces.get(td.src)
            dst = spaces.get(td.dst)
            if src is None or dst is None:
                raise RecipeError(
                    f"{td.provenance}: 变换 {td.id} 引用了未声明的空间"
                    f"（{td.src} -> {td.dst}）")
            region = _zone_region(td.where, src.bounds, td.provenance, diagnostics)
            if region is None:
                continue
            zone = Zone(region, td.matrix, td.error, td.provenance)
            old = transforms.get(td.id)
            if old is not None:
                if old.src != td.src or old.dst != td.dst:
                    raise RecipeError(
                        f"{td.provenance}: 变换 {td.id} 的空间对与 "
                        f"{old.provenance} 不一致")
                transforms[td.id] = replace(old, zones=old.zones + (zone,))
            else:
                transforms[td.id] = Transform(
                    td.id, td.src, td.dst, (zone,), td.provenance)
        for od in pf.overrides:
            tf = transforms.get(od.id)
            if tf is None:
                raise RecipeError(
                    f"{od.provenance}: override 找不到目标变换 {od.id}")
            if tf.src != od.src or tf.dst != od.dst:
                raise RecipeError(
                    f"{od.provenance}: override 的空间对 {od.src} -> {od.dst} "
                    f"与变换 {od.id} 声明的 {tf.src} -> {tf.dst} 不一致")
            region = _zone_region(od.where, spaces[od.src].bounds,
                                  od.provenance, diagnostics)
            if region is None:
                continue
            kept = []
            replaced = []
            for zone in tf.zones:
                inter = zone.region.intersect(region)
                if inter is not None and inter.has_area:
                    replaced.append(zone.provenance)
                    kept.extend(Zone(r, zone.matrix, zone.error,
                                     zone.provenance, zone.replaced)
                                for r in zone.region.subtract(region))
                else:
                    kept.append(zone)
            if not replaced:
                diagnostics.append(
                    f"{od.provenance}: override 区域与原有分区无交，按新增分区处理")
            kept.append(Zone(region, od.matrix, od.error, od.provenance,
                             replaced=tuple(replaced)))
            transforms[od.id] = replace(tf, zones=tuple(kept))
        for md in pf.maps:
            if md.id in maps:
                raise RecipeError(f"{md.provenance}: 地图 {md.id} 重复声明")
            for sid in md.sources + (md.target,):
                if sid not in spaces:
                    raise RecipeError(
                        f"{md.provenance}: 地图 {md.id} 引用了未声明的空间 {sid}")
            maps[md.id] = MapDecl(md.id, md.sources, md.target, md.provenance)

    routes = {}
    for md in maps.values():
        routes[md.id] = _build_routes(md, spaces, transforms, diagnostics)
    comparisons = _compare_routes(maps, routes)
    seams = _check_seams(maps, routes)
    overlaps = _coverage_overlaps(maps, routes)
    return Recipe(edition, spaces, transforms, maps, routes, comparisons,
                  seams, overlaps, diagnostics,
                  tuple((pf.path, pf.sha256) for pf in parsed_files))


def _build_routes(map_decl, spaces, transforms, diagnostics):
    graph = {}
    for tf in transforms.values():
        graph.setdefault(tf.src, []).append(tf)
    routes = []
    for source in map_decl.sources:
        for path in _enumerate_paths(graph, source, map_decl.target,
                                     len(transforms)):
            combos = itertools.product(*[tf.zones for tf in path])
            for combo in combos:
                route = _build_route(map_decl, source, spaces, path, combo)
                if route is not None:
                    routes.append(route)
                else:
                    chain = "∘".join(tf.id for tf in path)
                    diagnostics.append(
                        f"地图 {map_decl.id}: 路径 {source} -[{chain}]-> "
                        f"{map_decl.target} 的有效区域为空，未纳入")
        if not any(r.source == source for r in routes):
            diagnostics.append(
                f"地图 {map_decl.id}: 源空间 {source} 没有到达 "
                f"{map_decl.target} 的可用路径")
    return routes


def _enumerate_paths(graph, source, target, depth_cap):
    paths = []

    def dfs(current, path, visited):
        if current == target:
            if path:
                paths.append(path)
            return
        for tf in graph.get(current, []):
            if tf.dst in visited or len(path) >= depth_cap:
                continue
            dfs(tf.dst, path + [tf], visited | {tf.dst})

    dfs(source, [], {source})
    return paths


def _build_route(map_decl, source, spaces, path, combo):
    matrix = Affine.identity()
    error = 0.0
    steps = []
    for tf, zone in zip(path, combo):
        # 误差上界：前段误差经本步线性部分缩放，再累加本步局部上界
        error = error * zone.matrix.operator_norm() + zone.error
        matrix = zone.matrix.compose(matrix)
        steps.append(RouteStep(tf.id, tf.src, tf.dst, zone))

    # 源空间有效区域：把各步的分区区域与目标侧边界逐步拉回
    src_region = spaces[source].bounds
    exact = True
    composed = Affine.identity()
    for tf, zone in zip(path, combo):
        inv = composed.inverse()
        if inv is None:
            exact = False
        else:
            pulled, ex = inv.image_rect(zone.region)
            exact = exact and ex
            src_region = src_region.intersect(pulled)
            if src_region is None or not src_region.has_area:
                return None
        composed = zone.matrix.compose(composed)
        back = composed.inverse()
        if back is None:
            exact = False
        else:
            pulled_b, exb = back.image_rect(spaces[tf.dst].bounds)
            exact = exact and exb
            src_region = src_region.intersect(pulled_b)
            if src_region is None or not src_region.has_area:
                return None

    # 目标空间有效区域：正向线程（可能因奇异塌缩而退化）
    region = spaces[source].bounds
    for tf, zone in zip(path, combo):
        region = region.intersect(zone.region)
        if region is None:
            return None
        img, ex = zone.matrix.image_rect(region)
        exact = exact and ex
        region = img.intersect(spaces[tf.dst].bounds)
        if region is None:
            return None

    return Route(map_decl.id, source, map_decl.target, tuple(steps),
                 src_region, region, exact, matrix, error)


def _compare_routes(maps, routes):
    """同一地图同一源空间的路径两两比对：整段可互换或整段分歧。"""
    out = []
    for md in maps.values():
        for source in md.sources:
            mine = [r for r in routes[md.id] if r.source == source]
            for r1, r2 in itertools.combinations(mine, 2):
                overlap = r1.source_region.intersect(r2.source_region)
                if overlap is None or not overlap.has_area:
                    continue
                decls = sorted({str(p) for p in r1.declarations + r2.declarations})
                if r1.matrix == r2.matrix:
                    out.append({
                        "map": md.id, "source": source,
                        "routes": [list(r1.key), list(r2.key)],
                        "kind": "interchangeable",
                        "region": overlap.to_list(),
                        "max_discrepancy": 0.0,
                        "errors": [r1.error, r2.error],
                        "declarations": decls,
                        "note": "组合矩阵恒等，整段区域可互换",
                    })
                else:
                    # 仿射之差仍仿射，矩形上的最大偏差在角点取得（用于度量，
                    # 不用于等价认定）。
                    disc = max(_dist(r1.matrix.apply(x, y), r2.matrix.apply(x, y))
                               for x, y in overlap.corners())
                    out.append({
                        "map": md.id, "source": source,
                        "routes": [list(r1.key), list(r2.key)],
                        "kind": "divergent",
                        "region": overlap.to_list(),
                        "max_discrepancy": disc,
                        "errors": [r1.error, r2.error],
                        "declarations": decls,
                        "note": "组合矩阵不同，整段区域不可互换",
                    })
    return out


def _check_seams(maps, routes):
    """相邻分区共享一条边时，核对两侧矩阵在整条边上的位置是否相容。"""
    out = []
    for md in maps.values():
        for source in md.sources:
            mine = [r for r in routes[md.id] if r.source == source]
            for r1, r2 in itertools.combinations(mine, 2):
                edge = r1.source_region.shared_edge(r2.source_region)
                if edge is None:
                    continue
                orient, pos, lo, hi = edge
                p1 = (pos, lo) if orient == "v" else (lo, pos)
                p2 = (pos, hi) if orient == "v" else (hi, pos)
                gap = max(_dist(r1.matrix.apply(*p1), r2.matrix.apply(*p1)),
                          _dist(r1.matrix.apply(*p2), r2.matrix.apply(*p2)))
                decls = sorted({str(p) for p in r1.declarations + r2.declarations})
                kind = "continuous" if gap <= EPS else "conflict"
                entry = {
                    "map": md.id, "source": source,
                    "routes": [list(r1.key), list(r2.key)],
                    "edge": [orient, pos, lo, hi],
                    "kind": kind,
                    "gap": gap,
                    "declarations": decls,
                    "note": ("两侧矩阵在共享边上位置一致"
                             if kind == "continuous" else
                             "两侧矩阵在共享边上给出不相容位置；"
                             "按左闭右开约定归属，不做平均"),
                    "target_segments": [],
                }
                if kind == "conflict":
                    entry["target_segments"] = [
                        [list(r1.matrix.apply(*p1)), list(r1.matrix.apply(*p2))],
                        [list(r2.matrix.apply(*p1)), list(r2.matrix.apply(*p2))],
                    ]
                out.append(entry)
    return out


def _coverage_overlaps(maps, routes):
    """目标空间中被多条路径覆盖的区域（可能出现重复坐标，信息性记录）。"""
    out = []
    for md in maps.values():
        mine = routes[md.id]
        for r1, r2 in itertools.combinations(mine, 2):
            region = r1.target_region.intersect(r2.target_region)
            if region is None or not region.has_area:
                continue
            out.append({
                "map": md.id,
                "routes": [list(r1.key), list(r2.key)],
                "sources": [r1.source, r2.source],
                "region": region.to_list(),
                "declarations": sorted({str(p) for p in r1.declarations + r2.declarations}),
            })
    return out


def _dist(p, q):
    return ((p[0] - q[0]) ** 2 + (p[1] - q[1]) ** 2) ** 0.5


def compile_edition(edition, files):
    """从声明文件路径列表编译一个版次。"""
    return build_recipe(edition, [parse_file(f) for f in files])
