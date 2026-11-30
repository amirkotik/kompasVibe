"""Автономный Model Context Protocol (MCP) сервер для КОМПАС-3D.

Реализует спецификацию MCP (JSON-RPC 2.0) на стандартной библиотеке Python
(с поддержкой как stdio, так и SSE/HTTP по сети). Не требует внешних C-зависимостей
(cryptography, pyjwt и др.), что гарантирует работу на любой версии Python (включая 3.14 ARM64).
Все вызовы COM API изолированы в выделенном потоке STA (Single-Threaded Apartment).
"""

from __future__ import annotations

import argparse
import concurrent.futures
import http.server
import json
import logging
import queue
import sys
import threading
import urllib.parse
import uuid
from pathlib import Path
from typing import Any

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

from .builder import compile_script_to_plan, compile_script_to_plans
from .driver import DriverError, KompasDriver
from .native_editing import NativeModelEditor as ModelEditor
from .editing_tools import EDITING_TOOLS_SCHEMA
from .mesh_measurement import measure_mesh
from .mesh_tools import MESH_TOOL
from .render import render_active
from .render_tools import RENDER_TOOL
from .executor import execute
from .planner import plan_from_text, расхождения_с_заданием
from .schemas import Plan

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("kompas_mcp.server")

# Синглтон драйвера
_driver: KompasDriver | None = None
_model_editor: ModelEditor | None = None


def get_driver() -> KompasDriver:
    global _driver
    if _driver is None:
        workdir = Path.home() / "kompas_workspace"
        _driver = KompasDriver(workdir=workdir, visible=True)
    return _driver


def get_model_editor() -> ModelEditor:
    global _model_editor
    driver = get_driver()
    if _model_editor is None or _model_editor.driver is not driver:
        _model_editor = ModelEditor(driver)
    return _model_editor


def tool_kompas_inspect_model(filename: str = "", include_geometry: bool = False, include_topology: bool = False,
                              interfaces: list[str] | None = None, check_collisions: bool = False) -> str:
    try:
        result = get_model_editor().inspect(filename, include_geometry=include_geometry, include_topology=include_topology,
                                            interfaces=interfaces, check_collisions=check_collisions)
    except Exception as exc:
        result = {"status": "error", "error": str(exc)}
    return json.dumps(result, ensure_ascii=False)


def tool_kompas_edit_extrusion(**arguments) -> str:
    try:
        result = get_model_editor().edit_extrusion(**arguments)
    except Exception as exc:
        result = {"status": "error", "error": str(exc)}
    return json.dumps(result, ensure_ascii=False)


def tool_kompas_edit_model(**arguments) -> str:
    try:
        result = get_model_editor().edit_model(**arguments)
    except Exception as exc:
        result = {"status": "error", "error": str(exc)}
    return json.dumps(result, ensure_ascii=False)


def tool_kompas_list_interfaces(query: str = "") -> str:
    try:
        result = get_model_editor().list_interfaces(query)
    except Exception as exc:
        result = {"status":"error", "error":str(exc)}
    return json.dumps(result,ensure_ascii=False)


# ── Выделенный рабочий поток COM (STA) ────────────────────────────────────────


class COMWorker(threading.Thread):
    """Выделенный поток для исполнения всех вызовов COM API КОМПАС-3D.

    Защищает от RPC_E_DISCONNECTED и нарушений потокового апартамента Windows COM,
    когда запросы поступают из пула потоков ThreadingHTTPServer.
    """

    def __init__(self):
        super().__init__(name="KOMPAS-COM-Worker", daemon=True)
        self.tasks: queue.Queue = queue.Queue()

    def run(self):
        try:
            import pythoncom
            pythoncom.CoInitialize()
        except Exception:
            pass
        while True:
            fn, args, kwargs, fut = self.tasks.get()
            try:
                res = fn(*args, **kwargs)
                fut.set_result(res)
            except Exception as exc:
                fut.set_exception(exc)

    def call(self, fn, *args, **kwargs):
        fut = concurrent.futures.Future()
        self.tasks.put((fn, args, kwargs, fut))
        return fut.result(timeout=180)


