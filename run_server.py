"""Точка прямого запуска MCP-сервера КОМПАС-3D.

Добавляет папку src в sys.path автоматически, избавляя от необходимости
настраивать PYTHONPATH в Windows.
"""

import sys
from pathlib import Path

# Автоматически добавляем src в пути поиска Python
src_path = Path(__file__).resolve().parent / "src"
if str(src_path) not in sys.path:
    sys.path.insert(0, str(src_path))

from kompas_mcp.server import main

if __name__ == "__main__":
    main()
