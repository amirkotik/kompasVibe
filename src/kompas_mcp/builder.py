"""Parametric 3D Part & Assembly Builder (Part, Assembly, involute_gear, bolt_circle) and safe AST sandbox.

Allows AI agents to write clean, concise Python scripts in English (with full backward-compatible
Russian aliases) to construct complex 3D parts and multi-part 3D assemblies in KOMPAS-3D.
"""

from __future__ import annotations

import ast
import math
from typing import Any, Iterable, Sequence

from .planner import (
    ближайшее_предпочтительное,
    бобышка,
    зазор,
    зенковка,
    минимальная_стенка,
    номинал,
    под_ключ,
    под_резьбу,
    потай,
    притупление_кромки,
    ребро,
    резьба,
    скругление_угла,
    уклон,
)
from .schemas import Plan


_ACTIVE_REGISTRY: list[Any] | None = None


class Part:
    """Parametric 3D part builder (.m3d). Every operation appends to the plan and returns its operation id."""

    def __init__(self, name: str = "Part", название: str | None = None) -> None:
        actual_name = название if название is not None else name
        self.name = actual_name
        self.название = actual_name
        self._операции: list[dict[str, Any]] = [
            {"id": "doc", "op": "document.new", "name": actual_name[:120]}
        ]
        self._счёт = 0
        self._ждём: dict[str, Any] = {}
        self._файл: str | None = None
        if _ACTIVE_REGISTRY is not None:
            _ACTIVE_REGISTRY.append(self)

    def _ид(self, prefix: str) -> str:
        self._счёт += 1
        return f"{prefix}{self._счёт}"

    @classmethod
    def current(cls, target_id: str):
        """Collect new operations for the inspected current document."""
        if not isinstance(target_id, str) or not target_id:
            raise ValueError("current() requires a target_id from kompas_inspect_model")
        obj = cls("Current part")
        obj._операции = [{"id": "current", "op": "document.rebuild"}]
        obj._editing_target = target_id
        return obj

    def _добавить(self, op_dict: dict[str, Any]) -> str:
        self._операции.append(op_dict)
        return op_dict["id"]

    # ── 1. Sketches ──────────────────────────────────────────────────────────

    def sketch(
        self,
        plane: str = "XY",
        offset: float = 0.0,
        on_face: str | None = None,
        face: str = "top",
        *,
        on_face_of: str | None = None,
        face_target: str | None = None,
        origin: Sequence[float] | None = None,
        angle: float = 0.0,
        плоскость: str | None = None,
        смещение: float | None = None,
        на_грани: str | None = None,
        грань: str | None = None,
    ) -> str:
        actual_plane = плоскость if плоскость is not None else plane
        actual_offset = смещение if смещение is not None else offset
        actual_on_face = (
            на_грани
            if на_грани is not None
            else (on_face_of if on_face_of is not None else on_face)
        )
        actual_face = грань if грань is not None else face
        return self._добавить(
            {
                "id": self._ид("s"),
                "op": "sketch.create",
                "plane": actual_plane,
                "offset": float(actual_offset),
                "on_face_of": actual_on_face,
                "face": actual_face,
                "face_target": face_target,
                "origin": origin,
                "angle": angle,
            }
        )

    create_sketch = sketch
    эскиз = sketch

    def rect(
        self,
        sketch: str | None = None,
        width: float | None = None,
        height: float | None = None,
        center: Sequence[float] = (0.0, 0.0),
        *,
        parameters: tuple[str, str] | None = None,
        expressions: tuple[str | None, str | None] = (None, None),
        w: float | None = None,
        h: float | None = None,
        эскиз: str | None = None,
        ширина: float | None = None,
        высота: float | None = None,
        центр: Sequence[float] | None = None,
    ) -> str:
        sk = эскиз if эскиз is not None else sketch
        actual_w = ширина if ширина is not None else (w if w is not None else width)
        actual_h = высота if высота is not None else (h if h is not None else height)
        actual_c = центр if центр is not None else center
        if sk is None or actual_w is None or actual_h is None:
            raise ValueError("rect() requires sketch, width, and height")
        return self._добавить(
            {
                "id": self._ид("r"),
                "op": "sketch.rectangle",
                "sketch": sk,
                "width": float(actual_w),
                "height": float(actual_h),
                "center": (float(actual_c[0]), float(actual_c[1])),
                "parameters": parameters,
                "expressions": expressions,
            }
        )

    rectangle = rect
    прямоугольник = rect

    def circle(
        self,
        sketch: str | None = None,
        diameter: float | None = None,
        center: Sequence[float] = (0.0, 0.0),
        *,
        parameter: str | None = None,
        expression: str | None = None,
        d: float | None = None,
        radius: float | None = None,
        r: float | None = None,
        эскиз: str | None = None,
        диаметр: float | None = None,
        радиус: float | None = None,
        центр: Sequence[float] | None = None,
    ) -> str:
        sk = эскиз if эскиз is not None else sketch
        actual_d = (
            диаметр
            if диаметр is not None
            else (
                diameter
                if diameter is not None
                else (
                    d
                    if d is not None
                    else (
                        2.0 * float(radius)
                        if radius is not None
                        else (
                            2.0 * float(r)
                            if r is not None
                            else (2.0 * float(радиус) if радиус is not None else None)
                        )
                    )
                )
            )
        )
        actual_c = центр if центр is not None else center
        if sk is None or actual_d is None:
            raise ValueError("circle() requires sketch and diameter (or radius)")
        return self._добавить(
            {
                "id": self._ид("c"),
                "op": "sketch.circle",
                "sketch": sk,
                "diameter": float(actual_d),
                "center": (float(actual_c[0]), float(actual_c[1])),
                "parameter": parameter,
                "expression": expression,
            }
        )

    окружность = circle

    def require_defined(self, sketch: str) -> str:
        """Require KOMPAS to report a fully defined sketch."""
        return self._добавить({
            "id": self._ид("sd"),
            "op": "sketch.require_defined",
            "sketch": sketch,
        })

    def line(
        self,
        sketch: str | None = None,
        points: Iterable[Sequence[float]] | None = None,
        *,
        pts: Iterable[Sequence[float]] | None = None,
        эскиз: str | None = None,
        точки: Iterable[Sequence[float]] | None = None,
    ) -> str:
        sk = эскиз if эскиз is not None else sketch
        raw_pts = точки if точки is not None else (pts if pts is not None else points)
        if sk is None or raw_pts is None:
            raise ValueError("line() requires sketch and points")
        pt_list = [(float(x), float(y)) for x, y in raw_pts]
        if len(pt_list) < 2:
            raise ValueError("line() requires at least 2 points")
        return self._добавить(
            {
                "id": self._ид("ln"),
                "op": "sketch.line",
                "sketch": sk,
                "points": pt_list,
            }
        )

    open_line = line
    линия = line
    ломаная = line

    def polygon(
        self,
        sketch: str | None = None,
        points: Iterable[Sequence[float]] | None = None,
        *,
        pts: Iterable[Sequence[float]] | None = None,
        эскиз: str | None = None,
        точки: Iterable[Sequence[float]] | None = None,
    ) -> str:
        sk = эскиз if эскиз is not None else sketch
        raw_pts = точки if точки is not None else (pts if pts is not None else points)
        if sk is None or raw_pts is None:
            raise ValueError("polygon() requires sketch and points")
        pt_list = [(float(x), float(y)) for x, y in raw_pts]
        if len(pt_list) < 3:
            raise ValueError("polygon() requires at least 3 points")
        return self._добавить(
            {
                "id": self._ид("p"),
                "op": "sketch.polygon",
                "sketch": sk,
                "points": pt_list,
            }
        )

    contour = polygon
    polyline = polygon
    контур = polygon

    def regular_polygon(
        self,
        sketch: str | None = None,
        sides: int = 6,
        diameter: float | None = None,
        inscribed: bool = False,
        center: Sequence[float] = (0.0, 0.0),
        angle: float = 0.0,
        *,
        across_flats: float | None = None,
        flat_to_flat: float | None = None,
        radius: float | None = None,
        эскиз: str | None = None,
        сторон: int | None = None,
        диаметр: float | None = None,
        под_ключ: float | None = None,
        вписанный: bool | None = None,
        центр: Sequence[float] | None = None,
        угол: float | None = None,
    ) -> str:
        sk = эскиз if эскиз is not None else sketch
        actual_sides = сторон if сторон is not None else sides
        af = под_ключ if под_ключ is not None else (across_flats if across_flats is not None else flat_to_flat)
        if af is not None:
            actual_d = float(af)
            actual_insc = True
        else:
            actual_d = (
                диаметр
                if диаметр is not None
                else (diameter if diameter is not None else (2.0 * float(radius) if radius is not None else None))
            )
            actual_insc = bool(вписанный if вписанный is not None else inscribed)
        actual_c = центр if центр is not None else center
        actual_a = угол if угол is not None else angle
        if sk is None or actual_d is None:
            raise ValueError("regular_polygon() requires sketch and diameter (or across_flats)")
        return self._добавить(
            {
                "id": self._ид("rpg"),
                "op": "sketch.regular_polygon",
                "sketch": sk,
                "sides": int(actual_sides),
                "diameter": float(actual_d),
                "inscribed": actual_insc,
                "center": (float(actual_c[0]), float(actual_c[1])),
                "angle": float(actual_a),
            }
        )

    reg_polygon = regular_polygon
    правильный_многоугольник = regular_polygon

    def hex(
        self,
        sketch: str | None = None,
        flat_to_flat: float | None = None,
        center: Sequence[float] = (0.0, 0.0),
        angle: float = 0.0,
        *,
        across_flats: float | None = None,
        width: float | None = None,
        diameter: float | None = None,
        эскиз: str | None = None,
        под_ключ: float | None = None,
        центр: Sequence[float] | None = None,
        угол: float | None = None,
    ) -> str:
        """Draw a regular hexagon by wrench flat-to-flat size S (or circumscribed circle diameter)."""
        s_val = (
            под_ключ
            if под_ключ is not None
            else (
                flat_to_flat
                if flat_to_flat is not None
                else (across_flats if across_flats is not None else (width if width is not None else diameter))
            )
        )
        if s_val is None:
            raise ValueError("hex() requires flat_to_flat (wrench size S)")
        return self.regular_polygon(
            sketch=эскиз if эскиз is not None else sketch,
            sides=6,
            diameter=float(s_val),
            inscribed=True,
            center=центр if центр is not None else center,
            angle=угол if угол is not None else angle,
        )

    hexagon = hex
    шестигранник = hex

    def arc(
        self,
        sketch: str | None = None,
        diameter: float | None = None,
        center: Sequence[float] = (0.0, 0.0),
        start_angle: float = 0.0,
        end_angle: float = 180.0,
        *,
        radius: float | None = None,
        start: float | None = None,
        end: float | None = None,
        эскиз: str | None = None,
        диаметр: float | None = None,
        центр: Sequence[float] | None = None,
        начало: float | None = None,
        конец: float | None = None,
    ) -> str:
        sk = эскиз if эскиз is not None else sketch
        actual_d = (
            диаметр
            if диаметр is not None
            else (diameter if diameter is not None else (2.0 * float(radius) if radius is not None else None))
        )
        actual_c = центр if центр is not None else center
        a1 = начало if начало is not None else (start if start is not None else start_angle)
        a2 = конец if конец is not None else (end if end is not None else end_angle)
        if sk is None or actual_d is None:
            raise ValueError("arc() requires sketch and diameter (or radius)")
        return self._добавить(
            {
                "id": self._ид("ar"),
                "op": "sketch.arc",
                "sketch": sk,
                "diameter": float(actual_d),
                "center": (float(actual_c[0]), float(actual_c[1])),
                "start_angle": float(a1),
                "end_angle": float(a2),
            }
        )

    дуга = arc

    def slot(
        self,
        sketch: str | None = None,
        length: float | None = None,
        width: float | None = None,
        center: Sequence[float] = (0.0, 0.0),
        angle: float = 0.0,
        *,
        эскиз: str | None = None,
        длина: float | None = None,
        ширина: float | None = None,
        центр: Sequence[float] | None = None,
        угол: float | None = None,
    ) -> str:
        sk = эскиз if эскиз is not None else sketch
        actual_l = длина if длина is not None else length
        actual_w = ширина if ширина is not None else width
        actual_c = центр if центр is not None else center
        actual_a = угол if угол is not None else angle
        if sk is None or actual_l is None or actual_w is None:
            raise ValueError("slot() requires sketch, length, and width")
        return self._добавить(
            {
                "id": self._ид("sl"),
                "op": "sketch.slot",
                "sketch": sk,
                "length": float(actual_l),
                "width": float(actual_w),
                "center": (float(actual_c[0]), float(actual_c[1])),
                "angle": float(actual_a),
            }
        )

    паз = slot

    def rounded_rect(
        self,
        sketch: str | None = None,
        width: float | None = None,
        height: float | None = None,
        radius: float | None = None,
        center: Sequence[float] = (0.0, 0.0),
        *,
        w: float | None = None,
        h: float | None = None,
        r: float | None = None,
        эскиз: str | None = None,
        ширина: float | None = None,
        высота: float | None = None,
        радиус: float | None = None,
        центр: Sequence[float] | None = None,
    ) -> str:
        sk = эскиз if эскиз is not None else sketch
        actual_w = ширина if ширина is not None else (w if w is not None else width)
        actual_h = высота if высота is not None else (h if h is not None else height)
        actual_r = радиус if радиус is not None else (r if r is not None else radius)
        actual_c = центр if центр is not None else center
        if sk is None or actual_w is None or actual_h is None or actual_r is None:
            raise ValueError("rounded_rect() requires sketch, width, height, and radius")
        return self._добавить(
            {
                "id": self._ид("rr"),
                "op": "sketch.rounded_rect",
                "sketch": sk,
                "width": float(actual_w),
                "height": float(actual_h),
                "radius": float(actual_r),
                "center": (float(actual_c[0]), float(actual_c[1])),
            }
        )

    скруглённый_прямоугольник = rounded_rect
    скругленный_прямоугольник = rounded_rect

    def ellipse(
        self,
        sketch: str | None = None,
        width: float | None = None,
        height: float | None = None,
        center: Sequence[float] = (0.0, 0.0),
        angle: float = 0.0,
        *,
        эскиз: str | None = None,
        ширина: float | None = None,
        высота: float | None = None,
        центр: Sequence[float] | None = None,
        угол: float | None = None,
    ) -> str:
        sk = эскиз if эскиз is not None else sketch
        actual_w = ширина if ширина is not None else width
        actual_h = высота if высота is not None else height
        actual_c = центр if центр is not None else center
        actual_a = угол if угол is not None else angle
        if sk is None or actual_w is None or actual_h is None:
            raise ValueError("ellipse() requires sketch, width, and height")
        return self._добавить(
            {
                "id": self._ид("el"),
                "op": "sketch.ellipse",
                "sketch": sk,
                "width": float(actual_w),
                "height": float(actual_h),
                "center": (float(actual_c[0]), float(actual_c[1])),
                "angle": float(actual_a),
            }
        )

    эллипс = ellipse

    # ── 2. 3D Features ───────────────────────────────────────────────────────

    def extrude(
        self,
        sketch: str | None = None,
        depth: float | None = None,
        mode: str = "new",
        direction: str = "normal",
        profile: Any = 0,
        *,
        depth2: float = 0.0,
        draft: float = 0.0,
        to_face: str | None = None,
        new_body: bool = False,
        height: float | None = None,
        distance: float | None = None,
        length: float | None = None,
        symmetric: bool = False,
        эскиз: str | None = None,
        глубина: float | None = None,
        глубина2: float | None = None,
        уклон: float | None = None,
        режим: str | None = None,
        направление: str | None = None,
        контур: Any = None,
    ) -> str:
        sk = эскиз if эскиз is not None else sketch
        actual_depth = (
            глубина
            if глубина is not None
            else (
                depth
                if depth is not None
                else (
                    height
                    if height is not None
                    else (distance if distance is not None else length)
                )
            )
        )
        actual_depth2 = глубина2 if глубина2 is not None else depth2
        actual_draft = уклон if уклон is not None else draft
        actual_mode = режим if режим is not None else mode
        actual_dir = направление if направление is not None else ("symmetric" if symmetric else direction)
        actual_prof = контур if контур is not None else profile
        if sk is None or (actual_depth is None and to_face is None):
            raise ValueError("extrude() requires sketch and depth or to_face")
        return self._добавить(
            {
                "id": self._ид("e"),
                "op": "feature.extrude",
                "sketch": sk,
                "depth": float(actual_depth) if actual_depth is not None else 0.0,
                "depth2": float(actual_depth2),
                "draft": float(actual_draft),
                "mode": actual_mode,
                "direction": actual_dir,
                "profile": actual_prof,
                "to_face": to_face,
                "new_body": new_body,
            }
        )

    выдавить = extrude

    def revolve(
        self,
        sketch: str | None = None,
        axis: str = "Z",
        angle: float = 360.0,
        mode: str = "new",
        *,
        эскиз: str | None = None,
        ось: str | None = None,
        угол: float | None = None,
        режим: str | None = None,
    ) -> str:
        sk = эскиз if эскиз is not None else sketch
        actual_axis = ось if ось is not None else axis
        actual_angle = угол if угол is not None else angle
        actual_mode = режим if режим is not None else mode
        if sk is None:
            raise ValueError("revolve() requires sketch")
        return self._добавить(
            {
                "id": self._ид("rv"),
                "op": "feature.revolve",
                "sketch": sk,
                "axis": actual_axis,
                "angle": float(actual_angle),
                "mode": actual_mode,
            }
        )

    вращать = revolve

    def loft(
        self,
        sketches: Sequence[str] | None = None,
        mode: str = "new",
        *,
        sections: Sequence[str] | None = None,
        guides: Sequence[str] = (),
        couplings: Sequence[Sequence[Sequence[float]]] = (),
        new_body: bool = False,
        эскизы: Sequence[str] | None = None,
        сечения: Sequence[str] | None = None,
        режим: str | None = None,
    ) -> str:
        raw_sk = (
            эскизы
            if эскизы is not None
            else (сечения if сечения is not None else (sections if sections is not None else sketches))
        )
        actual_mode = режим if режим is not None else mode
        if not raw_sk or len(raw_sk) < 2:
            raise ValueError("loft() requires at least 2 sketches")
        return self._добавить(
            {
                "id": self._ид("lf"),
                "op": "feature.loft",
                "sketches": [str(s) for s in raw_sk],
                "mode": actual_mode,
                "guides": list(guides),
                "couplings": list(couplings),
                "new_body": new_body,
            }
        )

    по_сечениям = loft

    def spline3d(self, points: Sequence[Sequence[float]]) -> str:
        """Create an interpolated 3D curve through points in model coordinates."""
        return self._добавить({"id": self._ид("curve"), "op": "curve.spline3d", "points": list(points)})

    def boolean(self, base: str, tools: Sequence[str], operation: str) -> str:
        """Combine bodies addressed by operation IDs or inspection targets."""
        return self._добавить({"id": self._ид("bool"), "op": "feature.boolean",
                               "base": base, "tools": list(tools), "operation": operation})

    def sweep(
        self,
        profile: str | None = None,
        path: str | None = None,
        mode: str = "new",
        *,
        sketch: str | None = None,
        trajectory: str | None = None,
        сечение: str | None = None,
        траектория: str | None = None,
        режим: str | None = None,
    ) -> str:
        actual_prof = сечение if сечение is not None else (profile if profile is not None else sketch)
        actual_path = траектория if траектория is not None else (path if path is not None else trajectory)
        actual_mode = режим if режим is not None else mode
        if actual_prof is None or actual_path is None:
            raise ValueError("sweep() requires profile and path sketches")
        return self._добавить(
            {
                "id": self._ид("sw"),
                "op": "feature.sweep",
                "profile": str(actual_prof),
                "path": str(actual_path),
                "mode": actual_mode,
            }
        )

    по_траектории = sweep

    def hole(
        self,
        diameter: float | None = None,
        depth: float | None = None,
        plane: str = "XY",
        offset: float = 0.0,
        on_face: str | None = None,
        face: str = "top",
        center: Sequence[float] = (0.0, 0.0),
        cbore_dia: float | None = None,
        cbore_depth: float | None = None,
        *,
        d: float | None = None,
        on_face_of: str | None = None,
        counterbore: tuple[float, float] | float | None = None,
        counterbore_diameter: float | None = None,
        counterbore_depth: float | None = None,
        диаметр: float | None = None,
        глубина: float | None = None,
        плоскость: str | None = None,
        смещение: float | None = None,
        на_грани: str | None = None,
        грань: str | None = None,
        центр: Sequence[float] | None = None,
        зенковка: tuple[float, float] | float | None = None,
        зенковка_глубина: float | None = None,
    ) -> str:
        actual_d = диаметр if диаметр is not None else (diameter if diameter is not None else d)
        if actual_d is None:
            raise ValueError("hole() requires diameter")
        actual_depth = глубина if глубина is not None else depth
        actual_plane = плоскость if плоскость is not None else plane
        actual_offset = смещение if смещение is not None else offset
        actual_on_face = (
            на_грани
            if на_грани is not None
            else (on_face_of if on_face_of is not None else on_face)
        )
        actual_face = грань if грань is not None else face
        actual_c = центр if центр is not None else center

        cb_d = counterbore_diameter if counterbore_diameter is not None else cbore_dia
        cb_h = counterbore_depth if counterbore_depth is not None else (
            зенковка_глубина if зенковка_глубина is not None else cbore_depth
        )
        raw_cb = зенковка if зенковка is not None else counterbore
        if isinstance(raw_cb, (tuple, list)) and len(raw_cb) == 2:
            cb_d = float(raw_cb[0])
            cb_h = float(raw_cb[1])
        elif raw_cb is not None and cb_d is None:
            cb_d = float(raw_cb)

        return self._добавить(
            {
                "id": self._ид("h"),
                "op": "feature.hole",
                "diameter": float(actual_d),
                "depth": None if actual_depth is None else float(actual_depth),
                "plane": actual_plane,
                "offset": float(actual_offset),
                "on_face_of": actual_on_face,
                "face": actual_face,
                "center": (float(actual_c[0]), float(actual_c[1])),
                "counterbore_diameter": None if cb_d is None else float(cb_d),
                "counterbore_depth": None if cb_h is None else float(cb_h),
            }
        )

    отверстие = hole

    def circular_pattern(
        self,
        feature: str | None = None,
        count: int | None = None,
        axis: str = "Z",
        angle: float = 360.0,
        *,
        of: str | None = None,
        operation: str | None = None,
        операция: str | None = None,
        сколько: int | None = None,
        ось: str | None = None,
        угол: float | None = None,
    ) -> str:
        op_id = (
            операция
            if операция is not None
            else (of if of is not None else (operation if operation is not None else feature))
        )
        cnt = сколько if сколько is not None else count
        actual_axis = ось if ось is not None else axis
        actual_angle = угол if угол is not None else angle
        if op_id is None or cnt is None:
            raise ValueError("circular_pattern() requires feature and count")
        return self._добавить(
            {
                "id": self._ид("pc"),
                "op": "feature.pattern.circular",
                "of": op_id,
                "count": int(cnt),
                "axis": actual_axis,
                "angle": float(actual_angle),
            }
        )

    pattern_circular = circular_pattern
    по_кругу = circular_pattern

    def linear_pattern(
        self,
        feature: str | None = None,
        count: int | None = None,
        step: float | None = None,
        axis: str = "X",
        count2: int = 1,
        step2: float = 0.0,
        axis2: str = "Y",
        *,
        of: str | None = None,
        operation: str | None = None,
        операция: str | None = None,
        сколько: int | None = None,
        шаг: float | None = None,
        ось: str | None = None,
        сколько2: int | None = None,
        шаг2: float | None = None,
        ось2: str | None = None,
    ) -> str:
        op_id = (
            операция
            if операция is not None
            else (of if of is not None else (operation if operation is not None else feature))
        )
        cnt1 = сколько if сколько is not None else count
        st1 = шаг if шаг is not None else step
        ax1 = ось if ось is not None else axis
        cnt2 = сколько2 if сколько2 is not None else count2
        st2 = шаг2 if шаг2 is not None else step2
        ax2 = ось2 if ось2 is not None else axis2
        if op_id is None or cnt1 is None or st1 is None:
            raise ValueError("linear_pattern() requires feature, count, and step")
        return self._добавить(
            {
                "id": self._ид("pl"),
                "op": "feature.pattern.linear",
                "of": op_id,
                "count": int(cnt1),
                "step": float(st1),
                "axis": ax1,
                "count2": int(cnt2),
                "step2": float(st2),
                "axis2": ax2,
            }
        )

    pattern_linear = linear_pattern
    grid_pattern = linear_pattern
    по_сетке = linear_pattern

    def mirror(
        self,
        feature: str | None = None,
        plane: str = "YZ",
        offset: float = 0.0,
        *,
        of: str | None = None,
        operation: str | None = None,
        операция: str | None = None,
        плоскость: str | None = None,
        смещение: float | None = None,
    ) -> str:
        op_id = (
            операция
            if операция is not None
            else (of if of is not None else (operation if operation is not None else feature))
        )
        actual_plane = плоскость if плоскость is not None else plane
        actual_offset = смещение if смещение is not None else offset
        if op_id is None:
            raise ValueError("mirror() requires feature")
        return self._добавить(
            {
                "id": self._ид("mi"),
                "op": "feature.mirror",
                "of": op_id,
                "plane": actual_plane,
                "offset": float(actual_offset),
            }
        )

    зеркалить = mirror

    def mirror_body(
        self,
        plane: str = "YZ",
        offset: float = 0.0,
        *,
        плоскость: str | None = None,
        смещение: float | None = None,
    ) -> str:
        actual_plane = плоскость if плоскость is not None else plane
        actual_offset = смещение if смещение is not None else offset
        return self._добавить(
            {
                "id": self._ид("mb"),
                "op": "feature.mirror_body",
                "plane": actual_plane,
                "offset": float(actual_offset),
            }
        )

    mirror_all = mirror_body
    зеркалить_тело = mirror_body
    зеркалить_всё = mirror_body

    def fillet(
        self,
        feature: str | None = None,
        radius: float | None = None,
        where: str = "all",
        *,
        edge_targets: Sequence[str] | None = None,
        r: float | None = None,
        of: str | None = None,
        operation: str | None = None,
        face: str | None = None,
        операция: str | None = None,
        радиус: float | None = None,
        где: str | None = None,
    ) -> str:
        op_id = (
            операция
            if операция is not None
            else (of if of is not None else (operation if operation is not None else feature))
        )
        actual_r = радиус if радиус is not None else (r if r is not None else radius)
        actual_where = где if где is not None else (face if face is not None else where)
        if (op_id is None) == (edge_targets is None) or actual_r is None:
            raise ValueError("fillet() requires radius and either feature or edge_targets")
        return self._добавить(
            {
                "id": self._ид("fl"),
                "op": "feature.fillet",
                "edges": {"of": op_id, "where": actual_where} if edge_targets is None else {"target_ids": list(edge_targets)},
                "radius": float(actual_r),
            }
        )

    скруглить = fillet

    def chamfer(
        self,
        feature: str | None = None,
        distance: float | None = None,
        where: str = "all",
        angle: float = 45.0,
        *,
        size: float | None = None,
        length: float | None = None,
        d: float | None = None,
        of: str | None = None,
        operation: str | None = None,
        face: str | None = None,
        операция: str | None = None,
        катет: float | None = None,
        где: str | None = None,
        угол: float | None = None,
    ) -> str:
        op_id = (
            операция
            if операция is not None
            else (of if of is not None else (operation if operation is not None else feature))
        )
        actual_dist = (
            катет
            if катет is not None
            else (
                distance
                if distance is not None
                else (size if size is not None else (length if length is not None else d))
            )
        )
        actual_where = где if где is not None else (face if face is not None else where)
        actual_angle = угол if угол is not None else angle
        if op_id is None or actual_dist is None:
            raise ValueError("chamfer() requires feature and distance")
        return self._добавить(
            {
                "id": self._ид("ch"),
                "op": "feature.chamfer",
                "edges": {"of": op_id, "where": actual_where},
                "distance": float(actual_dist),
                "angle": float(actual_angle),
            }
        )

    фаска = chamfer

    def shell(
        self,
        thickness: float | None = None,
        feature: str | None = None,
        where: str = "top",
        *,
        of: str | None = None,
        operation: str | None = None,
        face: str | None = None,
        толщина: float | None = None,
        операция: str | None = None,
        где: str | None = None,
    ) -> str:
        actual_t = толщина if толщина is not None else thickness
        op_id = (
            операция
            if операция is not None
            else (of if of is not None else (operation if operation is not None else feature))
        )
        actual_where = где if где is not None else (face if face is not None else where)
        if actual_t is None:
            raise ValueError("shell() requires thickness")
        faces = None if op_id is None else {"of": op_id, "where": actual_where}
        return self._добавить(
            {
                "id": self._ид("sh"),
                "op": "feature.shell",
                "thickness": float(actual_t),
                "open_faces": faces,
            }
        )

    оболочка = shell

    def rib(
        self,
        sketch: str | None = None,
        thickness: float | None = None,
        symmetric: bool = True,
        *,
        эскиз: str | None = None,
        толщина: float | None = None,
        симметрично: bool | None = None,
    ) -> str:
        sk = эскиз if эскиз is not None else sketch
        actual_t = толщина if толщина is not None else thickness
        actual_sym = симметрично if симметрично is not None else symmetric
        if sk is None or actual_t is None:
            raise ValueError("rib() requires sketch and thickness")
        return self._добавить(
            {
                "id": self._ид("rb"),
                "op": "feature.rib",
                "sketch": sk,
                "thickness": float(actual_t),
                "symmetric": bool(actual_sym),
            }
        )

    ребро = rib

    def material(
        self,
        name: str | None = None,
        density: float = 7.85,
        marking: str = "",
        *,
        название: str | None = None,
        плотность: float | None = None,
        обозначение: str | None = None,
    ) -> str:
        actual_name = название if название is not None else name
        actual_dens = плотность if плотность is not None else density
        actual_mark = обозначение if обозначение is not None else marking
        if not actual_name:
            raise ValueError("material() requires material name")
        return self._добавить(
            {
                "id": self._ид("mat"),
                "op": "document.material",
                "name": str(actual_name),
                "density": float(actual_dens),
                "marking": str(actual_mark),
            }
        )

    set_material = material
    материал = material

    def rebuild(self) -> str:
        return self._добавить({"id": self._ид("rb"), "op": "document.rebuild"})

    перестроить = rebuild

    def save(
        self,
        filename: str | None = None,
        *,
        file: str | None = None,
        path: str | None = None,
        имя_файла: str | None = None,
    ) -> str:
        actual_file = (
            имя_файла
            if имя_файла is not None
            else (filename if filename is not None else (file if file is not None else path))
        )
        if not actual_file:
            raise ValueError("save() requires filename")
        self._файл = str(actual_file)
        return self._добавить(
            {
                "id": self._ид("save"),
                "op": "document.save",
                "filename": self._файл,
            }
        )

    сохранить = save

    def expect(
        self,
        bbox: Sequence[float] | None = None,
        volume: float | None = None,
        bodies: int | None = 1,
        internal: Iterable[float] = (),
        tol: float = 0.01,
        *,
        size: Sequence[float] | None = None,
        size_mm: Sequence[float] | None = None,
        volume_mm3: float | None = None,
        tolerance: float | None = None,
        габарит: Sequence[float] | None = None,
        объём: float | None = None,
        объем: float | None = None,
        тел: int | None = None,
        внутри: Iterable[float] | None = None,
        допуск: float | None = None,
    ) -> None:
        actual_tol = допуск if допуск is not None else (tolerance if tolerance is not None else tol)
        actual_bbox = (
            габарит
            if габарит is not None
            else (bbox if bbox is not None else (size if size is not None else size_mm))
        )
        actual_vol = (
            объём
            if объём is not None
            else (объем if объем is not None else (volume if volume is not None else volume_mm3))
        )
        actual_bodies = тел if тел is not None else bodies
        actual_internal = внутри if внутри is not None else internal

        exp: dict[str, Any] = {"tol_rel": float(actual_tol)}
        if actual_bbox is not None:
            exp["size_mm"] = tuple(float(v) for v in actual_bbox)
        if actual_vol is not None:
            exp["volume_mm3"] = float(actual_vol)
        if actual_bodies is not None:
            exp["bodies"] = int(actual_bodies)
        int_tuple = tuple(float(v) for v in actual_internal)
        if int_tuple:
            exp["internal_mm"] = int_tuple
        self._ждём = exp

    ждём = expect
    ждем = expect

    def to_plan(self) -> dict[str, Any]:
        ops = list(self._операции)
        has_save = any(op.get("op") == "document.save" for op in ops)
        if not has_save and len(ops) > 1 and not getattr(self, "_editing_target", ""):
            safe_name = "".join(
                ch if ch.isalnum() or ch in ("_", "-") else "_"
                for ch in self.name
            ).strip("_") or "part"
            filename = f"{safe_name}.m3d"
            self._файл = filename
            ops.append(
                {
                    "id": self._ид("auto_save"),
                    "op": "document.save",
                    "filename": filename,
                }
            )
        return {
            "plan_version": "1.0",
            "title": self.name[:200],
            "edit_target": getattr(self, "_editing_target", ""),
            "ops": ops,
            "expect": self._ждём or None,
        }

    план = to_plan