_com_worker: COMWorker | None = None


def get_com_worker() -> COMWorker:
    global _com_worker
    if _com_worker is None:
        _com_worker = COMWorker()
        _com_worker.start()
    return _com_worker


# ── Реализация инструментов ──────────────────────────────────────────────────


def tool_kompas_status() -> str:
    try:
        driver = get_driver()
        driver.connect()
        return f"Подключено к КОМПАС-3D ({driver.cad_version}). Окно активно."
    except Exception as exc:
        return f"КОМПАС-3D недоступен: {exc}. Убедитесь, что КОМПАС-3D запущен на Windows."


def tool_kompas_new_part(name: str = "Деталь") -> str:
    try:
        driver = get_driver()
        driver.document_new("doc_new", name=name)
        return f"Создана новая деталь: «{name}»"
    except Exception as exc:
        return f"Ошибка при создании детали: {exc}"


def tool_kompas_execute_plan(plan: dict[str, Any], task: str = "") -> str:
    try:
        validated_plan = Plan.model_validate(plan)
        task_issues = расхождения_с_заданием(task or validated_plan.title, validated_plan.expect)
        driver = get_driver()
        outcome = execute(validated_plan, driver, measure=True, checkpoint=True)

        if outcome.status == "ok":
            m = outcome.measurements
            bbox_str = f"{m.bbox}" if m and m.bbox else "—"
            vol_str = f"{m.volume_mm3:g} мм³" if m and m.volume_mm3 else "—"
            mass_str = f"{m.mass_g:g} г" if m and m.mass_g else "—"
            bodies_str = f"{m.bodies}" if m and m.bodies is not None else "—"
            verdict_str = outcome.verdict.summary() if outcome.verdict else "—"
            audit_str = f"\n• Вычитка задания: {'; '.join(task_issues)}" if task_issues else ""
            return (
                f"План успешно выполнен ({outcome.applied} операций за {outcome.duration_ms} мс).\n"
                f"• Габариты: {bbox_str}\n"
                f"• Объём: {vol_str}\n"
                f"• Масса: {mass_str}\n"
                f"• Число тел: {bodies_str}\n"
                f"• Приёмка: {verdict_str}{audit_str}"
            )
        else:
            return f"Сбой на операции {outcome.failed_op}: {outcome.error}. Модель откатана к контрольной точке."
    except Exception as exc:
        return f"Ошибка валидации или исполнения плана: {exc}"


def tool_kompas_run_script(script: str, task: str = "") -> str:
    try:
        plans = compile_script_to_plans(script)
        if any(plan.edit_target for plan in plans):
            if len(plans) != 1:
                raise ValueError("Редактирование текущего документа выполняется одним планом без создания других документов")
            return json.dumps(get_model_editor().extend_plan(plans[0]), ensure_ascii=False)
        driver = get_driver()
        reports: list[str] = []

        for idx, plan in enumerate(plans):
            is_last = idx == len(plans) - 1
            task_issues = расхождения_с_заданием((task if is_last else "") or plan.title, plan.expect)
            outcome = execute(plan, driver, measure=True, checkpoint=True)
            if outcome.status != "ok":
                return f"Сбой в «{plan.title}» на операции {outcome.failed_op}: {outcome.error}. Модель откатана."

            m = outcome.measurements
            bbox_str = f"{m.bbox}" if m and m.bbox else "—"
            vol_str = f"{m.volume_mm3:g} мм³" if m and m.volume_mm3 else "—"
            mass_str = f"{m.mass_g:g} г" if m and m.mass_g else "—"
            verdict_str = outcome.verdict.summary() if outcome.verdict else "—"
            parts_str = f"\n• Компонентов в сборке: {m.parts}" if (m and m.parts is not None) else ""
            audit_str = f"\n• Вычитка задания: {'; '.join(task_issues)}" if task_issues else ""
            saved_files = [getattr(op, "filename", "") for op in plan.ops if getattr(op, "op", "") == "document.save" and getattr(op, "filename", "")]
            file_str = f"\n• Сохранённый файл: {', '.join(saved_files)}" if saved_files else ""
            reports.append(
                f"Скрипт выполнен: «{plan.title}» ({outcome.applied} операций за {outcome.duration_ms} мс).\n"
                f"• Габариты: {bbox_str}\n"
                f"• Объём: {vol_str}\n"
                f"• Масса: {mass_str}{parts_str}{file_str}\n"
                f"• Приёмка: {verdict_str}{audit_str}"
            )

        return "\n\n".join(reports)
    except Exception as exc:
        return f"Ошибка в скрипте: {exc}"


