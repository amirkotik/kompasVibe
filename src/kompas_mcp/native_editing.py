"""Discover and edit reversible native API7 properties on the current model."""
from __future__ import annotations

import copy
import hashlib
import json
import math
from contextlib import contextmanager
from dataclasses import dataclass
from itertools import combinations
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .com_support import API7_GUID, api_module
from .driver import CastTo, DriverError, K
from .editing import ModelEditor, _indexed, _items, _optional
from .schemas import AssemblyMate, Boolean, Expectation, Extrude, Fillet, InspectedEdges, SketchCreate, check_expectation
from .sketch_constraints import sketch_constraints_state

# Operation-specific interfaces supplement the common IModelObject/IFeature7.
# Additional interfaces can be requested from the installed type library.
INTERFACES = {
    5: ("ISketch",), 14: ("IPlane3DByOffset",),
    24: ("IExtrusion",), 25: ("IExtrusion",), 26: ("ICutExtrusion",),
    27: ("IRotated",), 28: ("IRotated",), 29: ("IRotated",),
    30: ("ILoft",), 31: ("ILoft",), 32: ("ILoft",),
    33: ("IChamfer",), 34: ("IFillet",),
    35: ("ILinearPattern",), 36: ("ICircularPattern",),
    42: ("IIncline",), 43: ("IShell",), 44: ("IRib", "IThinParameters"),
    45: ("IEvolution",), 46: ("IEvolution",), 47: ("IEvolution",),
    48: ("IMirrorPattern",), 49: ("IMirrorPattern",), 52: ("IHole3D",),
    106: ("IMateConstraint3D", "IMate3DByAngle", "IMate3DByTangent", "IMate3DSymmetry", "IMateInterval", "IMate3DTransmission"),
}
GEOMETRY = ("ICircle", "ILineSegment", "IArc", "IRectangle", "IRegularPolygon", "IEllipse", "IEllipseArc", "INurbs", "IPolyLine2D")
INDEXED = {
    "IExtrusion": ("Depth", "ExtrusionType", "DraftValue", "DraftOutward", "DepthObject"),
    "ICutExtrusion": ("Depth", "ExtrusionType", "DraftValue", "DraftOutward", "DepthObject"),
    "IRotated": ("Angle", "RotatedType", "CutOffByPoint", "AngleObject"),
    "IThinParameters": ("Thickness",),
}
for _kind in (24,25,26,27,28,29,30,31,32,45,46,47):
    INTERFACES[_kind] = (*INTERFACES[_kind], "IThinParameters")
SKIP_PROPERTIES = {"ReadOnly", "DrawingObjectParamType", "NeedRebuild", "PropertyObjectEditable", "DoubleClickEditable"}
REFERENCE_ARRAYS = {"BaseObjects", "InitialObjects", "Edges", "Faces", "DeletedFaces", "Sketchs", "DirectionalLines", "Curves", "CamFaces"}


class PropertyChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target_id: str = Field(min_length=1)
    parameters: dict[str, Any] = Field(min_length=1)


