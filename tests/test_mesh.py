"""Check STL measurements against known contours and noisy input boundaries."""

import math
from pathlib import Path
import struct
import tempfile
import unittest

from kompas_mcp.mesh import measure_stl


def write_stl(path, triangles, *, binary=True):
    if binary:
        with path.open("wb") as stream:
            stream.write(b"solid fixture".ljust(80, b"\0"))
            stream.write(struct.pack("<I", len(triangles)))
            for a, b, c in triangles:
                stream.write(struct.pack("<12fH", 0, 0, 0, *a, *b, *c, 0))
    else:
        with path.open("w", encoding="ascii") as stream:
            stream.write("solid fixture\n")
            for triangle in triangles:
                stream.write("facet normal 0 0 0\nouter loop\n")
                for x, y, z in triangle:
                    stream.write(f"vertex {x} {y} {z}\n")
                stream.write("endloop\nendfacet\n")
            stream.write("endsolid fixture\n")


def counterbore():
    count = 64
    rings = [[(10 + radius*math.cos(i*math.tau/count), -7 + radius*math.sin(i*math.tau/count), z)
              for i in range(count)] for radius, z in ((20, -4), (20, 6), (5, -4), (5, 2), (8, 2), (8, 6))]
    triangles = []
    for first, second in ((0, 1), (1, 5), (5, 4), (4, 3), (3, 2), (2, 0)):
        for i in range(count):
            j = (i + 1) % count
            a, b, c, d = rings[first][i], rings[first][j], rings[second][j], rings[second][i]
            triangles.extend(((a, b, c), (a, c, d)))
    return triangles


class MeshTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file = Path(folder.name) / "fixture.stl"

    def test_binary_file_and_two_circular_sections(self):
        write_stl(self.file, counterbore())
        bounds, count, sections = measure_stl(self.file, [("XY", 0), ("XY", 4)], 1, 1e-5, 100)
        self.assertEqual(bounds.size, (40, 40, 10))
        self.assertEqual(count, 768)
        for section, inner in zip(sections, (10, 16)):
            self.assertEqual(section["coordinate_axes"], ["X", "Y"])
            self.assertEqual(section["contour_count"], 2)
            for contour, diameter in zip(section["contours"], (40, inner)):
                self.assertTrue(contour["closed"])
                self.assertEqual(contour["point_count"], 64)
                circle = contour["circle_candidate"]
                self.assertAlmostEqual(circle["diameter_mm"], diameter, places=5)
                self.assertAlmostEqual(circle["center_mm"][0], 10, places=5)
                self.assertAlmostEqual(circle["center_mm"][1], -7, places=5)
                self.assertLess(circle["fit_max_error_mm"], circle["chord_midpoint_max_error_mm"])

    def test_ascii_units_and_section_coordinates(self):
        write_stl(self.file, [((7, 2, -3), (7, 2, 3), (3, 6, -3))], binary=False)
        bounds, _, sections = measure_stl(self.file, [("YZ", 10), ("XZ", 6)], 2, 1e-5, 100)
        self.assertEqual(bounds.size, (8, 8, 12))
        for section, axes, points in zip(sections, ("YZ", "XZ"), ({(8, -6), (8, 0)}, {(12, -6), (12, 3)})):
            self.assertEqual(section["coordinate_axes"], list(axes))
            contour, = section["contours"]
            self.assertFalse(contour["closed"])
            self.assertEqual(set(contour["points_mm"]), points)
            self.assertIsNone(contour["circle_candidate"])

    def test_reduction_leaves_measurements_based_on_the_full_contour(self):
        write_stl(self.file, counterbore())
        _, _, (section,) = measure_stl(self.file, [("XY", 0)], 1, 1e-5, 16)
        contour = section["contours"][0]
        self.assertTrue(contour["points_truncated"])
        self.assertEqual(len(contour["points_mm"]), 16)
        self.assertEqual(contour["point_count"], 64)
        self.assertAlmostEqual(contour["circle_candidate"]["diameter_mm"], 40, places=5)

    def test_coplanar_and_empty_sections_are_identifiable(self):
        write_stl(self.file, [((0, 0, 1), (1, 0, 1), (0, 1, 1))])
        _, _, (coplanar, empty) = measure_stl(self.file, [("XY", 1), ("XY", 2)], 1, 1e-5, 100)
        self.assertEqual(coplanar["coplanar_triangles"], 1)
        self.assertEqual(empty["contour_count"], 0)
        self.assertEqual(empty["coplanar_triangles"], 0)

    def test_invalid_file_is_rejected(self):
        self.file.write_bytes(b"solid broken\nfacet normal 0 0 1\nvertex 0 0 1\n")
        with self.assertRaises(ValueError):
            measure_stl(self.file, [], 1, 1e-5, 100)


if __name__ == "__main__":
    unittest.main()
