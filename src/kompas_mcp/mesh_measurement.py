"""Measure the active polygonal KOMPAS part or an explicitly chosen STL."""

from contextlib import contextmanager
import math
from pathlib import Path
import shutil
from tempfile import gettempdir
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from .driver import CastTo, DriverError, K
from .editing import _indexed, _items
from .mesh import measure_stl


class SectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    plane: Literal["XY", "XZ", "YZ"]
    offset: float = Field(strict=True, allow_inf_nan=False)


class MeshRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    filename: str = ""
    sections: list[SectionRequest] = Field(default_factory=list, max_length=12)
    tolerance_mm: float = Field(default=1e-5, ge=1e-8, le=1, strict=True)
    max_points: int = Field(default=200, ge=16, le=1000, strict=True)
    scale_to_mm: float = Field(default=1, gt=0, le=100000, strict=True)


def _single_mesh(driver, part):
    container = CastTo(part, "IModelContainer")
    meshes = _items(_indexed(container, "Objects", K["mesh_3d"]))
    if len(meshes) != 1 or driver.result_bodies(part):
        raise DriverError("Откройте деталь с одной полигональной сеткой или укажите filename исходного STL")
    return CastTo(meshes[0], "IMeshObject3D")


@contextmanager
def _export_copy(driver, app, path):
    # KOMPAS may keep the export directory as its working directory on Windows.
    folder = Path(gettempdir()) / "kompas-mesh"
    folder.mkdir(exist_ok=True)
    stem = uuid4().hex
    copy, output = folder / f"{stem}.m3d", folder / f"{stem}.stl"
    try:
        shutil.copyfile(path, copy)
        raw = app.Documents.Open(str(copy), False, True)
        if raw is None:
            raise DriverError("КОМПАС не открыл временную копию сетки")
        try:
            part = CastTo(raw, "IKompasDocument3D").TopPart
            mesh = _single_mesh(driver, part)
            settings = CastTo(CastTo(raw, "IKompasDocument1").GetInterface(10131), "IAdditionConvertParameters")
            settings.Format = 6  # ksConverterToSTL
            settings.LengthUnits = 1  # ksLUnMM
            settings.ExportObjects = (mesh,)
            settings.SaveResultDocument = False
            converted = CastTo(raw, "IKompasDocument3D1").ConvertToAdditionFormat(str(output), settings)
            if not converted or not output.is_file():
                raise DriverError("КОМПАС не экспортировал сетку из временной копии. Укажите filename исходного STL")
        finally:
            raw.Close(0)
        yield output
    finally:
        output.unlink(missing_ok=True)
        copy.unlink(missing_ok=True)


def _measure_file(path, request):
    sections = [(item.plane, item.offset) for item in request.sections]
    bounds, triangles, results = measure_stl(path, sections, request.scale_to_mm, request.tolerance_mm, request.max_points)
    return {"bounds_mm": bounds.model_dump(mode="json"), "size_mm": bounds.size,
            "triangle_count": triangles, "sections": results}


def measure_mesh(driver, **arguments):
    request = MeshRequest.model_validate(arguments)
    if request.filename:
        path = Path(request.filename)
        path = (driver.workdir / path).resolve() if not path.is_absolute() else path.resolve()
        if path.suffix.lower() != ".stl" or not path.is_file():
            raise DriverError("Укажите существующий файл .stl в Windows")
        result = _measure_file(path, request)
        return {"status": "ok", "source": "stl_file", "filename": str(path),
                "scale_to_mm": request.scale_to_mm, **result}
    if request.scale_to_mm != 1:
        raise DriverError("scale_to_mm применяется к исходному файлу STL. Координаты КОМПАС уже в мм")

    app = driver.connect()
    active = app.ActiveDocument
    if active is None or int(active.DocumentType) != K["doc_part"]:
        raise DriverError("Откройте импортированный STL в КОМПАС или передайте filename исходного файла")
    doc = CastTo(active, "IKompasDocument3D")
    part = doc.TopPart
    _single_mesh(driver, part)
    bounds = driver._bbox(part=part)
    if bounds is None:
        raise DriverError("КОМПАС не вернул габариты активной сетки")
    result = {"status": "ok", "source": "active_mesh", "document": str(doc.Name),
              "bounds_mm": bounds.model_dump(mode="json"), "size_mm": bounds.size}
    if not request.sections:
        return result

    path = Path(str(doc.PathName))
    if doc.Changed or path.suffix.lower() != ".m3d" or not path.is_file():
        raise DriverError("Для сечений сохраните текущую сетку как .m3d или явно передайте filename исходного STL")
    with _export_copy(driver, app, path) as export:
        details = _measure_file(export, request)
    exported = details["bounds_mm"]
    if doc.Changed or not all(math.isclose(a, b, abs_tol=0.0002, rel_tol=1e-7)
                             for endpoint in ("min", "max")
                             for a, b in zip(getattr(bounds, endpoint), exported[endpoint])):
        raise DriverError("Сетка в открытой детали и сохранённая копия различаются. Сохраните модель и повторите обмер")
    return {**result, "triangle_count": details["triangle_count"], "sections": details["sections"]}
