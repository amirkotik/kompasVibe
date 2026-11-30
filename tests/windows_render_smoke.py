"""Pass a real active part and assembly through the render MCP handler."""

import base64
import hashlib
from pathlib import Path
import struct
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from kompas_mcp import server
from kompas_mcp.driver import CastTo, KompasDriver


def call(views):
    return server.handle_rpc_request({
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": "kompas_render", "arguments": {"views": views, "size": 720}},
    })["result"]


def show(driver, views):
    doc = driver._doc
    manager = CastTo(doc, "IKompasDocument3D1").ViewProjectionManager
    def state():
        return (tuple(manager.Matrix3D), manager.Scale, doc.DrawMode,
                doc.Perspective, doc.HideAllPlanes, doc.ShadedWireframe)
    geometry_before = driver.measure()
    camera_before = state()
    was_changed = bool(doc.Changed)
    result = call(views)
    assert not result["isError"], result
    content = result["content"]
    count = len(views) * 2
    if not was_changed and doc.Changed:
        assert "пометил документ" in content[count]["text"]
    content = content[:count]
    assert len(content) == count
    images = []
    for label, image in zip(content[::2], content[1::2]):
        assert image["type"] == "image" and image["mimeType"] == "image/png"
        data = base64.b64decode(image["data"], validate=True)
        assert data[:8] == b"\x89PNG\r\n\x1a\n"
        dims = struct.unpack_from(">II", data, 16)
        assert min(dims) >= 20 and max(dims) <= 800, dims
        print(label["text"], len(data), flush=True)
        images.append(data)
    assert len({hashlib.sha256(data).digest() for data in images}) == len(views)
    assert state() == camera_before, (state(), camera_before)
    assert driver.measure() == geometry_before
    print("PASS: distinct PNGs, original viewport and geometry intact", flush=True)
    return images


def main():
    with TemporaryDirectory(ignore_cleanup_errors=True) as temp:
        driver = KompasDriver(temp)
        app = driver.connect()
        previous = app.ActiveDocument
        server._driver = driver
        try:
            driver.document_new("part", "Render smoke")
            driver.sketch_create("s")
            driver.sketch_rectangle("r", sketch="s", width=30, height=20)
            driver.feature_extrude("body", sketch="s", depth=5)
            driver.feature_hole("hole", diameter=4, on_face_of="body", center=(9, 4))
            filename = Path(driver.document_save("save", "render_part.m3d"))
            saved = filename.read_bytes()
            show(driver, ["front", "isometric", {"azimuth": 20, "elevation": 65}])
            assert filename.read_bytes() == saved
            assert call([{"azimuth": 999, "elevation": 0}])["isError"]
            driver.close_current()
            driver.assembly_new("asm", "Render assembly smoke")
            driver.assembly_add_part("base", file=str(filename), fixed=True)
            driver.assembly_add_part("offset", file=str(filename), x=35, z=6, rz=12)
            show(driver, ["isometric", "right"])
            assert filename.read_bytes() == saved
        finally:
            driver.close_current()
            if previous is not None:
                previous.Active = True


if __name__ == "__main__":
    with patch.object(server, "dispatch_tool", server._dispatch_tool_impl):
        main()