def tool_kompas_build_assembly(
    name: str = "Сборка",
    parts: list[dict[str, Any]] | None = None,
    filename: str = "",
) -> str:
    try:
        if not parts:
            return "Ошибка: список компонентов 'parts' пуст."
        ops: list[dict[str, Any]] = [{"id": "asm_doc", "op": "assembly.new", "name": name[:120]}]
        for i, item in enumerate(parts, start=1):
            ops.append(
                {
                    "id": f"comp_{i}",
                    "op": "assembly.add_part",
                    "file": str(item["file"]),
                    "x": float(item.get("x", 0.0)),
                    "y": float(item.get("y", 0.0)),
                    "z": float(item.get("z", 0.0)),
                    "rx": float(item.get("rx", 0.0)),
                    "ry": float(item.get("ry", 0.0)),
                    "rz": float(item.get("rz", 0.0)),
                    "fixed": bool(item.get("fixed", i == 1)),
                    "external": bool(item.get("external", True)),
                }
            )
        if filename:
            ops.append({"id": "asm_save", "op": "document.save", "filename": str(filename)})

        plan = Plan.model_validate({"plan_version": "1.0", "title": name[:200], "ops": ops})
        driver = get_driver()
        outcome = execute(plan, driver, measure=True, checkpoint=True)
        if outcome.status == "ok":
            m = outcome.measurements
            bbox_str = f"{m.bbox}" if m and m.bbox else "—"
            vol_str = f"{m.volume_mm3:g} мм³" if m and m.volume_mm3 else "—"
            mass_str = f"{m.mass_g:g} г" if m and m.mass_g else "—"
            parts_cnt = m.parts if (m and m.parts is not None) else len(parts)
            return (
                f"Сборка «{name}» успешно создана ({parts_cnt} комп., {outcome.duration_ms} мс).\n"
                f"• Габариты сборки: {bbox_str}\n"
                f"• Суммарный объём: {vol_str}\n"
                f"• Суммарная масса: {mass_str}"
            )
        return f"Сбой при создании сборки на операции {outcome.failed_op}: {outcome.error}"
    except Exception as exc:
        return f"Ошибка создания сборки: {exc}"


def tool_kompas_build_from_text(description: str) -> str:
    try:
        plan = plan_from_text(description)
        driver = get_driver()
        outcome = execute(plan, driver, measure=True, checkpoint=False)
        if outcome.status == "ok":
            m = outcome.measurements
            bbox_str = f"{m.bbox}" if m and m.bbox else "—"
            vol_str = f"{m.volume_mm3:g} мм³" if m and m.volume_mm3 else "—"
            mass_str = f"{m.mass_g:g} г" if m and m.mass_g else "—"
            verdict_str = outcome.verdict.summary() if outcome.verdict else "—"
            return (
                f"Построено по описанию: «{plan.title}» ({outcome.applied} операций за {outcome.duration_ms} мс).\n"
                f"• Габариты: {bbox_str}\n"
                f"• Объём: {vol_str}\n"
                f"• Масса: {mass_str}\n"
                f"• Приёмка: {verdict_str}"
            )
        return f"Сбой на операции {outcome.failed_op}: {outcome.error}"
    except Exception as exc:
        return f"Ошибка построения по тексту: {exc}"


