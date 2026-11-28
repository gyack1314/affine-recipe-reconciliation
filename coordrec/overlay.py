"""批量生成叠图：工作站按同一配方映射整片栅格。

执行约定：
- 叠图像元 (i, j) 覆盖目标坐标 [x0+i·res, x0+(i+1)·res) × [...]，
  以像元的左下角点（左闭约定的归属点）采样，判定函数与逐点查询相同。
- 分块（tile）只是执行方式：整块落在同一组路径的精确有效区内、
  且不跨冲突缝时走快速通道（复用路径结构，逐像元只算坐标与取值）；
  否则逐像元完整查询。粗分块不会盖掉内部不连续边，也不会扩大
  任何一条变换的有效区——有效区判定始终逐点进行。
- 无覆盖像元标记为空白（status="blank"）。
"""
from __future__ import annotations

import math

from .engine import _classify, query_point
from .model import Rect, RecipeError, segment_rect_intersects


def _cell_compact(result):
    chosen = result["chosen"] or {}
    return {
        "status": result["status"],
        "admissible": result["admissible"],
        "hint": result["hint"],
        "value": result["value"],
        "value_status": result["value_status"],
        "source": chosen.get("source"),
        "pixel": chosen.get("pixel"),
        "pixel_range": chosen.get("pixel_range"),
        "candidates": len(result["candidates"]),
        "error": chosen.get("error"),
    }


def _fast_cell(recipe, map_id, active_routes, point, use, tolerance,
               allow_ambiguous, scans):
    """均匀块内的快速判定：路径集合已知且整块在精确有效区内。"""
    hits = []
    for index, route in active_routes:
        inv = route.matrix.inverse()
        if inv is None:  # 均匀块内不应出现（有效区无面积），保险起见回退
            return None
        px, py = inv.apply(*point)
        src = recipe.spaces[route.source]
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
            "route_index": index,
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
        hits.append(hit)
    return _classify(recipe, map_id, point, hits, use, tolerance, allow_ambiguous)


def render_overlay(recipe, map_id, request, scans=None):
    """按视图请求批量生成叠图。

    request: {"id", "use", "tolerance", "allow_ambiguous", "tile": [w, h],
              "resolution": res（可选，默认 1 个目标单位）}
    """
    if map_id not in recipe.maps:
        raise RecipeError(f"版次 {recipe.edition} 中未声明地图 {map_id}")
    use = request.get("use", "registration")
    tolerance = request.get("tolerance")
    allow_ambiguous = request.get("allow_ambiguous", False)
    tile_w, tile_h = request.get("tile") or (4, 4)
    res = float(request.get("resolution", 1.0))
    if res <= 0 or tile_w <= 0 or tile_h <= 0:
        raise RecipeError("叠图请求的 tile/resolution 必须为正")

    target = recipe.spaces[recipe.maps[map_id].target]
    bounds = target.bounds
    nx = max(1, math.ceil((bounds.x1 - bounds.x0) / res - 1e-12))
    ny = max(1, math.ceil((bounds.y1 - bounds.y0) / res - 1e-12))
    routes = recipe.routes.get(map_id, [])
    conflict_seams = [s for s in recipe.seams
                      if s["map"] == map_id and s["kind"] == "conflict"]

    cells = [[None] * nx for _ in range(ny)]
    tile_reports = []
    summary = {"formal": 0, "preview": 0, "blank": 0}

    for ty in range(0, ny, tile_h):
        for tx in range(0, nx, tile_w):
            tile_rect = Rect(bounds.x0 + tx * res, bounds.x0 + (tx + tile_w) * res,
                             bounds.y0 + ty * res, bounds.y0 + (ty + tile_h) * res)
            tile_rect = tile_rect.intersect(bounds) or tile_rect
            active = [(k, r) for k, r in enumerate(routes)
                      if r.target_region.touches(tile_rect)]
            # 覆盖整块的路径才参与快速通道；仅与块边相触的路径不会命中
            # 任何采样点（左闭右开），部分覆盖的路径使整块回退逐点查询。
            covering = [(k, r) for k, r in active
                        if r.target_region.contains_rect(tile_rect)]
            uniform = all(
                r.region_exact and (r.target_region.contains_rect(tile_rect)
                                    or not r.target_region.intersects(tile_rect))
                for _, r in active)
            if uniform:
                uniform = not any(
                    segment_rect_intersects(tuple(seg[0]), tuple(seg[1]), tile_rect)
                    for seam in conflict_seams for seg in seam["target_segments"])
            mode = "uniform" if uniform else "mixed"
            route_keys = [list(r.key) for _, r in active]

            for j in range(ty, min(ty + tile_h, ny)):
                for i in range(tx, min(tx + tile_w, nx)):
                    x = bounds.x0 + i * res
                    y = bounds.y0 + j * res
                    if uniform:
                        result = _fast_cell(recipe, map_id, covering, (x, y),
                                            use, tolerance, allow_ambiguous, scans)
                        if result is None:
                            result = query_point(recipe, map_id, (x, y), use,
                                                 tolerance, allow_ambiguous, scans)
                    else:
                        result = query_point(recipe, map_id, (x, y), use,
                                             tolerance, allow_ambiguous, scans)
                    cells[j][i] = _cell_compact(result)
                    summary[result["status"]] += 1
            tile_reports.append({
                "rect": tile_rect.to_list(),
                "mode": mode,
                "routes": route_keys,
            })

    return {
        "edition": recipe.edition,
        "map": map_id,
        "request": dict(request),
        "grid": {"x0": bounds.x0, "y0": bounds.y0, "nx": nx, "ny": ny,
                 "resolution": res},
        "cells": cells,
        "tiles": tile_reports,
        "summary": summary,
    }
