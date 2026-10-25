"""Автономный Model Context Protocol (MCP) сервер для КОМПАС-3D.

Реализует спецификацию MCP (JSON-RPC 2.0) на стандартной библиотеке Python
(с поддержкой как stdio, так и SSE/HTTP по сети). Не требует внешних C-зависимостей
(cryptography, pyjwt и др.), что гарантирует работу на любой версии Python (включая 3.14 ARM64).
"""

from __future__ import annotations

import argparse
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

from .driver import KompasDriver
from .executor import execute
from .schemas import Plan

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("kompas_mcp.server")

# Синглтон драйвера
_driver: KompasDriver | None = None


def get_driver() -> KompasDriver:
    global _driver
    if _driver is None:
        workdir = Path.home() / "kompas_workspace"
        _driver = KompasDriver(workdir=workdir, visible=True)
    return _driver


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


def tool_kompas_execute_plan(plan: dict[str, Any]) -> str:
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
        return f"Форма '{shape}' построена. Габариты: {m.bbox}, объём: {m.volume_mm3:g} мм³."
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
        "description": "Снять точные физические характеристики активной детали (габариты, объём, масса, число тел).",
        "inputSchema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "kompas_save",
        "description": "Сохранить текущую деталь в файл .m3d.",
        "inputSchema": {
            "type": "object",
            "properties": {"filename": {"type": "string", "default": "part.m3d", "description": "Имя файла"}},
            "required": [],
        },
    },
    {
        "name": "kompas_execute_plan",
        "description": "Применить пакет 3D-операций (Plan) к активной детали в КОМПАС-3D.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "plan": {"type": "object", "description": "Объект Plan с массивом ops"}
            },
            "required": ["plan"],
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


def dispatch_tool(name: str, arguments: dict[str, Any]) -> str:
    if name == "kompas_status":
        return tool_kompas_status()
    elif name == "kompas_new_part":
        return tool_kompas_new_part(**arguments)
    elif name == "kompas_execute_plan":
        return tool_kompas_execute_plan(**arguments)
    elif name == "kompas_measure":
        return tool_kompas_measure()
    elif name == "kompas_save":
        return tool_kompas_save(**arguments)
    elif name == "kompas_build_primitive":
        return tool_kompas_build_primitive(**arguments)
    else:
        return f"Инструмент '{name}' не найден"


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
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "content": [{"type": "text", "text": output_text}]
            },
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
                        self.wfile.write(b": keepalive\r\n\r\n")
                        self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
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
                self.send_response(400)
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(str(exc).encode("utf-8"))
        else:
            self.send_response(404)
            self.end_headers()


def run_sse(host: str = "0.0.0.0", port: int = 8000):
    server = http.server.ThreadingHTTPServer((host, port), MCPSSEHandler)
    log.info("=" * 60)
    log.info("KOMPAS-3D MCP сервер запущен в режиме SSE!")
    log.info("Адрес для подключения агента: http://%s:%d/sse", host if host != "0.0.0.0" else "127.0.0.1", port)
    log.info("Для остановки нажмите Ctrl+C")
    log.info("=" * 60)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        log.info("Сервер остановлен.")


def main():
    parser = argparse.ArgumentParser(description="KOMPAS-3D Model Context Protocol (MCP) Server")
    parser.add_argument("--transport", choices=["stdio", "sse"], default="stdio",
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
