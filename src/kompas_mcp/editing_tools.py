"""Dependency-free tool descriptions shared by the server and stdio bridge."""

EDITING_TOOLS_SCHEMA = [
    {
        "name": "kompas_inspect_model",
        "description": (
            "Inspect an existing .m3d part without creating a replacement. "
            "With filename, open that file in Windows; otherwise inspect the active part. "
            "Returns measured geometry, the feature tree, parameters, and temporary feature_id values for editing."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "filename": {
                    "type": "string", "default": "",
                    "description": "Existing .m3d filename in the Windows workspace, or an absolute Windows path. Empty: active part.",
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "kompas_edit_extrusion",
        "description": (
            "Change the depth of an existing fixed-length extrusion or cut, preserving its sketch and other settings. "
            "First call kompas_inspect_model and use its feature_id. Requires expected final XYZ bounding dimensions. "
            "Checks geometry and feature errors; restores the original depth on rejection. "
            "Does not save: after success use kompas_save explicitly. Reinspect after each edit."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "feature_id": {"type": "string", "description": "Temporary feature_id from the latest inspection."},
                "depth": {"type": "number", "exclusiveMinimum": 0, "description": "New depth in mm."},
                "side": {"type": "string", "enum": ["normal", "reverse"], "default": "normal"},
                "expected_bbox": {
                    "type": "array", "minItems": 3, "maxItems": 3,
                    "items": {"type": "number", "exclusiveMinimum": 0},
                    "description": "Expected final X, Y, Z sizes in mm.",
                },
                "expected_volume": {"type": "number", "exclusiveMinimum": 0, "description": "Optional expected volume in cubic mm."},
            },
            "required": ["feature_id", "depth", "expected_bbox"],
            "additionalProperties": False,
        },
    },
]
