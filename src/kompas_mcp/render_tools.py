"""Shared tool descriptor. The macOS stdio proxy needs no CAD dependencies."""

VIEWS = {
    "front": 1, "rear": 2, "top": 3, "bottom": 4, "left": 5, "right": 6,
    "isometric": 7, "dimetric": 8,
}

RENDER_TOOL = {
    "name": "kompas_render",
    "description": (
        "Return shaded PNG images of the active KOMPAS part or assembly. "
        "Request up to six named KOMPAS views or custom camera angles in one call. "
        "For custom views, azimuth=0 looks from +X toward the origin, "
        "azimuth=90 from +Y, and elevation=90 from +Z. Angles are degrees. "
        "Uses the current in-memory model and restores the view after export."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "views": {
                "type": "array", "minItems": 1, "maxItems": 6, "default": ["isometric"],
                "items": {
                    "oneOf": [
                        {"type": "string", "enum": list(VIEWS)},
                        {
                            "type": "object",
                            "properties": {
                                "azimuth": {"type": "number", "minimum": -360, "maximum": 360},
                                "elevation": {"type": "number", "minimum": -90, "maximum": 90},
                            },
                            "required": ["azimuth", "elevation"], "additionalProperties": False,
                        },
                    ],
                },
            },
            "size": {
                "type": "integer", "minimum": 384, "maximum": 1600, "default": 1000,
                "description": "Pixel budget for the model extent. Actual dimensions vary with the projection.",
            },
        },
        "additionalProperties": False,
    },
}