def tool_kompas_measure() -> str:
    try:
        driver = get_driver()
        measurements = driver.measure()
        return json.dumps(measurements.model_dump(mode="json"), ensure_ascii=False, indent=2)
    except Exception as exc:
        return json.dumps({"error": str(exc)}, ensure_ascii=False)


def tool_kompas_save(filename: str = "part.m3d") -> str:
    try:
        driver = get_driver()
        path = driver.document_save("save", filename=filename)
        return f"Деталь сохранена: {path}"
    except Exception as exc:
        return f"Ошибка при сохранении: {exc}"


def tool_kompas_build_primitive(
    shape: str,
    length: float = 100.0,
    width: float = 100.0,
    thickness: float = 10.0,
    diameter: float = 50.0,
    hole_diameter: float | None = None,
    bolt_count: int = 4,
    bolt_circle: float = 70.0,
) -> str:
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
        bbox_str = f"{m.bbox}" if m and m.bbox else "—"
        vol_str = f"{m.volume_mm3:g} мм³" if m and m.volume_mm3 else "—"
        mass_str = f"{m.mass_g:g} г" if m and m.mass_g else "—"
        return f"Форма '{shape}' построена. Габариты: {bbox_str}, объём: {vol_str}, масса: {mass_str}."
    return f"Ошибка при построении формы: {outcome.error}"


# ── Реестр инструментов MCP ──────────────────────────────────────────────────

