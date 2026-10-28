"""Behavioural tests for checked edits; COM is replaced at the boundary."""
import math
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from pydantic import ValidationError

from kompas_mcp.driver import DriverError, KompasDriver
from kompas_mcp.editing import ModelEditor
from kompas_mcp.schemas import BBox, Measurements


class Extrusion:
    FeatureType = 25
    ModelObjectType = 25
    Name = "Base extrusion"
    Valid = True
    ObjectError = 0
    Excluded = False
    OrderNumber = 1
    Direction = 0
    UpdateStamp = 1

    def __init__(self):
        self.depth = 12.0
        self.reject_above = math.inf
        self.saved = False

    def SubFeatures(self, *args):
        return None

    def GetDepth(self, normal):
        return self.depth if normal else 0.0

    def GetExtrusionType(self, normal):
        return 0

    def GetDraftValue(self, normal):
        return 0.0

    def GetDraftOutward(self, normal):
        return False

    def GetDepthObject(self, normal):
        return None

    def SetSideParameters(self, normal, end, depth, draft, outward, obj):
        self.depth = depth
        self.UpdateStamp += 1
        return True

    def Update(self):
        return self.depth <= self.reject_above


class EditingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cast = patch("kompas_mcp.editing.CastTo", lambda obj, name: obj)
        self.cast.start()
        self.addCleanup(self.cast.stop)
        self.feature = Extrusion()
        self.part = SimpleNamespace(
            SubFeatures=lambda *args: self.feature,  # singleton COM return
            RebuildModel=lambda *args: True,
        )
        self.doc = SimpleNamespace(PathName="fixture.m3d", Name="fixture", DocumentType=4, ReadOnly=False, TopPart=self.part)
        self.app = SimpleNamespace(ActiveDocument=self.doc)
        self.driver = KompasDriver(Path(self.tmp.name))
        self.driver.connect = lambda: self.app
        self.driver.measure = lambda: Measurements(
            bbox=BBox(min=(0, 0, 0), max=(100, 60, self.feature.depth)),
            volume_mm3=6000 * self.feature.depth, bodies=1, broken_operations=(),
        )
        self.editor = ModelEditor(self.driver)

    def select(self):
        return self.editor.inspect()["features"][0]["feature_id"]

    def test_edit_preserves_document_and_existing_feature(self):
        fid = self.select()
        result = self.editor.edit_extrusion(feature_id=fid, depth=18, expected_bbox=(100, 60, 18), expected_volume=108000)
        self.assertEqual(result["status"], "ok")
        self.assertIs(self.driver._doc, self.doc)
        self.assertEqual(self.doc.PathName, "fixture.m3d")
        self.assertEqual(self.feature.depth, 18)
        self.assertFalse(result["saved"])
        with self.assertRaises(DriverError):
            self.editor.edit_extrusion(feature_id=fid, depth=20, expected_bbox=(100, 60, 20))

    def test_expectation_failure_restores_original_geometry(self):
        result = self.editor.edit_extrusion(feature_id=self.select(), depth=18, expected_bbox=(100, 60, 99))
        self.assertEqual(result["status"], "rolled_back")
        self.assertEqual(self.feature.depth, 12)
        self.assertEqual(result["measurements"]["volume_mm3"], 72000)

    def test_update_failure_restores_parameter(self):
        self.feature.reject_above = 15
        result = self.editor.edit_extrusion(feature_id=self.select(), depth=18, expected_bbox=(100, 60, 18))
        self.assertEqual(result["status"], "rolled_back")
        self.assertEqual(self.feature.depth, 12)

    def test_failed_rollback_is_reported_honestly(self):
        self.feature.reject_above = 0
        result = self.editor.edit_extrusion(feature_id=self.select(), depth=18, expected_bbox=(100, 60, 18))
        self.assertEqual(result["status"], "rollback_failed")
        self.assertIn("rollback_error", result)

    def test_external_changes_require_reinspection(self):
        fid = self.select()
        self.feature.depth = 14
        with self.assertRaisesRegex(DriverError, "изменилась"):
            self.editor.edit_extrusion(feature_id=fid, depth=18, expected_bbox=(100, 60, 18))
        self.assertEqual(self.feature.depth, 14)

    def test_new_document_cannot_reuse_same_named_old_handle(self):
        fid = self.select()
        self.driver._doc = SimpleNamespace(**vars(self.doc))
        with self.assertRaisesRegex(DriverError, "документ изменился"):
            self.editor.edit_extrusion(feature_id=fid, depth=18, expected_bbox=(100, 60, 18))

    def test_read_only_and_inactive_sides_rejected(self):
        fid = self.select()
        self.doc.ReadOnly = True
        with self.assertRaisesRegex(DriverError, "для чтения"):
            self.editor.edit_extrusion(feature_id=fid, depth=18, expected_bbox=(100, 60, 18))
        self.doc.ReadOnly = False
        with self.assertRaisesRegex(DriverError, "неподдерживаемая"):
            self.editor.edit_extrusion(feature_id=fid, side="reverse", depth=18, expected_bbox=(100, 60, 18))

    def test_nonfinite_or_nonpositive_input_never_changes_geometry(self):
        fid = self.select()
        for depth in (float("nan"), float("inf"), 0, -1):
            with self.subTest(depth=depth), self.assertRaises(ValidationError):
                self.editor.edit_extrusion(feature_id=fid, depth=depth, expected_bbox=(100, 60, 18))
        with self.assertRaises(ValidationError):
            self.editor.edit_extrusion(feature_id=fid, depth=18, expected_bbox=(100, 60, float("nan")))
        self.assertEqual(self.feature.depth, 12)


if __name__ == "__main__":
    unittest.main()
