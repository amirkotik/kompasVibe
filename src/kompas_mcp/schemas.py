"""Pydantic schemas for CAD operations, building plans, and physical measurements."""

from __future__ import annotations

import math
from typing import Annotated, Any, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, model_validator

Point2 = tuple[float, float]
PlaneName = Literal["XY", "XZ", "YZ"]
Mode = Literal["new", "join", "cut", "intersect"]
Direction = Literal["normal", "reverse", "symmetric"]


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
    what: str
    expected: Any
    measured: Any
    delta_rel: float | None = None


class Verdict(BaseModel):
    ok: bool
    checked: int = 0
    deviations: list[Deviation] = Field(default_factory=list)
    note: str = ""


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


class SketchCreate(_Op):
    op: Literal["sketch.create"] = "sketch.create"
    plane: PlaneName = "XY"
    offset: float = 0.0
    on_face_of: str | None = None
    face: Literal["top", "bottom"] = "top"


class SketchRectangle(_Op):
    op: Literal["sketch.rectangle"] = "sketch.rectangle"
    sketch: str
    width: float = Field(gt=0)
    height: float = Field(gt=0)
    center: Point2 = (0.0, 0.0)


class SketchCircle(_Op):
    op: Literal["sketch.circle"] = "sketch.circle"
    sketch: str
    diameter: float = Field(gt=0)
    center: Point2 = (0.0, 0.0)


class SketchPolygon(_Op):
    op: Literal["sketch.polygon"] = "sketch.polygon"
    sketch: str
    points: list[Point2] = Field(min_length=3)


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
    depth: float = Field(gt=0)
    direction: Direction = "normal"
    mode: Mode = "new"
    profile: int | Literal["all"] = 0


class Revolve(_Op):
    op: Literal["feature.revolve"] = "feature.revolve"
    sketch: str
    axis: Literal["X", "Y", "Z"] = "Z"
    angle: float = Field(default=360.0, gt=0, le=360.0)
    mode: Mode = "new"


class EdgeSelector(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    of: str
    where: Literal["all", "vertical", "horizontal", "top", "bottom"] = "all"


class Fillet(_Op):
    op: Literal["feature.fillet"] = "feature.fillet"
    edges: EdgeSelector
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
        DocumentNew, DocumentSave, DocumentRebuild,
        SketchCreate, SketchRectangle, SketchCircle, SketchPolygon,
        SketchArc, SketchEllipse, SketchSlot, SketchRoundedRect,
        Extrude, Revolve, Fillet, Chamfer, Hole,
        CircularPattern, LinearPattern, Mirror,
        Shell, Rib, Draft,
    ],
    Field(discriminator="op"),
]

_SHAPE_FEATURES = {
    "feature.extrude", "feature.revolve", "feature.hole",
    "feature.fillet", "feature.chamfer", "feature.rib",
    "feature.shell", "feature.draft",
    "feature.pattern.circular", "feature.pattern.linear",
    "feature.mirror",
}


class Plan(BaseModel):
    """Пакет операций построения детали."""
    model_config = ConfigDict(extra="forbid")

    title: str = Field(default="", max_length=200)
    ops: list[Operation] = Field(min_length=1)

    @model_validator(mode="after")
    def _validate_dag(self):
        seen: set[str] = set()
        kinds: dict[str, str] = {}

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
            check_ref(getattr(op, "on_face_of", None), {"feature.extrude"})
            if (edges := getattr(op, "edges", None)) is not None:
                check_ref(edges.of, _SHAPE_FEATURES)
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


@dataclass_outcome := BaseModel
class Outcome(BaseModel):
    status: str = "ok"                     # ok | failed
    applied: int = 0
    measurements: Measurements | None = None
    error: str = ""
    failed_op: str = ""
    duration_ms: int = 0