TOOLS_SCHEMA = [
    {
        "name": "kompas_status",
        "description": "Проверить статус подключения к КОМПАС-3D и определить версию приложения.",
        "inputSchema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "kompas_new_part",
        "description": "Создать новый 3D-документ детали в открытом окне КОМПАС-3D.",
        "inputSchema": {
            "type": "object",
            "properties": {"name": {"type": "string", "default": "Деталь", "description": "Название детали"}},
            "required": [],
        },
    },
    {
        "name": "kompas_measure",
        "description": "Снять точные физические характеристики активной детали (габариты, объём, масса, моменты инерции, число тел).",
        "inputSchema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "kompas_save",
        "description": "Сохранить текущую деталь в файл .m3d или текущую 3D-сборку в файл .a3d.",
        "inputSchema": {
            "type": "object",
            "properties": {"filename": {"type": "string", "default": "part.m3d", "description": "Имя файла (.m3d или .a3d)"}},
            "required": [],
        },
    },
    {
        "name": "kompas_build_assembly",
        "description": "Создать 3D-сборку (.a3d) в КОМПАС-3D из сохранённых деталей (.m3d) с размещением каждой детали в координатах (x, y, z) и поворотом (rx, ry, rz в градусах вокруг осей X, Y, Z).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "default": "Сборка", "description": "Название сборки"},
                "parts": {
                    "type": "array",
                    "description": "Список компонентов: [{'file': 'base.m3d', 'x': 0, 'y': 0, 'z': 0, 'rx': 0, 'ry': 0, 'rz': 0, 'fixed': true}, ...]",
                    "items": {
                        "type": "object",
                        "properties": {
                            "file": {"type": "string", "description": "Имя файла детали (.m3d)"},
                            "x": {"type": "number", "default": 0.0},
                            "y": {"type": "number", "default": 0.0},
                            "z": {"type": "number", "default": 0.0},
                            "rx": {"type": "number", "default": 0.0, "description": "Поворот вокруг оси X, град"},
                            "ry": {"type": "number", "default": 0.0, "description": "Поворот вокруг оси Y, град"},
                            "rz": {"type": "number", "default": 0.0, "description": "Поворот вокруг оси Z, град"},
                            "fixed": {"type": "boolean", "default": False},
                        },
                        "required": ["file"],
                    },
                },
                "filename": {"type": "string", "default": "", "description": "Необязательное имя файла для сохранения сборки (.a3d)"},
            },
            "required": ["parts"],
        },
    },
    {
        "name": "kompas_execute_plan",
        "description": "Применить пакет 3D-операций (Plan) к КОМПАС-3D (эскизы, выдавливание, вращение, массивы, фаски, скругления, оболочка, рёбра).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "plan": {"type": "object", "description": "Объект Plan с массивом ops и заявкой expect"},
                "task": {"type": "string", "default": "", "description": "Исходный текст задания для независимой сверки габаритов"},
            },
            "required": ["plan"],
        },
    },
    {
        "name": "kompas_run_script",
        "description": "Execute the Part/Assembly DSL. After inspecting topology, use Part.current with fillet(edge_targets=[...], radius=...) or sketch(face_target=..., origin=(x,y,z), angle=...) and extrude(...,mode='cut',direction='inward',to_face=...). For solid bodies use extrude(...,new_body=True) and boolean(base,[tool],operation=...). For controlled lofts use spline3d(points) and loft(...,guides=[curve],couplings=[...]). For defined sketches use rect(...,parameters=(width_name,height_name),expressions=(None,formula)), circle(...,parameter=diameter_name), and require_defined(sketch). Edit named dimensions with IVariable7.Value or IVariable7.Expression. For assembly mates use mate(kind,(base,'Z'),(lid,'Z')) for concentric, or use datum planes for coincident, distance (mm) and angle (degrees). Assembly.current also accepts inspected planar face IDs for those three mates. Use mate_dependent(base, added_component) to keep relative placement. For corrections or additions to an existing model, FIRST inspect it and use Part.current(target_id) or Assembly.current(target_id): operations are appended to the SAME document with checked rollback and no automatic save. Use ordinary Part/Assembly constructors only when asked to create a new model.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "script": {
                    "type": "string",
                    "description": "Python code using `Part('Name')` and/or `Assembly('Name')`",
                },
                "task": {
                    "type": "string",
                    "default": "",
                    "description": "Brief task summary for dimension verification",
                },
            },
            "required": ["script"],
        },
    },
    {
        "name": "kompas_build_from_text",
        "description": "Построить типовую машиностроительную деталь по русскоязычному описанию (пластина, брусок, диск, шайба, втулка, фланец, крышка, кронштейн; поддержка крепежа М1.6–М20).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "description": {
                    "type": "string",
                    "description": "Описание на русском, например: 'фланец ⌀100 толщиной 8, центральное отверстие 40, 6 отверстий под М8 на диаметре 70'",
                }
            },
            "required": ["description"],
        },
    },
    {
        "name": "kompas_build_primitive",
        "description": "Быстрое создание типовой геометрии в КОМПАС-3D (plate, cylinder, flange).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "shape": {"type": "string", "enum": ["plate", "cylinder", "flange"], "description": "Тип формы"},
                "length": {"type": "number", "default": 100.0},
                "width": {"type": "number", "default": 100.0},
                "thickness": {"type": "number", "default": 10.0},
                "diameter": {"type": "number", "default": 50.0},
                "hole_diameter": {"type": ["number", "null"], "default": None},
                "bolt_count": {"type": "integer", "default": 4},
                "bolt_circle": {"type": "number", "default": 70.0},
            },
            "required": ["shape"],
        },
    },
]


TOOLS_SCHEMA.extend(EDITING_TOOLS_SCHEMA)
TOOLS_SCHEMA.extend((RENDER_TOOL, MESH_TOOL))


