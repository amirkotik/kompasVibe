"""Versioned COM wrapper cache outside Windows temporary directories."""
from __future__ import annotations
import os, sys
from pathlib import Path
_CONFIGURED=False
API7_GUID='{69AC2981-37C0-4379-84FD-5DD2F3C0A520}'

def configure_cache():
    global _CONFIGURED
    if _CONFIGURED:return
    import win32com
    root=Path(os.environ.get('LOCALAPPDATA',str(Path.home())))/'kompas-mcp'/'com-cache'/f'py{sys.version_info.major}.{sys.version_info.minor}'
    root.mkdir(parents=True,exist_ok=True)
    win32com.__gen_path__=str(root)
    import win32com.gen_py
    win32com.gen_py.__path__=[str(root)]
    _CONFIGURED=True

def api_module(guid):
    configure_cache()
    from win32com.client import gencache
    module=gencache.EnsureModule(guid,0,1,0)
    if module is None or not hasattr(module,'CLSIDToClassMap'):
        raise RuntimeError('COM wrapper generation failed for '+guid)
    return module