class ModelChanges(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    changes: list[PropertyChange] = Field(min_length=1, max_length=200)
    expected_bbox: tuple[float, float, float]
    expected_volume: float | None = Field(default=None, gt=0)
    expected_bodies: int | None = Field(default=None, ge=1)
    expected_parts: int | None = Field(default=None, ge=1)
    allow_color_change: bool = False

    @field_validator("expected_bbox")
    @classmethod
    def positive_bbox(cls, value):
        if any(x <= 0 for x in value):
            raise ValueError("Габариты должны быть положительными")
        return value


def reference(obj):
    return int(CastTo(obj, "IKompasAPIObject").Reference)


def same_value(a, b):
    if isinstance(a, (int, float)) and not isinstance(a, bool) and isinstance(b, (int, float)) and not isinstance(b, bool):
        return math.isclose(a, b, rel_tol=1e-7, abs_tol=1e-6)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(same_value(x, y) for x, y in zip(a, b))
    return a == b


@dataclass
class Binding:
    get: Callable
    set: Callable


class NativeModelEditor(ModelEditor):
    def __init__(self, driver):
        super().__init__(driver)
        self._targets = {}
        self._references = {}
        self._general_revision = ""
        self._include_geometry = False
        self._include_topology = False
        self._interfaces = []
        self._geometry_objects = {}

    @staticmethod
    def list_interfaces(query=""):
        module = api_module(API7_GUID)
        if not isinstance(query,str) or len(query)>100:
            raise DriverError("Поиск интерфейса должен быть строкой до 100 символов")
        names = sorted(name for name in module.NamesToIIDMap if name.startswith("I") and query.casefold() in name.casefold())
        return {"status":"ok", "interfaces":names[:200], "total":len(names), "truncated":len(names)>200,
                "note":"Передайте выбранное имя в interfaces инструмента kompas_inspect_model; поддерживаемые объектом свойства появятся в targets."}

    def _attach(self, filename):
        # Existing single-part workflow keeps its original behaviour.
        app = self.driver.connect()
        if filename:
            path = Path(filename)
            if not path.is_absolute():
                path = self.driver.workdir / path
            path = path.resolve()
            if path.suffix.lower() not in (".m3d", ".a3d") or not path.is_file():
                raise DriverError(f"Не найдена деталь или сборка: {path}")
            doc = next((app.Documents.Item(i) for i in range(int(app.Documents.Count))
                        if str(app.Documents.Item(i).PathName).casefold() == str(path).casefold()), None)
            if doc is None:
                doc = app.Documents.Open(str(path), self.driver.visible, False)
            if doc is not None:
                doc.Active = True
        else:
            doc = app.ActiveDocument
        if doc is None or int(doc.DocumentType) not in (K["doc_part"], K["doc_assembly"]):
            raise DriverError("Нужен открытый 3D-документ .m3d или .a3d")
        doc = CastTo(doc, "IKompasDocument3D")
        try:
            old_key = self._document_key(self.driver._doc)
        except Exception:
            old_key = None
        if old_key != self._document_key(doc):
            self._clear_builder_handles()
        self.driver._doc, self.driver._part = doc, doc.TopPart
        return doc

    def _serialize(self, value, refs):
        if value is None or isinstance(value, (str, bool, int)):
            return value
        if isinstance(value, float):
            if not math.isfinite(value):
                raise ValueError("Non-finite API value")
            return value
        if isinstance(value, (tuple, list)):
            return [self._serialize(x, refs) for x in value]
        ref = reference(value)
        refs[ref] = value
        return {"reference": ref}

    def _decode(self, value, template):
        if isinstance(value, dict):
            if set(value) == {"target_id"}:
                target = self._targets.get(value["target_id"])
                if target is None:
                    raise DriverError("Неизвестная ссылка target_id")
                return target["raw"]
            if set(value) == {"reference"} and value["reference"] in self._references:
                return self._references[value["reference"]]
            raise DriverError("Используйте reference или target_id из последнего просмотра")
        if isinstance(value, list):
            old = list(template) if isinstance(template, (list, tuple)) else []
            return [self._decode(x, old[i] if i < len(old) else None) for i, x in enumerate(value)]
        if isinstance(template, bool) and not isinstance(value, bool):
            raise DriverError("Ожидается логическое значение")
        if isinstance(template, int) and not isinstance(template, bool) and (not isinstance(value, int) or isinstance(value, bool)):
            raise DriverError("Ожидается целое значение")
        if isinstance(template, float) and (not isinstance(value, (float, int)) or isinstance(value, bool)):
            raise DriverError("Ожидается число")
        if isinstance(template, str) and not isinstance(value, str):
            raise DriverError("Ожидается строка")
        if isinstance(value, (float, int)) and not isinstance(value, bool) and not math.isfinite(value):
            raise DriverError("Число должно быть конечным")
        if value is not None and not isinstance(value, (str, bool, int, float)):
            raise DriverError("Неподдерживаемое значение свойства")
        if isinstance(value, str) and len(value) > 4096:
            raise DriverError("Слишком длинное значение")
        return value

    def _native_bindings(self, raw, interfaces):
        bindings = {}
        for interface in dict.fromkeys(interfaces):
            try:
                typed = CastTo(raw, interface)
            except Exception:
                continue
            for name in getattr(type(typed), "_prop_map_put_", {}):
                if interface == "IColorParam7":
                    if name not in {"Color", "UseColor"} or (name == "UseColor" and _optional(typed, "UseColor", -1) == -1):
                        continue
                if name in SKIP_PROPERTIES or (interface != "IModelObject" and name in ("Name", "Hidden")):
                    continue
                key = f"{interface}.{name}"
                bindings[key] = Binding(lambda o=typed, p=name: _items(getattr(o,p)) if p in REFERENCE_ARRAYS else getattr(o, p),
                                        lambda v, o=typed, p=name: setattr(o, p, v))
            for name in INDEXED.get(interface, ()):
                for normal, side in ((True, "normal"), (False, "reverse")):
                    key = f"{interface}.{name}.{side}"
                    bindings[key] = Binding(lambda o=typed, p=name, n=normal: _indexed(o, p, n),
                                            lambda v, o=typed, p=name, n=normal: getattr(o, "Set" + p)(n, v))
        return bindings

    @staticmethod
    def _matrix(component):
        result = CastTo(component.Placement, "IPlacement3D").GetMatrix3D()
        if isinstance(result, (tuple, list)) and len(result) == 2 and isinstance(result[1], (tuple, list)):
            result = result[1]
        matrix = [float(x) for x in result]
        if len(matrix) != 16 or not all(math.isfinite(x) for x in matrix):
            raise DriverError("Не удалось прочитать матрицу компонента")
        return matrix

    def _set_matrix(self, component, matrix):
        if len(matrix) != 16 or not all(math.isfinite(x) for x in matrix):
            raise DriverError("Нужна матрица из 16 конечных чисел")
        if not same_value(matrix[3::4], [0.0,0.0,0.0,1.0]):
            raise DriverError("Некорректная однородная матрица компонента")
        # Components are positioned by a rigid transform, not scale/shear.
        for i in range(3):
            for j in range(3):
                dot = sum(matrix[i*4+k]*matrix[j*4+k] for k in range(3))
                if not math.isclose(dot, 1.0 if i == j else 0.0, abs_tol=1e-6):
                    raise DriverError("Матрица компонента должна задавать жёсткое перемещение")
        fixed = bool(component.Fixed)
        try:
            component.Fixed = False
            placement = CastTo(component.Placement, "IPlacement3D")
            if not placement.InitByMatrix3D(matrix):
                raise DriverError("КОМПАС отклонил матрицу компонента")
            # Like SaveAs, this API may return False after applying a change.
            # Verify the actual transform, then verify the whole assembly bbox.
            component.UpdatePlacement(True)
            component.Update()
            if not same_value(self._matrix(component), list(matrix)):
                raise DriverError("КОМПАС не применил матрицу компонента")
        finally:
            component.Fixed = fixed

    def _component_placements(self):
        parts = self.driver._part.Parts
        components = (CastTo(_indexed(parts, "Part", i), "IPart7") for i in range(int(parts.Count)))
        return [(component, self._matrix(component)) for component in components]

    def _restore_placements(self, placements):
        for component, matrix in placements:
            if not same_value(self._matrix(component), matrix):
                self._set_matrix(component, matrix)
        if not self.driver._part.RebuildModel(True):
            raise DriverError("Не удалось восстановить пересчёт")
        if any(not same_value(self._matrix(component), matrix) for component, matrix in placements):
            raise DriverError("Не восстановлено исходное положение компонентов")

    def _component_file(self, filename):
        path = Path(filename)
        if not path.is_absolute():
            path = self.driver.workdir / path
        path = path.resolve()
        if path.suffix.lower() not in (".m3d", ".a3d") or not path.is_file():
            raise DriverError("Нужен существующий файл компонента .m3d или .a3d в Windows")
        return path

    def _placement_bindings(self, component):
        def origin():
            return self._matrix(component)[12:15]
        def set_origin(value):
            if len(value) != 3:
                raise DriverError("position требует [x,y,z]")
            matrix = self._matrix(component)
            matrix[12:15] = value
            self._set_matrix(component, matrix)
        def rotation():
            m = self._matrix(component)
            ry = math.asin(max(-1.0, min(1.0, -m[2])))
            rx = math.atan2(m[6], m[10]) if abs(math.cos(ry)) > 1e-8 else 0.0
            rz = math.atan2(m[1], m[0]) if abs(math.cos(ry)) > 1e-8 else math.atan2(-m[4], m[5])
            return [math.degrees(x) for x in (rx, ry, rz)]
        def set_rotation(value):
            if len(value) != 3:
                raise DriverError("rotation требует [rx,ry,rz] в градусах")
            old = self._matrix(component)
            matrix = []
            for vector in ((1,0,0), (0,1,0), (0,0,1)):
                matrix.extend((*self.driver._rot_vec(*vector, *value), 0.0))
            matrix.extend((*old[12:15], 1.0))
            self._set_matrix(component, matrix)
        return {"placement.position": Binding(origin, set_origin),
                "placement.rotation": Binding(rotation, set_rotation),
                "placement.matrix": Binding(lambda: self._matrix(component), lambda v: self._set_matrix(component, v))}

    def _collect(self, rows):
        records, refs = [], {}
        assembly = int(self.driver._doc.DocumentType) == K["doc_assembly"]

        def add(key, raw, kind, name, interfaces, **extra):
            if kind in ("part", "feature", "component"):
                interfaces = (*interfaces, "IColorParam7")
            bindings = self._native_bindings(raw, interfaces)
            if kind == "component":
                bindings.update(self._placement_bindings(raw))
                filename = _optional(raw, "FileName", "")
                if not filename or filename.startswith(">>"):
                    bindings.pop("IPart7.FileName", None)
            parameters, kept = {}, {}
            for prop, binding in bindings.items():
                try:
                    value = self._serialize(binding.get(), refs)
                    parameters[prop] = {"value": value}
                    kept[prop] = binding
                except Exception:
                    continue
            try:
                ref = reference(raw)
                refs[ref] = raw
            except Exception:
                ref = None
            record = {"key": key, "kind": kind, "name": str(name), "reference": ref, "parameters": parameters}
            item = {"record": record, "raw": raw, "bindings": kept, **extra}
            if kind == "geometry":
                rebound = {}
                for prop, old_binding in kept.items():
                    def current(p=prop, target=item):
                        active = self._geometry_objects.get(reference(target["sketch"]))
                        if active is None:
                            raise DriverError("Для геометрии требуется открытый контекст эскиза")
                        geometry = active[target["geometry_index"]]
                        return self._native_bindings(geometry, (p.split(".")[0],))[p]
                    rebound[prop] = Binding(
                        lambda resolve=current: resolve().get(),
                        lambda value, resolve=current: resolve().set(value),
                    )
                item["bindings"] = rebound
            records.append(item)

        def variables(key, raw):
            try:
                values = _items(CastTo(raw, "IFeature7").Variables(False, False))
            except Exception:
                return
            for i, var in enumerate(values):
                typed = CastTo(var, "IVariable7")
                add(f"{key}/variable/{i}", typed, "variable", typed.Name, ("IVariable7",))

        add("root", self.driver._part, "part", self.driver._part.Name, ("IModelObject", "IFeature7"))
        variables("root", self.driver._part)
        if self._include_topology and not assembly:
            for i, body in enumerate(self.driver.result_bodies(self.driver._part)):
                typed = CastTo(body, "IBody7")
                add(f"body/{i}", typed, "body", typed.Name or f"Тело {i + 1}", ())
                record = records[-1]["record"]
                record["object_type"] = K["body"]
                coords = typed.GetGabarit()
                if coords and len(coords) == 7 and coords[0]:
                    record["bbox"] = {"min": list(coords[1:4]), "max": list(coords[4:7])}
        for info, raw in rows:
            key = "feature/" + info["tree_path"]
            add(key, raw, "feature", info["name"], ("IModelObject", "IFeature7", *INTERFACES.get(info["type"], ()), *self._interfaces))
            if info["type"] == K["sketch"]:
                try:
                    state = sketch_constraints_state(CastTo(raw, "ISketch"))
                except Exception:
                    state = "unknown"
                records[-1]["record"]["constraints_state"] = state
            variables(key, raw)
            if info["type"] == K["sketch"] and self._include_geometry:
                sketch = CastTo(raw, "ISketch")
                context = {"record": {"kind": "geometry"}, "sketch": sketch}
                with self._geometry_context([context], read_only=True):
                    for i, geometry in enumerate(self._geometry_objects[reference(sketch)]):
                        add(f"{key}/geometry/{i}", geometry, "geometry", f'{info["name"]}: geometry {i}', GEOMETRY, sketch=sketch, geometry_index=i)
            if self._include_topology:
                for object_type in (K["face"], K["edge"]):
                    try:
                        objects = _items(_indexed(CastTo(raw, "IFeature7"), "ModelObjects", object_type))
                    except Exception:
                        continue
                    for i, obj in enumerate(objects):
                        add(f"{key}/topology/{object_type}/{i}", obj, "topology", f'{info["name"]}: {"face" if object_type == K["face"] else "edge"} {i}', ())
                        records[-1]["record"]["object_type"] = object_type
                        if object_type == K["edge"]:
                            points = self.driver._edge_endpoints(obj)
                            records[-1]["record"]["endpoints"] = points
                        else:
                            face = CastTo(obj, "IFace")
                            record = records[-1]["record"]
                            record["planar"] = bool(face.IsPlanar)
                            if face.IsPlanar:
                                points = {tuple(round(v, 7) for v in pt)
                                          for edge in _items(face.LimitingEdges)
                                          for pt in self.driver._edge_endpoints(edge) or ()}
                                if points:
                                    record["vertex_center"] = tuple(sum(coords) / len(points)
                                                                    for coords in zip(*sorted(points)))
        if assembly:
            component_paths = {reference(raw): info["tree_path"] for info, raw in rows if info["type"] == 104}
            parts = self.driver._part.Parts
            for i in range(int(parts.Count)):
                component = CastTo(_indexed(parts, "Part", i), "IPart7")
                add(f"component/{i}", component, "component", component.Name, ("IModelObject", "IFeature7", "IPart7"))
                records[-1]["record"]["tree_path"] = component_paths.get(reference(component))
                records[-1]["record"]["position_defined"] = bool(
                    component.Fixed or CastTo(component, "IFeature7").State & 0x200
                )
        if len(records) > 3000:
            raise DriverError("Слишком много объектов: используйте просмотр без геометрии")
        return records, refs

    def _signature(self, rows, records):
        # A sketch editor creates temporary 2D dispatch references on every open.
        # Compare their coordinates/properties and parent path, not those handles.
        targets = []
        for item in records:
            record = dict(item["record"])
            if record["kind"] in ("geometry", "topology"):
                record.pop("reference", None)
            targets.append(record)
        data = {"tree": self._fingerprint(rows), "targets": targets}
        return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()

    def _collisions(self, targets):
        components = [(target, self._targets[target["target_id"]]["raw"])
                      for target in targets if target["kind"] == "component"]
        if len(components) < 2:
            return []
        collection = CastTo(self.driver._part, "IMeasurementContainer").Collisions
        original_count = int(collection.Count)
        calculation = collection.Add()
        intersections = []
        try:
            collision = CastTo(calculation, "ICollision")
            collision.Regime = 1  # two groups
            collision.CheckTangent = False
            collision.CheckGaps = False
            collision.CheckThreads = False
            for (first, a), (second, b) in combinations(components, 2):
                collision.Objects1 = (a,)
                collision.Objects2 = (b,)
                result = CastTo(collision.CalculateCollisions(), "ICalculateCollisionsResult")
                volumes = [float(_indexed(result, "CollisionValue", i))
                           for i in range(int(result.CollisionsCount))
                           if int(_indexed(result, "CollisionType", i)) == 0]
                if volumes:
                    if not all(math.isfinite(volume) and volume > 0 for volume in volumes):
                        raise DriverError("КОМПАС вернул некорректный объём пересечения")
                    intersections.append({
                        "components": [{key: target[key] for key in ("target_id", "name")}
                                       for target in (first, second)],
                        "volume_mm3": sum(volumes),
                    })
        finally:
            CastTo(calculation, "IFeature7").Delete()
            if int(collection.Count) != original_count:
                raise DriverError("Не удалось убрать временный расчёт коллизий из сборки")
        return intersections

    def inspect(self, filename="", include_geometry=False, include_topology=False, interfaces=None, check_collisions=False):
        interfaces = interfaces or []
        if len(interfaces) > 12 or any(not x.startswith("I") or not x.isidentifier() for x in interfaces):
            raise DriverError("Нужны имена интерфейсов API7 (не более 12)")
        self._include_geometry = bool(include_geometry)
        self._include_topology = bool(include_topology)
        self._interfaces = interfaces
        self._targets.clear()
        result = super().inspect(filename)
        if check_collisions and int(self.driver._doc.DocumentType) != K["doc_assembly"]:
            raise DriverError("Проверка пересечений требует открытой сборки .a3d")
        records, self._references = self._collect(self._scan())
        self._general_revision = self._signature(self._scan(), records)
        token = next(iter(self._handles), "snapshot").split(":")[0]
        targets = []
        for i, item in enumerate(records):
            tid = f"{token}:target:{i}"
            self._targets[tid] = item
            targets.append({"target_id": tid, **copy.deepcopy(item["record"])})
        result["targets"] = targets
        if check_collisions:
            result["intersections"] = self._collisions(targets)
        result["note"] = "Правьте текущий документ через kompas_edit_model. Параметры — по targets; ссылки — {reference: N} или {target_id: ID}. Если нужного интерфейса нет, найдите его через kompas_list_interfaces и повторите просмотр с interfaces. Для добавлений используйте Part.current(target_id)/Assembly.current(target_id) в kompas_run_script. После изменения повторите просмотр; не создавайте заменяющий документ."
        return result

    def _guard(self):
        if not self._targets:
            raise DriverError("Сначала вызовите kompas_inspect_model")
        active = self.driver.connect().ActiveDocument
        if active is None or self.driver._doc is not self._bound_doc or self._document_key(active) != self._document:
            raise DriverError("Документ изменился: повторите просмотр")
        if self.driver._doc.ReadOnly:
            raise DriverError("Документ доступен только для чтения")
        rows = self._scan()
        records, _ = self._collect(rows)
        if self._signature(self._scan(), records) != self._general_revision:
            self._targets.clear()
            raise DriverError("Модель изменилась после просмотра: повторите kompas_inspect_model")

    @contextmanager
    def _geometry_context(self, targets, read_only=False):
        sketches = {}
        try:
            for target in targets:
                if target["record"]["kind"] != "geometry":
                    continue
                sketch = target["sketch"]
                ref = reference(sketch)
                if ref not in sketches:
                    document = sketch.BeginEditEx(True) if read_only else sketch.BeginEdit()
                    sketches[ref] = sketch
                    view = document.ViewsAndLayersManager.Views.View(0)
                    self._geometry_objects[ref] = _items(_indexed(CastTo(view, "IDrawingContainer"), "Objects", 0))
            yield
        finally:
            for sketch in reversed(list(sketches.values())):
                self._geometry_objects.pop(reference(sketch), None)
                if not sketch.EndEdit():
                    raise DriverError("Не удалось завершить редактирование эскиза")

    def _update_targets(self, targets):
        seen = set()
        for target in targets:
            if target["record"]["kind"] == "variable":
                continue
            raw = target["raw"]
            if target["record"]["kind"] == "geometry":
                raw = self._geometry_objects[reference(target["sketch"])][target["geometry_index"]]
            key = id(raw)
            if key not in seen:
                seen.add(key)
                updated = self.driver._update(raw)
                # Component Update may return False after a successful placement;
                # require actual property readback and full assembly acceptance.
                if not updated and target["record"]["kind"] != "component":
                    raise DriverError("КОМПАС отклонил обновление объекта " + target["record"]["name"])

    @staticmethod
    def _target_groups(targets):
        groups = {}
        for target in targets:
            key = reference(target["sketch"]) if target["record"]["kind"] == "geometry" else None
            groups.setdefault(key, []).append(target)
        return list(groups.values())

    def _write_batch(self, values, targets, restore=False):
        # KOMPAS permits one active sketch editor. Finish each sketch before
        # opening another, while the whole model remains one checked transaction.
        for group in self._target_groups(targets):
            owned = {id(binding) for target in group for binding in target["bindings"].values()}
            with self._geometry_context(group):
                for binding, value, serialized, _ in values:
                    if id(binding) in owned and (not restore or not same_value(self._serialize(binding.get(), dict(self._references)), serialized)):
                        binding.set(value)
                self._update_targets(group)

    def _verify_batch(self, values, targets):
        for group in self._target_groups(targets):
            owned = {id(binding) for target in group for binding in target["bindings"].values()}
            with self._geometry_context(group, read_only=True):
                for binding, _, expected, prop in values:
                    if id(binding) in owned and not same_value(self._serialize(binding.get(), dict(self._references)), expected):
                        raise DriverError("Фактическое значение не совпало: " + prop)

    def _check_result(self, edit, before, *, expectation=None):
        if not self.driver._part.RebuildModel(True):
            raise DriverError("КОМПАС отклонил пересчёт")
        self._clear_builder_handles()
        after = self.driver.measure()
        self._check_tree()
        if after.bbox is None or not after.volume_mm3 or not math.isfinite(after.volume_mm3):
            raise DriverError("Результат не содержит измеримого объёма")
        bodies = edit.expected_bodies if edit.expected_bodies is not None else before.bodies
        parts = edit.expected_parts if edit.expected_parts is not None else before.parts
        verdict = check_expectation(after, expectation or Expectation(size_mm=edit.expected_bbox, volume_mm3=edit.expected_volume, bodies=bodies))
        if not verdict.ok or (parts is not None and after.parts != parts):
            raise DriverError(verdict.summary() + f"; компонентов: {after.parts}, ожидалось: {parts}")
        return after, verdict

    def _plan_topology(self, plan):
        resolved = {}
        op_ids = {op.id for op in plan.ops}
        component_paths = {target["record"]["tree_path"] for target in self._targets.values()
                           if target["record"]["kind"] == "component"}
        for op in plan.ops:
            if isinstance(op, AssemblyMate):
                owners = []
                for end in (op.first, op.second):
                    if not isinstance(end, str):
                        target = self._targets.get(end.component)
                        owners.append(target["record"].get("tree_path") if target else None)
                        continue
                    target = self._targets.get(end)
                    record = target["record"] if target else {}
                    owner = record.get("key", "").split("/")
                    # Use final faces from the component instance itself.
                    if (record.get("planar") is not True or len(owner) != 5
                            or owner[0] != "feature" or owner[1] not in component_paths):
                        raise DriverError("Выберите плоскую грань из итоговой геометрии компонента через include_topology=true")
                    owners.append(owner[1])
                    resolved[end] = target["raw"]
                if owners[0] and owners[0] == owners[1]:
                    raise DriverError("Для сопряжения нужны опоры от разных компонентов")
                continue
            if isinstance(op, Fillet) and isinstance(op.edges, InspectedEdges):
                ids, kind = op.edges.target_ids, K["edge"]
            elif isinstance(op, SketchCreate) and op.face_target:
                ids, kind = [op.face_target], K["face"]
            elif isinstance(op, Extrude) and op.to_face:
                ids, kind = [op.to_face], K["face"]
            elif isinstance(op, Boolean):
                ids = [key for key in (op.base, *op.tools) if key not in op_ids]
                kind = K["body"]
            else:
                continue
            if len(set(ids)) != len(ids):
                raise DriverError("Уберите повторяющиеся идентификаторы рёбер")
            for ident in ids:
                target = self._targets.get(ident)
                if target is None or target["record"].get("object_type") != kind:
                    raise DriverError("Возьмите актуальные цели из kompas_inspect_model(include_topology=true)")
                resolved[ident] = target["raw"]
        return resolved

    def _check_tree(self):
        rows = self._scan()
        excluded = [info["tree_path"] for info, _ in rows if info["excluded"]]
        active = [info for info, _ in rows if not any(info["tree_path"] == path or info["tree_path"].startswith(path + ".") for path in excluded)]
        # An empty mates group is reported Valid=False, although no mate failed.
        bad = [info["name"] for info in active
               if (info["valid"] is not True and info["type"] not in (143,612))
               or info["error"] not in (None, 0)]
        if bad:
            raise DriverError("Ошибки дерева: " + ", ".join(bad[:8]))

    @staticmethod
    def _added_roots(added):
        # A new component exposes its source part's entire feature tree.
        # Remove the component instance, never features inside that instance.
        paths = {info["tree_path"] for info, _ in added}
        return [(info, raw) for info, raw in added
                if not any(".".join(info["tree_path"].split(".")[:i]) in paths
                           for i in range(1, len(info["tree_path"].split("."))))]

    def extend_plan(self, plan):
        """Append DSL operations to the inspected document, deleting only new
        features if construction or acceptance fails. Never SaveAs a checkpoint.
        """
        from .executor import _OP_METHODS, _get_kwargs

        self._guard()
        if plan.edit_target not in self._targets and plan.edit_target not in self._handles:
            raise DriverError("Устаревшая цель Part.current/Assembly.current")
        if plan.expect is None or plan.expect.size_mm is None:
            raise DriverError("Для current() обязательна expect(bbox=..., bodies=.../parts=...)")
        if plan.expect.bodies is None:
            raise DriverError("Укажите ожидаемое число тел или компонентов")
        if len(plan.ops) < 2 or any(not op.op.startswith(("sketch.", "curve.", "feature.", "assembly.add_part", "assembly.mate", "document.rebuild")) for op in plan.ops):
            raise DriverError("current() допускает только добавление геометрии/компонентов и пересчёт")
        before = self.driver.measure()
        original_refs = {reference(raw) for _, raw in self._scan()}
        assembly = int(self.driver._doc.DocumentType) == K["doc_assembly"]
        expected = SimpleNamespace(expected_bbox=plan.expect.size_mm, expected_volume=plan.expect.volume_mm3,
                                   expected_bodies=plan.expect.bodies,
                                   expected_parts=plan.expect.bodies if assembly else None)
        self._clear_builder_handles()
        topology = self._plan_topology(plan)
        operation_ids = {op.id for op in plan.ops}
        placements = []
        if assembly and any(op.op in ("assembly.mate", "assembly.mate_dependent") for op in plan.ops):
            placements = self._component_placements()
        for op in plan.ops:
            if op.op == "assembly.mate":
                component_ids = tuple(end.component for end in (op.first, op.second) if not isinstance(end, str))
            elif op.op == "assembly.mate_dependent":
                component_ids = (op.base,)
            else:
                continue
            for component_id in component_ids:
                if component_id in operation_ids:
                    continue
                target = self._targets.get(component_id)
                if target is None or target["record"]["kind"] != "component":
                    raise DriverError("Для существующего компонента нужен свежий target_id из просмотра сборки")
                self.driver._components[component_id] = target["raw"]
        applied = 0
        self.driver._inspection_topology = topology
        try:
            for op in plan.ops:
                method = _OP_METHODS.get(op.op)
                if method is None:
                    raise DriverError("Операция не поддерживается: " + op.op)
                getattr(self.driver, method)(op.id, **_get_kwargs(op))
                applied += 1
            after, verdict = self._check_result(expected, before, expectation=plan.expect)
        except Exception as exc:
            try:
                for _ in range(4000):
                    added = [(info, raw) for info, raw in self._scan() if reference(raw) not in original_refs]
                    if not added:
                        break
                    _, latest = self._added_roots(added)[-1]
                    latest_ref = reference(latest)
                    CastTo(latest, "IFeature7").Delete()
                    if latest_ref in {reference(raw) for _, raw in self._scan()}:
                        raise DriverError("Не удалось удалить добавленный элемент при откате")
                else:
                    raise DriverError("Слишком много добавленных элементов при откате")
                self._restore_placements(placements)
                self._clear_builder_handles()
                restored = self.driver.measure()
                if before.bbox and before.volume_mm3:
                    verdict = check_expectation(restored, Expectation(size_mm=before.bbox.size, volume_mm3=before.volume_mm3,
                                                                    bodies=before.bodies, tol_rel=1e-6, tol_abs_mm=1e-5))
                    if not verdict.ok or before.parts != restored.parts:
                        raise DriverError("Не восстановлена исходная геометрия")
            except Exception as rollback_error:
                return {"status": "rollback_failed", "error": str(exc), "rollback_error": str(rollback_error), "saved": False}
            return {"status": "rolled_back", "error": str(exc), "measurements": restored.model_dump(mode="json"), "saved": False}
        finally:
            self.driver._components.clear()
            self.driver._inspection_topology.clear()
            self.driver._face_cut_directions.clear()
            self._targets.clear()
            self._handles.clear()
        return {"status": "ok", "added_operations": applied - 1, "before": before.model_dump(mode="json"),
                "after": after.model_dump(mode="json"), "verification": verdict.summary(), "saved": False}

    def edit_model(self, **arguments):
        edit = ModelChanges.model_validate(arguments)
        self._guard()
        before = self.driver.measure()
        requested, touched, snapshots = [], [], []
        used = set()
        for change in edit.changes:
            target = self._targets.get(change.target_id)
            if target is None:
                raise DriverError("Устаревший target_id: повторите просмотр")
            if target not in touched:
                touched.append(target)
            for prop in change.parameters:
                if prop.rsplit(".", 1)[-1] in {"Color", "UseColor"} and not edit.allow_color_change:
                    raise DriverError("Для смены цвета укажите allow_color_change=true по явной просьбе пользователя")
                if (change.target_id, prop) in used:
                    raise DriverError("Повторная правка одного параметра в пакете")
                used.add((change.target_id, prop))
                binding = target["bindings"].get(prop)
                if binding is None:
                    raise DriverError(f"Параметр {prop!r} отсутствует в каталоге доступных свойств")
        # Preserve all readable writable properties, including variable expressions
        # changed indirectly by setting a numeric value.
        for group in self._target_groups(touched):
            with self._geometry_context(group, read_only=True):
                for target in group:
                    for prop, binding in target["bindings"].items():
                        old = binding.get()
                        snapshots.append((binding, old, self._serialize(old, dict(self._references)), prop))
        originals = {id(binding): old for binding, old, _, _ in snapshots}
        replacing = False
        for change in edit.changes:
            target = self._targets[change.target_id]
            for prop, value in change.parameters.items():
                binding = target["bindings"][prop]
                decoded = self._decode(value, originals[id(binding)])
                if prop == "IPart7.FileName":
                    if target["record"]["kind"] != "component":
                        raise DriverError("Для замены выберите внешний компонент сборки")
                    source = self._component_file(originals[id(binding)])
                    replacement = self._component_file(decoded)
                    if source.suffix.lower() != replacement.suffix.lower():
                        raise DriverError("Исходный и новый файлы компонента должны иметь один тип")
                    decoded = str(replacement)
                    replacing = True
                if prop.endswith((".Radius", ".Radius1", ".Width", ".Height", ".SemiAxisA", ".SemiAxisB", ".Diameter")) and isinstance(decoded, (float,int)) and decoded <= 0:
                    raise DriverError("Размер должен быть положительным: " + prop)
                requested.append((binding, decoded, self._serialize(decoded, dict(self._references)), prop))
        placements = []
        if replacing:
            self._check_tree()
            placements = self._component_placements()
        try:
            self._write_batch(requested, touched)
            after, verdict = self._check_result(edit, before)
            self._verify_batch(requested, touched)
        except Exception as exc:
            try:
                # Expressions last, so restoring Value cannot destroy a formula.
                restore = sorted(snapshots, key=lambda item: item[3].endswith(".Expression"))
                self._write_batch(restore, touched, restore=True)
                self._restore_placements(placements)
                if replacing:
                    self._check_tree()
                self._clear_builder_handles()
                restored = self.driver.measure()
                self._verify_batch(snapshots, touched)
                if before.bbox and before.volume_mm3:
                    verify = check_expectation(restored, Expectation(size_mm=before.bbox.size, volume_mm3=before.volume_mm3, bodies=before.bodies, tol_rel=1e-6, tol_abs_mm=1e-5))
                    if not verify.ok or restored.parts != before.parts:
                        raise DriverError("Не восстановлена исходная геометрия: " + verify.summary())
            except Exception as rollback_error:
                return {"status": "rollback_failed", "error": str(exc), "rollback_error": str(rollback_error), "saved": False}
            return {"status": "rolled_back", "error": str(exc), "measurements": restored.model_dump(mode="json"), "saved": False}
        finally:
            self._targets.clear()
            self._handles.clear()
        return {"status": "ok", "changed_parameters": len(requested), "before": before.model_dump(mode="json"), "after": after.model_dump(mode="json"), "verification": verdict.summary(), "saved": False}
