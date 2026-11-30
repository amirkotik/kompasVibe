"""Точка прямого запуска MCP-сервера КОМПАС-3D."""

import os
import sys
from pathlib import Path

# Принудительно включаем UTF-8 для консоли Windows
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

os.environ["PYTHONIOENCODING"] = "utf-8"

# Автоматически добавляем src в пути поиска Python
src_path = Path(__file__).resolve().parent / "src"
if str(src_path) not in sys.path:
    sys.path.insert(0, str(src_path))

from kompas_mcp.server import main

if __name__ == "__main__":
    main(default_transport="sse" if getattr(sys, "frozen", False) else "stdio")
