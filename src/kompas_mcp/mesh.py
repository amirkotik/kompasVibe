"""STL measurement and plane sections in model coordinates."""

from collections import defaultdict
from itertools import pairwise
import math
from pathlib import Path
from struct import Struct

from .schemas import BBox

_FACET = Struct("<12fH")
_COUNT = Struct("<I")
_MAX_FACETS = 2_000_000
_MAX_STL_BYTES = 300_000_000
_MAX_SECTION_EDGES = 100_000
_PLANES = {"XY": (0, 1, 2), "XZ": (0, 2, 1), "YZ": (1, 2, 0)}


def _stl_triangles(path: Path):
    size = path.stat().st_size
    if size > _MAX_STL_BYTES:
        raise ValueError("Файл STL превышает 300 МБ")
    with path.open("rb") as stream:
        header = stream.read(84)
        count = _COUNT.unpack_from(header, 80)[0] if len(header) == 84 else None
        if count is not None and size == 84 + _FACET.size * count:
            if count > _MAX_FACETS:
                raise ValueError("В STL более 2 млн треугольников")
            for start in range(0, count, 4096):
                records = stream.read(_FACET.size * min(count - start, 4096))
                for facet in _FACET.iter_unpack(records):
                    yield facet[3:6], facet[6:9], facet[9:12]
            return
        if not header.lstrip().lower().startswith(b"solid"):
            raise ValueError("Неверный заголовок или размер STL")
        stream.seek(0)
        vertices = None
        count = 0
        for line in stream:
            fields = line.lower().split()
            if not fields:
                continue
            keyword = fields[0]
            if keyword == b"facet" and vertices is None:
                vertices = []
            elif keyword == b"vertex" and vertices is not None and len(fields) == 4 and len(vertices) < 3:
                vertices.append(tuple(float(value) for value in fields[1:]))
            elif keyword == b"endfacet" and vertices is not None and len(vertices) == 3:
                count += 1
                if count > _MAX_FACETS:
                    raise ValueError("В STL более 2 млн треугольников")
                yield tuple(vertices)
                vertices = None
            elif keyword not in (b"solid", b"endsolid", b"outer", b"endloop"):
                raise ValueError("Повреждённый треугольник в текстовом STL")
        if vertices is not None:
            raise ValueError("Незавершённый треугольник в текстовом STL")


def _chain_contours(edges):
    neighbors = defaultdict(set)
    for a, b in sorted(edges):
        neighbors[a].add(b)
        neighbors[b].add(a)
    junctions = {point for point, links in neighbors.items() if len(links) != 2}
    branches = sum(len(links) > 2 for links in neighbors.values())

    def follow(start, next_point):
        chain = [start]
        while True:
            prev, current = chain[-1], next_point
            neighbors[prev].remove(current)
            neighbors[current].remove(prev)
            chain.append(current)
            if current == start or current in junctions or not neighbors[current]:
                return chain
            next_point = next(iter(neighbors[current]))

    paths = []
    for start in sorted(junctions):
        while neighbors[start]:
            paths.append(follow(start, min(neighbors[start])))
    for start, links in neighbors.items():
        if links:
            paths.append(follow(start, min(links)))
    return paths, branches


def _corners(points, closed, tolerance):
    if closed:
        before, after = points[-1:] + points[:-1], points[1:] + points[:1]
    else:
        before, after = points[:1] + points[:-1], points[1:] + points[-1:]
    result = []
    for (ax, ay), (bx, by), (cx, cy) in zip(before, points, after):
        ux, uy, vx, vy = bx - ax, by - ay, cx - bx, cy - by
        if ux * vx + uy * vy <= 0 or abs(ux * vy - uy * vx) > tolerance * math.hypot(cx - ax, cy - ay):
            result.append((bx, by))
    return result


def _circle(points, tolerance):
    # Fit to the corners of the STL section, after removing subdivision points on its chords.
    if len(points) < 12:
        return None
    n = len(points)
    mx, my = (math.fsum(axis) / n for axis in zip(*points))
    xx = xy = yy = xq = yq = 0.
    for x, y in points:
        u, v = x - mx, y - my
        q = u*u + v*v
        xx += u*u
        xy += u*v
        yy += v*v
        xq += u*q
        yq += v*q
    determinant = xx*yy - xy*xy
    if determinant <= (xx + yy)**2 * 1e-8:
        return None
    cx = mx + (yy*xq - xy*yq) / (2*determinant)
    cy = my + (xx*yq - xy*xq) / (2*determinant)
    distances = [math.hypot(x - cx, y - cy) for x, y in points]
    radius = math.fsum(distances) / n
    error = max(abs(value - radius) for value in distances)
    angles = sorted(math.atan2(y - cy, x - cx) for x, y in points)
    gap = max(b - a for a, b in pairwise(angles + [angles[0] + math.tau]))
    if error > max(tolerance * 2, radius * 0.003) or gap > math.pi / 4:
        return None
    chord_error = max(abs(math.hypot((a[0]+b[0])/2-cx, (a[1]+b[1])/2-cy) - radius)
                      for a, b in pairwise(points + points[:1]))
    return {"center_mm": [cx, cy], "diameter_mm": 2*radius,
            "fit_max_error_mm": error, "chord_midpoint_max_error_mm": chord_error}


