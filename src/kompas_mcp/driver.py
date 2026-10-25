"""Драйвер прямого управления КОМПАС-3D через COM API версии 7."""

from __future__ import annotations

import logging
import math
from pathlib import Path
from typing import Any, Sequence

from .schemas import BBox, Measurements

log = logging.getLogger("kompas_mcp.driver")


class DriverError(RuntimeError):
    """Ошибка драйвера при выполнении операции в CAD."""
    def __init__(self, message: str, op_id: str = "") -> None:
        super().__init__(message)
        self.op_id = op_id


def CastTo(com_object: Any, interface_name: str) -> Any:
    """Безопасное приведение COM-объекта к конкретному интерфейсу API7."""
    from win32com.client import CastTo as _win32_cast
    return _win32_cast(com_object, interface_name)


#: Числовые константы API7 (obj3dtype и перечисления SDK КОМПАС-3D)
K = {
    "doc_part": 4,          # ksDocumentPart (3D-деталь)
    "plane_XOY": 1,         # o3d_planeXOY
    "plane_XOZ": 2,         # o3d_planeXOZ
    "plane_YOZ": 3,         # o3d_planeYOZ
    "sketch": 5,            # o3d_sketch
    "face": 6,              # o3d_face (грань в FindObjectsByPointEx)
    "body": 115,            # o3d_body (IBody7 для подсчёта тел)
    "boss_extrusion": 25,   # o3d_bossExtrusion -> IExtrusion
    "cut_extrusion": 26,    # o3d_cutExtrusion -> ICutExtrusion
    "planeOffset": 14,      # o3d_planeOffset -> IPlane3DByOffset
    "boss_rotated": 28,     # o3d_bossRotated -> IRotated
    "cut_rotated": 29,      # o3d_cutRotated -> ICutRotated

    # ksEndTypeEnum
    "etBlind": 0,           # на точную глубину
    "etThroughAll": 1,      # через всю деталь

    # ksDirectionTypeEnum
    "dtNormal": 0,          # прямое
    "dtReverse": 1,         # обратное
    "dtBoth": 2,            # в две стороны
    "dtMiddlePlane": 3,     # симметрично (глубина делится пополам)

    # Массивы и элементы формы
    "circular_pattern": 36, # o3d_circularCopy -> ICircularPattern
    "linear_pattern": 35,   # o3d_meshCopy -> ILinearPattern
    "mirror_pattern": 48,   # o3d_mirrorOperation -> IMirrorPattern
    "chamfer": 33,          # o3d_chamfer -> IChamfer
    "fillet": 34,           # o3d_fillet -> IFillet
    "shell": 43,            # o3d_shellOperation -> IShell
    "rib": 44,              # o3d_ribOperation -> IRib
    "incline": 42,          # o3d_incline -> IIncline

    # Оси координат
    "axisOX": 71,
    "axisOY": 72,
    "axisOZ": 73,

    "ksCPSaveAll": 0,
    "ksLPSaveAll": 0,
    "стиль_основная": 1,
}

_PLANE_KEY = {"XY": "plane_XOY", "XZ": "plane_XOZ", "YZ": "plane_YOZ"}
СМ3_В_ММ3 = 1000.0


