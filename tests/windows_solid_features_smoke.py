"""Verify solid-modeling DSL operations and their renders in real KOMPAS."""

import base64
import json
import math
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from kompas_mcp import server
from kompas_mcp.driver import KompasDriver
from kompas_mcp.native_editing import NativeModelEditor


def rpc(name, **kwargs):
    return server.handle_rpc_request({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                      "params": {"name": name, "arguments": kwargs}})["result"]


def build(script):
    reply = rpc("kompas_run_script", script=script)
    assert not reply.get("isError"), reply
    assert "Приёмка: принято" in reply["content"][0]["text"], reply


def add(script, status="ok"):
    reply = rpc("kompas_run_script", script=script)
    response = json.loads(reply["content"][0]["text"])
    assert response["status"] == status, response
    return response


def render(folder, name):
    result = rpc("kompas_render", views=["isometric", {"azimuth": 35, "elevation": 60}], size=840)
    assert not result.get("isError"), result
    images = [base64.b64decode(c["data"], validate=True) for c in result["content"] if c["type"] == "image"]
    assert len(images) == 2 and images[0] != images[1]
    for i, image in enumerate(images, 1):
        (folder / f"{name}-{i}.png").write_bytes(image)
    print(f"PASS render {name}: two different PNG views", flush=True)


TWO_BODIES = """
p = Part("Boolean blocks")
s = p.sketch()
p.rect(s,20,12)
first = p.extrude(s, 5, new_body=True)
t = p.sketch()
p.rect(t,20,12,center=(10,6))
second = p.extrude(t, 5, new_body=True)
"""


def check_boolean(driver, editor, images):
    build(TWO_BODIES + "p.expect(bbox=(30,18,5), volume=2400, bodies=2)")
    view = editor.inspect(include_topology=True)
    targets = sorted((t for t in view["targets"] if t["kind"] == "body"), key=lambda t: t["bbox"]["min"][0])
    assert len(targets) == 2, targets
    key = editor._document_key(driver._doc)
    def script(view, targets, expected):
        return f"""
p = Part.current({view["targets"][0]["target_id"]!r})
p.boolean({targets[0]["target_id"]!r}, [{targets[1]["target_id"]!r}], operation="subtract")
p.expect(bbox=(20,12,5), volume={expected}, bodies=1)
"""
    rejected = add(script(view, targets, 999), "rolled_back")
    assert rejected["measurements"]["bodies"] == 2
    assert abs(rejected["measurements"]["volume_mm3"] - 2400) < .01
    view = editor.inspect(include_topology=True)
    targets = sorted((t for t in view["targets"] if t["kind"] == "body"), key=lambda t: t["bbox"]["min"][0])
    add(script(view, targets, 900))
    assert editor._document_key(driver._doc) == key
    render(images, "boolean-subtract")
    driver.close_current()
    for mode, bbox, volume in (("union", (30,18,5), 2100), ("intersect", (10,6,5), 300)):
        build(TWO_BODIES + f"""
p.boolean(first, [second], operation={mode!r})
p.expect(bbox={bbox}, volume={volume}, bodies=1)
""")
        render(images, f"boolean-{mode}")
        driver.close_current()
    print("PASS: union, intersection, subtraction by body target and verified rollback", flush=True)


def check_to_face(driver, editor, images):
    build("""
p = Part("Associative blind cut")
s = p.sketch()
p.rect(s,30,20)
p.extrude(s, 10)
p.expect(bbox=(30,20,10), volume=6000, bodies=1)
""")
    key = editor._document_key(driver._doc)
    view = editor.inspect(include_topology=True)
    faces = {round(t["vertex_center"][2]):t for t in view["targets"] if t.get("vertex_center")
             and abs(t["vertex_center"][0]) + abs(t["vertex_center"][1]) < 1e-5}
    assert set(faces) == {0,10}, faces
    before = 6000 - 8*math.pi*9
    add(f"""
p = Part.current({view["targets"][0]["target_id"]!r})
s = p.sketch(face_target={faces[10]["target_id"]!r}, origin=(0,0,10))
p.circle(s,6)
p.extrude(s, depth=2, mode="cut", direction="inward", to_face={faces[0]["target_id"]!r})
p.expect(bbox=(30,20,10), volume={before}, bodies=1, tol=0.0001)
""")
    view = editor.inspect()
    base = next(t for t in view["targets"] if t["parameters"].get("IExtrusion.Depth.normal", {}).get("value") == 10)
    # Same termination and offset after the start face moves by 3 mm.
    response = json.loads(rpc("kompas_edit_model", changes=[{"target_id":base["target_id"],
          "parameters":{"IExtrusion.Depth.normal":13}}], expected_bbox=[30,20,13],
          expected_volume=7800-11*math.pi*9, expected_bodies=1)["content"][0]["text"])
    assert response["status"] == "ok", response
    assert abs(response["after"]["volume_mm3"] - (7800-11*math.pi*9)) < .01
    assert editor._document_key(driver._doc) == key
    render(images, "cut-to-face")
    view = editor.inspect(include_topology=True)
    end_face = next(t for t in view["targets"] if t.get("vertex_center")
                    and abs(t["vertex_center"][2]) < 1e-6)
    through = add(f"""
p = Part.current({view["targets"][0]["target_id"]!r})
s = p.sketch(offset=13)
p.circle(s, diameter=4, center=(8,0))
p.extrude(s, mode="cut", direction="reverse", to_face={end_face["target_id"]!r})
p.expect(bbox=(30,20,13), volume={7800-11*math.pi*9-13*math.pi*4}, bodies=1, tol=0.0001)
""")
    assert abs(through["after"]["volume_mm3"] - (7800-11*math.pi*9-13*math.pi*4)) < .01
    render(images, "cut-to-face-zero-clearance")
    driver.close_current()
    print("PASS: cut to face kept its 2 mm clearance after edit", flush=True)


