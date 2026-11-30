"""Check dimension edits and assembly mates through MCP in real KOMPAS."""

import json
import math
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

from windows_solid_features_smoke import add, build, render, rpc
from kompas_mcp import server
from kompas_mcp.driver import CastTo, KompasDriver
from kompas_mcp.editing import _indexed
from kompas_mcp.native_editing import NativeModelEditor, reference


def inspect(**options):
    result = rpc("kompas_inspect_model", **options)
    assert not result.get("isError"), result
    return json.loads(result["content"][0]["text"])


def edit_variable(name, prop, value, bbox, status="ok"):
    view = inspect()
    variable = next(t for t in view["targets"] if t["kind"] == "variable" and t["name"] == name)
    result = rpc("kompas_edit_model", changes=[{
        "target_id": variable["target_id"],
        "parameters": {f"IVariable7.{prop}": value},
    }], expected_bbox=bbox, expected_bodies=1)
    result = json.loads(result["content"][0]["text"])
    assert result["status"] == status, result
    return result


def check_sketches(driver, images):
    build("""
p = Part("Parametric base plate")
s = p.sketch()
p.rect(s, 80, 40, center=(10, -8), parameters=("plate_width", "plate_height"),
       expressions=(None, "plate_width / 2"))
p.require_defined(s)
p.extrude(s, 5)
p.expect(bbox=(80, 40, 5), volume=16000, bodies=1)
""")
    attempt = edit_variable("plate_width", "Value", 100, [100, 40, 5], "rolled_back")
    assert attempt["measurements"]["bbox"]["min"] == [-30.0, -28.0, 0.0], attempt
    after = edit_variable("plate_width", "Value", 100, [100, 50, 5])["after"]
    assert after["bbox"]["min"] == [-40.0, -33.0, 0.0], after
    assert after["bbox"]["max"] == [60.0, 17.0, 5.0], after
    after = edit_variable("plate_height", "Expression", "plate_width * 0.4", [100, 40, 5])["after"]
    assert math.isclose(after["volume_mm3"], 20000), after
    assert [t["constraints_state"] for t in inspect()["targets"] if "constraints_state" in t] == ["fully_defined"]
    render(images, "dimensioned-plate")
    driver.close_current()

    build("""
p = Part("Parametric circular lid")
s = p.sketch()
p.circle(s, 20, parameter="lid_diameter")
p.require_defined(s)
p.extrude(s, 5)
p.save("mate_lid.m3d")
p.expect(bbox=(20, 20, 5), bodies=1)
""")
    after = edit_variable("lid_diameter", "Value", 24, [24, 24, 5])["after"]
    assert math.isclose(after["volume_mm3"], math.pi * 12**2 * 5), after
    assert [t["constraints_state"] for t in inspect()["targets"] if "constraints_state" in t] == ["fully_defined"]
    driver.close_current()
    print("PASS: rectangle width, formula edit, circle diameter, defined-state verification and rollback", flush=True)


def components(view):
    return [t for t in view["targets"] if t["kind"] == "component"]


def matrix(target):
    return target["parameters"]["placement.matrix"]["value"]


def check_mates(driver, images):
    build("""
p = Part("Mate base")
s = p.sketch()
p.circle(s, 30)
p.extrude(s, 5)
p.save("mate_base.m3d")
p.expect(bbox=(30, 30, 5), bodies=1)

a = Assembly("Datum positioning")
base = a.add(p, fixed=True)
lid = a.add("mate_lid.m3d", x=30, y=12, z=16)
a.expect(bbox=(55, 37, 21), parts=2)
""")
    before = inspect()
    originals = [matrix(t) for t in components(before)]

    def centered(view, bbox):
        base, lid = components(view)
        return f"""
a = Assembly.current({view["targets"][0]["target_id"]!r})
base, lid = {base["target_id"]!r}, {lid["target_id"]!r}
a.mate("concentric", (base, "Z"), (lid, "Z"), alignment="same")
a.mate("distance", (base, "XY"), (lid, "XY"), value=8, alignment="same")
a.expect(bbox={bbox!r}, parts=2, tol=0.0001)
"""
    add(centered(before, (31, 30, 13)), "rolled_back")
    assert int(driver._part.MateConstraints.Count) == 0
    view = inspect()
    assert [matrix(t) for t in components(view)] == originals
    add(centered(view, (30, 30, 13)))
    lid = matrix(components(inspect())[1])
    assert all(math.isclose(a, b, abs_tol=1e-6) for a, b in zip(lid[12:15], (0, 0, 8))), lid
    render(images, "concentric-distance")
    driver.close_current()

    build("""
a = Assembly("Coincident and angled datums")
base = a.add("mate_base.m3d", fixed=True)
lid = a.add("mate_lid.m3d", x=30, y=0, z=16, rx=12)
a.mate("coincident", (base, "XY"), (lid, "XY"), alignment="same")
a.expect(bbox=(55, 30, 5), parts=2)
""")
    lid = matrix(components(inspect())[1])
    assert all(math.isclose(a, b, abs_tol=1e-6) for a, b in zip(lid[8:11], (0, 0, 1))), lid
    assert abs(lid[14]) < 1e-6
    driver.close_current()

    build("""
a = Assembly("Angled datum")
base = a.add("mate_base.m3d", fixed=True)
lid = a.add("mate_lid.m3d", x=30, y=0, z=16, rx=12)
a.mate("angle", (base, "XY"), (lid, "XY"), value=30)
a.expect(parts=2)
""")
    lid = matrix(components(inspect())[1])
    assert math.isclose(lid[10], math.cos(math.radians(30)), abs_tol=1e-6), lid
    render(images, "angled-datum")
    driver.close_current()
    print("PASS: concentric, coincident, distance, angle and restoration of component placement", flush=True)


