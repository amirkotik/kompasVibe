"""Reproduce the dodecahedron regression using a temporary document."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from kompas_mcp import server
from kompas_mcp.driver import KompasDriver
from kompas_mcp.native_editing import NativeModelEditor

SHARP_SPAN = 25.241505826
SHARP_VOLUME = 6867.924398274
ROUND_SPAN = 24.820136615
ROUND_VOLUME = 6841.724682210

BUILD = """
die = Part("Dodecahedron regression")
base = die.sketch("XY")
die.rect(base, 30, 30)
die.extrude(base, 30, direction="symmetric")
golden = (1 + math.sqrt(5)) / 2
a = golden / math.hypot(golden, 1)
b = 1 / math.hypot(golden, 1)
square = [(-18,-18), (18,-18), (18,18), (-18,18)]
for plane, u, v in [("XY", a, b), ("XZ", b, a), ("YZ", b, a)]:
    for sign_v in (1, -1):
        trim = die.sketch(plane)
        for sign in (1, -1):
            polygon = []
            for i in range(4):
                x, y = square[i]
                nx, ny = square[(i+1) % 4]
                d = sign*(u*x + sign_v*v*y) - 10.7358536675
                nd = sign*(u*nx + sign_v*v*ny) - 10.7358536675
                if d >= 0:
                    polygon.append((x, y))
                if (d >= 0) != (nd >= 0):
                    t = d / (d - nd)
                    polygon.append((x+(nx-x)*t, y+(ny-y)*t))
            die.polygon(trim, polygon)
        die.extrude(trim, 36, mode="cut", direction="symmetric")
die.expect(bbox=(25.241505826,)*3, volume=6867.924398274, bodies=1)
die.save("temporary_die.m3d")
"""


def run_script(script):
    reply = server.handle_rpc_request({
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": "kompas_run_script", "arguments": {"script": script}},
    })["result"]
    return reply.get("isError", False), reply["content"][0]["text"]


def fillet(editor, span):
    view = editor.inspect(include_topology=True)
    features = {t["key"] for t in view["targets"] if t["parameters"].get("ICutExtrusion.Cut", {}).get("value")}
    edges = {tuple(sorted(tuple(p) for p in t["endpoints"])): t["target_id"]
             for t in view["targets"] if t.get("object_type") == 7 and t.get("endpoints")
             and t["key"].split("/topology")[0] in features}
    assert len(edges) == 30, len(edges)
    return run_script(f"""
die = Part.current({view["targets"][0]["target_id"]!r})
die.fillet(edge_targets={list(edges.values())!r}, radius=1.2)
die.expect(bbox=({span},)*3, volume={ROUND_VOLUME}, bodies=1, tol=0.001)
""")


def main():
    with TemporaryDirectory(ignore_cleanup_errors=True) as temp:
        driver = KompasDriver(temp)
        app = driver.connect()
        previous = app.ActiveDocument
        editor = NativeModelEditor(driver)
        server._driver, server._model_editor = driver, editor
        try:
            bad, report = run_script(BUILD.replace('25.241505826,', '999,'))
            assert bad and "expect" in report and not (Path(temp) / "temporary_die.m3d").exists(), report
            bad, report = run_script(BUILD)
            assert not bad and "Приёмка: принято" in report, report
            key = editor._document_key(driver._doc)
            bad, raw = fillet(editor, 999)
            result = json.loads(raw)
            assert bad and result["status"] == "rolled_back", result
            assert abs(result["measurements"]["volume_mm3"] - SHARP_VOLUME) < 0.001
            print("PASS: failed expectation prevents saving; rejected fillet restores the same body", flush=True)

            bad, raw = fillet(editor, ROUND_SPAN)
            result = json.loads(raw)
            assert not bad and result["status"] == "ok", result
            assert editor._document_key(driver._doc) == key
            print("PASS: R1.2 fillet on all 30 existing edges", result["after"], flush=True)

            view = editor.inspect(include_topology=True)
            face = next(t for t in view["targets"] if t.get("planar") and t.get("vertex_center"))
            bad, raw = run_script(f"""
die = Part.current({view["targets"][0]["target_id"]!r})
s = die.sketch(face_target={face["target_id"]!r}, origin={face["vertex_center"]!r}, angle=35)
die.rect(s, width=1.2, height=3)
die.extrude(s, 0.35, direction="inward", mode="cut")
die.expect(bbox=({ROUND_SPAN},)*3, volume={ROUND_VOLUME - 1.2 * 3 * 0.35}, bodies=1, tol=0.0001)
""")
            result = json.loads(raw)
            assert not bad and result["status"] == "ok", result
            assert abs(result["before"]["volume_mm3"] - result["after"]["volume_mm3"] - 1.26) < 0.01
            assert editor._document_key(driver._doc) == key
            print("PASS: rotated Roman I engraving on a selected inclined face", result["after"], flush=True)
        finally:
            driver.close_current()
            if previous is not None:
                previous.Active = True


if __name__ == "__main__":
    with patch.object(server, "dispatch_tool", server._dispatch_tool_impl):
        main()
