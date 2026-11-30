"""Pydantic schemas for CAD operations, building plans, and physical measurements."""

from __future__ import annotations

import math
from typing import Annotated, Any, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, model_validator

Point2 = tuple[float, float]
Point3 = tuple[FiniteFloat, FiniteFloat, FiniteFloat]
PlaneName = Literal["XY", "XZ", "YZ"]
Mode = Literal["new", "join", "cut", "intersect"]
Direction = Literal["normal", "reverse", "symmetric"]
VariableName = Annotated[str, Field(max_length=64, pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")]


# ── Физические измерения и ожидания ──────────────────────────────────────────

class BBox(BaseModel):
    """Габаритный параллелепипед, миллиметры."""
    model_config = ConfigDict(extra="forbid", frozen=True)

    min: tuple[float, float, float]
    max: tuple[float, float, float]

    @property
    def size(self) -> tuple[float, float, float]:
        return tuple(round(b - a, 6) for a, b in zip(self.min, self.max))  # type: ignore[return-value]

    def __str__(self) -> str:
        x, y, z = self.size
        return f"{x:g}×{y:g}×{z:g} мм"


class Measurements(BaseModel):
    """Физические мерки, полученные с реальной детали в CAD."""
    model_config = ConfigDict(extra="forbid")

    bbox: BBox | None = None
    volume_mm3: float | None = Field(default=None, ge=0)
    area_mm2: float | None = Field(default=None, ge=0)
    mass_g: float | None = Field(default=None, ge=0)
    bodies: int | None = Field(default=None, ge=0)
    parts: int | None = Field(default=None, ge=0, description="Число компонентов в сборке.")
    faces: int | None = Field(default=None, ge=0)
    edges: int | None = Field(default=None, ge=0)
    solid: bool | None = Field(default=None, description="Тело замкнуто и пригодно.")
    inertia: tuple[float, float, float] | None = Field(
        default=None, description="Главные моменты инерции по возрастанию.")
    self_intersecting: bool | None = Field(default=None, description="Есть ли самопересечения.")
    broken_operations: tuple[str, ...] | None = Field(
        default=None, description="Операции, помеченные как вырожденные.")
    source: str = Field(default="", description="Источник измерений.")


class Deviation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    what: str
    expected: Any
    measured: Any
    delta_rel: float | None = None

    def __str__(self) -> str:
        if self.measured is None:
            return f"{self.what}: не измерено, ждали {self.expected}"
        if self.delta_rel is None:
            return f"{self.what}: {self.measured} против {self.expected}"
        return f"{self.what}: {self.measured:g} против {self.expected:g} (расхождение {self.delta_rel * 100:.2f}%)"


class Expectation(BaseModel):
    """Ожидаемые физические характеристики детали для автоматической приёмки."""
    model_config = ConfigDict(extra="forbid")

    size_mm: tuple[float, float, float] | None = None
    internal_mm: tuple[float, ...] | None = None
    volume_mm3: float | None = Field(default=None, gt=0)
    bodies: int | None = Field(default=None, ge=0)
    min_faces: int | None = Field(default=None, ge=0)
    solid: bool | None = None
    inertia: tuple[float, float, float] | None = None
    tol_rel: float = Field(default=0.01, gt=0, le=0.5)
    tol_abs_mm: float = Field(default=0.1, ge=0)

    def is_empty(self) -> bool:
        return not any((
            self.size_mm,
            self.volume_mm3,
            self.inertia,
            self.bodies is not None,
            self.min_faces is not None,
            self.solid is not None,
        ))


class Verdict(BaseModel):
    ok: bool
    checked: int = 0
    deviations: list[Deviation] = Field(default_factory=list)
    note: str = ""

    def summary(self) -> str:
        head = ("принято" if self.ok else "отклонено") + f", сверено позиций: {self.checked}"
        lines = [head]
        if self.note:
            lines.append("  " + self.note)
        lines += ["  " + str(d) for d in self.deviations]
        return "\n".join(lines)


def _within(expected: float, measured: float, tol_rel: float, tol_abs: float) -> tuple[bool, float]:
    diff = abs(measured - expected)
    rel = diff / abs(expected) if expected else math.inf
    return (diff <= tol_abs or rel <= tol_rel), rel


def check_integrity(measurements: Measurements | None, expected_bodies: int | None = None) -> list[Deviation]:
    devs: list[Deviation] = []
    if measurements is None:
        return [Deviation(what="целостность", expected=1, measured=None)]
    is_assembly = measurements.parts is not None and measurements.parts > 0
    if measurements.bodies is not None and measurements.bodies == 0 and not is_assembly:
        devs.append(Deviation(what="тел построено", expected=1, measured=0))
    elif measurements.bodies is not None and measurements.bodies > 1 and expected_bodies is None and not is_assembly:
        devs.append(
            Deviation(
                what=f"деталь распалась на {measurements.bodies} тел",
                expected=1,
                measured=measurements.bodies,
            )
        )
    if measurements.volume_mm3 is not None and measurements.volume_mm3 <= 0:
        devs.append(Deviation(what="объём положителен", expected=1, measured=0))
    if measurements.broken_operations:
        devs.append(
            Deviation(
                what=f"вырожденные операции ({', '.join(measurements.broken_operations[:5])})",
                expected=0,
                measured=len(measurements.broken_operations),
            )
        )
    return devs


def check_expectation(measurements: Measurements, expectation: Expectation | None) -> Verdict:
    integrity_devs = check_integrity(
        measurements, expectation.bodies if expectation is not None else None
    )
    if expectation is None or expectation.is_empty():
        return Verdict(
            ok=not integrity_devs,
            checked=1,
            deviations=integrity_devs,
            note="проверена целостность тела" if not integrity_devs else "нарушена целостность",
        )

    devs: list[Deviation] = list(integrity_devs)
    checked = 0

    if expectation.size_mm is not None:
        if measurements.bbox is None:
            checked += 3
            for axis, want in zip("XYZ", expectation.size_mm):
                devs.append(Deviation(what=f"габарит {axis}", expected=want, measured=None))
        else:
            for axis, want, have in zip("XYZ", expectation.size_mm, measurements.bbox.size):
                checked += 1
                ok, rel = _within(want, have, expectation.tol_rel, expectation.tol_abs_mm)
                if not ok:
                    devs.append(Deviation(what=f"габарит {axis}", expected=want, measured=have, delta_rel=rel))

    if expectation.volume_mm3 is not None:
        checked += 1
        if measurements.volume_mm3 is None:
            devs.append(Deviation(what="объём, мм³", expected=expectation.volume_mm3, measured=None))
        else:
            ok, rel = _within(expectation.volume_mm3, measurements.volume_mm3, expectation.tol_rel, 0.0)
            if not ok:
                devs.append(
                    Deviation(
                        what="объём, мм³",
                        expected=expectation.volume_mm3,
                        measured=measurements.volume_mm3,
                        delta_rel=rel,
                    )
                )

    if expectation.bodies is not None:
        checked += 1
        if measurements.bodies != expectation.bodies:
            devs.append(Deviation(what="тел", expected=expectation.bodies, measured=measurements.bodies))

    return Verdict(ok=not devs, checked=checked, deviations=devs)


# ── Атомарные операции плана ────────────────────────────────────────────────

class _Op(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    id: str = Field(min_length=1, max_length=64, description="Идентификатор операции.")


class DocumentNew(_Op):
    op: Literal["document.new"] = "document.new"
    name: str = Field(default="Деталь", max_length=120)


class DocumentSave(_Op):
    op: Literal["document.save"] = "document.save"
    filename: str = Field(max_length=200)


class DocumentRebuild(_Op):
    op: Literal["document.rebuild"] = "document.rebuild"


class DocumentMaterial(_Op):
    op: Literal["document.material"] = "document.material"
    name: str = Field(min_length=1, max_length=120)
    density: float = Field(default=7.85, gt=0)
    marking: str = Field(default="", max_length=120)


class AssemblyNew(_Op):
    op: Literal["assembly.new"] = "assembly.new"
    name: str = Field(default="Сборка", max_length=120)


class AssemblyAddPart(_Op):
    op: Literal["assembly.add_part"] = "assembly.add_part"
    file: str = Field(min_length=1, max_length=260)
    x: float = 0.0
    y: float = 0.0
    z: float = 0.0
    rx: float = 0.0
    ry: float = 0.0
    rz: float = 0.0
    fixed: bool = False
    external: bool = False


class AssemblyMateDependent(_Op):
    op: Literal["assembly.mate_dependent"] = "assembly.mate_dependent"
    base: str = Field(min_length=1, max_length=200)
    component: str = Field(min_length=1, max_length=200)


class MateDatum(BaseModel):
    model_config = ConfigDict(extra="forbid")

    component: str = Field(min_length=1, max_length=200)
    datum: Literal["XY", "XZ", "YZ", "X", "Y", "Z"]


class AssemblyMate(_Op):
    op: Literal["assembly.mate"] = "assembly.mate"
    kind: Literal["concentric", "coincident", "distance", "angle"]
    first: MateDatum | Annotated[str, Field(min_length=1, max_length=200)]
    second: MateDatum | Annotated[str, Field(min_length=1, max_length=200)]
    value: FiniteFloat | None = None
    alignment: Literal["closest", "same", "opposite"] = "closest"

    @model_validator(mode="after")
    def validate_mate(self):
        if all(isinstance(end, MateDatum) for end in (self.first, self.second)):
            if self.first.component == self.second.component:
                raise ValueError("Для сопряжения нужны разные компоненты")
        for end in (self.first, self.second):
            if self.kind == "concentric":
                if not isinstance(end, MateDatum) or len(end.datum) != 1:
                    raise ValueError("Соосность требует две базовые оси")
            elif isinstance(end, MateDatum) and len(end.datum) != 2:
                raise ValueError("Сопряжение требует базовые плоскости или плоские грани")
        if self.kind == "distance":
            if self.value is None or self.value <= 0:
                raise ValueError("distance требует value > 0 в мм")
        elif self.kind == "angle":
            if self.value is None or not 0 < self.value < 180:
                raise ValueError("angle требует 0 < value < 180 в градусах")
        elif self.value is not None:
            raise ValueError("value применяется для distance и angle")
        return self


class SketchCreate(_Op):
    op: Literal["sketch.create"] = "sketch.create"
    plane: PlaneName = "XY"
    offset: float = 0.0
    on_face_of: str | None = None
    face: Literal["top", "bottom"] = "top"
    face_target: str | None = None
    origin: tuple[float, float, float] | None = None
    angle: float = Field(default=0.0, allow_inf_nan=False)

    @model_validator(mode="after")
    def validate_face_target(self):
        if self.face_target and (self.on_face_of or self.offset or self.plane != "XY"):
            raise ValueError("face_target задаёт опорную грань вместо plane, offset и on_face")
        if not self.face_target and (self.origin is not None or self.angle):
            raise ValueError("origin и angle поддерживаются с face_target")
        if self.origin is not None and not all(math.isfinite(v) for v in self.origin):
            raise ValueError("Координаты origin должны быть конечными")
        return self


class SketchRectangle(_Op):
    op: Literal["sketch.rectangle"] = "sketch.rectangle"
    sketch: str
    width: float = Field(gt=0)
    height: float = Field(gt=0)
    center: Point2 = (0.0, 0.0)
    parameters: tuple[VariableName, VariableName] | None = None
    expressions: tuple[str | None, str | None] = (None, None)

    @model_validator(mode="after")
    def validate_expressions(self):
        if any(expr is not None for expr in self.expressions) and self.parameters is None:
            raise ValueError("expressions требует parameters для ширины и высоты")
        return self


class SketchCircle(_Op):
    op: Literal["sketch.circle"] = "sketch.circle"
    sketch: str
    diameter: float = Field(gt=0)
    center: Point2 = (0.0, 0.0)
    parameter: VariableName | None = None
    expression: str | None = None

    @model_validator(mode="after")
    def validate_expression(self):
        if self.expression is not None and self.parameter is None:
            raise ValueError("expression требует parameter для диаметра")
        return self


class SketchRequireDefined(_Op):
    op: Literal["sketch.require_defined"] = "sketch.require_defined"
    sketch: str


class SketchPolygon(_Op):
    op: Literal["sketch.polygon"] = "sketch.polygon"
    sketch: str
    points: list[Point2] = Field(min_length=3)


class SketchLine(_Op):
    op: Literal["sketch.line"] = "sketch.line"
    sketch: str
    points: list[Point2] = Field(min_length=2)


class SketchRegularPolygon(_Op):
    op: Literal["sketch.regular_polygon"] = "sketch.regular_polygon"
    sketch: str
    sides: int = Field(default=6, ge=3, le=64)
    diameter: float = Field(gt=0)
    inscribed: bool = False
    center: Point2 = (0.0, 0.0)
    angle: float = 0.0


class SketchArc(_Op):
    op: Literal["sketch.arc"] = "sketch.arc"
    sketch: str
    diameter: float = Field(gt=0)
    center: Point2 = (0.0, 0.0)
    start_angle: float = 0.0
    end_angle: float = 180.0


class SketchEllipse(_Op):
    op: Literal["sketch.ellipse"] = "sketch.ellipse"
    sketch: str
    width: float = Field(gt=0)
    height: float = Field(gt=0)
    center: Point2 = (0.0, 0.0)
    angle: float = 0.0


class SketchSlot(_Op):
    op: Literal["sketch.slot"] = "sketch.slot"
    sketch: str
    length: float = Field(gt=0)
    width: float = Field(gt=0)
    center: Point2 = (0.0, 0.0)
    angle: float = 0.0

    @model_validator(mode="after")
    def _validate_dimensions(self):
        if self.length <= self.width:
            raise ValueError(f"Длина паза ({self.length}) должна быть больше ширины ({self.width})")
        return self


class SketchRoundedRect(_Op):
    op: Literal["sketch.rounded_rect"] = "sketch.rounded_rect"
    sketch: str
    width: float = Field(gt=0)
    height: float = Field(gt=0)
    radius: float = Field(gt=0)
    center: Point2 = (0.0, 0.0)

    @model_validator(mode="after")
    def _validate_radius(self):
        limit = min(self.width, self.height) / 2
        if self.radius >= limit:
            raise ValueError(f"Радиус ({self.radius}) превышает предел ({limit})")
        return self


class Extrude(_Op):
    op: Literal["feature.extrude"] = "feature.extrude"
    sketch: str
    depth: FiniteFloat = Field(ge=0)
    depth2: float = Field(default=0.0, ge=0)
    draft: float = Field(default=0.0, ge=-45.0, le=45.0)
    direction: Literal["normal", "reverse", "symmetric", "inward"] = "normal"
    mode: Mode = "new"
    profile: int | Literal["all"] = 0
    to_face: str | None = Field(default=None, min_length=1, max_length=200)
    new_body: bool = False

    @model_validator(mode="after")
    def validate_end_condition(self):
        if self.to_face and (self.direction == "symmetric" or self.depth2):
            raise ValueError("to_face поддерживает одностороннее выдавливание")
        if not self.to_face and self.depth == 0:
            raise ValueError("depth должна быть больше нуля")
        if self.new_body and self.mode != "new":
            raise ValueError("new_body=True применяется с mode='new'")
        return self


class Revolve(_Op):
    op: Literal["feature.revolve"] = "feature.revolve"
    sketch: str
    axis: Literal["X", "Y", "Z"] = "Z"
    angle: float = Field(default=360.0, gt=0, le=360.0)
    mode: Mode = "new"


class Loft(_Op):
    op: Literal["feature.loft"] = "feature.loft"
    sketches: list[str] = Field(min_length=2)
    mode: Mode = "new"
    guides: list[str] = Field(default_factory=list, max_length=20)
    couplings: list[list[Point3]] = Field(default_factory=list, max_length=20)
    new_body: bool = False

    @model_validator(mode="after")
    def validate_guided_loft(self):
        if any(len(points) != len(self.sketches) for points in self.couplings):
            raise ValueError("В каждой цепочке couplings нужна одна 3D-точка на сечение")
        if self.new_body and self.mode != "new":
            raise ValueError("new_body=True применяется с mode='new'")
        if (self.guides or self.couplings or self.new_body) and self.mode not in ("new", "join"):
            raise ValueError("Расширенный loft поддерживает mode='new' или 'join'")
        return self


class Spline3D(_Op):
    op: Literal["curve.spline3d"] = "curve.spline3d"
    points: list[Point3] = Field(min_length=3, max_length=200)


class Boolean(_Op):
    op: Literal["feature.boolean"] = "feature.boolean"
    base: str = Field(min_length=1, max_length=200)
    tools: list[str] = Field(min_length=1, max_length=30)
    operation: Literal["union", "subtract", "intersect"]

    @model_validator(mode="after")
    def validate_body_refs(self):
        if len({self.base, *self.tools}) != len(self.tools) + 1:
            raise ValueError("Укажите разные тела для булевой операции")
        return self


class Sweep(_Op):
    op: Literal["feature.sweep"] = "feature.sweep"
    profile: str
    path: str
    mode: Mode = "new"


class EdgeSelector(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    of: str
    where: Literal["all", "vertical", "horizontal", "top", "bottom"] = "all"


class InspectedEdges(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    target_ids: list[str] = Field(min_length=1, max_length=500)


class Fillet(_Op):
    op: Literal["feature.fillet"] = "feature.fillet"
    edges: EdgeSelector | InspectedEdges
    radius: float = Field(gt=0)


class Chamfer(_Op):
    op: Literal["feature.chamfer"] = "feature.chamfer"
    edges: EdgeSelector
    distance: float = Field(gt=0)
    angle: float = Field(default=45.0, gt=0, lt=90.0)


class Hole(_Op):
    op: Literal["feature.hole"] = "feature.hole"
    diameter: float = Field(gt=0)
    depth: float | None = Field(default=None, gt=0)
    plane: PlaneName = "XY"
    offset: float = 0.0
    on_face_of: str | None = None
    face: Literal["top", "bottom"] = "top"
    center: Point2 = (0.0, 0.0)
    counterbore_diameter: float | None = Field(default=None, gt=0)
    counterbore_depth: float | None = Field(default=None, gt=0)


class CircularPattern(_Op):
    op: Literal["feature.pattern.circular"] = "feature.pattern.circular"
    of: str
    count: int = Field(ge=2)
    axis: Literal["X", "Y", "Z"] = "Z"
    angle: float = Field(default=360.0, gt=0, le=360.0)


class LinearPattern(_Op):
    op: Literal["feature.pattern.linear"] = "feature.pattern.linear"
    of: str
    count: int = Field(ge=2)
    step: float = Field(gt=0)
    axis: Literal["X", "Y", "Z"] = "X"
    count2: int = Field(default=1, ge=1)
    step2: float = 0.0
    axis2: Literal["X", "Y", "Z"] = "Y"


class Mirror(_Op):
    op: Literal["feature.mirror"] = "feature.mirror"
    of: str
    plane: PlaneName = "YZ"
    offset: float = 0.0


class MirrorBody(_Op):
    op: Literal["feature.mirror_body"] = "feature.mirror_body"
    plane: PlaneName = "YZ"
    offset: float = 0.0


class Shell(_Op):
    op: Literal["feature.shell"] = "feature.shell"
    thickness: float = Field(gt=0)
    open_faces: EdgeSelector | None = None


class Rib(_Op):
    op: Literal["feature.rib"] = "feature.rib"
    sketch: str
    thickness: float = Field(gt=0)
    symmetric: bool = True


class Draft(_Op):
    op: Literal["feature.draft"] = "feature.draft"
    faces: EdgeSelector
    angle: float = Field(gt=0, lt=45.0)
    neutral_plane: PlaneName = "XY"


Operation = Annotated[
    Union[
        DocumentNew, DocumentSave, DocumentRebuild, DocumentMaterial,
        AssemblyNew, AssemblyAddPart, AssemblyMateDependent, AssemblyMate,
        SketchCreate, SketchRectangle, SketchCircle, SketchPolygon, SketchRequireDefined,
        SketchLine, SketchRegularPolygon,
        SketchArc, SketchEllipse, SketchSlot, SketchRoundedRect,
        Extrude, Revolve, Loft, Spline3D, Boolean, Sweep, Fillet, Chamfer, Hole,
        CircularPattern, LinearPattern, Mirror, MirrorBody,
        Shell, Rib, Draft,
    ],
    Field(discriminator="op"),
]

_SHAPE_FEATURES = {
    "feature.extrude", "feature.revolve", "feature.loft", "feature.sweep",
    "feature.hole", "feature.fillet", "feature.chamfer", "feature.rib",
    "feature.shell", "feature.draft",
    "feature.pattern.circular", "feature.pattern.linear",
    "feature.mirror", "feature.mirror_body", "feature.boolean",
}


class Plan(BaseModel):
    """Пакет операций построения детали."""
    model_config = ConfigDict(extra="Ignore" if False else "forbid")

    plan_version: str = "1.0"
    title: str = Field(default="", max_length=200)
    edit_target: str = Field(default="", max_length=200, description="Inspection target anchoring an extension of an existing document.")
    ops: list[Operation] = Field(min_length=1)
    expect: Expectation | None = None

    @model_validator(mode="after")
    def _validate_dag(self):
        if self.edit_target and any(op.op in ("document.new", "assembly.new", "document.save", "document.material") for op in self.ops):
            raise ValueError("Existing-document plans cannot create/replace/save a document or change its material")
        seen: set[str] = set()
        kinds: dict[str, str] = {}
        variable_names: set[str] = set()

        for op in self.ops:
            if op.id in seen:
                raise ValueError(f"Повтор идентификатора операции: {op.id}")
            seen.add(op.id)

            def check_ref(field_val: str | None, expected_kinds: set[str]):
                if field_val is not None:
                    if field_val not in kinds:
                        raise ValueError(f"{op.id}: ссылка на {field_val!r} не найдена выше по плану")
                    if kinds[field_val] not in expected_kinds:
                        raise ValueError(f"{op.id}: {field_val!r} имеет неподходящий тип {kinds[field_val]}")

            check_ref(getattr(op, "sketch", None), {"sketch.create"})
            names = ()
            if isinstance(op, SketchRectangle) and op.parameters:
                names = op.parameters
            elif isinstance(op, SketchCircle) and op.parameter:
                names = (op.parameter,)
            for name in names:
                if name.casefold() in variable_names:
                    raise ValueError(f"{op.id}: имя переменной {name!r} уже используется в плане")
                variable_names.add(name.casefold())
            if isinstance(op, AssemblyMateDependent):
                check_ref(op.component, {"assembly.add_part"})
                if not self.edit_target or op.base in kinds:
                    check_ref(op.base, {"assembly.add_part"})
                if op.base == op.component:
                    raise ValueError("Для сопряжения нужны разные компоненты")
            if isinstance(op, AssemblyMate):
                for end in (op.first, op.second):
                    if isinstance(end, str):
                        if not self.edit_target:
                            raise ValueError("Грани для mate требуют Assembly.current и свежего просмотра топологии")
                    elif not self.edit_target or end.component in kinds:
                        check_ref(end.component, {"assembly.add_part"})
            if op.op == "feature.sweep":
                check_ref(getattr(op, "profile", None), {"sketch.create"})
                check_ref(getattr(op, "path", None), {"sketch.create"})
            if op.op == "feature.loft":
                for sk_ref in getattr(op, "sketches", ()):
                    check_ref(sk_ref, {"sketch.create"})
                for guide in op.guides:
                    check_ref(guide, {"curve.spline3d"})
            if isinstance(op, Extrude) and op.to_face and not self.edit_target:
                raise ValueError("to_face требует Part.current и свежего просмотра топологии")
            if isinstance(op, Boolean):
                for body in (op.base, *op.tools):
                    if not self.edit_target or body in kinds:
                        check_ref(body, _SHAPE_FEATURES)
            check_ref(getattr(op, "on_face_of", None), {"feature.extrude"})
            if (edges := getattr(op, "edges", None)) is not None:
                if isinstance(edges, InspectedEdges):
                    if not self.edit_target:
                        raise ValueError("edge_targets требуют Part.current и свежего просмотра топологии")
                else:
                    check_ref(edges.of, _SHAPE_FEATURES)
            if isinstance(op, SketchCreate) and op.face_target and not self.edit_target:
                raise ValueError("face_target требует Part.current и свежего просмотра топологии")
            if (faces := getattr(op, "faces", None)) is not None:
                check_ref(faces.of, _SHAPE_FEATURES)
            if (open_faces := getattr(op, "open_faces", None)) is not None:
                check_ref(open_faces.of, _SHAPE_FEATURES)
            if op.op in ("feature.pattern.circular", "feature.pattern.linear", "feature.mirror"):
                check_ref(getattr(op, "of", None), _SHAPE_FEATURES)

            kinds[op.id] = op.op

        return self

    def verbs(self) -> set[str]:
        return {o.op for o in self.ops}


class Outcome(BaseModel):
    status: str = "ok"                     # ok | failed
    applied: int = 0
    measurements: Measurements | None = None
    verdict: Verdict | None = None
    error: str = ""
    failed_op: str = ""
    duration_ms: int = 0