class _Section:
    def __init__(self, plane, offset, tolerance):
        self.plane, self.offset, self.tolerance = plane, offset, tolerance
        self.u, self.v, self.n = _PLANES[plane]
        self.points = {}
        self.edges = set()
        self.coplanar = 0

    def add(self, triangle):
        u, v, n = self.u, self.v, self.n
        signed = [p[n] - self.offset for p in triangle]
        tol = self.tolerance
        if min(signed) > tol or max(signed) < -tol:
            return
        sides = [0 if abs(z) <= tol else (1 if z > 0 else -1) for z in signed]
        if not any(sides):
            self.coplanar += 1
            return
        points = [(p[u], p[v]) for p, side in zip(triangle, sides) if side == 0]
        for i, j in ((0, 1), (1, 2), (2, 0)):
            if sides[i] * sides[j] == -1:
                if signed[i] > signed[j]:
                    i, j = j, i
                a, b = triangle[i], triangle[j]
                t = -signed[i] / (signed[j] - signed[i])
                points.append((a[u] + t*(b[u]-a[u]), a[v] + t*(b[v]-a[v])))
        if len(points) != 2:
            return
        a, b = (tuple(round(value / tol) for value in point) for point in points)
        if a != b:
            self.points.setdefault(a, points[0])
            self.points.setdefault(b, points[1])
            self.edges.add(tuple(sorted((a, b))))
            if len(self.edges) > _MAX_SECTION_EDGES:
                raise ValueError(f"Слишком много отрезков в сечении {self.plane} на {self.offset:g} мм")

    def result(self, max_points, point_budget):
        paths, branches = _chain_contours(self.edges)
        contours = []
        for path in paths:
            closed = path[0] == path[-1] and len(path) > 3
            points = [self.points[key] for key in (path[:-1] if closed else path)]
            points = _corners(points, closed, self.tolerance) or points
            low, high = (tuple(fn(axis) for axis in zip(*points)) for fn in (min, max))
            area = (abs(math.fsum((a[0] - low[0])*(b[1] - low[1]) - (a[1] - low[1])*(b[0] - low[0])
                                  for a, b in pairwise(points + points[:1]))) / 2 if closed else None)
            contours.append((points, {"closed": closed, "point_count": len(points),
                                      "bounds_mm": {"min": low, "max": high},
                                      "area_mm2": area,
                                      "circle_candidate": _circle(points, self.tolerance) if closed else None}))
        contours.sort(key=lambda pair: (pair[1]["area_mm2"] or 0, len(pair[0])), reverse=True)
        details = []
        for points, record in contours[:32]:
            returned = min(len(points), max_points, point_budget)
            record["points_mm"] = [points[i * len(points) // returned] for i in range(returned)] if returned else []
            record["points_truncated"] = returned < len(points)
            point_budget -= returned
            details.append(record)
        return {"plane": self.plane, "offset_mm": self.offset, "coordinate_axes": list(self.plane),
                "coplanar_triangles": self.coplanar, "branch_vertices": branches,
                "contour_count": len(contours), "contours_truncated": len(contours) > len(details),
                "contours": details}, point_budget


def measure_stl(path, sections, scale, tolerance, max_points):
    section_calculations = [_Section(plane, offset, tolerance) for plane, offset in sections]
    low, high = [math.inf] * 3, [-math.inf] * 3
    count = 0
    for triangle in _stl_triangles(path):
        if scale != 1:
            triangle = tuple(tuple(x * scale for x in point) for point in triangle)
        for point in triangle:
            for i, coordinate in enumerate(point):
                if not math.isfinite(coordinate) or abs(coordinate) > 1e10:
                    raise ValueError("STL содержит координаты вне диапазона ±10¹⁰ мм")
                low[i] = min(low[i], coordinate)
                high[i] = max(high[i], coordinate)
        count += 1
        for section in section_calculations:
            section.add(triangle)
    if not count:
        raise ValueError("В STL нет треугольников")
    section_results = []
    point_budget = 3000  # Bound the total coordinate payload across all sections.
    for section in section_calculations:
        result, point_budget = section.result(max_points, point_budget)
        section_results.append(result)
    return BBox(min=low, max=high), count, section_results