Деталь = Part


class Assembly:
    """Parametric 3D assembly builder (.a3d) from 3D parts (.m3d)."""

    def __init__(self, name: str = "Assembly", название: str | None = None) -> None:
        actual_name = название if название is not None else name
        self.name = actual_name
        self.название = actual_name
        self._операции: list[dict[str, Any]] = [
            {"id": "asm_doc", "op": "assembly.new", "name": actual_name[:120]}
        ]
        self._счёт = 0
        self._ждём: dict[str, Any] = {}
        self._файл: str | None = None
        if _ACTIVE_REGISTRY is not None:
            _ACTIVE_REGISTRY.append(self)

    def _ид(self, prefix: str) -> str:
        self._счёт += 1
        return f"{prefix}{self._счёт}"

    @classmethod
    def current(cls, target_id: str):
        """Collect additions for the inspected existing assembly."""
        if not isinstance(target_id, str) or not target_id:
            raise ValueError("current() requires a target_id from kompas_inspect_model")
        obj = cls("Current assembly")
        obj._операции = [{"id": "current", "op": "document.rebuild"}]
        obj._editing_target = target_id
        return obj

    def _добавить(self, op_dict: dict[str, Any]) -> str:
        self._операции.append(op_dict)
        return op_dict["id"]

    def add(
        self,
        part: str | Part | None = None,
        x: float = 0.0,
        y: float = 0.0,
        z: float = 0.0,
        rx: float = 0.0,
        ry: float = 0.0,
        rz: float = 0.0,
        fixed: bool = False,
        external: bool = False,
        *,
        file: str | Part | None = None,
        деталь_или_файл: str | Part | None = None,
        зафиксировать: bool | None = None,
        внешняя: bool | None = None,
    ) -> str:
        target = (
            деталь_или_файл
            if деталь_или_файл is not None
            else (file if file is not None else part)
        )
        if target is None:
            raise ValueError("add() requires a Part object or .m3d filename")
        actual_fixed = зафиксировать if зафиксировать is not None else fixed
        actual_ext = внешняя if внешняя is not None else external

        if isinstance(target, Part):
            if not target._файл:
                safe_name = "".join(
                    ch if ch.isalnum() or ch in ("_", "-") else "_"
                    for ch in target.name
                ).strip("_") or "part"
                target.save(f"{safe_name}_{self._счёт + 1}.m3d")
            filename = target._файл or "part.m3d"
        else:
            filename = str(target)

        return self._добавить(
            {
                "id": self._ид("comp"),
                "op": "assembly.add_part",
                "file": filename,
                "x": float(x),
                "y": float(y),
                "z": float(z),
                "rx": float(rx),
                "ry": float(ry),
                "rz": float(rz),
                "fixed": bool(actual_fixed),
                "external": bool(actual_ext),
            }
        )

    add_part = add
    insert = add
    вставить = add

    def mate_dependent(self, base: str, component: str) -> str:
        """Keep a newly added component in its current position relative to the base."""
        return self._добавить({
            "id": self._ид("mate"),
            "op": "assembly.mate_dependent",
            "base": base,
            "component": component,
        })

    def mate(
        self,
        kind: str,
        first: tuple[str, str] | str,
        second: tuple[str, str] | str,
        *,
        value: float | None = None,
        alignment: str = "closest",
    ) -> str:
        """Use component datums or fresh planar face IDs from an assembly inspection."""
        def encode(end):
            if isinstance(end, str):
                return end
            component, datum = end
            return {"component": component, "datum": datum}

        return self._добавить({
            "id": self._ид("mate"),
            "op": "assembly.mate",
            "kind": kind,
            "first": encode(first),
            "second": encode(second),
            "value": value,
            "alignment": alignment,
        })

    def material(
        self,
        name: str | None = None,
        density: float = 7.85,
        marking: str = "",
        *,
        название: str | None = None,
        плотность: float | None = None,
        обозначение: str | None = None,
    ) -> str:
        actual_name = название if название is not None else name
        actual_dens = плотность if плотность is not None else density
        actual_mark = обозначение if обозначение is not None else marking
        if not actual_name:
            raise ValueError("material() requires material name")
        return self._добавить(
            {
                "id": self._ид("mat"),
                "op": "document.material",
                "name": str(actual_name),
                "density": float(actual_dens),
                "marking": str(actual_mark),
            }
        )

    set_material = material
    материал = material

    def rebuild(self) -> str:
        return self._добавить({"id": self._ид("rb"), "op": "document.rebuild"})

    перестроить = rebuild

    def save(
        self,
        filename: str | None = None,
        *,
        file: str | None = None,
        path: str | None = None,
        имя_файла: str | None = None,
    ) -> str:
        actual_file = (
            имя_файла
            if имя_файла is not None
            else (filename if filename is not None else (file if file is not None else path))
        )
        if not actual_file:
            raise ValueError("save() requires filename")
        self._файл = str(actual_file)
        return self._добавить(
            {
                "id": self._ид("save"),
                "op": "document.save",
                "filename": self._файл,
            }
        )

    сохранить = save

    def expect(
        self,
        bbox: Sequence[float] | None = None,
        volume: float | None = None,
        parts: int | None = None,
        bodies: int | None = None,
        tol: float = 0.01,
        *,
        size: Sequence[float] | None = None,
        components: int | None = None,
        tolerance: float | None = None,
        габарит: Sequence[float] | None = None,
        объём: float | None = None,
        объем: float | None = None,
        деталей: int | None = None,
        тел: int | None = None,
        допуск: float | None = None,
    ) -> None:
        actual_tol = допуск if допуск is not None else (tolerance if tolerance is not None else tol)
        actual_bbox = габарит if габарит is not None else (bbox if bbox is not None else size)
        actual_vol = объём if объём is not None else (объем if объем is not None else volume)
        count = (
            деталей
            if деталей is not None
            else (
                parts
                if parts is not None
                else (components if components is not None else (тел if тел is not None else bodies))
            )
        )
        exp: dict[str, Any] = {"tol_rel": float(actual_tol)}
        if actual_bbox is not None:
            exp["size_mm"] = tuple(float(v) for v in actual_bbox)
        if actual_vol is not None:
            exp["volume_mm3"] = float(actual_vol)
        if count is not None:
            exp["bodies"] = int(count)
        self._ждём = exp

    ждём = expect
    ждем = expect

    def to_plan(self) -> dict[str, Any]:
        ops = list(self._операции)
        has_save = any(op.get("op") == "document.save" for op in ops)
        if not has_save and len(ops) > 1 and not getattr(self, "_editing_target", ""):
            safe_name = "".join(
                ch if ch.isalnum() or ch in ("_", "-") else "_"
                for ch in self.name
            ).strip("_") or "part"
            filename = f"{safe_name}.a3d"
            self._файл = filename
            ops.append(
                {
                    "id": self._ид("auto_save"),
                    "op": "document.save",
                    "filename": filename,
                }
            )
        return {
            "plan_version": "1.0",
            "title": self.name[:200],
            "edit_target": getattr(self, "_editing_target", ""),
            "ops": ops,
            "expect": self._ждём or None,
        }

    план = to_plan


