"""Tool schema shared by the Windows server and the stdio proxy."""

MESH_TOOL = {
    "name": "kompas_measure_mesh",
    "description": (
        "Measure an imported STL mesh in the active KOMPAS part, or read a specified Windows STL file. "
        "With no arguments returns the active mesh bounds. For sections of the active mesh use a saved "
        "part with a single mesh. For a fresh import pass the original STL filename. "
        "Sections return contours in model coordinates and estimated circle centers and diameters. "
        "XY measures Z offsets, XZ measures Y offsets, YZ measures X offsets. All results are in mm. "
        "Use scale_to_mm only for a file with known source units other than mm."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "filename": {"type": "string", "default": "",
                         "description": "Relative to the Windows KOMPAS workspace or an absolute path to a .stl file."},
            "sections": {
                "type": "array", "maxItems": 12,
                "items": {
                    "type": "object", "required": ["plane", "offset"], "additionalProperties": False,
                    "properties": {
                        "plane": {"type": "string", "enum": ["XY", "XZ", "YZ"]},
                        "offset": {"type": "number", "description": "Signed coordinate along the other axis in mm."},
                    },
                },
            },
            "tolerance_mm": {"type": "number", "default": 0.00001, "minimum": 0.00000001,
                             "maximum": 1, "description": "Tolerance for joining neighboring section segments."},
            "max_points": {"type": "integer", "default": 200, "minimum": 16, "maximum": 1000,
                           "description": "Maximum returned points per contour. Bounds and fits use the full contour."},
            "scale_to_mm": {"type": "number", "default": 1, "exclusiveMinimum": 0, "maximum": 100000,
                            "description": "Input STL coordinate multiplier. Defaults to interpreting file units as mm."},
        },
        "additionalProperties": False,
    },
}
