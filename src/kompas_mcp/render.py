"""Export the active 3D document to MCP images through KOMPAS raster export."""

from base64 import b64encode
import math
import struct
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from .driver import CastTo, DriverError, K
from .render_tools import VIEWS


class Angles(BaseModel):
    model_config = ConfigDict(extra="forbid")
    azimuth: float = Field(ge=-360, le=360, allow_inf_nan=False, strict=True)
    elevation: float = Field(ge=-90, le=90, allow_inf_nan=False, strict=True)


ViewName = Literal["front", "rear", "top", "bottom", "left", "right", "isometric", "dimetric"]


class RenderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    views: list[ViewName | Angles] = Field(default_factory=lambda: ["isometric"], min_length=1, max_length=6)
    size: Annotated[int, Field(ge=384, le=1600, strict=True)] = 1000


def _camera(angles: Angles):
    yaw, el = math.radians(angles.azimuth), math.radians(angles.elevation)
    x, y = math.cos(yaw), math.sin(yaw)
    h, z = math.cos(el), math.sin(el)
    return (-y, x, 0., 0., -x*z, -y*z, h, 0., x*h, y*h, z, 0., 0., 0., 0., 1.)


def render_active(driver, **arguments):
    request = RenderRequest.model_validate(arguments)
    import pythoncom
    from win32com.client import VARIANT

    app = driver.connect()
    active = app.ActiveDocument
    if active is None or int(active.DocumentType) not in (K["doc_part"], K["doc_assembly"]):
        raise DriverError("Откройте деталь .m3d или сборку .a3d в КОМПАС-3D")
    doc = CastTo(active, "IKompasDocument3D")
    top = doc.TopPart
    title = str(doc.Name or top.Name or "Активная модель")
    bounds = driver._bbox(part=top)
    if bounds is None or not (diagonal := math.hypot(*bounds.size)):
        raise DriverError("У активного документа нет измеримого габарита для рендера")
    manager = CastTo(doc, "IKompasDocument3D1").ViewProjectionManager
    projection = tuple(manager.Matrix3D)
    original_scale = float(manager.Scale)
    was_changed = bool(doc.Changed)
    display = {
        "HideAllPlanes": True, "HideAllSketches": True, "HideAllAxis": True,
        "HideAllCurves": True, "HideAllControlPoints": True, "HideAllPlaces": True,
        "Perspective": False, "DrawMode": 3, "ShadedWireframe": True,
    }
    original_display = {}
    for key, value in display.items():
        current = getattr(doc, key)
        if current != value:
            original_display[key] = current

    doc5 = driver._connect_api5().TransferInterface(doc, 1, 0)
    if doc5 is None:
        raise DriverError("Не удалось получить интерфейс экспорта активного документа")
    params = doc5.RasterFormatParam()
    if not params.Init():
        raise DriverError("КОМПАС отклонил параметры PNG")
    params.format = 3  # ksRasterFormatPNG
    params.colorBPP = 24
    params.saveWorkArea = False
    params.returnResultAsArrayBytes = True
    params.extResolution = 144
    params.extScale = request.size * 25.4 / (diagonal * params.extResolution)

    def orient(matrix, scale):
        value = VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_R8, list(matrix))
        if not manager.SetMatrix3D(value, scale):
            raise DriverError("КОМПАС отклонил матрицу ракурса")

    content = []
    total = 0
    try:
        for key in original_display:
            setattr(doc, key, display[key])
        for view in request.views:
            if isinstance(view, str):
                matrix = manager.ViewProjection(VIEWS[view]).Placement.GetMatrix3D()
                label = view
            else:
                matrix = _camera(view)
                label = f"азимут {view.azimuth:g}°, подъём {view.elevation:g}°"
            orient(matrix, 1.0)
            if not doc5.SaveAsToRasterFormat("", params):
                raise DriverError(f"КОМПАС не экспортировал вид {label}")
            raw = params.resultArrayBytes
            total += len(raw or ())
            if total > 5_000_000:
                raise DriverError("Уменьшите size или число ракурсов для экспорта")
            data = bytes(raw or ())
            if not data.startswith(b"\x89PNG\r\n\x1a\n") or len(data) < 33 or data[12:16] != b"IHDR":
                raise DriverError(f"КОМПАС вернул некорректный PNG для вида {label}")
            width, height = struct.unpack_from(">II", data, 16)
            content.extend([
                {"type": "text", "text": f"{title} — {label}, {width} × {height} px"},
                {"type": "image", "mimeType": "image/png", "data": b64encode(data).decode("ascii")},
            ])
    finally:
        failures = []
        for key, value in original_display.items():
            try:
                setattr(doc, key, value)
            except Exception:
                failures.append(key)
        try:
            orient(projection, original_scale)
        except Exception:
            failures.append("ориентация")
        if failures:
            raise DriverError("Не удалось восстановить параметры вида: " + ", ".join(failures))
    if not was_changed and doc.Changed:
        content.append({"type": "text", "text": (
            "КОМПАС пометил документ изменённым после переключения отображения. "
            "Исходный вид восстановлен. Рендер не сохранял документ."
        )})
    return {"content": content, "isError": False}