Сборка = Assembly


# ── Geometric & ISO Fastener Helper Functions ────────────────────────────────


def bolt_circle(
    count: int | None = None,
    diameter: float | None = None,
    start_angle: float = 0.0,
    *,
    сколько: int | None = None,
    диаметр: float | None = None,
    начало: float | None = None,
) -> list[tuple[float, float]]:
    """Coordinates (x, y) of hole centers on a bolt circle."""
    cnt = сколько if сколько is not None else count
    dia = диаметр if диаметр is not None else diameter
    a0 = начало if начало is not None else start_angle
    if cnt is None or dia is None:
        raise ValueError("bolt_circle() requires count and diameter")
    r = float(dia) / 2.0
    step = 360.0 / int(cnt)
    return [
        (
            r * math.cos(math.radians(float(a0) + step * i)),
            r * math.sin(math.radians(float(a0) + step * i)),
        )
        for i in range(int(cnt))
    ]


circle_points = bolt_circle
точки_по_кругу = bolt_circle


def involute_gear(
    module: float | None = None,
    teeth: int | None = None,
    pressure_angle: float = 20.0,
    points_per_tooth: int = 8,
    *,
    m: float | None = None,
    z: int | None = None,
    модуль: float | None = None,
    зубьев: int | None = None,
    угол_зацепления: float | None = None,
    точек_на_зуб: int | None = None,
) -> list[tuple[float, float]]:
    """Closed 2D involute spur gear profile points (x, y) for given module m and tooth count z."""
    mod = модуль if модуль is not None else (module if module is not None else m)
    z_cnt = зубьев if зубьев is not None else (teeth if teeth is not None else z)
    pa = угол_зацепления if угол_зацепления is not None else pressure_angle
    ppt = точек_на_зуб if точек_на_зуб is not None else points_per_tooth
    if mod is None or z_cnt is None:
        raise ValueError("involute_gear() requires module and teeth")
    z_int = int(z_cnt)
    if z_int < 6:
        raise ValueError("teeth count must be at least 6")
    m_val = float(mod)
    alpha = math.radians(float(pa))
    r_pitch = m_val * z_int / 2.0
    r_base = r_pitch * math.cos(alpha)
    r_tip = r_pitch + m_val
    r_root = r_pitch - 1.25 * m_val

    def inv_angle(r: float) -> float:
        if r <= r_base:
            return 0.0
        k = math.sqrt((r / r_base) ** 2 - 1.0)
        return k - math.atan(k)

    half_tooth = math.pi / (2.0 * z_int) + inv_angle(r_pitch)
    step = 2.0 * math.pi / z_int

    pts: list[tuple[float, float]] = []
    for tooth in range(z_int):
        center = tooth * step
        radii = [
            r_base + (r_tip - r_base) * i / (int(ppt) - 1)
            for i in range(int(ppt))
        ]
        for r in radii:
            ang = center - half_tooth + inv_angle(r)
            pts.append((r * math.cos(ang), r * math.sin(ang)))
        for r in reversed(radii):
            ang = center + half_tooth - inv_angle(r)
            pts.append((r * math.cos(ang), r * math.sin(ang)))
        mid = center + step / 2.0
        pts.append((r_root * math.cos(mid), r_root * math.sin(mid)))
    return pts


