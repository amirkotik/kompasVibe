"""Локальный stdio <-> SSE мост для подключения любого MCP-клиента на Mac к КОМПАС-3D в Windows VM.

Позволяет подключать агентов, которые поддерживают только stdio (command/args),
прозрачно пересылая JSON-RPC запросы на http://10.211.55.9:8000/sse.
"""

from __future__ import annotations

import argparse
import queue
import sys
import threading
import urllib.request

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")


def main():
    parser = argparse.ArgumentParser(description="MCP stdio-to-SSE proxy for KOMPAS-3D")
    parser.add_argument("--url", default="http://10.211.55.9:8000", help="Базовый URL сервера в Windows")
    args = parser.parse_args()

    base_url = args.url.rstrip("/")
    sse_url = f"{base_url}/sse"
    endpoint_q: queue.Queue[str] = queue.Queue()

    def sse_reader():
        try:
            req = urllib.request.urlopen(sse_url, timeout=3600)
            event_type = None
            for raw_line in req:
                line = raw_line.decode("utf-8", errors="replace").strip()
                if line.startswith("event:"):
                    event_type = line.split(":", 1)[1].strip()
                elif line.startswith("data:"):
                    data = line.split(":", 1)[1].strip()
                    if event_type == "endpoint":
                        endpoint_q.put(data)
                    elif event_type == "message":
                        sys.stdout.write(data + "\n")
                        sys.stdout.flush()
        except Exception as exc:
            sys.stderr.write(f"SSE error: {exc}\n")
            sys.stderr.flush()

    t = threading.Thread(target=sse_reader, daemon=True)
    t.start()

    try:
        post_path = endpoint_q.get(timeout=10)
    except queue.Empty:
        sys.stderr.write(f"Не удалось подключиться к {sse_url}. Проверьте, что сервер запущен в Windows.\n")
        sys.exit(1)

    post_url = f"{base_url}{post_path}"

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = urllib.request.Request(
                post_url,
                data=line.encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            urllib.request.urlopen(req, timeout=180)
        except Exception as exc:
            sys.stderr.write(f"POST error: {exc}\n")
            sys.stderr.flush()


if __name__ == "__main__":
    main()