def _dispatch_tool_impl(name: str, arguments: dict[str, Any]) -> str | dict[str, Any]:
    try:
        if name == "kompas_render":
            return render_active(get_driver(), **arguments)
        elif name == "kompas_measure_mesh":
            try:
                result = measure_mesh(get_driver(), **arguments)
            except (DriverError, OSError, ValueError) as exc:
                result = {"status": "error", "error": str(exc)}
            return json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        elif name == "kompas_inspect_model":
            return tool_kompas_inspect_model(**arguments)
        elif name == "kompas_edit_extrusion":
            return tool_kompas_edit_extrusion(**arguments)
        elif name == "kompas_edit_model":
            return tool_kompas_edit_model(**arguments)
        elif name == "kompas_list_interfaces":
            return tool_kompas_list_interfaces(**arguments)
        elif name == "kompas_status":
            return tool_kompas_status()
        elif name == "kompas_new_part":
            return tool_kompas_new_part(**arguments)
        elif name == "kompas_execute_plan":
            return tool_kompas_execute_plan(**arguments)
        elif name == "kompas_build_assembly":
            return tool_kompas_build_assembly(**arguments)
        elif name == "kompas_run_script":
            return tool_kompas_run_script(**arguments)
        elif name == "kompas_build_from_text":
            return tool_kompas_build_from_text(**arguments)
        elif name == "kompas_measure":
            return tool_kompas_measure()
        elif name == "kompas_save":
            return tool_kompas_save(**arguments)
        elif name == "kompas_build_primitive":
            return tool_kompas_build_primitive(**arguments)
        else:
            return f"Инструмент '{name}' не найден"
    except Exception as exc:
        log.exception("Исключение внутри инструмента %s: %s", name, exc)
        if name == "kompas_render":
            return {"content": [{"type": "text", "text": str(exc)}], "isError": True}
        if name in {"kompas_inspect_model", "kompas_edit_extrusion", "kompas_edit_model", "kompas_list_interfaces", "kompas_measure_mesh"}:
            return json.dumps({"status": "error", "error": str(exc)}, ensure_ascii=False)
        return f"Ошибка при выполнении {name}: {exc}"


def dispatch_tool(name: str, arguments: dict[str, Any]) -> str | dict[str, Any]:
    """Диспетчеризация через выделенный поток COM."""
    worker = get_com_worker()
    return worker.call(_dispatch_tool_impl, name, arguments)


# ── Обработчик JSON-RPC 2.0 ──────────────────────────────────────────────────


def handle_rpc_request(req: dict[str, Any]) -> dict[str, Any] | None:
    method = req.get("method")
    req_id = req.get("id")

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "kompas-mcp", "version": "0.1.0"},
            },
        }
    elif method == "notifications/initialized":
        return None
    elif method == "tools/list":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {"tools": TOOLS_SCHEMA},
        }
    elif method == "tools/call":
        params = req.get("params", {})
        tool_name = params.get("name", "")
        tool_args = params.get("arguments", {})
        output_text = dispatch_tool(tool_name, tool_args)
        if isinstance(output_text, dict):
            return {"jsonrpc": "2.0", "id": req_id, "result": output_text}
        result = {"content": [{"type": "text", "text": output_text}]}
        if tool_name in {"kompas_inspect_model", "kompas_edit_extrusion", "kompas_edit_model", "kompas_list_interfaces", "kompas_measure_mesh"}:
            result["isError"] = json.loads(output_text).get("status") != "ok"
        elif tool_name == "kompas_run_script":
            if output_text.startswith(("Ошибка в скрипте:", "Сбой в «")):
                result["isError"] = True
            elif output_text.startswith("{"):
                try:
                    payload = json.loads(output_text)
                    if "status" in payload:
                        result["isError"] = payload["status"] != "ok"
                except ValueError:
                    pass
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": result,
        }
    elif method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}
    else:
        if req_id is not None:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"Method {method!r} not found"},
            }
        return None


# ── Транспорт 1: stdio ───────────────────────────────────────────────────────


def run_stdio():
    log.info("Запуск KOMPAS MCP сервера через stdio...")
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
            resp = handle_rpc_request(req)
            if resp is not None:
                sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
                sys.stdout.flush()
        except Exception as exc:
            log.exception("Ошибка обработки запроса: %s", exc)