involute = involute_gear
эвольвента = involute_gear

# English aliases for ISO metric fastener & engineering standard helpers
clearance_hole = зазор
clearance = зазор
tap_drill = под_резьбу
thread_drill = под_резьбу
counterbore = зенковка
cbore = зенковка
countersink = потай
csink = потай
hex_width = под_ключ
wrench_size = под_ключ
boss_dia = бобышка
boss = бобышка
nominal_dia = номинал
thread_spec = резьба
preferred_number = ближайшее_предпочтительное
nearest_preferred = ближайшее_предпочтительное
min_wall = минимальная_стенка
corner_fillet = скругление_угла
edge_chamfer = притупление_кромки
rib_thickness = ребро
draft_angle = уклон


# ── Safe AST Sandbox for Parametric Scripts ──────────────────────────────────

_ALLOWED_IMPORTS = frozenset({"math", "cmath", "itertools", "functools", "statistics", "random", "decimal", "fractions"})
_FORBIDDEN_NAMES = frozenset({
    "eval", "exec", "compile", "open", "input", "__import__", "globals",
    "locals", "vars", "getattr", "setattr", "delattr", "breakpoint", "exit", "quit",
    "help", "memoryview", "object",
})


def validate_script_ast(source: str) -> None:
    if len(source) > 65536:
        raise ValueError("Script exceeds maximum size (64 KB)")
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names = (
                [a.name.split(".")[0] for a in node.names]
                if isinstance(node, ast.Import)
                else [(node.module or "").split(".")[0]]
            )
            bad = [n for n in names if n not in _ALLOWED_IMPORTS]
            if bad:
                raise ValueError(f"Import {', '.join(bad)} is forbidden. Allowed: {', '.join(sorted(_ALLOWED_IMPORTS))}")
        elif isinstance(node, ast.Attribute):
            if node.attr.startswith("__") and node.attr.endswith("__"):
                raise ValueError(f"Access to dunder attribute {node.attr} is forbidden")
        elif isinstance(node, ast.Name) and node.id in _FORBIDDEN_NAMES:
            raise ValueError(f"Use of {node.id} in script is forbidden")


