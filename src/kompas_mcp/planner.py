"""Аналитический планировщик типовых машиностроительных деталей и справочник ISO крепежа.

Позволяет строить пластины, бруски, диски, шайбы, втулки, фланцы, крышки и кронштейны
по текстовому описанию на русском языке (включая резьбовые и проходные отверстия М1.6–М20).
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import NamedTuple

from .schemas import Plan

# ── Таблицы метрического крепежа ISO 273 / ISO 4017 ──────────────────────────


class MetricThread(NamedTuple):
    nominal: float
    pitch: float
    tap_drill: float
    clearance_close: float
    clearance_normal: float
    clearance_coarse: float
    counterbore_d: float
    counterbore_h: float
    countersink_d: float
    hex_size: float


_METRIC_TABLE: dict[float, tuple[float, ...]] = {
    1.6: (0.35, 1.25, 1.70, 1.80, 2.00, 3.5, 1.8, 3.5, 3.2),
    2.0: (0.40, 1.60, 2.20, 2.40, 2.60, 4.3, 2.3, 4.0, 4.0),
    2.5: (0.45, 2.05, 2.70, 2.90, 3.10, 5.0, 2.8, 5.0, 5.0),
    3.0: (0.50, 2.50, 3.20, 3.40, 3.60, 6.5, 3.4, 6.3, 5.5),
    4.0: (0.70, 3.30, 4.30, 4.50, 4.80, 8.0, 4.6, 8.4, 7.0),
    5.0: (0.80, 4.20, 5.30, 5.50, 5.80, 9.5, 5.7, 10.4, 8.0),
    6.0: (1.00, 5.00, 6.40, 6.60, 7.00, 11.0, 6.8, 12.6, 10.0),
    8.0: (1.25, 6.80, 8.40, 9.00, 10.00, 14.0, 9.0, 17.0, 13.0),
    10.0: (1.50, 8.50, 10.50, 11.00, 12.00, 17.5, 11.0, 20.0, 16.0),
    12.0: (1.75, 10.20, 13.00, 13.50, 14.50, 19.5, 13.0, 24.0, 18.0),
    16.0: (2.00, 14.00, 17.00, 17.50, 18.50, 26.0, 17.0, 30.0, 24.0),
    20.0: (2.50, 17.50, 21.00, 22.00, 24.00, 32.0, 21.0, 36.0, 30.0),
}

_THREAD_RE = re.compile(r"\b[mм]\s?(\d{1,2}(?:[.,]\d)?)\b(?!\s*(?:мм|mm))", re.IGNORECASE)


def find_fasteners(text: str) -> list[float]:
    res = []
    for m in _THREAD_RE.finditer(text):
        num = float(m.group(1).replace(",", "."))
        if num in _METRIC_TABLE and num not in res:
            res.append(num)
    return res


def get_thread(nom: float) -> MetricThread:
    return MetricThread(nom, *_METRIC_TABLE[nom])


# ── Правила разбора текста ───────────────────────────────────────────────────

NUM = r"(\d+(?:[.,]\d+)?)"


def _f(text: str) -> float:
    return float(text.replace(",", "."))


def _norm(task: str) -> str:
    t = task.lower().replace("ø", "⌀").replace("d⌀", "⌀")
    t = re.sub(r"(?<=\d)\s*[xх×*]\s*(?=\d)", "x", t)
    t = re.sub(r"(?<=\d)\s*на\s*(?=\d)", "x", t)
    t = re.sub(r"\b[dд]\s*(?=\d)", "⌀", t)
    return re.sub(r"\s+", " ", t).strip()


@dataclass
class _Dims:
    pair: tuple[float, float] | None = None
    triple: tuple[float, float, float] | None = None
    thickness: float | None = None
    outer: float | None = None
    inner: float | None = None
    diameter: float | None = None
    hole: float | None = None
    length: float | None = None
    central: float | None = None
    count: int | None = None
    bolt_d: float | None = None
    bolt_circle: float | None = None
    flange_height: float | None = None


def _parse_dims(t: str) -> _Dims:
    r = _Dims()

    triple = re.search(rf"{NUM}\s*(?:x|на)\s*{NUM}\s*(?:x|на)\s*{NUM}", t)
    if triple:
        r.triple = tuple(_f(g) for g in triple.groups())  # type: ignore[assignment]
    else:
        pair = re.search(rf"{NUM}\s*(?:x|на)\s*{NUM}", t)
        if pair:
            r.pair = (_f(pair.group(1)), _f(pair.group(2)))

    for field, pattern in (
        ("thickness", rf"толщин\w*\s*(?:в\s*)?{NUM}"),
        ("length", rf"(?:длин\w*|высот\w*)\s*(?:в\s*)?{NUM}"),
        ("outer", rf"наружн\w*\s*(?:диаметр\w*\s*)?⌀?\s*{NUM}"),
        ("inner", rf"внутренн\w*\s*(?:диаметр\w*\s*)?⌀?\s*{NUM}"),
        ("hole", rf"отверсти\w*\s*(?:⌀|диаметр\w*\s*)?\s*{NUM}"),
    ):
        m = re.search(pattern, t)
        if m:
            setattr(r, field, _f(m.group(1)))

    without_ring = re.sub(rf"(?:на|по)\s*(?:диаметр\w*|окружност\w*|⌀)\s*{NUM}", " ", t)
    m = re.search(rf"(?:диаметр\w*|⌀)\s*{NUM}", without_ring)
    if m:
        r.diameter = _f(m.group(1))
    elif m := re.search(
        rf"(?:фланц\w*|фланец|диск\w*|шайб\w*|втулк\w*|кольц\w*|труб\w*)\s*⌀?\s*{NUM}",
        without_ring,
    ):
        r.diameter = _f(m.group(1))

    m = re.search(rf"центральн\w*\s*(?:отверсти\w*\s*)?(?:⌀|диаметр\w*\s*)?{NUM}", t)
    if m:
        r.central = _f(m.group(1))

    m = re.search(rf"(\d+)\s*отверст\w*\s*(?:⌀|диаметр\w*\s*)?\s*{NUM}", t)
    if m:
        r.count, r.bolt_d = int(m.group(1)), _f(m.group(2))
    else:
        m = re.search(r"(\d+)\s*отверст", t)
        if m:
            r.count = int(m.group(1))

    m = re.search(rf"(?:на|по)\s*(?:диаметр\w*|окружност\w*|⌀)\s*{NUM}", t)
    if m:
        r.bolt_circle = _f(m.group(1))

    fasteners = find_fasteners(t)
    if fasteners:
        th = get_thread(fasteners[0])
        is_tapped = re.search(r"(?:резьб\w*|нарез\w*|метчик)", t) is not None
        chosen = th.tap_drill if is_tapped else th.clearance_normal
        if r.count and not r.bolt_d:
            r.bolt_d = chosen
        elif not r.count and not r.hole:
            r.hole = chosen

    m = re.search(rf"(?:полк\w*|стенк\w*|высот\w*)\s*{NUM}", t)
    if m:
        r.flange_height = _f(m.group(1))

    return r


def _ring_holes(sketch: str, count: int, diameter: float, bolt_circle: float, prefix: str) -> list[dict]:
    ops: list[dict] = []
    for i in range(count):
        angle = 2 * math.pi * i / count
        ops.append(
            {
                "id": f"{prefix}{i}",
                "op": "sketch.circle",
                "sketch": sketch,
                "diameter": diameter,
                "center": (
                    round(bolt_circle / 2 * math.cos(angle), 4),
                    round(bolt_circle / 2 * math.sin(angle), 4),
                ),
            }
        )
    return ops


def plan_from_text(description: str) -> Plan:
    """Построить проверенный Plan из русскоязычного инженерного описания."""
    t = _norm(description)
    d = _parse_dims(t)

    # 1. Фланец
    if re.search(r"фланец|фланц", t):
        D = d.outer or d.diameter
        T = d.thickness
        if D is None or T is None:
            raise ValueError("Для фланца укажите наружный диаметр и толщину (например: «фланец ⌀100 толщиной 8»)")
        ops: list[dict] = [
            {"id": "doc", "op": "document.new", "name": "Фланец"},
            {"id": "s1", "op": "sketch.create", "plane": "XY"},
            {"id": "c1", "op": "sketch.circle", "sketch": "s1", "diameter": D},
            {"id": "e1", "op": "feature.extrude", "sketch": "s1", "depth": T},
        ]
        central = d.central or d.inner or (d.hole if not d.count else None)
        if central:
            ops += [
                {"id": "s2", "op": "sketch.create", "plane": "XY"},
                {"id": "c2", "op": "sketch.circle", "sketch": "s2", "diameter": central},
                {"id": "e2", "op": "feature.extrude", "sketch": "s2", "depth": T, "mode": "cut"},
            ]
        if d.count and d.bolt_d and d.bolt_circle:
            ops.append({"id": "s3", "op": "sketch.create", "plane": "XY"})
            ops += _ring_holes("s3", d.count, d.bolt_d, d.bolt_circle, "h")
            ops.append({"id": "e3", "op": "feature.extrude", "sketch": "s3", "depth": T, "mode": "cut", "profile": "all"})
        return Plan(title=description.strip()[:200], ops=ops)

    # 2. Крышка
    if re.search(r"крышк", t) and d.pair is not None and d.thickness is not None:
        L, W, T = d.pair[0], d.pair[1], d.thickness
        ops = [
            {"id": "doc", "op": "document.new", "name": "Крышка"},
            {"id": "s1", "op": "sketch.create", "plane": "XY"},
            {"id": "r1", "op": "sketch.rectangle", "sketch": "s1", "width": L, "height": W},
            {"id": "e1", "op": "feature.extrude", "sketch": "s1", "depth": T},
        ]
        if d.hole:
            margin = d.hole * 1.5
            ops.append({"id": "s2", "op": "sketch.create", "plane": "XY"})
            for i, (sx, sy) in enumerate(((-1, -1), (1, -1), (1, 1), (-1, 1))):
                ops.append(
                    {
                        "id": f"h{i}",
                        "op": "sketch.circle",
                        "sketch": "s2",
                        "diameter": d.hole,
                        "center": (round(sx * (L / 2 - margin), 4), round(sy * (W / 2 - margin), 4)),
                    }
                )
            ops.append({"id": "e2", "op": "feature.extrude", "sketch": "s2", "depth": T, "mode": "cut", "profile": "all"})
        return Plan(title=description.strip()[:200], ops=ops)

    # 3. Кронштейн / уголок
    if re.search(r"кронштейн|уголок", t):
        if d.pair is None or d.thickness is None or d.flange_height is None:
            raise ValueError("Для кронштейна нужны размеры основания, толщина и высота полки")
        L, W, T, H = d.pair[0], d.pair[1], d.thickness, d.flange_height
        ops = [
            {"id": "doc", "op": "document.new", "name": "Кронштейн"},
            {"id": "s1", "op": "sketch.create", "plane": "XY"},
            {"id": "r1", "op": "sketch.rectangle", "sketch": "s1", "width": L, "height": W},
            {"id": "e1", "op": "feature.extrude", "sketch": "s1", "depth": T},
            {"id": "s2", "op": "sketch.create", "plane": "XY", "offset": T},
            {"id": "r2", "op": "sketch.rectangle", "sketch": "s2", "width": L, "height": T, "center": (0.0, round(-(W - T) / 2, 4))},
            {"id": "e2", "op": "feature.extrude", "sketch": "s2", "depth": round(H - T, 4), "mode": "join"},
        ]
        return Plan(title=description.strip()[:200], ops=ops)

    # 4. Пластина / плита
    if re.search(r"пластин|плит|проставк", t):
        if d.pair is None or d.thickness is None:
            raise ValueError("Для пластины нужны длина, ширина и толщина")
        L, W, T = d.pair[0], d.pair[1], d.thickness
        ops = [
            {"id": "doc", "op": "document.new", "name": "Пластина"},
            {"id": "s1", "op": "sketch.create", "plane": "XY"},
            {"id": "r1", "op": "sketch.rectangle", "sketch": "s1", "width": L, "height": W},
            {"id": "e1", "op": "feature.extrude", "sketch": "s1", "depth": T},
        ]
        if d.hole:
            ops += [
                {"id": "s2", "op": "sketch.create", "plane": "XY"},
                {"id": "c1", "op": "sketch.circle", "sketch": "s2", "diameter": d.hole},
                {"id": "e2", "op": "feature.extrude", "sketch": "s2", "depth": T, "mode": "cut"},
            ]
        return Plan(title=description.strip()[:200], ops=ops)

    # 5. Брусок / параллелепипед
    if re.search(r"брус|куб|паралле", t) and d.triple is not None:
        a, b, c = d.triple
        ops = [
            {"id": "doc", "op": "document.new", "name": "Брусок"},
            {"id": "s1", "op": "sketch.create", "plane": "XY"},
            {"id": "r1", "op": "sketch.rectangle", "sketch": "s1", "width": a, "height": b},
            {"id": "e1", "op": "feature.extrude", "sketch": "s1", "depth": c},
        ]
        return Plan(title=description.strip()[:200], ops=ops)

    # 6. Диск / шайба
    if re.search(r"диск|шайб|кругл", t):
        D = d.outer or d.diameter
        T = d.thickness or d.length
        if D is None or T is None:
            raise ValueError("Для диска нужны диаметр и толщина")
        hole = d.hole or d.inner
        ops = [
            {"id": "doc", "op": "document.new", "name": "Диск"},
            {"id": "s1", "op": "sketch.create", "plane": "XY"},
            {"id": "c1", "op": "sketch.circle", "sketch": "s1", "diameter": D},
            {"id": "e1", "op": "feature.extrude", "sketch": "s1", "depth": T},
        ]
        if hole:
            ops += [
                {"id": "s2", "op": "sketch.create", "plane": "XY"},
                {"id": "c2", "op": "sketch.circle", "sketch": "s2", "diameter": hole},
                {"id": "e2", "op": "feature.extrude", "sketch": "s2", "depth": T, "mode": "cut"},
            ]
        return Plan(title=description.strip()[:200], ops=ops)

    # 7. Втулка / кольцо / труба
    if re.search(r"втулк|труб|кольц", t):
        D = d.outer or d.diameter
        inner = d.inner or d.hole
        L = d.length or d.thickness
        if D is None or inner is None or L is None:
            raise ValueError("Для втулки нужны наружный диаметр, внутренний диаметр и длина")
        ops = [
            {"id": "doc", "op": "document.new", "name": "Втулка"},
            {"id": "s1", "op": "sketch.create", "plane": "XY"},
            {"id": "c1", "op": "sketch.circle", "sketch": "s1", "diameter": D},
            {"id": "e1", "op": "feature.extrude", "sketch": "s1", "depth": L},
            {"id": "s2", "op": "sketch.create", "plane": "XY"},
            {"id": "c2", "op": "sketch.circle", "sketch": "s2", "diameter": inner},
            {"id": "e2", "op": "feature.extrude", "sketch": "s2", "depth": L, "mode": "cut"},
        ]
        return Plan(title=description.strip()[:200], ops=ops)

    raise ValueError(
        "Описание не распознано встроенными правилами (поддерживаются: пластина, брусок, диск, шайба, "
        "втулка, фланец, крышка, кронштейн). Для произвольной геометрии используйте kompas_execute_plan."
    )
