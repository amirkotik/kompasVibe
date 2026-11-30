"""Dependency-free tool descriptions shared by the server and stdio bridge."""

EDITING_TOOLS_SCHEMA = [
    {
        "name": "kompas_inspect_model",
        "description": (
            "Inspect an existing .m3d part or .a3d assembly without creating a replacement. "
            "With filename, open that file in Windows; otherwise inspect the active part. "
            "Returns measurements, the feature tree, and targets with discovered native editable parameters. "
            "Reports constraints_state on sketches and named dimension variables. Use include_geometry for individual sketch entities. "
            "Set check_collisions to measure volume intersections between top-level assembly components. "
            "For corrections always inspect and edit the current document instead of constructing a new one."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "filename": {
                    "type": "string", "default": "",
                    "description": "Existing .m3d/.a3d filename in the Windows workspace, or an absolute Windows path. Empty: active model.",
                },
                "include_geometry": {"type": "boolean", "default": False, "description": "Include editable sketch geometry (circles, lines, arcs, rectangles, etc.)."},
                "include_topology": {"type": "boolean", "default": False, "description": "Include face/edge targets for operations such as fillets and assembly face mates."},
                "check_collisions": {"type": "boolean", "default": False, "description": "Calculate intersections between top-level assembly components. Returns component pairs and intersecting volume in mm³."},
                "interfaces": {"type": "array", "maxItems": 12, "items": {"type": "string"}, "description": "Optional API7 interface names for additional operation types; unsupported interfaces are ignored."},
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
    {
        "name": "kompas_list_interfaces",
        "description": "Search the installed API7 interface catalog by name (e.g. Fillet, Mate, SheetMetal). Pass selected names to kompas_inspect_model.interfaces to discover editable parameters for additional operation types. Does not modify a model.",
        "inputSchema": {"type":"object", "properties":{"query":{"type":"string","default":"","maxLength":100}}, "additionalProperties":False},
    },
    {
        "name": "kompas_edit_model",
        "description": (
            "Apply a checked batch of native parameter changes to the EXISTING model or assembly. "
            "First inspect it; use target_id and exact parameter keys from targets. "
            "Supports operation parameters, sketch geometry, variables, exclusion, references and assembly component position/rotation. "
            "Replace an external assembly component through the catalogued IPart7.FileName property and a Windows file of the same type. "
            "Change IColorParam7.Color or IColorParam7.UseColor only on an explicit user request with allow_color_change=true. "
            "Rebuilds and verifies the whole result, restores prior values on rejection, never creates a replacement document or saves automatically."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "changes": {
                    "type": "array", "minItems": 1, "maxItems": 200,
                    "items": {"type": "object", "properties": {
                        "target_id": {"type": "string"},
                        "parameters": {"type": "object", "minProperties": 1, "description": "Keys and types must match the inspection catalog. References: {reference:N} or {target_id:ID}. placement.position=[x,y,z] mm; placement.rotation=[rx,ry,rz] degrees."},
                    }, "required": ["target_id", "parameters"], "additionalProperties": False},
                },
                "expected_bbox": {"type": "array", "items": {"type": "number", "exclusiveMinimum": 0}, "minItems": 3, "maxItems": 3},
                "expected_volume": {"type": "number", "exclusiveMinimum": 0},
                "expected_bodies": {"type": "integer", "minimum": 1},
                "expected_parts": {"type": "integer", "minimum": 1},
                "allow_color_change": {"type": "boolean", "default": False},
            },
            "required": ["changes", "expected_bbox"], "additionalProperties": False,
        },
    },
]