def compile_script_to_plans(source: str) -> list[Plan]:
    """Validate and execute a parametric script, returning a list of compiled Plan objects (parts and/or assemblies)."""
    global _ACTIVE_REGISTRY
    validate_script_ast(source)

    real_import = __import__

    def safe_import(name, globals=None, locals=None, fromlist=(), level=0):
        root = name.split(".")[0]
        if root not in _ALLOWED_IMPORTS:
            raise ImportError(f"Module {root!r} is not allowed in builder scripts")
        return real_import(name, globals, locals, fromlist, level)

    safe_builtins_names = (
        "abs", "all", "any", "bool", "dict", "divmod", "enumerate", "filter",
        "float", "format", "frozenset", "int", "len", "list", "map", "max", "min",
        "pow", "range", "repr", "reversed", "round", "set", "slice",
        "sorted", "str", "sum", "tuple", "zip", "isinstance",
        "ValueError", "TypeError", "KeyError", "IndexError", "ZeroDivisionError", "Exception",
    )
    raw_builtins = __builtins__ if isinstance(__builtins__, dict) else vars(__builtins__)
    allowed_builtins = {k: raw_builtins[k] for k in safe_builtins_names if k in raw_builtins}
    allowed_builtins["__import__"] = safe_import
    allowed_builtins["True"] = True
    allowed_builtins["False"] = False
    allowed_builtins["None"] = None

    namespace: dict[str, Any] = {
        # Primary English API
        "Part": Part,
        "Assembly": Assembly,
        "involute_gear": involute_gear,
        "involute": involute_gear,
        "bolt_circle": bolt_circle,
        "circle_points": bolt_circle,
        "clearance_hole": clearance_hole,
        "clearance": clearance_hole,
        "tap_drill": tap_drill,
        "thread_drill": tap_drill,
        "counterbore": counterbore,
        "cbore": counterbore,
        "countersink": countersink,
        "csink": countersink,
        "hex_width": hex_width,
        "wrench_size": wrench_size,
        "boss_dia": boss_dia,
        "boss": boss_dia,
        "nominal_dia": nominal_dia,
        "thread_spec": thread_spec,
        "preferred_number": preferred_number,
        "nearest_preferred": preferred_number,
        "min_wall": min_wall,
        "corner_fillet": corner_fillet,
        "edge_chamfer": edge_chamfer,
        "rib_thickness": rib_thickness,
        "draft_angle": draft_angle,
        # Backward-compatible Russian aliases
        "Деталь": Part,
        "Сборка": Assembly,
        "точки_по_кругу": bolt_circle,
        "эвольвента": involute_gear,
        "номинал": номинал,
        "резьба": резьба,
        "зазор": зазор,
        "под_резьбу": под_резьбу,
        "зенковка": зенковка,
        "потай": потай,
        "под_ключ": под_ключ,
        "ближайшее_предпочтительное": ближайшее_предпочтительное,
        "минимальная_стенка": минимальная_стенка,
        "скругление_угла": скругление_угла,
        "притупление_кромки": притупление_кромки,
        "бобышка": бобышка,
        "ребро": ребро,
        "уклон": уклон,
        "math": math,
        "__builtins__": allowed_builtins,
    }

    registry: list[Part | Assembly] = []
    _ACTIVE_REGISTRY = registry
    try:
        exec(compile(source, "<builder_script>", "exec"), namespace)
    finally:
        _ACTIVE_REGISTRY = None

    active_objs = [obj for obj in registry if len(obj._операции) > 1]
    if not active_objs:
        fallback = (
            namespace.get("assembly")
            or namespace.get("asm")
            or namespace.get("part")
            or namespace.get("сборка")
            or namespace.get("деталь")
            or next((v for v in namespace.values() if isinstance(v, (Part, Assembly))), None)
        )
        if fallback is not None:
            active_objs = [fallback]

    if not active_objs:
        raise ValueError(
            "Script did not create any Part or Assembly instance "
            "(e.g. part = Part('Gear') or asm = Assembly('Gearbox'))"
        )

    return [Plan.model_validate(obj.to_plan()) for obj in active_objs]


def compile_script_to_plan(source: str) -> Plan:
    """Validate and execute a parametric script, returning the final Plan object."""
    plans = compile_script_to_plans(source)
    return plans[-1]
