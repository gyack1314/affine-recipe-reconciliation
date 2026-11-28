"""坐标配方数据模型与基础约定。

约定（与 README 一致）：
- 坐标区域一律左闭右开：[x0, x1) × [y0, y1)。
- 像素下标 (i, j)：i 沿第一轴（列）、j 沿第二轴（行），从 0 起。
- origin corner：像素 (i, j) 覆盖 [i, i+1) × [j, j+1)，代表点 (i+0.5, j+0.5)。
- origin center：像素 (i, j) 覆盖 [i-0.5, i+0.5) × [j-0.5, j+0.5)，代表点 (i, j)。
- origin mark：非像素空间（如装夹、视图坐标），无像素下标换算。
- axes 声明坐标架方向（如 -y 表示该空间 y 轴与参考方向相反）；
  轴间翻转由仿射矩阵表达，像素下标与坐标之间只按 origin 约定换算。
- 每条变换的 error 是该变换输出侧（目标空间单位）的局部误差上界。
"""
from __future__ import annotations

from dataclasses import dataclass
import itertools
import math

EPS = 1e-9


class RecipeError(ValueError):
    """配方声明或编译错误。"""


@dataclass(frozen=True)
class Provenance:
    """一条声明的来源（文件、行号、声明标识）。"""

    file: str
    line: int
    label: str

    def __str__(self):
        return f"{self.file}:{self.line} ({self.label})"

    def to_dict(self):
        return {"id": self.label, "file": self.file, "line": self.line}


@dataclass(frozen=True)
class Rect:
    """左闭右开矩形 [x0,x1) × [y0,y1)。允许退化（宽或高为 0）表示线状/点状覆盖。"""

    x0: float
    x1: float
    y0: float
    y1: float

    @property
    def empty(self):
        """严格为空（区间翻转）。退化矩形不算空。"""
        return self.x0 > self.x1 or self.y0 > self.y1

    @property
    def has_area(self):
        return self.x0 < self.x1 and self.y0 < self.y1

    def contains_point(self, x, y):
        return self.x0 <= x < self.x1 and self.y0 <= y < self.y1

    def contains_rect(self, other):
        return (not other.empty and self.x0 <= other.x0 and other.x1 <= self.x1
                and self.y0 <= other.y0 and other.y1 <= self.y1)

    def intersects(self, other):
        return (self.x0 < other.x1 and other.x0 < self.x1
                and self.y0 < other.y1 and other.y0 < self.y1)

    def touches(self, other):
        """含边界的相交（用于调度超集，保守）。"""
        return (self.x0 <= other.x1 and other.x0 <= self.x1
                and self.y0 <= other.y1 and other.y0 <= self.y1)

    def intersect(self, other):
        r = Rect(max(self.x0, other.x0), min(self.x1, other.x1),
                 max(self.y0, other.y0), min(self.y1, other.y1))
        return None if r.empty else r

    def subtract(self, other):
        """返回 self \\ other 的矩形列表（0..4 块）。"""
        inter = self.intersect(other)
        if inter is None or not inter.has_area:
            return [self] if self.has_area else []
        parts = [
            Rect(self.x0, inter.x0, self.y0, self.y1),
            Rect(inter.x1, self.x1, self.y0, self.y1),
            Rect(inter.x0, inter.x1, self.y0, inter.y0),
            Rect(inter.x0, inter.x1, inter.y1, self.y1),
        ]
        return [p for p in parts if p.has_area]

    def shared_edge(self, other):
        """两矩形相邻时返回共享边 ('v'|'h', 位置, 起点, 终点)；否则 None。"""
        if self.x1 == other.x0 or other.x1 == self.x0:
            x = self.x1 if self.x1 == other.x0 else other.x1
            lo, hi = max(self.y0, other.y0), min(self.y1, other.y1)
            if lo < hi:
                return ("v", x, lo, hi)
        if self.y1 == other.y0 or other.y1 == self.y0:
            y = self.y1 if self.y1 == other.y0 else other.y1
            lo, hi = max(self.x0, other.x0), min(self.x1, other.x1)
            if lo < hi:
                return ("h", y, lo, hi)
        return None

    def corners(self):
        return [(self.x0, self.y0), (self.x1, self.y0),
                (self.x0, self.y1), (self.x1, self.y1)]

    def center(self):
        return ((self.x0 + self.x1) / 2.0, (self.y0 + self.y1) / 2.0)

    def to_list(self):
        return [self.x0, self.x1, self.y0, self.y1]