class KompasDriver:
    """Управление одной сессией документа в КОМПАС-3D."""

    name = "kompas-api7"

    def __init__(self, workdir: str | Path | None = None, *, document: str = "main", visible: bool = True) -> None:
        self.workdir = Path(workdir or (Path.home() / "kompas_workspace")).resolve()
        self.workdir.mkdir(parents=True, exist_ok=True)
        self.document = document
        self.visible = visible
        self.cad_version = "неизвестна"

        self._app: Any = None
        self._doc: Any = None
        self._part: Any = None
        self._sketches: dict[str, Any] = {}
        self._features: dict[str, Any] = {}
        self._на_чём: dict[str, tuple[str, float]] = {}
        self._extrude_sketch: dict[str, str] = {}
        self._sketch_probe: dict[str, tuple[float, float]] = {}
        self._checkpoints: dict[str, Path] = {}
        self._n = 0

    # ── Подключение ──────────────────────────────────────────────────────────
    def connect(self) -> Any:
        if self._app is not None:
            return self._app
        try:
            import pythoncom
            from win32com import client as win32
        except ImportError as exc:
            raise DriverError("pywin32 не установлен: управление КОМПАС-3D работает только под Windows") from exc

        pythoncom.CoInitialize()
        try:
            app = win32.GetActiveObject("KOMPAS.Application.7")
        except Exception:
            app = win32.Dispatch("KOMPAS.Application.7")

        try:
            app = win32.gencache.EnsureDispatch(app)
        except Exception:
            pass

        try:
            app.Visible = self.visible
        except Exception:
            pass

        try:
            ver = app.GetSystemVersion()
            if ver:
                nums = [int(v) for v in ver][-4:]
                self.cad_version = "v" + ".".join(str(v) for v in nums if v is not None)
        except Exception:
            try:
                self.cad_version = str(app.ApplicationName(True))
            except Exception:
                pass

        self._app = app
        return app

    def _приведи(self, obj: Any, interface: str, op_id: str = "") -> Any:
        try:
            return CastTo(obj, interface)
        except Exception as exc:
            raise DriverError(f"Не удалось привести COM-объект к {interface}: {exc}", op_id) from exc

    def _require_part(self, op_id: str = "") -> Any:
        if self._part is None:
            raise DriverError("Документ не открыт: сначала создайте деталь через document.new", op_id)
        return self._part

    def _контейнер(self, op_id: str = "") -> Any:
        return self._приведи(self._require_part(op_id), "IModelContainer", op_id)

    @staticmethod
    def _обновить(*кандидаты: Any) -> bool:
        for obj in кандидаты:
            try:
                return bool(obj.Update())
            except Exception:
                continue
        try:
            return bool(CastTo(кандидаты[0], "IModelObject").Update())
        except Exception as exc:
            raise DriverError(f"Update не сработал: {exc}") from None

    # ── Документ ─────────────────────────────────────────────────────────────
    def document_new(self, op_id: str = "doc", name: str = "Деталь") -> None:
        app = self.connect()
        try:
            doc = app.Documents.Add(K["doc_part"], self.visible)
            try:
                doc = CastTo(doc, "IKompasDocument3D")
            except Exception:
                pass
            part = doc.TopPart
            part.Name = name
            part.Update()
        except Exception as exc:
            raise DriverError(f"Не удалось создать документ детали: {exc}", op_id) from exc
        self._doc, self._part = doc, part
        self._sketches.clear()
        self._features.clear()

    def document_rebuild(self, op_id: str = "rebuild") -> None:
        part = self._require_part(op_id)
        try:
            part.RebuildModel(True)
        except Exception as exc:
            raise DriverError(f"Перестроение модели не удалось: {exc}", op_id) from exc

    def document_save(self, op_id: str = "save", filename: str = "model.m3d") -> str:
        if self._doc is None:
            raise DriverError("Нет открытого документа для сохранения", op_id)
        path = self.workdir / (Path(filename).stem + ".m3d")
        try:
            self._doc.SaveAs(str(path))
        except Exception as exc:
            raise DriverError(f"Сохранение не удалось: {exc}", op_id) from exc
        return str(path)

    # ── Эскизы ───────────────────────────────────────────────────────────────
    def _смещённая_плоскость(self, base_plane: Any, offset: float, op_id: str) -> Any:
        part = self._require_part(op_id)
        container = CastTo(part, "IModelContainer")
        raw = container.AddObject(K["planeOffset"])
        plane = CastTo(raw, "IPlane3DByOffset")
        plane.BasePlane = base_plane
        plane.Offset = abs(float(offset))
        plane.Direction = offset > 0
        if not self._обновить(raw, plane):
            raise DriverError("Не удалось создать смещённую плоскость", op_id)
        return raw

    def sketch_create(self, op_id: str, *, plane: str = "XY", offset: float = 0.0,
                      on_face_of: str | None = None, face: str = "top") -> None:
        part = self._require_part(op_id)
        base = part.DefaultObject(K[_PLANE_KEY[plane]])
        if offset:
            base = self._смещённая_плоскость(base, offset, op_id)

        try:
            container = CastTo(part, "IModelContainer")
            entity = CastTo(container.Sketchs.Add(), "ISketch")
            entity.Plane = base
            entity.Update()
        except Exception as exc:
            raise DriverError(f"Не удалось создать эскиз {op_id}: {exc}", op_id) from exc

        self._sketches[op_id] = entity
        self._на_чём[op_id] = (plane, float(offset))

    def _edit(self, sketch_id: str, op_id: str):
        entity = self._sketches.get(sketch_id)
        if entity is None:
            raise DriverError(f"Эскиз {sketch_id!r} не существует", op_id)
        frag = entity.BeginEdit()
        view = frag.ViewsAndLayersManager.Views.View(0)
        drawing = CastTo(view, "IDrawingContainer")
        return entity, drawing

    def _отрезок(self, drawing: Any, x1: float, y1: float, x2: float, y2: float, op_id: str):
        line = self._приведи(drawing.LineSegments.Add(), "ILineSegment", op_id)
        line.X1, line.Y1, line.X2, line.Y2 = x1, y1, x2, y2
        line.Style = K["стиль_основная"]
        line.Update()

    def _дуга(self, drawing: Any, op_id: str, cx: float, cy: float, r: float,
              x1: float, y1: float, x2: float, y2: float):
        arc = self._приведи(drawing.Arcs.Add(), "IArc", op_id)
        arc.Xc, arc.Yc, arc.Radius = cx, cy, r
        arc.X1, arc.Y1, arc.X2, arc.Y2 = x1, y1, x2, y2
        # Знак векторного произведения для однозначного направления против часовой стрелки
        cross = (x1 - cx) * (y2 - cy) - (y1 - cy) * (x2 - cx)
        arc.Direction = 0 if cross >= 0 else 1
        arc.Style = K["стиль_основная"]
        arc.Update()

    def sketch_rectangle(self, op_id: str, *, sketch: str, width: float, height: float,
                         center: tuple[float, float] = (0.0, 0.0)) -> None:
        entity, drawing = self._edit(sketch, op_id)
        cx, cy = center
        w, h = width / 2, height / 2
        pts = [(cx - w, cy - h), (cx + w, cy - h), (cx + w, cy + h), (cx - w, cy + h)]
        try:
            for i in range(4):
                x1, y1 = pts[i]
                x2, y2 = pts[(i + 1) % 4]
                self._отрезок(drawing, x1, y1, x2, y2, op_id)
        finally:
            entity.EndEdit()
            entity.Update()
        self._sketch_probe.setdefault(sketch, (cx + w, cy))

    def sketch_circle(self, op_id: str, *, sketch: str, diameter: float,
                      center: tuple[float, float] = (0.0, 0.0)) -> None:
        entity, drawing = self._edit(sketch, op_id)
        try:
            circle = CastTo(drawing.Circles.Add(), "ICircle")
            circle.Xc, circle.Yc = center
            circle.Radius = diameter / 2
            circle.Style = K["стиль_основная"]
            circle.Update()
        finally:
            entity.EndEdit()
            entity.Update()
        self._sketch_probe.setdefault(sketch, (center[0] + diameter / 2, center[1]))

    def sketch_polygon(self, op_id: str, *, sketch: str, points: Sequence[tuple[float, float]]) -> None:
        entity, drawing = self._edit(sketch, op_id)
        try:
            n = len(points)
            for i in range(n):
                x1, y1 = points[i]
                x2, y2 = points[(i + 1) % n]
                self._отрезок(drawing, x1, y1, x2, y2, op_id)
        finally:
            entity.EndEdit()
            entity.Update()
        self._sketch_probe.setdefault(sketch, (points[0][0], points[0][1]))

    def sketch_slot(self, op_id: str, *, sketch: str, length: float, width: float,
                    center: tuple[float, float] = (0.0, 0.0), angle: float = 0.0) -> None:
        entity, drawing = self._edit(sketch, op_id)
        cx, cy = center
        r = width / 2
        arm = (length - width) / 2
        rad = math.radians(angle)
        nx, ny = math.cos(rad), math.sin(rad)
        px, py = -math.sin(rad), math.cos(rad)
        p1 = (cx - arm * nx, cy - arm * ny)
        p2 = (cx + arm * nx, cy + arm * ny)
        try:
            for sign in (1, -1):
                self._отрезок(drawing,
                              p1[0] + sign * r * px, p1[1] + sign * r * py,
                              p2[0] + sign * r * px, p2[1] + sign * r * py, op_id)
            self._дуга(drawing, op_id, p2[0], p2[1], r,
                       p2[0] + r * px, p2[1] + r * py,
                       p2[0] - r * px, p2[1] - r * py)
            self._дуга(drawing, op_id, p1[0], p1[1], r,
                       p1[0] - r * px, p1[1] - r * py,
                       p1[0] + r * px, p1[1] + r * py)
        finally:
            entity.EndEdit()
            entity.Update()
        self._sketch_probe.setdefault(sketch, (p2[0] + r * px, p2[1] + r * py))

    # ── 3D-операции ──────────────────────────────────────────────────────────
    def feature_extrude(self, op_id: str, *, sketch: str, depth: float,
                        direction: str = "normal", mode: str = "new", profile: int | str = 0) -> None:
        part = self._require_part(op_id)
        entity = self._sketches.get(sketch)
        if entity is None:
            raise DriverError(f"Эскиз {sketch!r} не найден", op_id)

        kind = K["cut_extrusion"] if mode == "cut" else K["boss_extrusion"]
        dt, side = {
            "normal": (K["dtNormal"], True),
            "reverse": (K["dtReverse"], False),
            "symmetric": (K["dtMiddlePlane"], True),
        }[direction]

        try:
            container = CastTo(part, "IModelContainer")
            raw = container.Extrusions.Add(kind)
            op = CastTo(raw, "IExtrusion")
            op.Sketch = entity
            op.Direction = dt
            # Строго 6 параметров API7
            op.SetSideParameters(side, K["etBlind"], float(depth), 0.0, False, None)
            if not self._обновить(raw, op):
                raise DriverError("КОМПАС отклонил операцию выдавливания", op_id)
        except Exception as exc:
            raise DriverError(f"Выдавливание не удалось: {exc}", op_id) from exc

        self._features[op_id] = op
        self._extrude_sketch[op_id] = sketch

    def feature_revolve(self, op_id: str, *, sketch: str, axis: str = "Z",
                        angle: float = 360.0, mode: str = "new") -> None:
        part = self._require_part(op_id)
        entity = self._sketches.get(sketch)
        if entity is None:
            raise DriverError(f"Эскиз {sketch!r} не найден", op_id)

        kind = K["cut_rotated"] if mode == "cut" else K["boss_rotated"]
        axis_const = K[f"axisO{axis}"]
        try:
            container = CastTo(part, "IModelContainer")
            axis_obj = part.DefaultObject(axis_const)
            raw = container.Rotateds.Add(kind)
            op = CastTo(raw, "IRotated")
            op.Profile = entity
            op.Axis = axis_obj
            op.SetAngle(True, float(angle))
            if not op.Update():
                raise DriverError("КОМПАС отклонил операцию вращения", op_id)
        except Exception as exc:
            raise DriverError(f"Вращение не удалось: {exc}", op_id) from exc

        self._features[op_id] = op
        self._extrude_sketch[op_id] = sketch

    def feature_hole(self, op_id: str, *, diameter: float, depth: float | None = None,
                     plane: str = "XY", offset: float = 0.0, on_face_of: str | None = None,
                     face: str = "top", center: tuple[float, float] = (0.0, 0.0),
                     counterbore_diameter: float | None = None, counterbore_depth: float | None = None) -> None:
        """Отверстие вырезом со сквозным флагом etThroughAll."""
        through = depth is None
        sketch_tag = f"{op_id}:h_sk"
        self.sketch_create(sketch_tag, plane=plane, offset=offset)
        self.sketch_circle(f"{op_id}:c", sketch=sketch_tag, diameter=diameter, center=center)

        part = self._require_part(op_id)
        container = CastTo(part, "IModelContainer")
        raw = container.Extrusions.Add(K["cut_extrusion"])
        op = CastTo(raw, "IExtrusion")
        op.Sketch = self._sketches[sketch_tag]
        op.Direction = K["dtReverse"]
        end_type = K["etThroughAll"] if through else K["etBlind"]
        op.SetSideParameters(False, end_type, float(depth or 0.0), 0.0, False, None)

        if not self._обновить(raw, op):
            raise DriverError("КОМПАС отклонил вырез отверстия", op_id)
        self._features[op_id] = op

    def feature_pattern_circular(self, op_id: str, *, of: str, count: int, axis: str = "Z", angle: float = 360.0) -> None:
        """Круговой массив (Count2/Step2 по круговой сетке)."""
        feature = self._features.get(of)
        if feature is None:
            raise DriverError(f"Исходная операция {of!r} для массива не найдена", op_id)
        part = self._require_part(op_id)
        axis_obj = part.DefaultObject(K[f"axisO{axis}"])
        container = CastTo(part, "IModelContainer")

        raw = container.AddObject(K["circular_pattern"])
        pattern = CastTo(raw, "ICircularPattern")
        pattern.InitialObjects = [feature]
        pattern.Axis = axis_obj
        pattern.Count1 = 1
        pattern.Step1 = 0.0
        pattern.Count2 = int(count)
        pattern.Step2 = float(angle) / (count if abs(angle - 360.0) < 1e-6 else max(count - 1, 1))
        pattern.SaveInitialOrientation = True

        if not self._обновить(raw, pattern):
            raise DriverError("КОМПАС отклонил создание кругового массива", op_id)
        self._features[op_id] = pattern

    # ── Физические измерения и ребилд ────────────────────────────────────────
    def _bbox(self) -> BBox | None:
        """Точный габарит детали (GetGabarit(False, True) обходит дефолтную заготовку)."""
        part = self._part
        if part is None:
            return None
        try:
            res = part.GetGabarit(False, True)
        except Exception:
            return None
        if not res:
            return None
        values = list(res)
        coords = values[1:] if len(values) == 7 else values
        if len(coords) < 6:
            return None
        x1, y1, z1, x2, y2, z2 = (float(v) for v in coords[:6])
        return BBox(min=(min(x1, x2), min(y1, y2), min(z1, z2)),
                    max=(max(x1, x2), max(y1, y2), max(z1, z2)))

    def _мцх(self) -> Any | None:
        part = self._part
        if part is None:
            return None
        try:
            part.RebuildModel(True)
        except Exception:
            pass
        try:
            fresh_part = self._doc.TopPart if self._doc else part
            return CastTo(fresh_part, "IMassInertiaParam7")
        except Exception:
            return None

    def measure(self) -> Measurements:
        """Снятие точных физических параметров с построенной детали."""
        part = self._part
        if part is None:
            return Measurements(bodies=0, source=self.name)

        мцх = self._мцх()
        mass = getattr(мцх, "CalculateMass", None) if мцх else getattr(part, "Mass", None)
        density = getattr(мцх, "Density", None) if мцх else None
        area = getattr(мцх, "Area", None) if мцх else None

        volume = None
        if mass and density:
            # Масса в граммах, плотность в г/см3 -> см3 переводим в мм3 (*1000)
            volume = (float(mass) / float(density)) * СМ3_В_ММ3

        return Measurements(
            bbox=self._bbox(),
            volume_mm3=round(volume, 2) if volume is not None else None,
            area_mm2=round(float(area), 2) if area is not None else None,
            mass_g=round(float(mass), 2) if mass is not None else None,
            bodies=1 if self._features else 0,
            solid=True if volume and volume > 0 else None,
            source=f"{self.name} {self.cad_version}".strip(),
        )

    # ── Транзакции и откат ───────────────────────────────────────────────────
    def checkpoint(self) -> str:
        """Сохранение контрольной точки перед пачкой операций."""
        if self._doc is None:
            return ""
        self._n += 1
        token = f"cp{self._n}"
        path = self.workdir / f".{self.document}.{token}.m3d"
        try:
            self._doc.SaveAs(str(path))
            self._checkpoints[token] = path
            return token
        except Exception as exc:
            log.warning("Не удалось сохранить контрольную точку: %s", exc)
            return ""

    def restore(self, token: str) -> None:
        """Откат детали к контрольной точке при ошибке построения."""
        path = self._checkpoints.get(token)
        if path is None or not path.exists() or self._app is None:
            return
        try:
            if self._doc is not None:
                self._doc.Close(0)
            self._doc = self._app.Documents.Open(str(path), self.visible, False)
            self._part = self._doc.TopPart
        except Exception as exc:
            log.error("Откат к контрольной точке не удался: %s", exc)

    def close(self) -> None:
        try:
            if self._doc is not None:
                self._doc.Close(0)
        except Exception:
            pass
        for path in self._checkpoints.values():
            path.unlink(missing_ok=True)
        self._doc = self._part = self._app = None
        self._sketches.clear()
        self._features.clear()
        self._checkpoints.clear()