def check_boss_to_face(driver, editor, images):
    build("""
p = Part("Boss to face")
s = p.sketch()
p.rect(s,30,20)
p.extrude(s, 10)
p.expect(bbox=(30,20,10), volume=6000, bodies=1)
""")
    view = editor.inspect(include_topology=True)
    face = next(t for t in view["targets"] if t.get("vertex_center")
                and all(abs(x-y) < 1e-6 for x, y in zip(t["vertex_center"], (0,0,10))))
    response = add(f"""
p = Part.current({view["targets"][0]["target_id"]!r})
s = p.sketch(offset=2)
p.rect(s,10,8,center=(14,0))
p.extrude(s, depth=1, mode="join", to_face={face["target_id"]!r})
p.expect(bbox=(34,20,10), volume=6224, bodies=1, tol=0.0001)
""")
    assert abs(response["after"]["volume_mm3"] - 6224) < .01
    render(images, "boss-to-face")
    driver.close_current()


def check_loft(driver, editor, images):
    build("""
p = Part("Guided swept blade")
sections = []
for x, z in [(0,0),(2,8),(3,18)]:
    s = p.sketch(offset=z)
    p.polygon(s,[(x-5,-2),(x-2,-3),(x+2,-3),(x+5,-2),(x+5,1),(x+2,3),(x-2,3),(x-5,1)])
    sections.append(s)
leading = [(5,1,0),(7,1,8),(8,1,18)]
trailing = [(-5,1,0),(-3,1,8),(-2,1,18)]
g1 = p.spline3d(leading)
g2 = p.spline3d(trailing)
p.loft(sections,guides=[g1,g2],couplings=[leading,trailing],new_body=True)
p.expect(bbox=(13,6,18),bodies=1,tol=0.001)
""")
    key = editor._document_key(driver._doc)
    view = editor.inspect(interfaces=["ILoft"])
    loft = next(t for t in view["targets"] if "ILoft.DirectionalLines" in t["parameters"])
    feature = editor._targets[loft["target_id"]]["raw"]
    from kompas_mcp.driver import CastTo
    from kompas_mcp.editing import _items, _indexed
    native = CastTo(feature, "ILoft")
    assert len(_items(native.DirectionalLines)) == 2 and int(native.CouplingsCount) == 2
    chain = _indexed(native,"Coupling",0)
    assert tuple(chain.GetPoint(1)[-3:]) == (7.0,1.0,8.0)
    render(images, "guided-loft")
    view = editor.inspect(include_geometry=True)
    before = view["measurements"]["volume_mm3"]
    changes = []
    for t in view["targets"]:
        for end in (1, 2):
            px, py = f"ILineSegment.X{end}", f"ILineSegment.Y{end}"
            params = t["parameters"]
            if px in params and abs(params[px]["value"]) < 1e-7 and abs(params[py]["value"] + 3) < 1e-7:
                changes.append({"target_id": t["target_id"], "parameters": {py: -2.5}})
    assert len(changes) == 2, changes
    edit = json.loads(rpc("kompas_edit_model", changes=changes, expected_bbox=[13,6,18],
                          expected_bodies=1)["content"][0]["text"])
    if edit["status"] == "ok":
        assert edit["after"]["volume_mm3"] < before, edit
    else:
        assert edit["status"] == "rolled_back", edit
        assert abs(edit["measurements"]["volume_mm3"] - before) < .001, edit
    render(images, "guided-loft-after-edit")
    assert editor._document_key(driver._doc) == key and driver.measure().bodies == 1
    driver.close_current()
    print("PASS: loft with native 3D guides and two section couplings; subsequent contour edit:",
          edit["status"], flush=True)


def main():
    images = Path(sys.argv[1])
    images.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(ignore_cleanup_errors=True) as temp:
        driver = KompasDriver(temp)
        app = driver.connect()
        previous = app.ActiveDocument
        editor = NativeModelEditor(driver)
        server._driver, server._model_editor = driver, editor
        try:
            check_boolean(driver, editor, images)
            check_to_face(driver, editor, images)
            check_boss_to_face(driver, editor, images)
            check_loft(driver, editor, images)
        finally:
            driver.close_current()
            if previous is not None:
                previous.Active = True


if __name__ == "__main__":
    with patch.object(server, "dispatch_tool", server._dispatch_tool_impl):
        main()
