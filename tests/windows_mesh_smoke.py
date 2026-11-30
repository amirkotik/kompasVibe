"""Check an imported STL and isolated section export in real KOMPAS-3D."""

import hashlib
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

from windows_solid_features_smoke import render, rpc
from test_mesh import counterbore, write_stl
from kompas_mcp import server
from kompas_mcp.driver import CastTo, KompasDriver


def call(ok=True, **arguments):
    result = rpc("kompas_measure_mesh", **arguments)
    assert bool(result.get("isError")) != ok, result
    return json.loads(result["content"][0]["text"])


def check_sections(result):
    assert result["size_mm"] == [40, 40, 10], result
    assert result["triangle_count"] == 768, result
    assert len(result["sections"]) == 2
    for section, diameter in zip(result["sections"], (10, 16)):
        assert section["contour_count"] == 2
        outer, inner = (c["circle_candidate"] for c in section["contours"])
        for circle, expected in ((outer, 40), (inner, diameter)):
            assert abs(circle["diameter_mm"] - expected) < 1e-4, circle
            assert all(abs(a - b) < 1e-4 for a, b in zip(circle["center_mm"], (10, -7))), circle


def smoke(folder, images):
    driver = KompasDriver(folder)
    server._driver = driver
    stl = Path(folder) / "reference_fixture.stl"
    write_stl(stl, counterbore())
    sections = [{"plane": "XY", "offset": offset} for offset in (0, 4)]
    check_sections(call(filename=stl.name, sections=sections))
    app = driver.connect()
    previous = app.ActiveDocument
    doc = None
    try:
        raw = app.Documents.Open(str(stl), True, False)
        doc = CastTo(raw, "IKompasDocument3D")
        doc.Active = True
        assert call()["size_mm"] == [40, 40, 10]
        assert "filename" in call(False, sections=sections)["error"]
        native = stl.with_suffix(".m3d")
        doc.SaveAs(str(native))
        before = (str(doc.PathName), bool(doc.Changed), hashlib.sha256(native.read_bytes()).digest(), int(app.Documents.Count))
        result = call(sections=sections)
        assert result["source"] == "active_mesh"
        check_sections(result)
        after = (str(app.ActiveDocument.PathName), bool(doc.Changed),
                 hashlib.sha256(native.read_bytes()).digest(), int(app.Documents.Count))
        assert before == after, (before, after)
        render(images, "imported-mesh")
        print("PASS: file and active bounds, two section diameters, active document and source file unchanged", flush=True)
    finally:
        if doc is not None:
            doc.Close(0)
        if previous is not None:
            previous.Active = True


if __name__ == "__main__":
    destination = Path(sys.argv[1])
    destination.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(ignore_cleanup_errors=True) as temp, patch.object(server, "dispatch_tool", server._dispatch_tool_impl):
        smoke(temp, destination)
