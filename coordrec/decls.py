"""解析 .coords 配方声明文件。

语法（语句可跨行，续行以空白开头；# 之后为注释）：

    space <id> axes(<±x|±y>,<±x|±y>) unit <单位> origin <corner|center|mark>
        bounds [x0,x1) x [y0,y1)
    transform <id>: <src> -> <dst> [where x in [a,b) [and y in [c,d)]]
        affine [a,b,tx;c,d,ty] error <上界>
    override <id> for <src> -> <dst> [where ...] affine [...] error <上界>
    map <id> from <src1,src2,...> to <dst>
"""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
from pathlib import Path
import re

from .model import Affine, Provenance, RecipeError, Rect

_NUM = r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?"

_SPACE_RE = re.compile(
    r"space\s+(\w+)\s+axes\(\s*([+-][xy])\s*,\s*([+-][xy])\s*\)"
    r"\s+unit\s+(\w+)\s+origin\s+(\w+)"
    rf"\s+bounds\s*\[\s*({_NUM})\s*,\s*({_NUM})\s*\)"
    rf"\s*x\s*\[\s*({_NUM})\s*,\s*({_NUM})\s*\)\s*$")
_TRANSFORM_RE = re.compile(
    r"transform\s+(\w+)\s*:\s*(\w+)\s*->\s*(\w+)"
    rf"(?:\s+where\s+(.*?))?\s*affine\s*\[([^\]]+)\]\s*error\s+({_NUM})\s*$")
_OVERRIDE_RE = re.compile(
    r"override\s+(\w+)\s+for\s+(\w+)\s*->\s*(\w+)"
    rf"(?:\s+where\s+(.*?))?\s*affine\s*\[([^\]]+)\]\s*error\s+({_NUM})\s*$")
_MAP_RE = re.compile(r"map\s+(\w+)\s+from\s+([\w\s,]+?)\s+to\s+(\w+)\s*$")
_WHERE_RE = re.compile(rf"([xy])\s+in\s*\[\s*({_NUM})\s*,\s*({_NUM})\s*\)")

_ORIGINS = ("corner", "center", "mark")


@dataclass(frozen=True)
class SpaceDecl:
    id: str
    axes: tuple
    unit: str
    origin: str
    bounds: Rect
    provenance: Provenance


@dataclass(frozen=True)
class TransformDecl:
    id: str
    src: str
    dst: str
    where: tuple        # ((x0,x1) 或 None, (y0,y1) 或 None)
    matrix: Affine
    error: float
    provenance: Provenance


@dataclass(frozen=True)
class MapDeclStmt:
    id: str
    sources: tuple
    target: str
    provenance: Provenance


@dataclass
class ParsedFile:
    path: str
    sha256: str
    spaces: list = field(default_factory=list)
    transforms: list = field(default_factory=list)
    overrides: list = field(default_factory=list)
    maps: list = field(default_factory=list)


def _statements(text):
    """把文本切分为语句：(语句字符串, 起始行号)。续行以空白开头。"""
    stmts = []
    current = None
    for lineno, raw in enumerate(text.splitlines(), 1):
        line = raw.split("#", 1)[0].rstrip()
        if not line.strip():
            continue
        if line[0] in " \t" and current is not None:
            current.append(line.strip())
        else:
            if current:
                stmts.append(current)
            current = [lineno, line.strip()]
    if current:
        stmts.append(current)
    return [(" ".join(parts[1:]), parts[0]) for parts in stmts]


def _parse_where(clause, prov):
    if clause is None:
        return (None, None)
    found = _WHERE_RE.findall(clause)
    consumed = _WHERE_RE.sub("", clause).replace("and", "").strip()
    if consumed or not found:
        raise RecipeError(f"{prov}: where 子句无法解析：{clause!r}")
    axes = {}
    for axis, lo, hi in found:
        if axis in axes:
            raise RecipeError(f"{prov}: where 子句中轴 {axis} 重复")
        axes[axis] = (float(lo), float(hi))
    return (axes.get("x"), axes.get("y"))


def _parse_matrix(body, prov):
    rows = [r.strip() for r in body.split(";")]
    if len(rows) != 2:
        raise RecipeError(f"{prov}: 仿射矩阵需要 2 行（分号分隔）：[{body}]")
    nums = []
    for row in rows:
        vals = [v.strip() for v in row.split(",")]
        if len(vals) != 3:
            raise RecipeError(f"{prov}: 仿射矩阵每行需要 3 个数：[{body}]")
        nums.extend(float(v) for v in vals)
    return Affine(nums[0], nums[1], nums[2], nums[3], nums[4], nums[5])


def parse_text(text, source_name):
    parsed = ParsedFile(path=source_name, sha256="")
    for stmt, lineno in _statements(text):
        prov = Provenance(source_name, lineno, stmt.split()[0])
        m = _SPACE_RE.match(stmt)
        if m:
            sid, ax1, ax2, unit, origin = m.group(1, 2, 3, 4, 5)
            if {ax1[-1], ax2[-1]} != {"x", "y"}:
                raise RecipeError(f"{prov}: axes 必须各含一个 x 和一个 y：{stmt}")
            if origin not in _ORIGINS:
                raise RecipeError(f"{prov}: 未知原点约定 {origin!r}（可选 {'/'.join(_ORIGINS)}）")
            bounds = Rect(float(m.group(6)), float(m.group(7)),
                          float(m.group(8)), float(m.group(9)))
            if not bounds.has_area:
                raise RecipeError(f"{prov}: 空间有效区域为空：{stmt}")
            parsed.spaces.append(SpaceDecl(
                sid, (ax1, ax2), unit, origin, bounds,
                Provenance(source_name, lineno, f"space {sid}")))
            continue
        m = _TRANSFORM_RE.match(stmt)
        if m:
            tid, src, dst = m.group(1, 2, 3)
            where = _parse_where(m.group(4), Provenance(source_name, lineno, tid))
            matrix = _parse_matrix(m.group(5), Provenance(source_name, lineno, tid))
            parsed.transforms.append(TransformDecl(
                tid, src, dst, where, matrix, float(m.group(6)),
                Provenance(source_name, lineno, tid)))
            continue
        m = _OVERRIDE_RE.match(stmt)
        if m:
            tid, src, dst = m.group(1, 2, 3)
            where = _parse_where(m.group(4), Provenance(source_name, lineno, tid))
            matrix = _parse_matrix(m.group(5), Provenance(source_name, lineno, tid))
            parsed.overrides.append(TransformDecl(
                tid, src, dst, where, matrix, float(m.group(6)),
                Provenance(source_name, lineno, f"override {tid}")))
            continue
        m = _MAP_RE.match(stmt)
        if m:
            sources = tuple(s for s in re.split(r"[,\s]+", m.group(2)) if s)
            if not sources:
                raise RecipeError(f"{prov}: map 缺少源空间")
            parsed.maps.append(MapDeclStmt(
                m.group(1), sources, m.group(3),
                Provenance(source_name, lineno, f"map {m.group(1)}")))
            continue
        raise RecipeError(f"{source_name}:{lineno}: 无法解析的声明：{stmt!r}")
    return parsed


def parse_file(path):
    path = Path(path)
    data = path.read_bytes()
    parsed = parse_text(data.decode("utf-8"), str(path))
    parsed.sha256 = hashlib.sha256(data).hexdigest()
    return parsed
