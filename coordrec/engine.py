"""逐点查询、反查与正向映射。

所有判定只依赖逐点约定（左闭右开区域 + 原点约定的像素换算），
批量叠图复用同一套函数，保证边界像素判定一致。

查询结果（JSON 友好的 dict）：
- status: "formal"（可用于正式套准）/ "preview"（仅供预览）/ "blank"（空白标记）
- admissible: 是否可作为正式套准的唯一证据
- hint: "dashed" 表示预览用途下允许以虚线提示继续显示
- candidates: 全部候选来源（原片、原像素或原像素范围、路径、声明来源、误差）
"""
from __future__ import annotations

from .model import (EPS, RecipeError, line_rect_segment, points_close)


def _preimage_segment(matrix, region, point):
    """奇异矩阵：求 point 在区域内的原像。返回 ((x1,y1),(x2,y2)) 或 None。"""
    qx, qy = point
    if matrix.rank() == 0:
        # 像塌缩为单点：命中则原像为整个分区区域
        if points_close((qx, qy), (matrix.tx, matrix.ty)):
            return ((region.x0, region.y0), (region.x1, region.y1))
        return None
    rows = [(matrix.a, matrix.b, qx - matrix.tx),
            (matrix.c, matrix.d, qy - matrix.ty)]
    r1, r2 = rows
    n1 = r1[0] != 0 or r1[1] != 0
    n2 = r2[0] != 0 or r2[1] != 0
    if n1 and n2:
        k = r2[0] / r1[0] if r1[0] != 0 else r2[1] / r1[1]
        if abs(r2[1] - k * r1[1]) > EPS or abs(r2[2] - k * r1[2]) > EPS:
            return None
        line = r1
    elif n1:
        if abs(r2[2]) > EPS:
            return None
        line = r1
    else:
        if abs(r1[2]) > EPS:
            return None
        line = r2
    return line_rect_segment(line[0], line[1], line[2], region)


def _range_hit(recipe, route, step, segment, scans):
    """首步变换无逆：原像为源空间中的一段（或一片），给出原像素范围。"""
    src = recipe.spaces[route.source]
    (x1, y1), (x2, y2) = segment
    hit = {
        "source": src.id,
        "coord": None,
        "pixel": None,
        "pixel_range": None,
        "segment": [[x1, y1], [x2, y2]],
        "value": None,
        "value_status": "no-pixel-space",
        "values": [],
        "route": list(route.key),
        "route_index": None,
        "declarations": [p.to_dict() for p in route.declarations],
        "error": route.error,
        "inverse": "none",
        "notes": ["变换无逆，原像素为范围而非唯一点"],
    }
    if src.origin in ("corner", "center"):
        # 端点位于区域右/上边界时向内收缩 EPS，避免把相邻像素算入范围
        dx, dy = x2 - x1, y2 - y1
        nudged = (x2 - EPS * (1 if dx > 0 else (-1 if dx < 0 else 0)),
                  y2 - EPS * (1 if dy > 0 else (-1 if dy < 0 else 0)))
        i1, j1 = src.coord_to_pixel(x1, y1)
        i2, j2 = src.coord_to_pixel(*nudged)
        rng = ((min(i1, i2), max(i1, i2)), (min(j1, j2), max(j1, j2)))
        hit["pixel_range"] = [list(rng[0]), list(rng[1])]
        if scans is not None and src.id in scans.sizes:
            w, h = scans.sizes[src.id]
            values = []
            for i in range(max(rng[0][0], 0), min(rng[0][1], w - 1) + 1):
                for j in range(max(rng[1][0], 0), min(rng[1][1], h - 1) + 1):
                    st, v = scans.lookup(src.id, i, j)
                    values.append({"pixel": [i, j], "value": v, "value_status": st})
            hit["values"] = values
            hit["value_status"] = "range"
    return hit


def _reverse_route(recipe, route, point, scans, route_index):
    """沿一条路径把目标点拉回源空间。未覆盖返回 None。"""
    x, y = point
    if not recipe.spaces[route.target].bounds.contains_point(x, y):
        return None
    px, py = x, y
    steps = route.steps
    for idx in range(len(steps) - 1, -1, -1):
        step = steps[idx]
        inv = step.zone.matrix.inverse()
        if inv is None:
            segment = _preimage_segment(step.zone.matrix, step.zone.region, (px, py))
            if segment is None:
                return None
            if idx != 0:
                hit = _range_hit(recipe, route, step, segment, scans)
                hit["coord"] = None
                hit["pixel"] = None
                hit["pixel_range"] = None
                hit["segment"] = None
                hit["values"] = []
                hit["value_status"] = "unreachable"
                hit["notes"] = ["链中间存在无逆变换，无法继续反查；来源已保留"]
                hit["route_index"] = route_index
                return hit
            hit = _range_hit(recipe, route, step, segment, scans)
            hit["route_index"] = route_index
            return hit
        px, py = inv.apply(px, py)
        if not step.zone.region.contains_point(px, py):
            return None
    src = recipe.spaces[route.source]
    if not src.bounds.contains_point(px, py):
        return None
    hit = {
        "source": src.id,
        "coord": [px, py],
        "pixel": None,
        "pixel_range": None,
        "segment": None,
        "value": None,
        "value_status": "no-pixel-space",
        "values": [],
        "route": list(route.key),
        "route_index": route_index,
        "declarations": [p.to_dict() for p in route.declarations],
        "error": route.error,
        "inverse": "unique",
        "notes": [],
    }
    if src.origin in ("corner", "center"):
        i, j = src.coord_to_pixel(px, py)
        hit["pixel"] = [i, j]
        if scans is not None:
            st, v = scans.lookup(src.id, i, j)
            hit["value"] = v
            hit["value_status"] = st
    return hit