def check_face_mates_and_replacement(driver, images):
    for name, depth in (("face_base", 5), ("face_lid", 4), ("face_lid_tall", 6)):
        build(f"""
p = Part({name!r})
s = p.sketch()
p.rect(s, 20, 12)
p.extrude(s, {depth})
p.save({name + ".m3d"!r})
p.expect(bbox=(20, 12, {depth}), bodies=1)
""")
        driver.close_current()
    build("""
a = Assembly("Face mate with replaceable component")
a.add("face_base.m3d", fixed=True, external=True)
a.add("face_lid.m3d", z=3, external=True)
a.expect(bbox=(20, 12, 7), parts=2)
""")
    native_checks = CastTo(driver._part, "IMeasurementContainer").Collisions
    baseline = inspect(include_topology=True)
    old_count, old_changed = native_checks.Count, driver._doc.Changed
    view = inspect(include_topology=True, check_collisions=True)
    assert old_count == native_checks.Count and old_changed == driver._doc.Changed, (
        old_count, native_checks.Count, old_changed, driver._doc.Changed)
    assert [matrix(t) for t in components(baseline)] == [matrix(t) for t in components(view)]
    assert len(view["intersections"]) == 1
    intersection, = view["intersections"]
    assert math.isclose(intersection["volume_mm3"], 480)
    assert [c["target_id"] for c in intersection["components"]] == [t["target_id"] for t in components(view)]

    def face(component, z):
        prefix = f'feature/{component["tree_path"]}/topology/6/'
        return next(t for t in view["targets"] if t["key"].startswith(prefix)
                    and t.get("vertex_center") == [0, 0, z])["target_id"]

    base, lid = components(view)
    add(f"""
a = Assembly.current({view["targets"][0]["target_id"]!r})
a.mate("coincident", {face(base, 5)!r}, {face(lid, 0)!r}, alignment="opposite")
a.expect(bbox=(20, 12, 9), parts=2)
""")
    checked = inspect(check_collisions=True)
    assert checked["intersections"] == [], checked["intersections"]
    lid = components(checked)[1]
    old_matrix = matrix(lid)
    mate_ref = reference(_indexed(driver._part.MateConstraints, "MateConstraint3D", 0))

    def replace(expected, status):
        current = components(inspect())[1]
        reply = rpc("kompas_edit_model", changes=[{
            "target_id": current["target_id"],
            "parameters": {"IPart7.FileName": "face_lid_tall.m3d"},
        }], expected_bbox=[20, 12, expected], expected_parts=2)
        result = json.loads(reply["content"][0]["text"])
        assert result["status"] == status, result
        target = components(inspect())[1]
        assert target["reference"] == lid["reference"] and matrix(target) == old_matrix, target
        assert reference(_indexed(driver._part.MateConstraints, "MateConstraint3D", 0)) == mate_ref
        return Path(target["parameters"]["IPart7.FileName"]["value"]).name

    assert replace(10, "rolled_back") == "face_lid.m3d"
    assert replace(11, "ok") == "face_lid_tall.m3d"
    render(images, "face-mate-external-replacement")
    driver.close_current()
    print("PASS: planar face mate, external replacement with rollback and overlap vs touch", flush=True)


def main():
    images = Path(sys.argv[1])
    images.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(ignore_cleanup_errors=True) as temp:
        driver = KompasDriver(temp)
        app = driver.connect()
        previous = app.ActiveDocument
        server._driver, server._model_editor = driver, NativeModelEditor(driver)
        try:
            check_sketches(driver, images)
            check_mates(driver, images)
            check_face_mates_and_replacement(driver, images)
        finally:
            driver.close_current()
            if previous is not None:
                previous.Active = True


if __name__ == "__main__":
    with patch.object(server, "dispatch_tool", server._dispatch_tool_impl):
        main()
