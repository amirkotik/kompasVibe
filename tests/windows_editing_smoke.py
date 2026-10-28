"""Run manually in Windows with KOMPAS already open; never starts an MCP server.

Uses a separate test part in %TEMP%, preserves other open documents, and closes
its own documents on completion. Imports the source tree next to this file.
"""
import hashlib
import json
import math
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from kompas_mcp.driver import KompasDriver
from kompas_mcp.editing import ModelEditor
from kompas_mcp.driver import CastTo


def main():
    with tempfile.TemporaryDirectory(prefix="kompas-edit-smoke-", ignore_cleanup_errors=True) as temp:
        import pythoncom
        from win32com import client
        pythoncom.CoInitialize()
        # Fail rather than creating a KOMPAS instance in a noninteractive session.
        app = CastTo(client.GetActiveObject("KOMPAS.Application.7"), "IApplication")
        driver = KompasDriver(temp)
        driver._app = app
        previous = app.ActiveDocument
        try:
            driver.document_new("doc", "MCP editing smoke test")
            driver.sketch_create("sketch", plane="XY")
            driver.sketch_rectangle("rect", sketch="sketch", width=100, height=60)
            driver.feature_extrude("base", sketch="sketch", depth=12, mode="new")
            driver.feature_hole("hole", diameter=10, on_face_of="base", face="top")
            driver.feature_hole("pocket", diameter=8, depth=4, plane="XY", center=(25, 0))
            source = Path(temp) / "fixture.m3d"
            driver._doc.SaveAs(str(source))
            assert source.is_file() and source.stat().st_size > 0
            original_hash = hashlib.sha256(source.read_bytes()).hexdigest()
            driver.close_current()

            # A fresh driver must discover the saved model without old handles.
            driver = KompasDriver(temp)
            driver._app = app
            editor = ModelEditor(driver)
            inspected = editor.inspect(str(source))
            print("INSPECTION", json.dumps({"document": inspected["document"], "features": [{k: f[k] for k in ("name", "type", "editable_sides")} for f in inspected["features"]]}, ensure_ascii=False), flush=True)
            feature = next(f for f in inspected["features"] if f["type"] == 25 and "normal" in f["editable_sides"])
            wanted_volume = (100*60 - math.pi*5**2)*18 - math.pi*4**2*4
            result = editor.edit_extrusion(feature_id=feature["feature_id"], depth=18, expected_bbox=(100,60,18), expected_volume=wanted_volume)
            print("EDIT", json.dumps(result, ensure_ascii=False), flush=True)
            assert result["status"] == "ok", result
            assert hashlib.sha256(source.read_bytes()).hexdigest() == original_hash

            inspected = editor.inspect()
            pocket = next(f for f in inspected["features"] if f["type"] == 26 and f["editable_sides"])
            result = editor.edit_extrusion(feature_id=pocket["feature_id"], side=pocket["editable_sides"][0], depth=6, expected_bbox=(100,60,18), expected_volume=wanted_volume-math.pi*4**2*2)
            print("CUT EDIT", json.dumps(result, ensure_ascii=False), flush=True)
            assert result["status"] == "ok", result
            assert driver._doc.PathName.casefold() == str(source).casefold()

            inspected = editor.inspect()
            feature = next(f for f in inspected["features"] if f["type"] == 25)
            result = editor.edit_extrusion(feature_id=feature["feature_id"], depth=21, expected_bbox=(100,60,99))
            print("ROLLBACK", json.dumps(result, ensure_ascii=False), flush=True)
            assert result["status"] == "rolled_back", result
            assert result["restored_depth"] == 18
            assert hashlib.sha256(source.read_bytes()).hexdigest() == original_hash

            edited = Path(temp) / "edited.m3d"
            driver._doc.SaveAs(str(edited))
            assert edited.is_file() and edited.stat().st_size > 0
            driver.close_current()
            fresh = KompasDriver(temp)
            fresh._app = app
            driver = fresh
            reopened = ModelEditor(driver).inspect(str(edited))
            assert reopened["measurements"]["bbox"]["max"][2] - reopened["measurements"]["bbox"]["min"][2] == 18
            print("PASS: saved-model discovery, in-place extrusion and cut edits, geometry check, rollback, unchanged source, save/reopen", flush=True)
        finally:
            driver.close_current()
            if previous is not None:
                previous.Active = True


if __name__ == "__main__":
    main()