def _on_conflict_seam(recipe, map_id, point):
    for seam in recipe.seams:
        if seam["map"] != map_id or seam["kind"] != "conflict":
            continue
        for seg in seam["target_segments"]:
            (x1, y1), (x2, y2) = seg
            # 点到线段距离
            dx, dy = x2 - x1, y2 - y1
            length2 = dx * dx + dy * dy
            if length2 == 0:
                close = points_close(point, (x1, y1))
            else:
                t = ((point[0] - x1) * dx + (point[1] - y1) * dy) / length2
                t = max(0.0, min(1.0, t))
                close = points_close(point, (x1 + t * dx, y1 + t * dy))
            if close:
                return seam
    return None


def _classify(recipe, map_id, point, hits, use, tolerance, allow_ambiguous):
    map_decl = recipe.maps[map_id]
    if not hits:
        return {
            "status": "blank", "admissible": False, "hint": None,
            "value": None, "value_status": "none", "chosen": None,
            "candidates": [], "inverse": "none",
            "reasons": ["目标坐标超出资料覆盖（空白标记）"],
            "divergence": [],
        }

    groups = {}
    for h in hits:
        key = (h["source"],
               tuple(h["pixel"]) if h["pixel"] is not None else None,
               (tuple(h["pixel_range"][0]), tuple(h["pixel_range"][1]))
               if h["pixel_range"] is not None else None)
        groups.setdefault(key, []).append(h)

    multi_route = len({tuple(h["route"]) for h in hits}) > 1
    candidates = []
    for (source, pixel, prange), hs in groups.items():
        coords = [tuple(h["coord"]) for h in hs if h["coord"] is not None]
        consistent = bool(coords) and all(points_close(c, coords[0]) for c in coords)
        errors = [h["error"] for h in hs if h["error"] is not None]
        decls = []
        for h in hs:
            for d in h["declarations"]:
                mark = (d["id"], d["file"], d["line"])
                if mark not in [(x["id"], x["file"], x["line"]) for x in decls]:
                    decls.append(d)
        notes = []
        for h in hs:
            notes.extend(h["notes"])
        if len(hs) > 1:
            notes.append("同一原像素经多条路径到达（路径见 routes）")
        candidates.append({
            "source": source,
            "coord": list(coords[0]) if coords else None,
            "pixel": list(pixel) if pixel is not None else None,
            "pixel_range": [list(prange[0]), list(prange[1])] if prange else None,
            "segment": hs[0]["segment"],
            "value": hs[0]["value"],
            "value_status": hs[0]["value_status"],
            "values": hs[0]["values"],
            "routes": [h["route"] for h in hs],
            "route_order": min(h["route_index"] for h in hs),
            "declarations": decls,
            "error": max(errors) if errors else None,
            "inverse": ("none" if any(h["inverse"] == "none" for h in hs)
                        else ("local" if multi_route else "unique")),
            "coords_consistent": consistent,
            "notes": notes,
        })

    source_order = {sid: k for k, sid in enumerate(map_decl.sources)}
    candidates.sort(key=lambda c: (source_order.get(c["source"], 99), c["route_order"]))
    chosen = candidates[0]

    reasons = []
    divergence = []
    same_source = len({c["source"] for c in candidates}) == 1
    if len(candidates) > 1:
        if same_source:
            reasons.append("一个正向目标对应同一原片的多处原像素（折叠/分区重叠）")
        else:
            reasons.append("一个正向目标对应多片扫描的原像素（重复坐标）")
        keys = {tuple(r) for c in candidates for r in c["routes"]}
        for comp in recipe.comparisons:
            if comp["map"] != map_id:
                continue
            if {tuple(r) for r in comp["routes"]} & keys and comp["kind"] == "divergent":
                divergence.append(comp)
    distinct_coords = {tuple(c["coord"]) for c in candidates
                       if c["coord"] is not None}
    if len(distinct_coords) > 1:
        reasons.append("不同路径把该点拉回不同的源坐标（路径不一致）")
    if any(c["inverse"] == "none" for c in candidates):
        reasons.append("存在无逆或仅有局部逆的区域，原像素不能唯一确定")
    seam = _on_conflict_seam(recipe, map_id, point)
    if seam is not None:
        reasons.append("该点位于分区接缝，两侧声明给出不相容位置（未做平均）")

    unique = (len(candidates) == 1 and chosen["coords_consistent"]
              and chosen["inverse"] != "none" and seam is None)
    error_ok = chosen["error"] is not None and (
        tolerance is None or chosen["error"] <= tolerance)
    if chosen["error"] is None:
        reasons.append("组合误差上界未知")
    elif tolerance is not None and chosen["error"] > tolerance:
        reasons.append(
            f"组合误差上界 {chosen['error']:g} 超出容差 {tolerance:g}")
    if chosen["value_status"] == "missing":
        reasons.append("对应原像素无测量值（缺测）")

    formal = unique and error_ok
    status = "formal" if formal else "preview"
    hint = None
    if status == "preview" and use == "preview" and allow_ambiguous:
        hint = "dashed"
    return {
        "status": status,
        "admissible": formal,
        "hint": hint,
        "value": chosen["value"],
        "value_status": chosen["value_status"],
        "chosen": chosen,
        "candidates": candidates,
        "inverse": chosen["inverse"] if unique else (
            "none" if any(c["inverse"] == "none" for c in candidates) else "local"),
        "reasons": reasons,
        "divergence": divergence,
    }


