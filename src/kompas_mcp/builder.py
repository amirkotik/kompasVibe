"""Конструктор сложных параметрических планов (Деталь, эвольвента, точки_по_кругу) и безопасная песочница AST.

Позволяет ИИ-агенту писать лаконичный Python-код на русском языке для построения
сложных деталей (зубчатых колёс с эвольвентным профилем, корпусов с бобышками, рёбрами,
зенковками, фасками и массивами), который автоматически компилируется в проверенный Plan.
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


class Деталь:
    """Строящийся план 3D-детали. Каждый вызов добавляет операцию и возвращает её id."""

    def __init__(self, название: str = "Деталь") -> None:
        self.название = название
        self._операции: list[dict[str, Any]] = [
            {"id": "doc", "op": "document.new", "name": название[:120]}
        ]
        self._счёт = 0
        self._ждём: dict[str, Any] = {}
        self._файл: str | None = None
        if _ACTIVE_REGISTRY is not None:
            _ACTIVE_REGISTRY.append(self)

    def _ид(self, префикс: str) -> str:
        self._счёт += 1
        return f"{префикс}{self._счёт}"

    def _добавить(self, операция: dict[str, Any]) -> str:
        self._операции.append(операция)
        return операция["id"]

    # ── Эскизы ───────────────────────────────────────────────────────────────

    def эскиз(
        self,
        плоскость: str = "XY",
        смещение: float = 0.0,
        на_грани: str | None = None,
        грань: str = "top",
    ) -> str:
        return self._добавить(
            {
                "id": self._ид("s"),
                "op": "sketch.create",
                "plane": плоскость,
                "offset": float(смещение),
                "on_face_of": на_грани,
                "face": грань,
            }
        )

    def прямоугольник(
        self,
        эскиз: str,
        ширина: float,
        высота: float,
        центр: Sequence[float] = (0.0, 0.0),
    ) -> str:
        return self._добавить(
            {
                "id": self._ид("r"),
                "op": "sketch.rectangle",
                "sketch": эскиз,
                "width": float(ширина),
                "height": float(высота),
                "center": (float(центр[0]), float(центр[1])),
            }
        )

    def окружность(
        self,
        эскиз: str,
        диаметр: float,
        центр: Sequence[float] = (0.0, 0.0),
    ) -> str:
        return self._добавить(
            {
                "id": self._ид("c"),
                "op": "sketch.circle",
                "sketch": эскиз,
                "diameter": float(диаметр),
                "center": (float(центр[0]), float(центр[1])),
            }
        )

    def контур(self, эскиз: str, точки: Iterable[Sequence[float]]) -> str:
        pts = [(float(x), float(y)) for x, y in точки]
        if len(pts) < 3:
            raise ValueError("Контуру нужно хотя бы три точки")
        return self._добавить(
            {
                "id": self._ид("p"),
                "op": "sketch.polygon",
                "sketch": эскиз,
                "points": pts,
            }
        )

    def дуга(
        self,
        эскиз: str,
        диаметр: float,
        центр: Sequence[float] = (0.0, 0.0),
        начало: float = 0.0,
        конец: float = 180.0,
    ) -> str:
        return self._добавить(
            {
                "id": self._ид("ar"),
                "op": "sketch.arc",
                "sketch": эскиз,
                "diameter": float(диаметр),
                "center": (float(центр[0]), float(центр[1])),
                "start_angle": float(начало),
                "end_angle": float(конец),
            }
        )

    def паз(
        self,
        эскиз: str,
        длина: float,
        ширина: float,
        центр: Sequence[float] = (0.0, 0.0),
        угол: float = 0.0,
    ) -> str:
        return self._добавить(
            {
                "id": self._ид("sl"),
                "op": "sketch.slot",
                "sketch": эскиз,
                "length": float(длина),
                "width": float(ширина),
                "center": (float(центр[0]), float(центр[1])),
                "angle": float(угол),
            }
        )

    def скруглённый_прямоугольник(
        self,
        эскиз: str,
        ширина: float,
        высота: float,
        радиус: float,
        центр: Sequence[float] = (0.0, 0.0),
    ) -> str:
        return self._добавить(
            {
                "id": self._ид("rr"),
                "op": "sketch.rounded_rect",
                "sketch": эскиз,
                "width": float(ширина),
                "height": float(высота),
                "radius": float(радиус),
                "center": (float(центр[0]), float(центр[1])),
            }
        )

    def эллипс(
        self,
        эскиз: str,
        ширина: float,
        высота: float,
        центр: Sequence[float] = (0.0, 0.0),
        угол: float = 0.0,
    ) -> str:
        return self._добавить(
            {
                "id": self._ид("el"),
                "op": "sketch.ellipse",
                "sketch": эскиз,
                "width": float(ширина),
                "height": float(высота),
                "center": (float(центр[0]), float(центр[1])),
                "angle": float(угол),
            }
        )

    # ── Формообразование ─────────────────────────────────────────────────────

    def выдавить(
        self,
        эскиз: str,
        глубина: float,
        режим: str = "new",
        направление: str = "normal",
        контур: Any = 0,
    ) -> str:
        return self._добавить(
            {
                "id": self._ид("e"),
                "op": "feature.extrude",
                "sketch": эскиз,
                "depth": float(глубина),
                "mode": режим,
                "direction": направление,
                "profile": контур,
            }
        )

    def вращать(
        self,
        эскиз: str,
        ось: str = "Z",
        угол: float = 360.0,
        режим: str = "new",
    ) -> str:
        return self._добавить(
            {
                "id": self._ид("rv"),
                "op": "feature.revolve",
                "sketch": эскиз,
                "axis": ось,
                "angle": float(угол),
                "mode": режим,
            }
        )

    def отверстие(
        self,
        диаметр: float,
        глубина: float | None = None,
        плоскость: str = "XY",
        смещение: float = 0.0,
        на_грани: str | None = None,
        грань: str = "top",
        центр: Sequence[float] = (0.0, 0.0),
        зенковка: float | None = None,
        зенковка_глубина: float | None = None,
    ) -> str:
        return self._добавить(
            {
                "id": self._ид("h"),
                "op": "feature.hole",
                "diameter": float(диаметр),
                "depth": None if глубина is None else float(глубина),
                "plane": плоскость,
                "offset": float(смещение),
                "on_face_of": на_грани,
                "face": грань,
                "center": (float(центр[0]), float(центр[1])),
                "counterbore_diameter": None if зенковка is None else float(зенковка),
                "counterbore_depth": None if зенковка_глубина is None else float(зенковка_глубина),
            }
        )

    def по_кругу(
        self,
        операция: str,
        сколько: int,
        ось: str = "Z",
        угол: float = 360.0,
    ) -> str:
        return self._добавить(
            {
                "id": self._ид("pc"),
                "op": "feature.pattern.circular",
                "of": операция,
                "count": int(сколько),
                "axis": ось,
                "angle": float(угол),
            }
        )

    def по_сетке(
        self,
        операция: str,
        сколько: int,
        шаг: float,
        ось: str = "X",
        сколько2: int = 1,
        шаг2: float = 0.0,
        ось2: str = "Y",
    ) -> str:
        return self._добавить(
            {
                "id": self._ид("pl"),
                "op": "feature.pattern.linear",
                "of": операция,
                "count": int(сколько),
                "step": float(шаг),
                "axis": ось,
                "count2": int(сколько2),
                "step2": float(шаг2),
                "axis2": ось2,
            }
        )

    def зеркалить(self, операция: str, плоскость: str = "YZ") -> str:
        return self._добавить(
            {
                "id": self._ид("mi"),
                "op": "feature.mirror",
                "of": операция,
                "plane": плоскость,
            }
        )

    def скруглить(self, операция: str, радиус: float, где: str = "all") -> str:
        return self._добавить(
            {
                "id": self._ид("fl"),
                "op": "feature.fillet",
                "edges": {"of": операция, "where": где},
                "radius": float(радиус),
            }
        )

    def фаска(
        self,
        операция: str,
        катет: float,
        где: str = "all",
        угол: float = 45.0,
    ) -> str:
        return self._добавить(
            {
                "id": self._ид("ch"),
                "op": "feature.chamfer",
                "edges": {"of": операция, "where": где},
                "distance": float(катет),
                "angle": float(угол),
            }
        )

    def оболочка(
        self,
        толщина: float,
        операция: str | None = None,
        где: str = "top",
    ) -> str:
        faces = None if операция is None else {"of": операция, "where": где}
        return self._добавить(
            {
                "id": self._ид("sh"),
                "op": "feature.shell",
                "thickness": float(толщина),
                "open_faces": faces,
            }
        )

    def ребро(self, эскиз: str, толщина: float, симметрично: bool = True) -> str:
        return self._добавить(
            {
                "id": self._ид("rb"),
                "op": "feature.rib",
                "sketch": эскиз,
                "thickness": float(толщина),
                "symmetric": bool(симметрично),
            }
        )

    def перестроить(self) -> str:
        return self._добавить({"id": self._ид("rb"), "op": "document.rebuild"})

    def сохранить(self, имя_файла: str) -> str:
        self._файл = str(имя_файла)
        return self._добавить(
            {
                "id": self._ид("save"),
                "op": "document.save",
                "filename": self._файл,
            }
        )

    def ждём(
        self,
        габарит: Sequence[float] | None = None,
        объём: float | None = None,
        тел: int | None = 1,
        внутри: Iterable[float] = (),
        допуск: float = 0.01,
    ) -> None:
        exp: dict[str, Any] = {"tol_rel": float(допуск)}
        if габарит is not None:
            exp["size_mm"] = tuple(float(v) for v in габарит)
        if объём is not None:
            exp["volume_mm3"] = float(объём)
        if тел is not None:
            exp["bodies"] = int(тел)
        internal = tuple(float(v) for v in внутри)
        if internal:
            exp["internal_mm"] = internal
        self._ждём = exp

    def план(self) -> dict[str, Any]:
        return {
            "plan_version": "1.0",
            "title": self.название[:200],
            "ops": self._операции,
            "expect": self._ждём or None,
        }


class Сборка:
    """Строящийся план 3D-сборки (.a3d) из деталей (.m3d)."""

    def __init__(self, название: str = "Сборка") -> None:
        self.название = название
        self._операции: list[dict[str, Any]] = [
            {"id": "asm_doc", "op": "assembly.new", "name": название[:120]}
        ]
        self._счёт = 0
        self._ждём: dict[str, Any] = {}
        self._файл: str | None = None
        if _ACTIVE_REGISTRY is not None:
            _ACTIVE_REGISTRY.append(self)

    def _ид(self, префикс: str) -> str:
        self._счёт += 1
        return f"{префикс}{self._счёт}"

    def _добавить(self, операция: dict[str, Any]) -> str:
        self._операции.append(операция)
        return операция["id"]

    def вставить(
        self,
        деталь_или_файл: str | Деталь,
        x: float = 0.0,
        y: float = 0.0,
        z: float = 0.0,
        rx: float = 0.0,
        ry: float = 0.0,
        rz: float = 0.0,
        зафиксировать: bool = False,
        внешняя: bool = True,
    ) -> str:
        if isinstance(деталь_или_файл, Деталь):
            if not деталь_или_файл._файл:
                safe_name = "".join(
                    ch if ch.isalnum() or ch in ("_", "-") else "_"
                    for ch in деталь_или_файл.название
                ).strip("_") or "part"
                деталь_или_файл.сохранить(f"{safe_name}_{self._счёт + 1}.m3d")
            filename = деталь_или_файл._файл or "part.m3d"
        else:
            filename = str(деталь_или_файл)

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
                "fixed": bool(зафиксировать),
                "external": bool(внешняя),
            }
        )

    add_part = вставить

    def перестроить(self) -> str:
        return self._добавить({"id": self._ид("rb"), "op": "document.rebuild"})

    def сохранить(self, имя_файла: str) -> str:
        self._файл = str(имя_файла)
        return self._добавить(
            {
                "id": self._ид("save"),
                "op": "document.save",
                "filename": self._файл,
            }
        )

    def ждём(
        self,
        габарит: Sequence[float] | None = None,
        объём: float | None = None,
        деталей: int | None = None,
        тел: int | None = None,
        допуск: float = 0.01,
    ) -> None:
        exp: dict[str, Any] = {"tol_rel": float(допуск)}
        if габарит is not None:
            exp["size_mm"] = tuple(float(v) for v in габарит)
        if объём is not None:
            exp["volume_mm3"] = float(объём)
        count = деталей if деталей is not None else тел
        if count is not None:
            exp["bodies"] = int(count)
        self._ждём = exp

    def план(self) -> dict[str, Any]:
        return {
            "plan_version": "1.0",
            "title": self.название[:200],
            "ops": self._операции,
            "expect": self._ждём or None,
        }


# ── Вспомогательные геометрические функции ───────────────────────────────────


def точки_по_кругу(
    сколько: int, диаметр: float, начало: float = 0.0
) -> list[tuple[float, float]]:
    """Координаты центров отверстий на делительной/болтовой окружности."""
    r = диаметр / 2
    step = 360.0 / сколько
    return [
        (
            r * math.cos(math.radians(начало + step * i)),
            r * math.sin(math.radians(начало + step * i)),
        )
        for i in range(сколько)
    ]


def эвольвента(
    модуль: float,
    зубьев: int,
    угол_зацепления: float = 20.0,
    точек_на_зуб: int = 8,
) -> list[tuple[float, float]]:
    """Замкнутый профиль прямозубого эвольвентного зубчатого колеса по модулю m и числу зубьев z."""
    if зубьев < 6:
        raise ValueError("Число зубьев должно быть не меньше 6")
    m = float(модуль)
    alpha = math.radians(угол_зацепления)
    r_pitch = m * зубьев / 2
    r_base = r_pitch * math.cos(alpha)
    r_tip = r_pitch + m
    r_root = r_pitch - 1.25 * m

    def inv_angle(r: float) -> float:
        if r <= r_base:
            return 0.0
        k = math.sqrt((r / r_base) ** 2 - 1)
        return k - math.atan(k)

    half_tooth = math.pi / (2 * зубьев) + inv_angle(r_pitch)
    step = 2 * math.pi / зубьев

    pts: list[tuple[float, float]] = []
    for tooth in range(зубьев):
        center = tooth * step
        radii = [
            r_base + (r_tip - r_base) * i / (точек_на_зуб - 1)
            for i in range(точек_на_зуб)
        ]
        for r in radii:
            ang = center - half_tooth + inv_angle(r)
            pts.append((r * math.cos(ang), r * math.sin(ang)))
        for r in reversed(radii):
            ang = center + half_tooth - inv_angle(r)
            pts.append((r * math.cos(ang), r * math.sin(ang)))
        mid = center + step / 2
        pts.append((r_root * math.cos(mid), r_root * math.sin(mid)))
    return pts


# ── Безопасная AST-песочница для запуска параметрических скриптов ────────────

_ALLOWED_IMPORTS = frozenset({"math", "cmath", "itertools", "functools", "statistics", "random", "decimal", "fractions"})
_FORBIDDEN_NAMES = frozenset({
    "eval", "exec", "compile", "open", "input", "__import__", "globals",
    "locals", "vars", "getattr", "setattr", "delattr", "breakpoint", "exit", "quit",
    "help", "memoryview", "object",
})


def validate_script_ast(source: str) -> None:
    if len(source) > 65536:
        raise ValueError("Скрипт превышает допустимый размер (64 КБ)")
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
                raise ValueError(f"Импорт {', '.join(bad)} запрещён. Доступны: {', '.join(sorted(_ALLOWED_IMPORTS))}")
        elif isinstance(node, ast.Attribute):
            if node.attr.startswith("__") and node.attr.endswith("__"):
                raise ValueError(f"Обращение к служебному атрибуту {node.attr} запрещено")
        elif isinstance(node, ast.Name) and node.id in _FORBIDDEN_NAMES:
            raise ValueError(f"Использование {node.id} в скрипте запрещено")


def compile_script_to_plans(source: str) -> list[Plan]:
    """Проверить и исполнить параметрический скрипт, вернув список планов (деталей и/или сборок)."""
    global _ACTIVE_REGISTRY
    validate_script_ast(source)

    real_import = __import__

    def safe_import(name, globals=None, locals=None, fromlist=(), level=0):
        root = name.split(".")[0]
        if root not in _ALLOWED_IMPORTS:
            raise ImportError(f"Модуль {root!r} не разрешён в конструкторе деталей")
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
        "Деталь": Деталь,
        "Part": Деталь,
        "Сборка": Сборка,
        "Assembly": Сборка,
        "точки_по_кругу": точки_по_кругу,
        "эвольвента": эвольвента,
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

    registry: list[Деталь | Сборка] = []
    _ACTIVE_REGISTRY = registry
    try:
        exec(compile(source, "<builder_script>", "exec"), namespace)
    finally:
        _ACTIVE_REGISTRY = None

    active_objs = [obj for obj in registry if len(obj._операции) > 1]
    if not active_objs:
        fallback = (
            namespace.get("сборка")
            or namespace.get("assembly")
            or namespace.get("деталь")
            or namespace.get("part")
            or next((v for v in namespace.values() if isinstance(v, (Деталь, Сборка))), None)
        )
        if fallback is not None:
            active_objs = [fallback]

    if not active_objs:
        raise ValueError(
            "Скрипт не создал экземпляр класса Деталь или Сборка "
            "(например: деталь = Деталь('Шестерня') или сборка = Сборка('Узел'))"
        )

    return [Plan.model_validate(obj.план()) for obj in active_objs]


def compile_script_to_plan(source: str) -> Plan:
    """Проверить и исполнить параметрический скрипт, вернув итоговый объект Plan."""
    plans = compile_script_to_plans(source)
    return plans[-1]
