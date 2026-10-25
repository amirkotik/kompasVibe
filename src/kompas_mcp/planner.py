"""Аналитический планировщик типовых деталей, справочник стандартов ISO и независимая вычитка задания.

Включает:
- полный справочник метрического крепежа ISO 273 / ISO 4017 (М1.6–М20), ряды Ренара (R5/R10/R20),
  минимальные толщины стенок по технологическим процессам и правила конструирования;
- аналитический планировщик по правилам (пластина, брусок, диск, шайба, втулка, фланец, крышка, кронштейн)
  с точным расчётом ожидаемого объёма (Expectation);
- независимую вычитку габаритных чисел из текста задания (audit_task_dimensions).
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import NamedTuple

from .schemas import Expectation, Plan

# ── 1. Справочник стандартов (ISO / DIN / ряды Ренара) ───────────────────────


class Резьба(NamedTuple):
    """Параметры метрической резьбы крупного шага."""

    номинал: float
    шаг: float
    под_резьбу: float
    зазор_плотный: float
    зазор_обычный: float
    зазор_свободный: float
    зенковка_d: float
    зенковка_h: float
    потай_d: float
    под_ключ: float


_МЕТРИЧЕСКИЕ: dict[float, tuple[float, ...]] = {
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


def номинал(обозначение: str | float | int) -> float:
    """Разобрать «M6», «м6», «M6x1.0», «6» в номинальный диаметр."""
    if isinstance(обозначение, (int, float)):
        return float(обозначение)
    s = str(обозначение).strip().lower().lstrip("mм")
    for sep in ("x", "*", "×", "х"):
        if sep in s:
            s = s.split(sep, 1)[0]
    try:
        return float(s.strip().replace(",", "."))
    except ValueError:
        raise ValueError(f"Не распознано обозначение резьбы: {обозначение!r}") from None


def резьба(обозначение: str | float | int) -> Резьба:
    num = номинал(обозначение)
    row = _МЕТРИЧЕСКИЕ.get(num)
    if row is None:
        known = ", ".join(f"M{int(k) if k == int(k) else k}" for k in sorted(_МЕТРИЧЕСКИЕ))
        raise KeyError(f"Нет табличных данных для M{num:g}. Известны: {known}")
    return Резьба(num, *row)


def под_резьбу(обозначение: str | float | int) -> float:
    """Диаметр сверла перед нарезанием внутренней резьбы."""
    return резьба(обозначение).под_резьбу


def зазор(обозначение: str | float | int, посадка: str = "обычный") -> float:
    """Проходной диаметр отверстия под болт (ISO 273)."""
    sp = резьба(обозначение)
    table = {
        "плотный": sp.зазор_плотный,
        "close": sp.зазор_плотный,
        "обычный": sp.зазор_обычный,
        "normal": sp.зазор_обычный,
        "средний": sp.зазор_обычный,
        "свободный": sp.зазор_свободный,
        "coarse": sp.зазор_свободный,
    }
    key = посадка.strip().lower()
    if key not in table:
        raise ValueError(f"Посадка бывает плотный/обычный/свободный, получено {посадка!r}")
    return table[key]


def зенковка(обозначение: str | float | int) -> tuple[float, float]:
    """Диаметр и глубина зенковки под цилиндрическую головку винта."""
    sp = резьба(обозначение)
    return sp.зенковка_d, sp.зенковка_h


def потай(обозначение: str | float | int) -> float:
    """Больший диаметр конуса под потайную головку 90°."""
    return резьба(обозначение).потай_d


def под_ключ(обозначение: str | float | int) -> float:
    """Размер шестигранника под ключ (ISO 4017/4032)."""
    return резьба(обозначение).под_ключ


РЕНАР: dict[str, tuple[float, ...]] = {
    "R5": (1.0, 1.6, 2.5, 4.0, 6.3),
    "R10": (1.0, 1.25, 1.6, 2.0, 2.5, 3.15, 4.0, 5.0, 6.3, 8.0),
    "R20": (
        1.0, 1.12, 1.25, 1.4, 1.6, 1.8, 2.0, 2.24, 2.5, 2.8,
        3.15, 3.55, 4.0, 4.5, 5.0, 5.6, 6.3, 7.1, 8.0, 9.0,
    ),
}


def ближайшее_предпочтительное(значение: float, ряд: str = "R10") -> float:
    """Округлить конструктивный размер к предпочтительному ряду Ренара."""
    if значение <= 0:
        return float(значение)
    base = РЕНАР.get(ряд.upper())
    if base is None:
        raise ValueError(f"Ряд бывает {sorted(РЕНАР)}, получено {ряд!r}")
    decade = math.floor(math.log10(значение))
    candidates = [c * 10.0**d for d in (decade - 1, decade, decade + 1) for c in base]
    return round(min(candidates, key=lambda c: abs(c - значение)), 4)


СТЕНКА_ПО_ПРОЦЕССУ: dict[str, float] = {
    "fdm": 1.2,
    "sla": 0.8,
    "sls": 0.8,
    "mjf": 0.8,
    "литьё": 2.0,
    "фрезеровка": 1.0,
    "фрезеровка_сталь": 0.8,
    "листовой": 0.9,
    "литьё_в_землю": 4.0,
    "литьё_в_кокиль": 1.5,
}


def минимальная_стенка(процесс: str = "fdm") -> float:
    key = процесс.strip().lower().replace("-", "_").replace(" ", "_")
    if key not in СТЕНКА_ПО_ПРОЦЕССУ:
        raise ValueError(f"Неизвестный процесс {процесс!r}. Доступны: {sorted(СТЕНКА_ПО_ПРОЦЕССУ)}")
    return СТЕНКА_ПО_ПРОЦЕССУ[key]


def скругление_угла(стенка: float) -> float:
    """Радиус внутреннего нагруженного угла — примерно в толщину стенки."""
    return round(max(0.5, min(стенка, 12.0)), 3)


def притупление_кромки(наибольший_размер: float | None = None) -> float:
    """Фаска, снимающая острую наружную кромку (0.5–1.5 мм)."""
    if наибольший_размер is None:
        return 0.5
    return round(max(0.5, min(наибольший_размер * 0.01, 1.5)), 3)


def бобышка(обозначение: str | float | int) -> float:
    """Наружный диаметр бобышки под винт — два номинала резьбы."""
    return round(2.0 * номинал(обозначение), 3)


def ребро(стенка: float) -> float:
    """Толщина ребра жёсткости — половина толщины стенки."""
    return round(0.5 * стенка, 3)


def уклон(процесс: str = "литьё") -> float:
    """Литейный уклон в градусах на сторону."""
    key = процесс.strip().lower()
    if key in ("литьё", "литье", "литьё_в_кокиль", "injection"):
        return 1.0
    if key in ("литьё_в_землю", "литье_в_землю", "casting"):
        return 2.0
    return 0.0


_РЕЗЬБА_В_ТЕКСТЕ = re.compile(r"\b[mм]\s?(\d{1,2}(?:[.,]\d)?)\b(?!\s*(?:мм|mm))", re.IGNORECASE)


def найти_крепёж(текст: str) -> list[str]:
    """Найти обозначения резьбы в тексте задания («6 отверстий под М8»)."""
    found = []
    for m in _РЕЗЬБА_В_ТЕКСТЕ.finditer(текст):
        num = float(m.group(1).replace(",", "."))
        if num in _МЕТРИЧЕСКИЕ:
            tag = f"M{int(num) if num == int(num) else num}"
            if tag not in found:
                found.append(tag)
    return found


# Совместимость по именам
get_thread = резьба


# ── 2. Независимая вычитка задания (из independent.py) ───────────────────────

ЧИСЛО = r"(\d+(?:[.,]\d+)?)"


def _f(text: str) -> float:
    return float(text.replace(",", "."))


def _norm(task: str) -> str:
    t = task.lower().replace("ø", "⌀").replace("d⌀", "⌀")
    t = re.sub(r"(?<=\d)\s*[xх×*]\s*(?=\d)", "x", t)
    t = re.sub(r"(?<=\d)\s*на\s*(?=\d)", "x", t)
    t = re.sub(r"\b[dд]\s*(?=\d)", "⌀", t)
    return re.sub(r"\s+", " ", t).strip()


_ГАБАРИТНЫЕ = r"наружн|толщин|длин|высот|ширин|габарит"
_ПРОЧИЕ = r"отверст|внутренн|резьб|паз|фаск|скруглен|радиус|шаг|зенков|проточ"
_СЧЁТНОЕ = r"\s*(?:отверст|шт|паз|винт|болт|реб)"
_RE_NUM = re.compile(r"\d+(?:[.,]\d+)?")
_RE_WORD = re.compile(rf"({_ГАБАРИТНЫЕ}|{_ПРОЧИЕ}|⌀)")
_RE_PAIR = re.compile(r"(\d+(?:[.,]\d+)?)\s*x\s*(\d+(?:[.,]\d+)?)(?:\s*x\s*(\d+(?:[.,]\d+)?))?")


def названные_габариты(task: str) -> list[float]:
    """Извлечь числа, которые пользователь явно назвал габаритами детали."""
    t = _norm(task)
    from_pair: set[int] = set()
    dims: list[float] = []
    for m in _RE_PAIR.finditer(t):
        for g in range(1, 4):
            if m.group(g):
                dims.append(float(m.group(g).replace(",", ".")))
                from_pair.add(m.start(g))

    for m in _RE_NUM.finditer(t):
        if m.start() in from_pair:
            continue
        if re.match(_СЧЁТНОЕ, t[m.end():]):
            continue
        words = _RE_WORD.findall(t[: m.start()])
        was_diam = False
        while words and words[-1] == "⌀":
            was_diam = True
            words.pop()
        if words:
            if not re.match(_ГАБАРИТНЫЕ, words[-1]):
                continue
        elif not was_diam:
            continue
        dims.append(float(m.group().replace(",", ".")))
    return dims


def расхождения_с_заданием(task: str, expect: Expectation | None) -> list[str]:
    """Проверить, что каждое габаритное число из текста задания учтено в плане."""
    if not task or expect is None or expect.size_mm is None:
        return []
    nums = названные_габариты(task)
    if not nums:
        return []
    size_str = "×".join(f"{g:g}" for g in expect.size_mm)
    remaining = list(expect.size_mm) + list(expect.internal_mm or ())
    issues: list[str] = []
    for want in nums:
        tol = max(want * 0.01, 0.05)
        matched = next((g for g in remaining if abs(want - g) <= tol), None)
        if matched is None:
            issues.append(
                f"в задании названо {want:g} мм, но в заявке плана габарит {size_str} мм "
                f"и внутренних размеров с таким числом нет"
            )
            continue
        remaining.remove(matched)
    return issues


# ── 3. Аналитический планировщик по правилам (из rules.py) ───────────────────


@dataclass
class _Размеры:
    пара: tuple[float, float] | None = None
    тройка: tuple[float, float, float] | None = None
    толщина: float | None = None
    наружный: float | None = None
    внутренний: float | None = None
    диаметр: float | None = None
    отверстие: float | None = None
    длина: float | None = None
    центральное: float | None = None
    сколько: int | None = None
    крепёж: float | None = None
    резьба: str | None = None
    насквозь: bool = False
    по_кругу: float | None = None
    буртик: float | None = None
    полка: float | None = None


def _размеры(t: str) -> _Размеры:
    r = _Размеры()

    тройка = re.search(rf"{ЧИСЛО}\s*(?:x|на)\s*{ЧИСЛО}\s*(?:x|на)\s*{ЧИСЛО}", t)
    if тройка:
        r.тройка = tuple(_f(g) for g in тройка.groups())  # type: ignore[assignment]
    else:
        пара = re.search(rf"{ЧИСЛО}\s*(?:x|на)\s*{ЧИСЛО}", t)
        if пара:
            r.пара = (_f(пара.group(1)), _f(пара.group(2)))

    for поле, шаблон in (
        ("толщина", rf"толщин\w*\s*(?:в\s*)?{ЧИСЛО}"),
        ("длина", rf"(?:длин\w*|высот\w*)\s*(?:в\s*)?{ЧИСЛО}"),
        ("наружный", rf"наружн\w*\s*(?:диаметр\w*\s*)?⌀?\s*{ЧИСЛО}"),
        ("внутренний", rf"внутренн\w*\s*(?:диаметр\w*\s*)?⌀?\s*{ЧИСЛО}"),
        ("отверстие", rf"отверсти\w*\s*(?:⌀|диаметр\w*\s*)?\s*{ЧИСЛО}"),
    ):
        m = re.search(шаблон, t)
        if m:
            setattr(r, поле, _f(m.group(1)))

    без_кольца = re.sub(rf"(?:на|по)\s*(?:диаметр\w*|окружност\w*|⌀)\s*{ЧИСЛО}", " ", t)
    m = re.search(rf"(?:диаметр\w*|⌀)\s*{ЧИСЛО}", без_кольца)
    if m:
        r.диаметр = _f(m.group(1))
    elif m := re.search(
        rf"(?:фланц\w*|фланец|диск\w*|шайб\w*|втулк\w*|кольц\w*|труб\w*)\s*⌀?\s*{ЧИСЛО}",
        без_кольца,
    ):
        r.диаметр = _f(m.group(1))

    m = re.search(rf"центральн\w*\s*(?:отверсти\w*\s*)?(?:⌀|диаметр\w*\s*)?{ЧИСЛО}", t)
    if m:
        r.центральное = _f(m.group(1))

    m = re.search(rf"(\d+)\s*отверст\w*\s*(?:⌀|диаметр\w*\s*)?\s*{ЧИСЛО}", t)
    if m:
        r.сколько, r.крепёж = int(m.group(1)), _f(m.group(2))
    else:
        m = re.search(r"(\d+)\s*отверст", t)
        if m:
            r.сколько = int(m.group(1))

    m = re.search(rf"(?:на|по)\s*(?:диаметр\w*|окружност\w*|⌀)\s*{ЧИСЛО}", t)
    if m:
        r.по_кругу = _f(m.group(1))

    резьбы = найти_крепёж(t)
    if резьбы:
        r.резьба = резьбы[0]
        нарезка = re.search(r"(?:резьб\w*|нарез\w*|метчик)", t) is not None
        подобрано = под_резьбу(r.резьба) if нарезка else зазор(r.резьба)
        if r.сколько and not r.крепёж:
            r.крепёж = подобрано
        elif not r.сколько and not r.отверстие:
            r.отверстие = подобрано

    r.насквозь = re.search(r"насквоз\w*|сквозн\w*", t) is not None

    m = re.search(rf"бурти\w*\s*{ЧИСЛО}", t)
    if m:
        r.буртик = _f(m.group(1))
    m = re.search(rf"(?:полк\w*|стенк\w*|высот\w*)\s*{ЧИСЛО}", t)
    if m:
        r.полка = _f(m.group(1))
    return r


def _кольцо(sketch: str, count: int, diameter: float, on: float, префикс: str) -> list[dict]:
    ops: list[dict] = []
    for i in range(count):
        угол = 2 * math.pi * i / count
        ops.append(
            {
                "id": f"{префикс}{i}",
                "op": "sketch.circle",
                "sketch": sketch,
                "diameter": diameter,
                "center": (
                    round(on / 2 * math.cos(угол), 4),
                    round(on / 2 * math.sin(угол), 4),
                ),
            }
        )
    return ops


def _влезает(отверстие: float, куда: float, что: str) -> None:
    if отверстие >= куда:
        raise ValueError(
            f"Отверстие ⌀{отверстие:g} не помещается: {что} {куда:g} мм. "
            f"Отверстие должно быть меньше, иначе от детали ничего не останется."
        )


def plan_from_text(description: str) -> Plan:
    """Построить проверенный Plan с аналитической заявкой Expectation из описания на русском."""
    t = _norm(description)
    d = _размеры(t)

    # 1. Фланец
    if re.search(r"фланец|фланц", t):
        D = d.наружный or d.диаметр
        T = d.толщина
        if D is None or T is None:
            raise ValueError(
                "Для фланца нужны наружный диаметр и толщина: например "
                "«фланец ⌀100 толщиной 8, центральное 40, 6 отверстий ⌀9 на диаметре 70»"
            )
        ops: list[dict] = [
            {"id": "doc", "op": "document.new", "name": "Фланец"},
            {"id": "s1", "op": "sketch.create", "plane": "XY"},
            {"id": "c1", "op": "sketch.circle", "sketch": "s1", "diameter": D},
            {"id": "e1", "op": "feature.extrude", "sketch": "s1", "depth": T},
        ]
        объём = math.pi * (D / 2) ** 2 * T

        центральное = d.центральное or d.внутренний or (d.отверстие if not d.сколько else None)
        if центральное:
            _влезает(центральное, D, "наружный диаметр фланца")
            ops += [
                {"id": "s2", "op": "sketch.create", "plane": "XY"},
                {"id": "c2", "op": "sketch.circle", "sketch": "s2", "diameter": центральное},
                {"id": "e2", "op": "feature.extrude", "sketch": "s2", "depth": T, "mode": "cut"},
            ]
            объём -= math.pi * (центральное / 2) ** 2 * T

        крепёж = d.крепёж if d.сколько else None
        if d.сколько and крепёж and d.по_кругу:
            if d.по_кругу + крепёж >= D:
                raise ValueError(
                    f"Отверстия ⌀{крепёж:g} на диаметре {d.по_кругу:g} выходят за обод фланца ⌀{D:g}"
                )
            if центральное and d.по_кругу - крепёж <= центральное:
                raise ValueError(
                    f"Отверстия ⌀{крепёж:g} на диаметре {d.по_кругу:g} наезжают на центральное ⌀{центральное:g}"
                )
            ops.append({"id": "s3", "op": "sketch.create", "plane": "XY"})
            ops += _кольцо("s3", d.сколько, крепёж, d.по_кругу, "h")
            ops.append(
                {"id": "e3", "op": "feature.extrude", "sketch": "s3", "depth": T, "mode": "cut", "profile": "all"}
            )
            объём -= d.сколько * math.pi * (крепёж / 2) ** 2 * T

        внутри = tuple(
            x for x in (центральное, крепёж if d.сколько else None, d.по_кругу if d.сколько else None) if x
        )
        return Plan(
            title=description.strip()[:200],
            ops=ops,
            expect=Expectation(size_mm=(D, D, T), volume_mm3=объём, bodies=1, internal_mm=внутри),
        )

    # 2. Крышка
    if re.search(r"крышк", t) and d.пара is not None and d.толщина is not None:
        L, W, T = d.пара[0], d.пара[1], d.толщина
        ops = [
            {"id": "doc", "op": "document.new", "name": "Крышка"},
            {"id": "s1", "op": "sketch.create", "plane": "XY"},
            {"id": "r1", "op": "sketch.rectangle", "sketch": "s1", "width": L, "height": W},
            {"id": "e1", "op": "feature.extrude", "sketch": "s1", "depth": T},
        ]
        объём = L * W * T
        if d.отверстие:
            отступ = d.отверстие * 1.5
            ops.append({"id": "s2", "op": "sketch.create", "plane": "XY"})
            for i, (sx, sy) in enumerate(((-1, -1), (1, -1), (1, 1), (-1, 1))):
                ops.append(
                    {
                        "id": f"h{i}",
                        "op": "sketch.circle",
                        "sketch": "s2",
                        "diameter": d.отверстие,
                        "center": (round(sx * (L / 2 - отступ), 4), round(sy * (W / 2 - отступ), 4)),
                    }
                )
            ops.append(
                {"id": "e2", "op": "feature.extrude", "sketch": "s2", "depth": T, "mode": "cut", "profile": "all"}
            )
            объём -= 4 * math.pi * (d.отверстие / 2) ** 2 * T
        return Plan(
            title=description.strip()[:200],
            ops=ops,
            expect=Expectation(
                size_mm=(L, W, T), volume_mm3=объём, bodies=1, internal_mm=(d.отверстие,) if d.отверстие else ()
            ),
        )

    # 3. Кронштейн / уголок
    if re.search(r"кронштейн|уголок", t):
        if d.пара is None or d.толщина is None or d.полка is None:
            raise ValueError(
                "Для кронштейна нужны основание, толщина и высота полки: "
                "например «кронштейн 80 на 60 толщиной 6, полка 50»"
            )
        L, W, T, H = d.пара[0], d.пара[1], d.толщина, d.полка
        if H <= T:
            raise ValueError(f"Полка {H:g} не выше толщины {T:g} — это пластина")
        ops = [
            {"id": "doc", "op": "document.new", "name": "Кронштейн"},
            {"id": "s1", "op": "sketch.create", "plane": "XY"},
            {"id": "r1", "op": "sketch.rectangle", "sketch": "s1", "width": L, "height": W},
            {"id": "e1", "op": "feature.extrude", "sketch": "s1", "depth": T},
            {"id": "s2", "op": "sketch.create", "plane": "XY", "offset": T},
            {
                "id": "r2",
                "op": "sketch.rectangle",
                "sketch": "s2",
                "width": L,
                "height": T,
                "center": (0.0, round(-(W - T) / 2, 4)),
            },
            {"id": "e2", "op": "feature.extrude", "sketch": "s2", "depth": round(H - T, 4), "mode": "join"},
        ]
        объём = L * W * T + L * T * (H - T)
        return Plan(
            title=description.strip()[:200],
            ops=ops,
            expect=Expectation(size_mm=(L, W, H), volume_mm3=объём, bodies=1, internal_mm=(T,)),
        )

    # 4. Пластина / плита
    if re.search(r"пластин|плит|проставк", t):
        if d.пара is None or d.толщина is None:
            raise ValueError("Для пластины нужны длина, ширина и толщина: например «пластина 80 на 60 толщиной 10»")
        L, W = d.пара
        T = d.толщина
        ops = [
            {"id": "doc", "op": "document.new", "name": "Пластина"},
            {"id": "s1", "op": "sketch.create", "plane": "XY"},
            {"id": "r1", "op": "sketch.rectangle", "sketch": "s1", "width": L, "height": W},
            {"id": "e1", "op": "feature.extrude", "sketch": "s1", "depth": T},
        ]
        объём = L * W * T
        if d.отверстие:
            _влезает(d.отверстие, min(L, W), "меньшая сторона пластины")
            ops += [
                {"id": "s2", "op": "sketch.create", "plane": "XY"},
                {"id": "c1", "op": "sketch.circle", "sketch": "s2", "diameter": d.отверстие},
                {"id": "e2", "op": "feature.extrude", "sketch": "s2", "depth": T, "mode": "cut"},
            ]
            объём -= math.pi * (d.отверстие / 2) ** 2 * T
        return Plan(
            title=description.strip()[:200],
            ops=ops,
            expect=Expectation(
                size_mm=(L, W, T), volume_mm3=объём, bodies=1, internal_mm=(d.отверстие,) if d.отверстие else ()
            ),
        )

    # 5. Брусок / куб
    if re.search(r"брус|куб|паралле", t) and d.тройка is not None:
        a, b, c = d.тройка
        ops = [
            {"id": "doc", "op": "document.new", "name": "Брусок"},
            {"id": "s1", "op": "sketch.create", "plane": "XY"},
            {"id": "r1", "op": "sketch.rectangle", "sketch": "s1", "width": a, "height": b},
            {"id": "e1", "op": "feature.extrude", "sketch": "s1", "depth": c},
        ]
        return Plan(
            title=description.strip()[:200],
            ops=ops,
            expect=Expectation(size_mm=(a, b, c), volume_mm3=a * b * c, bodies=1),
        )

    # 6. Диск / шайба
    if re.search(r"диск|шайб|кругл", t):
        D = d.наружный or d.диаметр
        T = d.толщина or d.длина
        if D is None or T is None:
            raise ValueError("Для диска нужны диаметр и толщина: например «диск ⌀40 толщиной 4 с отверстием 12»")
        отв = d.отверстие or d.внутренний
        ops = [
            {"id": "doc", "op": "document.new", "name": "Диск"},
            {"id": "s1", "op": "sketch.create", "plane": "XY"},
            {"id": "c1", "op": "sketch.circle", "sketch": "s1", "diameter": D},
            {"id": "e1", "op": "feature.extrude", "sketch": "s1", "depth": T},
        ]
        объём = math.pi * (D / 2) ** 2 * T
        if отв:
            _влезает(отв, D, "диаметр диска")
            ops += [
                {"id": "s2", "op": "sketch.create", "plane": "XY"},
                {"id": "c2", "op": "sketch.circle", "sketch": "s2", "diameter": отв},
                {"id": "e2", "op": "feature.extrude", "sketch": "s2", "depth": T, "mode": "cut"},
            ]
            объём -= math.pi * (отв / 2) ** 2 * T
        return Plan(
            title=description.strip()[:200],
            ops=ops,
            expect=Expectation(size_mm=(D, D, T), volume_mm3=объём, bodies=1, internal_mm=(отв,) if отв else ()),
        )

    # 7. Втулка / труба / кольцо
    if re.search(r"втулк|труб|кольц", t):
        D = d.наружный or d.диаметр
        внутр = d.внутренний or d.отверстие
        L = d.длина or d.толщина
        if D is None or внутр is None or L is None:
            raise ValueError(
                "Для втулки нужны наружный диаметр, внутренний и длина: "
                "например «втулка наружный 50 внутренний 30 длиной 40»"
            )
        if внутр >= D:
            raise ValueError(f"Внутренний диаметр {внутр:g} не меньше наружного {D:g}")
        ops = [
            {"id": "doc", "op": "document.new", "name": "Втулка"},
            {"id": "s1", "op": "sketch.create", "plane": "XY"},
            {"id": "c1", "op": "sketch.circle", "sketch": "s1", "diameter": D},
            {"id": "e1", "op": "feature.extrude", "sketch": "s1", "depth": L},
            {"id": "s2", "op": "sketch.create", "plane": "XY"},
            {"id": "c2", "op": "sketch.circle", "sketch": "s2", "diameter": внутр},
            {"id": "e2", "op": "feature.extrude", "sketch": "s2", "depth": L, "mode": "cut"},
        ]
        объём = math.pi * ((D / 2) ** 2 - (внутр / 2) ** 2) * L
        return Plan(
            title=description.strip()[:200],
            ops=ops,
            expect=Expectation(size_mm=(D, D, L), volume_mm3=объём, bodies=1),
        )

    raise ValueError(
        "Описание не распознано встроенными правилами (поддерживаются: пластина, брусок, диск, шайба, "
        "втулка, фланец, крышка, кронштейн). Для сложных деталей используйте kompas_run_script или kompas_execute_plan."
    )
