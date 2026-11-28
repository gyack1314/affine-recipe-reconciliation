"""命令行入口：python3 -m coordrec <子命令>。

子命令：
  report   编译并输出配方报告（路径比对、接缝、诊断）
  query    逐点查询 / 反查
  forward  正向映射（原片像素 -> 目标位置）
  overlay  批量生成叠图
  impact   版次间影响评估
  inspect  跨版次点击检查（可选原片、像素范围、分歧声明）

版次来源二选一：--views <views.json>（按其中 editions 编译全部版次），
或 --declarations <a.coords> <b.coords> ...（编译为单个版次 cli）。
"""
from __future__ import annotations

import argparse
import json

from . import api


def _build_catalog(args):
    scans = args.scans if args.scans else None
    if args.views:
        views = api.load_views(args.views)
        return api.catalog_from_views(views, scans=scans), views
    if args.declarations:
        catalog = api.compile_recipe(args.declarations, scans=scans,
                                     edition="cli")
        return catalog, None
    raise SystemExit("需要 --views 或 --declarations 之一")


def _dump(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def main(argv=None):
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--views", help="视图请求文件（含 editions 定义）")
    common.add_argument("--declarations", nargs="+", help="声明文件列表")
    common.add_argument("--scans", help="扫描栅格 JSON")
    parser = argparse.ArgumentParser(
        prog="coordrec", description=__doc__,
        usage="python3 -m coordrec <子命令> [--views F | --declarations F...] "
              "[--scans F] [选项]")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("report", parents=[common], help="编译报告")
    p.add_argument("--edition", default=None)
    p.add_argument("--map", dest="map_id", default=None)

    p = sub.add_parser("query", parents=[common], help="逐点查询/反查")
    p.add_argument("--edition", required=True)
    p.add_argument("--map", dest="map_id", required=True)
    p.add_argument("--point", nargs=2, type=float, required=True)
    p.add_argument("--use", default="registration",
                   choices=["preview", "registration"])
    p.add_argument("--tolerance", type=float, default=None)
    p.add_argument("--allow-ambiguous", action="store_true")

    p = sub.add_parser("forward", parents=[common], help="正向映射")
    p.add_argument("--edition", required=True)
    p.add_argument("--map", dest="map_id", required=True)
    p.add_argument("--source", required=True)
    p.add_argument("--pixel", nargs=2, type=int, default=None)
    p.add_argument("--coord", nargs=2, type=float, default=None)

    p = sub.add_parser("overlay", parents=[common], help="批量叠图")
    p.add_argument("--edition", required=True)
    p.add_argument("--map", dest="map_id", required=True)
    p.add_argument("--request", help="views.json 中的请求 id（缺省用内置参数）")
    p.add_argument("--use", default="registration",
                   choices=["preview", "registration"])
    p.add_argument("--tolerance", type=float, default=None)
    p.add_argument("--allow-ambiguous", action="store_true")
    p.add_argument("--tile", nargs=2, type=int, default=None)

    p = sub.add_parser("impact", parents=[common], help="版次影响评估")
    p.add_argument("--base", required=True)
    p.add_argument("--new", required=True)
    p.add_argument("--map", dest="map_id", required=True)
    p.add_argument("--tolerance", type=float, default=None)

    p = sub.add_parser("inspect", parents=[common], help="跨版次点击检查")
    p.add_argument("--editions", nargs="+", required=True)
    p.add_argument("--map", dest="map_id", required=True)
    p.add_argument("--point", nargs=2, type=float, required=True)
    p.add_argument("--tolerance", type=float, default=None)

    args = parser.parse_args(argv)
    catalog, views = _build_catalog(args)

    if args.command == "report":
        edition = args.edition or catalog.editions[0]
        _dump(api.compile_report(catalog, edition, args.map_id))
    elif args.command == "query":
        _dump(api.query_point(catalog, args.edition, args.map_id,
                              tuple(args.point), use=args.use,
                              tolerance=args.tolerance,
                              allow_ambiguous=args.allow_ambiguous))
    elif args.command == "forward":
        pixel = tuple(args.pixel) if args.pixel else None
        coord = tuple(args.coord) if args.coord else None
        _dump(api.forward_map(catalog, args.edition, args.map_id,
                              args.source, pixel=pixel, coord=coord))
    elif args.command == "overlay":
        request = None
        if args.request:
            if views is None:
                raise SystemExit("--request 需要配合 --views 使用")
            request = next((r for r in views["requests"]
                            if r["id"] == args.request), None)
            if request is None:
                raise SystemExit(f"views 中找不到请求 {args.request}")
        else:
            request = {"id": "cli", "use": args.use,
                       "tolerance": args.tolerance,
                       "allow_ambiguous": args.allow_ambiguous,
                       "tile": args.tile}
        _dump(api.render_overlay(catalog, args.edition, args.map_id, request))
    elif args.command == "impact":
        _dump(api.assess_impact(catalog, args.base, args.new, args.map_id,
                                tolerance=args.tolerance))
    elif args.command == "inspect":
        _dump(api.inspect_point(catalog, args.editions, args.map_id,
                                tuple(args.point), tolerance=args.tolerance))


if __name__ == "__main__":
    main()