# ── Транспорт 2: SSE / HTTP по сети (для Parallels Mac -> Windows) ───────────

_sse_sessions: dict[str, queue.Queue] = {}


class MCPSSEHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass  # без лишнего шума в консоли

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "*")
        self.end_headers()

    def do_GET(self):
        if self.path.startswith("/sse"):
            session_id = uuid.uuid4().hex
            msg_queue: queue.Queue = queue.Queue()
            _sse_sessions[session_id] = msg_queue

            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()

            log.info("Новое подключение клиента SSE: session_id=%s", session_id)
            endpoint_msg = f"event: endpoint\r\ndata: /messages?session_id={session_id}\r\n\r\n"
            self.wfile.write(endpoint_msg.encode("utf-8"))
            self.wfile.flush()

            try:
                while True:
                    try:
                        msg = msg_queue.get(timeout=15)
                        payload = f"event: message\r\ndata: {json.dumps(msg, ensure_ascii=False)}\r\n\r\n"
                        self.wfile.write(payload.encode("utf-8"))
                        self.wfile.flush()
                    except queue.Empty:
                        try:
                            self.wfile.write(b": keepalive\r\n\r\n")
                            self.wfile.flush()
                        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, ConnectionError):
                            break
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, ConnectionError):
                pass
            finally:
                _sse_sessions.pop(session_id, None)
                log.info("Клиент SSE отключился: session_id=%s", session_id)
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        if "/messages" in self.path:
            parsed = urllib.parse.urlparse(self.path)
            query = urllib.parse.parse_qs(parsed.query)
            session_id = query.get("session_id", [None])[0]

            content_len = int(self.headers.get("Content-Length", 0))
            raw_body = self.rfile.read(content_len)

            try:
                req = json.loads(raw_body.decode("utf-8"))
                resp = handle_rpc_request(req)

                if resp is not None and session_id in _sse_sessions:
                    _sse_sessions[session_id].put(resp)

                self.send_response(202)
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
            except Exception as exc:
                log.exception("Ошибка при обработке запроса POST: %s", exc)
                self.send_response(202)
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
        else:
            self.send_response(404)
            self.end_headers()


class ReusableThreadingHTTPServer(http.server.ThreadingHTTPServer):
    allow_reuse_address = True


def _get_lan_ip() -> str:
    import socket
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except Exception:
        return "10.211.55.9"


def run_sse(host: str = "0.0.0.0", port: int = 8000):
    server = ReusableThreadingHTTPServer((host, port), MCPSSEHandler)
    lan_ip = _get_lan_ip() if host == "0.0.0.0" else host
    log.info("=" * 60)
    log.info("KOMPAS-3D MCP сервер запущен в режиме SSE (слушает %s:%d)!", host, port)
    log.info("Адрес для подключения с Mac:     http://%s:%d/sse", lan_ip, port)
    log.info("Адрес для подключения локально:  http://127.0.0.1:%d/sse", port)
    log.info("Для остановки нажмите Ctrl+C")
    log.info("=" * 60)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        log.info("Сервер остановлен.")


def main(default_transport="stdio"):
    parser = argparse.ArgumentParser(description="KOMPAS-3D Model Context Protocol (MCP) Server")
    parser.add_argument("--transport", choices=["stdio", "sse"], default=default_transport,
                        help="Транспорт: stdio (локально) или sse (по сети, например из Parallels)")
    parser.add_argument("--host", default="0.0.0.0", help="Хост для SSE (по умолчанию 0.0.0.0)")
    parser.add_argument("--port", type=int, default=8000, help="Порт для SSE (по умолчанию 8000)")
    args = parser.parse_args()

    if args.transport == "sse":
        run_sse(host=args.host, port=args.port)
    else:
        run_stdio()


if __name__ == "__main__":
    main()