def query_point(recipe, map_id, point, use="registration", tolerance=None,
                allow_ambiguous=False, scans=None):
    """逐点查询：目标坐标 -> 状态、候选来源与可采信级别。"""
    if map_id not in recipe.maps:
        raise RecipeError(f"版次 {recipe.edition} 中未声明地图 {map_id}")
    point = (float(point[0]), float(point[1]))
    hits = []
    for index, route in enumerate(recipe.routes.get(map_id, [])):
        hit = _reverse_route(recipe, route, point, scans, index)
        if hit is not None:
            hits.append(hit)
    result = _classify(recipe, map_id, point, hits, use, tolerance, allow_ambiguous)
    result.update({
        "edition": recipe.edition,
        "map": map_id,
        "point": [point[0], point[1]],
        "use": use,
        "tolerance": tolerance,
    })
    return result


def reverse_lookup(recipe, map_id, point, scans=None):
    """反查：目标坐标 -> 全部候选原片/原像素（含无逆时的像素范围）。"""
    return query_point(recipe, map_id, point, use="preview",
                       tolerance=None, allow_ambiguous=True, scans=scans)


def forward_map(recipe, map_id, source, pixel=None, coord=None, scans=None):
    """正向映射：某原片的一个像素/坐标 -> 各路径给出的目标位置。

    多条路径给出不同位置时全部列出并标注不一致，绝不合并。
    """
    if map_id not in recipe.maps:
        raise RecipeError(f"版次 {recipe.edition} 中未声明地图 {map_id}")
    if source not in recipe.spaces:
        raise RecipeError(f"版次 {recipe.edition} 中未声明空间 {source}")
    space = recipe.spaces[source]
    if coord is None:
        if pixel is None:
            raise RecipeError("forward_map 需要 pixel 或 coord 之一")
        coord = space.pixel_center(*pixel)
    coord = (float(coord[0]), float(coord[1]))
    positions = []
    for route in recipe.routes.get(map_id, []):
        if route.source != source:
            continue
        p = coord
        ok = True
        for step in route.steps:
            if not step.zone.region.contains_point(*p):
                ok = False
                break
            p = step.zone.matrix.apply(*p)
        if not ok:
            continue
        if not recipe.spaces[route.target].bounds.contains_point(*p):
            continue
        positions.append({
            "point": [p[0], p[1]],
            "route": list(route.key),
            "declarations": [d.to_dict() for d in route.declarations],
            "error": route.error,
        })
    consistent = len(positions) <= 1 or all(
        points_close(pos["point"], positions[0]["point"]) for pos in positions[1:])
    result = {
        "edition": recipe.edition,
        "map": map_id,
        "source": source,
        "pixel": list(pixel) if pixel is not None else None,
        "coord": [coord[0], coord[1]],
        "positions": positions,
        "consistent": consistent,
        "notes": [],
    }
    if pixel is not None and scans is not None:
        st, v = scans.lookup(source, *pixel)
        result["value"] = v
        result["value_status"] = st
    if pixel is not None and space.origin in ("corner", "center"):
        footprints = []
        rect = space.pixel_rect(*pixel)
        for route in recipe.routes.get(map_id, []):
            if route.source != source or not route.matrix.axis_aligned():
                continue
            img, exact = route.matrix.image_rect(rect)
            if exact:
                footprints.append({"route": list(route.key), "rect": img.to_list()})
        result["footprints"] = footprints
    if not positions:
        result["notes"].append("该坐标不在任何路径的有效区内（无覆盖）")
    elif not consistent:
        result["notes"].append("多条路径给出不同的目标位置（路径分歧，未合并）")
    return result