@dataclass(frozen=True)
class Affine:
    """二维仿射变换：x' = a·x + b·y + tx；y' = c·x + d·y + ty。"""

    a: float
    b: float
    tx: float
    c: float
    d: float
    ty: float

    @staticmethod
    def identity():
        return Affine(1.0, 0.0, 0.0, 0.0, 1.0, 0.0)

    def apply(self, x, y):
        return (self.a * x + self.b * y + self.tx,
                self.c * x + self.d * y + self.ty)

    def compose(self, other):
        """返回 self ∘ other（先作用 other）。"""
        return Affine(
            self.a * other.a + self.b * other.c,
            self.a * other.b + self.b * other.d,
            self.a * other.tx + self.b * other.ty + self.tx,
            self.c * other.a + self.d * other.c,
            self.c * other.b + self.d * other.d,
            self.c * other.tx + self.d * other.ty + self.ty,
        )

    def det(self):
        return self.a * self.d - self.b * self.c

    def rank(self):
        if self.a == 0 and self.b == 0 and self.c == 0 and self.d == 0:
            return 0
        return 2 if self.det() != 0 else 1

    def inverse(self):
        """可逆时返回逆矩阵；无逆（奇异）时返回 None。"""
        det = self.det()
        if det == 0:
            return None
        return Affine(self.d / det, -self.b / det,
                      (self.b * self.ty - self.d * self.tx) / det,
                      -self.c / det, self.a / det,
                      (self.c * self.tx - self.a * self.ty) / det)

    def operator_norm(self):
        """线性部分的谱范数（最大奇异值），用于误差上界传播。"""
        tr = self.a * self.a + self.b * self.b + self.c * self.c + self.d * self.d
        det2 = self.det() ** 2
        disc = max(tr * tr - 4.0 * det2, 0.0)
        return math.sqrt((tr + math.sqrt(disc)) / 2.0)

    def axis_aligned(self):
        """线性部分是否把坐标轴映到坐标轴（对角或交换）。"""
        return (self.b == 0 and self.c == 0) or (self.a == 0 and self.d == 0)

    def image_rect(self, rect):
        """矩形的像。返回 (Rect, exact)。

        exact=False 表示形状或边界归属为近似（非轴对齐、负系数翻转、
        奇异塌缩）；此时返回的矩形是外接/规范化的保守估计，
        只能用作调度超集，不能当作有效区的精确判定。
        """
        corners = [self.apply(x, y) for x in (rect.x0, rect.x1) for y in (rect.y0, rect.y1)]
        xs = [p[0] for p in corners]
        ys = [p[1] for p in corners]
        img = Rect(min(xs), max(xs), min(ys), max(ys))
        if self.b == 0 and self.c == 0:
            exact = self.a >= 0 and self.d >= 0
        elif self.a == 0 and self.d == 0:
            exact = self.b >= 0 and self.c >= 0
        else:
            exact = False
        return img, exact


@dataclass(frozen=True)
class Space:
    """坐标空间：单位、轴方向、像素原点约定与有效区域。"""

    id: str
    axes: tuple          # ("+x", "-y") 等，坐标架方向声明
    unit: str
    origin: str          # corner | center | mark
    bounds: Rect
    provenance: Provenance

    def pixel_rect(self, i, j):
        if self.origin == "corner":
            return Rect(float(i), float(i + 1), float(j), float(j + 1))
        if self.origin == "center":
            return Rect(i - 0.5, i + 0.5, j - 0.5, j + 0.5)
        raise RecipeError(f"空间 {self.id} 非像素空间（origin={self.origin}），无像素下标")

    def pixel_center(self, i, j):
        if self.origin == "corner":
            return (i + 0.5, j + 0.5)
        if self.origin == "center":
            return (float(i), float(j))
        raise RecipeError(f"空间 {self.id} 非像素空间（origin={self.origin}），无像素下标")

    def coord_to_pixel(self, x, y):
        if self.origin == "corner":
            return (math.floor(x), math.floor(y))
        if self.origin == "center":
            return (math.floor(x + 0.5), math.floor(y + 0.5))
        raise RecipeError(f"空间 {self.id} 非像素空间（origin={self.origin}），无像素下标")


@dataclass(frozen=True)
class Zone:
    """一条分区校准：源空间中的有效区域 + 仿射矩阵 + 局部误差上界。"""

    region: Rect
    matrix: Affine
    error: float
    provenance: Provenance
    replaced: tuple = ()   # 被本区替换掉的原有声明（override 时记录）


@dataclass(frozen=True)
class Transform:
    id: str
    src: str
    dst: str
    zones: tuple
    provenance: Provenance


@dataclass(frozen=True)
class MapDecl:
    id: str
    sources: tuple
    target: str
    provenance: Provenance


@dataclass(frozen=True)
class RouteStep:
    transform_id: str
    src: str
    dst: str
    zone: Zone


@dataclass(frozen=True)
class Route:
    """一条编译后的可用路径：从某个地图源空间到目标空间的完整变换链。"""

    map_id: str
    source: str
    target: str
    steps: tuple            # RouteStep 元组
    source_region: Rect     # 源空间中本路径的有效区域（保守超集，见 region_exact）
    target_region: Rect     # 目标空间中本路径的有效区域（可能退化）
    region_exact: bool      # 区域边界归属是否精确（否则以逐点查询为准）
    matrix: Affine          # 组合矩阵（源 → 目标）
    error: float            # 组合误差上界（目标空间单位）

    @property
    def key(self):
        return tuple(s.transform_id for s in self.steps)

    @property
    def declarations(self):
        return tuple(s.zone.provenance for s in self.steps)


