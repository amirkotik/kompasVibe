"""Model Context Protocol (MCP) сервер для интеграции агентов с КОМПАС-3D."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

from .driver import KompasDriver
from .executor import execute
from .schemas import Plan, Measurements

mcp = FastMCP(
    "kompas-mcp",
    description="Инструменты управления и 3D-моделирования в КОМПАС-3D для ИИ-агентов"
)

# Синглтон драйвера для сессии MCP
_driver: KompasDriver | None = None


def get_driver() -> KompasDriver:
    global _driver
    if _driver is None:
        workdir = Path.home() / "kompas_workspace"
        _driver = KompasDriver(workdir=workdir, visible=True)
    return _driver


@mcp.tool()
def kompas_status() -> str:
    """Проверить статус подключения к КОМПАС-3D и определить версию приложения."""
    try:
        driver = get_driver()
        driver.connect()
        return f"Подключено к КОМПАС-3D ({driver.cad_version}). Окно активно."
    except Exception as exc:
        return f"КОМПАС-3D недоступен: {exc}. Убедитесь, что КОМПАС-3D запущен на Windows-машине."


@mcp.tool()
def kompas_new_part(name: str = "Деталь") -> str:
    """Создать новый 3D-документ детали в открытом окне КОМПАС-3D."""
    try:
        driver = get_driver()
        driver.document_new("doc_new", name=name)
        return f"Создана новая деталь: «{name}»"
    except Exception as exc:
        return f"Ошибка при создании детали: {exc}"


@mcp.tool()
def kompas_execute_plan(plan: dict[str, Any]) -> str:
    """Применить пакет 3D-операций (Plan) к активной детали в КОМПАС-3D.

    План представляет собой JSON со списком операций:
    - sketch.create (plane: XY/XZ/YZ, offset: float)
    - sketch.rectangle (sketch: id, width: float, height: float, center: [x, y])
    - sketch.circle (sketch: id, diameter: float, center: [x, y])
    - sketch.slot (sketch: id, length: float, width: float, center: [x, y], angle: float)
    - feature.extrude (sketch: id, depth: float, direction: normal/reverse/symmetric, mode: new/cut/join)
    - feature.hole (diameter: float, depth: float|null, center: [x, y])
    - feature.pattern.circular (of: feature_id, count: int, axis: Z)
    """
    try:
        validated_plan = Plan.model_validate(plan)
        driver = get_driver()
        outcome = execute(validated_plan, driver, measure=True, checkpoint=True)

        if outcome.status == "ok":
            m = outcome.measurements
            bbox_str = f"{m.bbox}" if m and m.bbox else "—"
            vol_str = f"{m.volume_mm3:g} мм³" if m and m.volume_mm3 else "—"
            mass_str = f"{m.mass_g:g} г" if m and m.mass_g else "—"
            return (
                f"План успешно выполнен ({outcome.applied} операций за {outcome.duration_ms} мс).\n"
                f"• Габариты: {bbox_str}\n"
                f"• Объём: {vol_str}\n"
                f"• Масса: {mass_str}"
            )
        else:
            return f"Сбой на операции {outcome.failed_op}: {outcome.error}. Модель откатана к контрольной точке."
    except Exception as exc:
        return f"Ошибка валидации или исполнения плана: {exc}"


@mcp.tool()
def kompas_measure() -> dict[str, Any]:
    """Снять точные физические характеристики активной детали (габариты, объём, масса, число тел)."""
    try:
        driver = get_driver()
        measurements = driver.measure()
        return measurements.model_dump(mode="json")
    except Exception as exc:
        return {"error": str(exc)}


@mcp.tool()
def kompas_save(filename: str = "part.m3d") -> str:
    """Сохранить текущую деталь в файл .m3d."""
    try:
        driver = get_driver()
        path = driver.document_save("save", filename=filename)
        return f"Деталь сохранена: {path}"
    except Exception as exc:
        return f"Ошибка при сохранении: {exc}"


@mcp.tool()
def kompas_build_primitive(
    shape: str,
    length: float = 100.0,
    width: float = 100.0,
    thickness: float = 10.0,
    diameter: float = 50.0,
    hole_diameter: float | None = None,
    bolt_count: int = 4,
    bolt_circle: float = 70.0,
) -> str:
    """Быстрое создание типовой геометрии в КОМПАС-3D.

    Параметр shape:
    - 'plate': прямоугольная пластина length × width × thickness с опциональным отверстием hole_diameter
    - 'cylinder': круглый диск / пруток diameter × thickness с опциональным отверстием hole_diameter
    - 'flange': фланец diameter × thickness с центральным отверстием hole_diameter и болтовой окружностью bolt_circle (bolt_count отверстий)
    """
    driver = get_driver()
    driver.document_new("quick_doc", name=shape.capitalize())

    ops = []
    if shape == "plate":
        ops = [
            {"id": "s1", "op": "sketch.create", "plane": "XY"},
            {"id": "r1", "op": "sketch.rectangle", "sketch": "s1", "width": length, "height": width},
            {"id": "e1", "op": "feature.extrude", "sketch": "s1", "depth": thickness, "mode": "new"},
        ]
        if hole_diameter:
            ops += [
                {"id": "s2", "op": "sketch.create", "plane": "XY"},
                {"id": "c1", "op": "sketch.circle", "sketch": "s2", "diameter": hole_diameter},
                {"id": "e2", "op": "feature.extrude", "sketch": "s2", "depth": thickness, "mode": "cut"},
            ]
    elif shape == "cylinder":
        ops = [
            {"id": "s1", "op": "sketch.create", "plane": "XY"},
            {"id": "c1", "op": "sketch.circle", "sketch": "s1", "diameter": diameter},
            {"id": "e1", "op": "feature.extrude", "sketch": "s1", "depth": thickness, "mode": "new"},
        ]
        if hole_diameter:
            ops += [
                {"id": "s2", "op": "sketch.create", "plane": "XY"},
                {"id": "c2", "op": "sketch.circle", "sketch": "s2", "diameter": hole_diameter},
                {"id": "e2", "op": "feature.extrude", "sketch": "s2", "depth": thickness, "mode": "cut"},
            ]
    elif shape == "flange":
        ops = [
            {"id": "s1", "op": "sketch.create", "plane": "XY"},
            {"id": "c1", "op": "sketch.circle", "sketch": "s1", "diameter": diameter},
            {"id": "e1", "op": "feature.extrude", "sketch": "s1", "depth": thickness, "mode": "new"},
        ]
        if hole_diameter:
            ops += [
                {"id": "s2", "op": "sketch.create", "plane": "XY"},
                {"id": "c_center", "op": "sketch.circle", "sketch": "s2", "diameter": hole_diameter},
                {"id": "e_center", "op": "feature.extrude", "sketch": "s2", "depth": thickness, "mode": "cut"},
            ]
        # Болтовое отверстие и массив
        radius = bolt_circle / 2
        ops += [
            {"id": "s_bolt", "op": "sketch.create", "plane": "XY"},
            {"id": "c_bolt", "op": "sketch.circle", "sketch": "s_bolt", "diameter": 9.0, "center": [radius, 0.0]},
            {"id": "e_bolt", "op": "feature.extrude", "sketch": "s_bolt", "depth": thickness, "mode": "cut"},
            {"id": "p_bolt", "op": "feature.pattern.circular", "of": "e_bolt", "count": bolt_count, "axis": "Z"},
        ]
    else:
        return f"Неизвестный тип формы: {shape}. Доступны: 'plate', 'cylinder', 'flange'."

    plan = Plan(title=f"Быстрое построение: {shape}", ops=ops)
    outcome = execute(plan, driver, measure=True, checkpoint=False)
    if outcome.status == "ok":
        m = outcome.measurements
        return f"Форма '{shape}' успешно построена в КОМПАС-3D. Габариты: {m.bbox}, объём: {m.volume_mm3:g} мм³."
    return f"Ошибка при построении формы: {outcome.error}"


def main():
    import argparse
    parser = argparse.ArgumentParser(description="KOMPAS-3D Model Context Protocol (MCP) Server")
    parser.add_argument("--transport", choices=["stdio", "sse"], default="stdio",
                        help="Транспорт: stdio (локально) или sse (по сети, например из Parallels)")
    parser.add_argument("--host", default="0.0.0.0", help="Хост для SSE (по умолчанию 0.0.0.0)")
    parser.add_argument("--port", type=int, default=8000, help="Порт для SSE (по умолчанию 8000)")
    args = parser.parse_args()

    if args.transport == "sse":
        mcp.settings.host = args.host
        mcp.settings.port = args.port
        print(f"Запуск MCP-сервера в режиме SSE на http://{args.host}:{args.port}/sse ...")
        mcp.run(transport="sse")
    else:
        mcp.run(transport="stdio")


if __name__ == "__main__":
    main()