@dataclass
class Recipe:
    """一个版次编译后的不可变配方。查询只读，不修改。"""

    edition: str
    spaces: dict            # id -> Space
    transforms: dict        # id -> Transform
    maps: dict              # id -> MapDecl
    routes: dict            # map_id -> [Route]
    comparisons: list       # 同源路径比对（可互换/分歧）
    seams: list             # 分区接缝（连续/冲突）
    overlaps: list          # 目标空间多重覆盖（信息性）
    diagnostics: list       # 编译期提示（裁剪、丢弃、近似等）
    sources: tuple          # ((文件, sha256), ...)


@dataclass
class ScanStore:
    """扫描片栅格数据：稀疏三元组，未列点为缺测。"""

    sizes: dict             # space_id -> (w, h)
    pixels: dict            # space_id -> {(i, j): value}

    @staticmethod
    def from_dict(data):
        sizes = {}
        pixels = {}
        for space_id, entry in data.items():
            w, h = entry["size"]
            if not (isinstance(w, int) and isinstance(h, int) and w > 0 and h > 0):
                raise RecipeError(f"扫描 {space_id} 的栅格尺寸非法：{entry['size']}")
            sizes[space_id] = (w, h)
            table = {}
            for rec in entry.get("pixels", []):
                i, j, value = rec
                if not (0 <= i < w and 0 <= j < h):
                    raise RecipeError(f"扫描 {space_id} 的像素 ({i},{j}) 超出栅格 {w}x{h}")
                if (i, j) in table:
                    raise RecipeError(f"扫描 {space_id} 的像素 ({i},{j}) 重复记录")
                table[(i, j)] = value
            pixels[space_id] = table
        return ScanStore(sizes, pixels)

    def lookup(self, space_id, i, j):
        """返回 (状态, 值)：ok / missing（缺测）/ out-of-raster / no-scan。"""
        if space_id not in self.sizes:
            return ("no-scan", None)
        w, h = self.sizes[space_id]
        if not (0 <= i < w and 0 <= j < h):
            return ("out-of-raster", None)
        if (i, j) in self.pixels[space_id]:
            return ("ok", self.pixels[space_id][(i, j)])
        return ("missing", None)


def points_close(p, q, eps=EPS):
    return abs(p[0] - q[0]) <= eps and abs(p[1] - q[1]) <= eps


def segment_rect_intersects(p1, p2, rect):
    """线段是否与矩形（含边界）相交。"""
    def inside(p):
        return rect.x0 <= p[0] <= rect.x1 and rect.y0 <= p[1] <= rect.y1

    if inside(p1) or inside(p2):
        return True
    edges = [((rect.x0, rect.y0), (rect.x1, rect.y0)),
             ((rect.x1, rect.y0), (rect.x1, rect.y1)),
             ((rect.x1, rect.y1), (rect.x0, rect.y1)),
             ((rect.x0, rect.y1), (rect.x0, rect.y0))]
    return any(_segments_cross(p1, p2, a, b) for a, b in edges)


def _segments_cross(p1, p2, p3, p4):
    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    d1 = cross(p3, p4, p1)
    d2 = cross(p3, p4, p2)
    d3 = cross(p1, p2, p3)
    d4 = cross(p1, p2, p4)
    if ((d1 > 0) != (d2 > 0)) and ((d3 > 0) != (d4 > 0)):
        return True
    def on_seg(o, a, b):
        return (min(a[0], b[0]) - EPS <= o[0] <= max(a[0], b[0]) + EPS
                and min(a[1], b[1]) - EPS <= o[1] <= max(a[1], b[1]) + EPS)
    for d, p, a, b in ((d1, p1, p3, p4), (d2, p2, p3, p4),
                       (d3, p3, p1, p2), (d4, p4, p1, p2)):
        if abs(d) <= EPS and on_seg(p, a, b):
            return True
    return False


def line_rect_segment(alpha, beta, gamma, rect):
    """直线 αx+βy=γ 与矩形的交线段。返回 ((x1,y1),(x2,y2)) 或 None。"""
    pts = []
    if beta != 0:
        for x in (rect.x0, rect.x1):
            y = (gamma - alpha * x) / beta
            if rect.y0 - EPS <= y <= rect.y1 + EPS:
                pts.append((x, y))
    if alpha != 0:
        for y in (rect.y0, rect.y1):
            x = (gamma - beta * y) / alpha
            if rect.x0 - EPS <= x <= rect.x1 + EPS:
                pts.append((x, y))
    uniq = []
    for p in pts:
        if not any(points_close(p, q) for q in uniq):
            uniq.append(p)
    if len(uniq) < 2:
        return None
    best = None
    best_d = -1.0
    for p, q in itertools.combinations(uniq, 2):
        d = (p[0] - q[0]) ** 2 + (p[1] - q[1]) ** 2
        if d > best_d:
            best_d = d
            best = (p, q)
    return best
