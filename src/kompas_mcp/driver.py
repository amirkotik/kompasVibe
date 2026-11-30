"""Драйвер управления КОМПАС-3D через COM API версии 7.

Инкапсулирует все особенности работы с объектной моделью API7 через pywin32:
- раннее связывание через gencache.EnsureDispatch (для поддержки put-свойств)
- явное приведение интерфейсов через CastTo (QueryInterface)
- создание смещённых плоскостей через IModelContainer.AddObject(o3d_planeOffset)
- расчёт координат плоских торцов операций и поиск граней/рёбер через FindObjectsByPointEx
- перестроение и явный вызов IMassInertiaParam7.Calculate() для снятия точного объёма и массы
- извлечение точного габарита тела через GetGabarit(False, True)
"""

from __future__ import annotations

import logging
import math
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

from .com_support import API7_GUID, api_module, configure_cache
from .schemas import BBox, EdgeSelector, InspectedEdges, MateDatum, Measurements

log = logging.getLogger("kompas_mcp.driver")


def CastTo(obj: Any, interface: str) -> Any:
    """Привести COM-объект к нужному интерфейсу API7 через QueryInterface."""
    import pythoncom
    module = api_module(API7_GUID)
    from win32com.client import gencache

    iid = module.NamesToIIDMap[interface]
    target_module = gencache.GetModuleForCLSID(iid)
    target = getattr(target_module, interface)
    raw = obj
    while hasattr(raw, "_oleobj_"):
        raw = raw._oleobj_
    # Standard CastTo can retain a nested dynamic wrapper on this ARM64 setup.
    # Bind the generated class to an actual IDispatch of the requested interface.
    return target(raw.QueryInterface(iid, pythoncom.IID_IDispatch))


#: Константы API7 (из таблицы соответствия obj3dtype SDK КОМПАС-3D)
K = {
    "doc_part": 4,           # ksDocumentPart
    "doc_assembly": 5,       # ksDocumentAssembly
    "plane_XOY": 1,          # o3d_planeXOY
    "plane_XOZ": 2,          # o3d_planeXOZ
    "plane_YOZ": 3,          # o3d_planeYOZ
    "sketch": 5,             # o3d_sketch
    "face": 6,               # o3d_face — тип грани в FindObjectsByPointEx
    "edge": 7,               # o3d_edge — ребро тела
    "body": 115,             # o3d_body -> IBody7, для счёта тел
    "mesh_3d": 613,          # o3d_MeshObject3D -> IMeshObject3D
    "boss_extrusion": 25,    # o3d_bossExtrusion   -> IExtrusion
    "cut_extrusion": 26,     # o3d_cutExtrusion    -> ICutExtrusion
    "planeOffset": 14,       # o3d_planeOffset     -> IPlane3DByOffset
    "boss_rotated": 28,      # o3d_bossRotated     -> IRotated
    "cut_rotated": 29,       # o3d_cutRotated      -> ICutRotated
    "base_loft": 30,         # o3d_baseLoft        -> ILoft
    "boss_loft": 31,         # o3d_bossLoft        -> ILoft
    "cut_loft": 32,          # o3d_cutLoft         -> ICutLoft
    "base_evolution": 45,    # o3d_baseEvolution   -> IEvolution (sweep)
    "boss_evolution": 46,    # o3d_bossEvolution   -> IEvolution
    "cut_evolution": 47,     # o3d_cutEvolution    -> ICutEvolution
    # ksEndTypeEnum
    "etBlind": 0,            # строго на глубину
    "etThroughAll": 1,       # через всю деталь
    "etUpToSurfaceTo": 4,    # до поверхности с заданным отступом
    # ksDirectionTypeEnum
    "dtNormal": 0,
    "dtReverse": 1,
    "dtBoth": 2,
    "dtMiddlePlane": 3,      # симметрично от плоскости эскиза (общая глубина depth)
    # Массивы и элементы оформления
    "circular_pattern": 36,  # o3d_circularCopy    -> ICircularPattern
    "linear_pattern": 35,    # o3d_meshCopy        -> ILinearPattern
    "mirror_pattern": 48,    # o3d_mirrorOperation -> IMirrorPattern
    "mirror_all": 49,        # o3d_mirrorAllOperation -> зеркало всего тела
    "chamfer": 33,           # o3d_chamfer         -> IChamfer
    "fillet": 34,            # o3d_fillet          -> IFillet
    "shell": 43,             # o3d_shellOperation  -> IShell
    "rib": 44,               # o3d_ribOperation    -> IRib
    "incline": 42,           # o3d_incline         -> IIncline
    # Оси
    "axisOX": 71,            # o3d_axisOX
    "axisOY": 72,            # o3d_axisOY
    "axisOZ": 73,            # o3d_axisOZ
    # Способ построения массива
    "ksCPSaveAll": 0,        # ksCircularPatternBuildingTypeEnum
    "ksLPSaveAll": 0,        # ksLinearPatternBuildingTypeEnum
    "style_main": 1,         # основная линия эскиза
}

_PLANE_KEY = {"XY": "plane_XOY", "XZ": "plane_XOZ", "YZ": "plane_YOZ"}
CM3_TO_MM3 = 1000.0


@dataclass(frozen=True)
class FaceSupport:
    """Плоские торцы, оставленные операцией выдавливания."""

    plane: str
    bottom: float
    top: float

    def coord(self, which: str) -> float:
        return self.top if which == "top" else self.bottom


def compute_support(plane: str, offset: float, depth: float, direction: str, depth2: float = 0.0) -> FaceSupport:
    """Вычислить мировые координаты торцов выдавливания вдоль нормали плоскости."""
    if depth2 > 0:
        shift = (-depth, depth2) if direction == "reverse" else (-depth2, depth)
    else:
        shift = {
            "normal": (0.0, depth),
            "reverse": (-depth, 0.0),
            "symmetric": (-depth / 2, depth / 2),
        }[direction]
    return FaceSupport(plane=plane, bottom=offset + shift[0], top=offset + shift[1])


class DriverError(RuntimeError):
    """Ошибка выполнения операции в КОМПАС-3D."""

    def __init__(self, message: str, op_id: str = "") -> None:
        super().__init__(message)
        self.op_id = op_id


class KompasDriver:
    """Управление открытым сеансом и деталью в КОМПАС-3D."""

    def __init__(self, workdir: str | Path, *, document: str = "main", visible: bool = True) -> None:
        self.workdir = Path(workdir).resolve()
        self.workdir.mkdir(parents=True, exist_ok=True)
        self.document = document
        self.visible = visible
        self.cad_version = ""

        self._app: Any = None
        self._doc: Any = None
        self._part: Any = None
        self._sketches: dict[str, Any] = {}
        self._features: dict[str, Any] = {}
        self._components: dict[str, Any] = {}
        self._sketch_plane_offset: dict[str, tuple[str, float]] = {}
        self._extrude_sketch: dict[str, str] = {}
        self._sketch_probe: dict[str, tuple[float, float]] = {}
        self._supports: dict[str, FaceSupport] = {}
        self._inspection_topology: dict[str, Any] = {}
        self._face_cut_directions: dict[str, str] = {}
        self._checkpoints: dict[str, Path] = {}
        self._n = 0

    # ── Подключение к КОМПАС-3D ──────────────────────────────────────────────

    def connect(self) -> Any:
        if self._app is not None:
            try:
                _ = self._app.Visible
                return self._app
            except Exception:
                self._app = None
                self._doc = None
                self._part = None

        try:
            import pythoncom
            configure_cache()
            from win32com import client as win32
        except ImportError as exc:
            raise DriverError("Модуль pywin32 не установлен (требуется ОС Windows с КОМПАС-3D)") from exc

        pythoncom.CoInitialize()
        try:
            app = win32.GetActiveObject("KOMPAS.Application.7")
        except Exception:
            app = win32.Dispatch("KOMPAS.Application.7")

        try:
            app = win32.gencache.EnsureDispatch(app, bForDemand=0)
        except Exception:
            pass
        app = CastTo(app, "IApplication")

        try:
            app.Visible = self.visible
        except Exception:
            pass
        try:
            app.HideMessage = 1  # ksHideMessageYes — подавление модальных окон
        except Exception:
            pass

        self.cad_version = "неизвестна"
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

    def _connect_api5(self) -> Any:
        """Получить объект KOMPAS.Application.5 (iKompasObject) для гибридных операций API5."""
        import pythoncom
        configure_cache()
        from win32com import client as win32

        pythoncom.CoInitialize()
        try:
            api5 = win32.GetActiveObject("KOMPAS.Application.5")
        except Exception:
            api5 = win32.Dispatch("KOMPAS.Application.5")
        return api5

    def _cast(self, obj: Any, interface: str, op_id: str = "") -> Any:
        try:
            return CastTo(obj, interface)
        except Exception as exc:
            raise DriverError(f"Не удалось привести объект к {interface}: {exc}", op_id) from exc

    def _container(self, op_id: str) -> Any:
        return self._cast(self._require_part(op_id), "IModelContainer", op_id)

    @staticmethod
    def _update(*candidates: Any) -> bool:
        last_exc: Exception | None = None
        for obj in candidates:
            try:
                return bool(obj.Update())
            except Exception as exc:
                last_exc = exc
        try:
            return bool(CastTo(candidates[0], "IModelObject").Update())
        except Exception as exc:
            raise DriverError(f"Метод Update не вызвался: {last_exc or exc}") from None

    def _require_part(self, op_id: str) -> Any:
        if self._part is None:
            raise DriverError("Документ детали не открыт: сначала создайте деталь (document.new)", op_id)
        return self._part

    def _explain_error(self, *candidates: Any) -> str:
        parts: list[str] = []
        for obj in candidates:
            for attr in ("ErrorState", "ErrorText"):
                try:
                    val = getattr(obj, attr)
                except Exception:
                    continue
                if val:
                    parts.append(f"{attr}={val}")
        try:
            err = self._app.KompasError if self._app is not None else None
            txt = getattr(err, "Text", None) or getattr(err, "Description", None)
            if txt:
                parts.append(str(txt))
        except Exception:
            pass
        return (": " + "; ".join(parts)) if parts else ""

    # ── Адресация граней ─────────────────────────────────────────────────────

    def _mark_support(
        self, op_id: str, *, plane: str, offset: float, depth: float, direction: str, depth2: float = 0.0
    ) -> None:
        self._supports[op_id] = compute_support(plane, offset, depth, direction, depth2=depth2)

    def _support_for(self, op_id: str, on_face_of: str, face: str) -> tuple[str, float]:
        support = self._supports.get(on_face_of)
        if support is None:
            raise DriverError(
                f"Операция {on_face_of!r} не оставила плоской грани, эскиз на неё не поставить", op_id
            )
        return support.plane, support.coord(face)

    # ── Управление документом ────────────────────────────────────────────────

    def document_new(self, op_id: str, name: str = "Деталь") -> None:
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
        self._components.clear()
        self._sketch_plane_offset.clear()
        self._extrude_sketch.clear()
        self._sketch_probe.clear()
        self._supports.clear()

    def document_rebuild(self, op_id: str) -> None:
        part = self._require_part(op_id)
        try:
            part.RebuildModel(True)
            if self._doc is not None:
                try:
                    self._doc.RebuildDocument()
                except Exception:
                    pass
        except Exception as exc:
            raise DriverError(f"Перестроение не удалось: {exc}", op_id) from exc

    def document_material(self, op_id: str, *, name: str, density: float = 7.85, marking: str = "") -> None:
        part = self._require_part(op_id)
        try:
            if marking:
                try:
                    part.Marking = str(marking)
                except Exception:
                    pass
            part.SetMaterial(str(name), float(density))
            part.Update()
            part.RebuildModel(True)
        except Exception as exc:
            raise DriverError(f"Не удалось назначить материал {name!r}: {exc}", op_id) from exc

    def document_save(self, op_id: str, filename: str) -> str:
        if self._doc is None:
            raise DriverError("Нет открытого документа для сохранения", op_id)
        raw_ext = Path(filename).suffix.lower()
        export_formats = {".step": 3, ".stp": 3, ".iges": 4, ".igs": 4, ".stl": 6}
        if raw_ext in export_formats:
            path = (self.workdir / (Path(filename).stem + raw_ext)).resolve()
            win_path = os.path.normpath(str(path))
            try:
                if self._part is not None:
                    self._part.RebuildModel(True)
            except Exception:
                pass
            saved = False
            try:
                api5 = self._connect_api5()
                doc5 = api5.TransferInterface(self._doc, 1, 0) or api5.ActiveDocument3D()
                if doc5 is not None:
                    par = doc5.AdditionFormatParam()
                    par.Init()
                    par.format = export_formats[raw_ext]
                    saved = bool(doc5.SaveAsToAdditionFormat(win_path, par))
            except Exception:
                saved = False
            if not saved:
                try:
                    self._doc.SaveAs(win_path)
                except Exception as exc:
                    raise DriverError(f"Экспорт в {raw_ext} не удался: {exc}", op_id) from exc
            return str(path)

        is_assembly = getattr(self._doc, "DocumentType", K["doc_part"]) == K["doc_assembly"]
        ext = ".a3d" if is_assembly else ".m3d"
        path = (self.workdir / (Path(filename).stem + ext)).resolve()
        def save_as(target: Path) -> bool:
            result = self._doc.SaveAs(str(target))
            # API7 SaveAs can return None even when the document was saved.
            if result is not None:
                return bool(result)
            return target.is_file() and Path(str(self._doc.PathName)) == target

        saved = False
        try:
            saved = save_as(path)
        except Exception as exc:
            log.warning("SaveAs вызвал исключение: %s", exc)
            saved = False

        if not saved:
            # Попытка 2: перестроить документ и повторить сохранение
            try:
                if self._doc is not None:
                    try:
                        self._doc.RebuildDocument()
                    except Exception:
                        pass
                if self._part is not None:
                    try:
                        self._part.RebuildModel(True)
                    except Exception:
                        pass
                saved = save_as(path)
            except Exception:
                saved = False

        if not saved:
            # Попытка 3: если файл занят/заблокирован, сохраняем с временным штампом
            import time
            alt_path = self.workdir / f"{Path(filename).stem}_{int(time.time())}{ext}"
            try:
                saved = save_as(alt_path)
                if saved:
                    path = alt_path
            except Exception:
                saved = False

        if not saved and not path.exists():
            raise DriverError(f"КОМПАС вернул False при сохранении {path.name!r}", op_id)

        log.info("Документ успешно сохранён: %s", path)
        return str(path)

    # ── Управление 3D-сборкой (.a3d) ─────────────────────────────────────────

    def assembly_new(self, op_id: str, name: str = "Сборка") -> None:
        app = self.connect()
        try:
            doc = app.Documents.Add(K["doc_assembly"], self.visible)
            try:
                doc = CastTo(doc, "IKompasDocument3D")
            except Exception:
                pass
            part = doc.TopPart
            part.Name = name
            part.Update()
        except Exception as exc:
            raise DriverError(f"Не удалось создать документ сборки: {exc}", op_id) from exc

        self._doc, self._part = doc, part
        self._sketches.clear()
        self._features.clear()
        self._components.clear()
        self._sketch_plane_offset.clear()
        self._extrude_sketch.clear()
        self._sketch_probe.clear()
        self._supports.clear()

    @staticmethod
    def _rot_vec(
        vx: float, vy: float, vz: float, rx_deg: float, ry_deg: float, rz_deg: float
    ) -> tuple[float, float, float]:
        """Повернуть 3D-вектор по правилу правой руки вокруг осей X (rx), Y (ry), Z (rz) в градусах."""
        rx = math.radians(rx_deg)
        ry = math.radians(ry_deg)
        rz = math.radians(rz_deg)
        if rx:
            cx, sx = math.cos(rx), math.sin(rx)
            vy, vz = vy * cx - vz * sx, vy * sx + vz * cx
        if ry:
            cy, sy = math.cos(ry), math.sin(ry)
            vx, vz = vx * cy + vz * sy, -vx * sy + vz * cy
        if rz:
            cz, sz = math.cos(rz), math.sin(rz)
            vx, vy = vx * cz - vy * sz, vx * sz + vy * cz
        return vx, vy, vz

    def assembly_add_part(
        self,
        op_id: str,
        *,
        file: str,
        x: float = 0.0,
        y: float = 0.0,
        z: float = 0.0,
        rx: float = 0.0,
        ry: float = 0.0,
        rz: float = 0.0,
        fixed: bool = False,
        external: bool = False,
    ) -> None:
        top = self._require_part(op_id)
        raw_path = Path(file)
        if not raw_path.suffix:
            raw_path = raw_path.with_suffix(".m3d")
        full_path = raw_path if raw_path.is_absolute() else (self.workdir / raw_path)
        full_path = full_path.resolve()
        if not full_path.exists():
            raise DriverError(f"Файл компонента не найден: {full_path}", op_id)

        win_path = os.path.normpath(str(full_path))
        try:
            comp = top.Parts.AddFromFile(win_path, bool(external), True)
            if comp is None:
                raise DriverError(f"AddFromFile вернул None для {win_path}", op_id)
            comp = self._cast(comp, "IPart7", op_id)
            pl3d = self._cast(comp.Placement, "IPlacement3D", op_id)

            r0 = self._rot_vec(1.0, 0.0, 0.0, rx, ry, rz)
            r1 = self._rot_vec(0.0, 1.0, 0.0, rx, ry, rz)
            r2 = self._rot_vec(0.0, 0.0, 1.0, rx, ry, rz)
            mat = [
                r0[0], r0[1], r0[2], 0.0,
                r1[0], r1[1], r1[2], 0.0,
                r2[0], r2[1], r2[2], 0.0,
                float(x), float(y), float(z), 1.0,
            ]
            pl3d.InitByMatrix3D(mat)
            comp.Fixed = False
            comp.UpdatePlacement(True)
            if fixed:
                comp.Fixed = True
            comp.Update()
            top.RebuildModel(True)
            if self._doc is not None:
                try:
                    self._doc.RebuildDocument()
                except Exception:
                    pass
            self._components[op_id] = comp
        except DriverError:
            raise
        except Exception as exc:
            raise DriverError(f"Не удалось вставить компонент {file!r} в сборку: {exc}", op_id) from exc

    def assembly_mate_dependent(self, op_id: str, *, base: str, component: str) -> None:
        top = self._require_part(op_id)
        if self._doc.DocumentType != K["doc_assembly"]:
            raise DriverError("Сопряжение доступно в сборке", op_id)
        parent, child = self._components.get(base), self._components.get(component)
        if parent is None or child is None:
            raise DriverError("Выберите базовый и зависимый компоненты этой сборки", op_id)
        defined = 0x200  # FeatureStateEnum: fully defined assembly component
        if not parent.Fixed and not CastTo(parent, "IFeature7").State & defined:
            raise DriverError("Базовый компонент должен быть зафиксирован или полностью определён", op_id)
        if child.Fixed or CastTo(child, "IFeature7").State & defined:
            raise DriverError("Зависимый компонент должен быть свободен перед сопряжением", op_id)

        mate = self._cast(top.MateConstraints.Add(14), "IMateConstraint3D", op_id)  # mc_Dependent
        mate.BaseObject1 = parent
        mate.BaseObject2 = child
        mate.Fixed = 0
        self._cast(mate, "IMate3DDependentPosition", op_id).BySample = False
        model_object = self._cast(mate, "IModelObject", op_id)
        if not model_object.Update() or not model_object.Valid or not top.RebuildModel(True):
            raise DriverError("КОМПАС отклонил сопряжение «Зависимое положение»", op_id)
        if not CastTo(child, "IFeature7").State & defined:
            raise DriverError("Положение зависимого компонента осталось неопределённым", op_id)

    def assembly_mate(
        self, op_id: str, *, kind: str, first: MateDatum | str, second: MateDatum | str,
        value: float | None, alignment: str,
    ) -> None:
        top = self._require_part(op_id)
        if self._doc.DocumentType != K["doc_assembly"]:
            raise DriverError("Сопряжение доступно в сборке", op_id)
        datum_types = {"XY": K["plane_XOY"], "XZ": K["plane_XOZ"], "YZ": K["plane_YOZ"],
                       "X": 71, "Y": 72, "Z": 73}
        objects = []
        for end in (first, second):
            if isinstance(end, str):
                face = self._inspection_topology.get(end)
                if face is None:
                    raise DriverError("Нужен актуальный target_id плоской грани компонента", op_id)
                objects.append(face)
                continue
            component = self._components.get(end.component)
            datum = component.DefaultObject(datum_types[end.datum]) if component is not None else None
            if datum is None:
                raise DriverError(f"У компонента {end.component!r} не найдена опора {end.datum}", op_id)
            objects.append(datum)
        mate_type = {"coincident": 0, "concentric": 4, "distance": 5, "angle": 6}[kind]
        mate = self._cast(top.MateConstraints.Add(mate_type), "IMateConstraint3D", op_id)
        mate.BaseObject1, mate.BaseObject2 = objects
        mate.Fixed = 0
        mate.Alignment = {"opposite": -1, "closest": 0, "same": 1}[alignment]
        if value is not None:
            mate.ParamValue = value
        model_object = self._cast(mate, "IModelObject", op_id)
        if not model_object.Update() or not top.RebuildModel(True) or not model_object.Valid:
            raise DriverError(f"КОМПАС отклонил сопряжение {kind}: {self._explain_error(mate)}", op_id)

    # ── Эскизы и 2D-контуры ──────────────────────────────────────────────────

    def _offset_plane(self, base_plane: Any, offset: float, op_id: str) -> Any:
        part = self._require_part(op_id)
        dist = float(offset)
        errors = []

        def via_addobject():
            return CastTo(part, "IModelContainer").AddObject(K["planeOffset"])

        def via_collection():
            aux = CastTo(part, "IAuxiliaryGeomContainer")
            return aux.Planes3D.Add(K["planeOffset"])

        for label, creator in (
            ("IModelContainer.AddObject", via_addobject),
            ("IAuxiliaryGeomContainer.Planes3D.Add", via_collection),
        ):
            try:
                raw = creator()
                plane = CastTo(raw, "IPlane3DByOffset")
                plane.BasePlane = base_plane
                plane.Offset = abs(dist)
                plane.Direction = dist > 0
                if not self._update(raw, plane):
                    raise RuntimeError("Update вернул FALSE")
                return raw
            except Exception as exc:
                errors.append(f"{label}: {exc}")

        raise DriverError("Не удалось создать смещённую плоскость:\n  " + "\n  ".join(errors), op_id)

    def _face_at_point(self, x: float, y: float, z: float) -> Any | None:
        if self._part is None:
            return None
        try:
            found = self._part.FindObjectsByPointEx(x, y, z, True, 0.1)
        except Exception:
            return None
        for obj in found or ():
            if getattr(obj, "ModelObjectType", None) == K["face"]:
                return obj
        return None

    def sketch_create(
        self,
        op_id: str,
        *,
        plane: str = "XY",
        offset: float = 0.0,
        on_face_of: str | None = None,
        face: str = "top",
        face_target: str | None = None,
        origin: tuple[float, float, float] | None = None,
        angle: float = 0.0,
    ) -> None:
        part = self._require_part(op_id)
        if face_target:
            self._sketch_on_inspected_face(op_id, face_target, origin, angle)
            return
        face_support_obj = None
        try:
            if on_face_of is not None:
                if self._bbox() is None:
                    raise DriverError("Некуда ставить эскиз: тела ещё нет", op_id)
                plane, offset = self._support_for(op_id, on_face_of, face)
                support_sketch = self._extrude_sketch.get(on_face_of)
                u, v = self._sketch_probe.get(support_sketch, (0.0, 0.0))  # type: ignore[arg-type]
                x, y, z = {
                    "XY": (u, v, offset),
                    "XZ": (u, offset, v),
                    "YZ": (offset, u, v),
                }[plane]
                face_support_obj = self._face_at_point(x, y, z)

            if face_support_obj is not None:
                base = face_support_obj
            else:
                base = part.DefaultObject(K[_PLANE_KEY[plane]])
                if offset:
                    base = self._offset_plane(base, offset, op_id)

            entity = CastTo(CastTo(part, "IModelContainer").Sketchs.Add(), "ISketch")
            entity.Plane = base
            entity.Update()
        except DriverError:
            raise
        except Exception as exc:
            raise DriverError(f"Эскиз не создан: {exc}", op_id) from exc

        self._sketches[op_id] = entity
        self._sketch_plane_offset[op_id] = (plane, float(offset))

    @staticmethod
    def _xyz(result, op_id: str) -> tuple[float, float, float]:
        if len(result) == 4 and result[0] and all(math.isfinite(v) for v in result[1:]):
            return tuple(result[1:])
        raise DriverError("КОМПАС не вернул координаты или нормаль плоской грани", op_id)

    def _sketch_on_inspected_face(self, op_id, target_id, origin, angle):
        face = self._cast(self._inspection_topology[target_id], "IFace", op_id)
        if not face.IsPlanar:
            raise DriverError("Для эскиза выберите плоскую грань", op_id)
        sketch = self._cast(self._container(op_id).Sketchs.Add(), "ISketch", op_id)
        sketch.Plane = face
        if not sketch.Update():
            raise DriverError("КОМПАС отклонил эскиз на выбранной грани", op_id)
        if origin is not None:
            ok, x, y = sketch.GetPointProjectionToXY(*origin)
            if not ok or not sketch.SetLocation(x, y):
                raise DriverError("Не удалось установить начало координат эскиза", op_id)
        if angle:
            sketch.Angle = angle
        if (origin is not None or angle) and not sketch.Update():
            raise DriverError("КОМПАС отклонил расположение эскиза", op_id)
        start = self._xyz(sketch.GetPoint3D(0.0, 0.0), op_id)
        if origin is not None and math.dist(start, origin) > 1e-4:
            raise DriverError("origin должен лежать на плоскости выбранной грани", op_id)
        u = self._xyz(sketch.GetPoint3D(1.0, 0.0), op_id)
        v = self._xyz(sketch.GetPoint3D(0.0, 1.0), op_id)
        a, b, c = (u[i] - start[i] for i in range(3))
        d, e, f = (v[i] - start[i] for i in range(3))
        normal = self._xyz(face.GetNormal((face.ParamUMin + face.ParamUMax) / 2,
                                          (face.ParamVMin + face.ParamVMax) / 2), op_id)
        direction = sum(x * y for x, y in zip((b*f-c*e, c*d-a*f, a*e-b*d), normal))
        if abs(direction) < 0.5:
            raise DriverError("Не удалось определить направление внутрь тела", op_id)
        self._face_cut_directions[op_id] = "reverse" if direction > 0 else "normal"
        self._sketches[op_id] = sketch

    def _edit_sketch(self, sketch_id: str, op_id: str):
        entity = self._sketches.get(sketch_id)
        if entity is None:
            raise DriverError(f"Эскиз {sketch_id!r} не найден", op_id)
        frag = entity.BeginEdit()
        view = frag.ViewsAndLayersManager.Views.View(0)
        drawing = CastTo(view, "IDrawingContainer")
        return entity, drawing

    def _draw_line(self, drawing: Any, x1: float, y1: float, x2: float, y2: float, op_id: str) -> Any:
        seg = self._cast(drawing.LineSegments.Add(), "ILineSegment", op_id)
        seg.X1, seg.Y1, seg.X2, seg.Y2 = x1, y1, x2, y2
        seg.Style = K["style_main"]
        seg.Update()
        return seg

    def _draw_arc(
        self,
        drawing: Any,
        op_id: str,
        cx: float,
        cy: float,
        r: float,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
    ) -> None:
        arc = self._cast(drawing.Arcs.Add(), "IArc", op_id)
        arc.Xc, arc.Yc, arc.Radius = cx, cy, r
        arc.X1, arc.Y1, arc.X2, arc.Y2 = x1, y1, x2, y2
        cross = (x1 - cx) * (y2 - cy) - (y1 - cy) * (x2 - cx)
        arc.Direction = 0 if cross >= 0 else 1
        arc.Style = K["style_main"]
        arc.Update()

    def sketch_rectangle(
        self,
        op_id: str,
        *,
        sketch: str,
        width: float,
        height: float,
        center: tuple[float, float] = (0.0, 0.0),
        parameters: tuple[str, str] | None = None,
        expressions: tuple[str | None, str | None] = (None, None),
    ) -> None:
        entity, drawing = self._edit_sketch(sketch, op_id)
        cx, cy = center
        w, h = width / 2, height / 2
        pts = [(cx - w, cy - h), (cx + w, cy - h), (cx + w, cy + h), (cx - w, cy + h)]
        try:
            lines = []
            for i in range(4):
                x1, y1 = pts[i]
                x2, y2 = pts[(i + 1) % 4]
                lines.append(self._draw_line(drawing, x1, y1, x2, y2, op_id))
            if parameters:
                from .sketch_constraints import drive_rectangle
                drive_rectangle(drawing, lines, center, parameters, expressions, op_id)
        finally:
            entity.EndEdit()
            entity.Update()
        self._sketch_probe.setdefault(sketch, (cx + w, cy))

    def sketch_circle(
        self,
        op_id: str,
        *,
        sketch: str,
        diameter: float,
        center: tuple[float, float] = (0.0, 0.0),
        parameter: str | None = None,
        expression: str | None = None,
    ) -> None:
        entity, drawing = self._edit_sketch(sketch, op_id)
        try:
            circle = self._cast(drawing.Circles.Add(), "ICircle", op_id)
            circle.Xc, circle.Yc = center
            circle.Radius = diameter / 2
            circle.Style = K["style_main"]
            circle.Update()
            if parameter:
                from .sketch_constraints import drive_circle
                drive_circle(drawing, circle, parameter, expression, op_id)
        finally:
            entity.EndEdit()
            entity.Update()
        self._sketch_probe.setdefault(sketch, (center[0] + diameter / 2, center[1]))

    def sketch_require_defined(self, op_id: str, *, sketch: str) -> None:
        from .sketch_constraints import sketch_constraints_state

        entity = self._sketches.get(sketch)
        if entity is None:
            raise DriverError(f"Эскиз {sketch!r} не найден", op_id)
        state = sketch_constraints_state(entity)
        if state != "fully_defined":
            raise DriverError(f"Эскиз {sketch!r} не определён полностью: {state}", op_id)

    def sketch_line(
        self,
        op_id: str,
        *,
        sketch: str,
        points: Sequence[tuple[float, float]],
    ) -> None:
        if len(points) < 2:
            raise DriverError("Ломаная линия (sketch.line) требует минимум 2 точки", op_id)
        entity, drawing = self._edit_sketch(sketch, op_id)
        try:
            for i in range(len(points) - 1):
                x1, y1 = points[i]
                x2, y2 = points[i + 1]
                self._draw_line(drawing, x1, y1, x2, y2, op_id)
        finally:
            entity.EndEdit()
            entity.Update()
        self._sketch_probe.setdefault(
            sketch, ((points[0][0] + points[1][0]) / 2, (points[0][1] + points[1][1]) / 2)
        )

    def sketch_polygon(
        self,
        op_id: str,
        *,
        sketch: str,
        points: Sequence[tuple[float, float]],
    ) -> None:
        entity, drawing = self._edit_sketch(sketch, op_id)
        try:
            for i in range(len(points)):
                x1, y1 = points[i]
                x2, y2 = points[(i + 1) % len(points)]
                self._draw_line(drawing, x1, y1, x2, y2, op_id)
        finally:
            entity.EndEdit()
            entity.Update()
        self._sketch_probe.setdefault(
            sketch, ((points[0][0] + points[1][0]) / 2, (points[0][1] + points[1][1]) / 2)
        )

    def sketch_regular_polygon(
        self,
        op_id: str,
        *,
        sketch: str,
        sides: int = 6,
        diameter: float,
        inscribed: bool = False,
        center: tuple[float, float] = (0.0, 0.0),
        angle: float = 0.0,
    ) -> None:
        if sides < 3:
            raise DriverError("Правильный многоугольник требует минимум 3 стороны", op_id)
        entity, drawing = self._edit_sketch(sketch, op_id)
        cx, cy = center
        r_base = float(diameter) / 2.0
        # Для вписанной окружности (inscribed=True, под ключ S=diameter) радиус вершин R = r / cos(pi/n)
        r_vertex = r_base / math.cos(math.pi / sides) if inscribed else r_base
        a0 = math.radians(float(angle))
        pts = [
            (
                cx + r_vertex * math.cos(a0 + 2.0 * math.pi * i / sides),
                cy + r_vertex * math.sin(a0 + 2.0 * math.pi * i / sides),
            )
            for i in range(sides)
        ]
        try:
            # Строим замкнутым контуром из отрезков: это гарантирует предсказуемые вершины,
            # точные вертикальные рёбра для fillet(where="vertical") и совместимость с IExtrusion/ILoft
            for i in range(sides):
                x1, y1 = pts[i]
                x2, y2 = pts[(i + 1) % sides]
                self._draw_line(drawing, x1, y1, x2, y2, op_id)
        finally:
            entity.EndEdit()
            entity.Update()
        self._sketch_probe.setdefault(
            sketch, ((pts[0][0] + pts[1][0]) / 2, (pts[0][1] + pts[1][1]) / 2)
        )

    def sketch_arc(
        self,
        op_id: str,
        *,
        sketch: str,
        diameter: float,
        center: tuple[float, float] = (0.0, 0.0),
        start_angle: float = 0.0,
        end_angle: float = 180.0,
    ) -> None:
        entity, drawing = self._edit_sketch(sketch, op_id)
        cx, cy = center
        r = diameter / 2
        a1, a2 = math.radians(start_angle), math.radians(end_angle)
        try:
            self._draw_arc(
                drawing,
                op_id,
                cx,
                cy,
                r,
                cx + r * math.cos(a1),
                cy + r * math.sin(a1),
                cx + r * math.cos(a2),
                cy + r * math.sin(a2),
            )
        finally:
            entity.EndEdit()
            entity.Update()
        self._sketch_probe.setdefault(sketch, (cx + r, cy))

    def sketch_ellipse(
        self,
        op_id: str,
        *,
        sketch: str,
        width: float,
        height: float,
        center: tuple[float, float] = (0.0, 0.0),
        angle: float = 0.0,
    ) -> None:
        entity, drawing = self._edit_sketch(sketch, op_id)
        cx, cy = center
        try:
            el = self._cast(drawing.Ellipses.Add(), "IEllipse", op_id)
            el.Xc, el.Yc = cx, cy
            el.SemiAxisA, el.SemiAxisB = width / 2, height / 2
            if angle:
                el.Angle = float(angle)
            el.Style = K["style_main"]
            el.Update()
        finally:
            entity.EndEdit()
            entity.Update()
        self._sketch_probe.setdefault(sketch, (cx + width / 2, cy))

    def sketch_slot(
        self,
        op_id: str,
        *,
        sketch: str,
        length: float,
        width: float,
        center: tuple[float, float] = (0.0, 0.0),
        angle: float = 0.0,
    ) -> None:
        entity, drawing = self._edit_sketch(sketch, op_id)
        cx, cy = center
        r = width / 2
        arm = (length - width) / 2
        theta = math.radians(angle)
        dx, dy = math.cos(theta), math.sin(theta)
        px, py = -math.sin(theta), math.cos(theta)
        left = (cx - arm * dx, cy - arm * dy)
        right = (cx + arm * dx, cy + arm * dy)
        try:
            for sign in (1, -1):
                self._draw_line(
                    drawing,
                    left[0] + sign * r * px,
                    left[1] + sign * r * py,
                    right[0] + sign * r * px,
                    right[1] + sign * r * py,
                    op_id,
                )
            self._draw_arc(
                drawing,
                op_id,
                right[0],
                right[1],
                r,
                right[0] + r * px,
                right[1] + r * py,
                right[0] - r * px,
                right[1] - r * py,
            )
            self._draw_arc(
                drawing,
                op_id,
                left[0],
                left[1],
                r,
                left[0] - r * px,
                left[1] - r * py,
                left[0] + r * px,
                left[1] + r * py,
            )
        finally:
            entity.EndEdit()
            entity.Update()
        self._sketch_probe.setdefault(sketch, (right[0] + r * px, right[1] + r * py))

    def sketch_rounded_rect(
        self,
        op_id: str,
        *,
        sketch: str,
        width: float,
        height: float,
        radius: float,
        center: tuple[float, float] = (0.0, 0.0),
    ) -> None:
        entity, drawing = self._edit_sketch(sketch, op_id)
        cx, cy = center
        w, h, r = width / 2, height / 2, radius
        left, right = cx - w, cx + w
        bottom, top = cy - h, cy + h

        segments = [
            ((left + r, bottom), (right - r, bottom)),
            ((right, bottom + r), (right, top - r)),
            ((right - r, top), (left + r, top)),
            ((left, top - r), (left, bottom + r)),
        ]
        arcs = [
            ((right - r, bottom + r), (right - r, bottom), (right, bottom + r)),
            ((right - r, top - r), (right, top - r), (right - r, top)),
            ((left + r, top - r), (left + r, top), (left, top - r)),
            ((left + r, bottom + r), (left, bottom + r), (left + r, bottom)),
        ]
        try:
            for (x1, y1), (x2, y2) in segments:
                self._draw_line(drawing, x1, y1, x2, y2, op_id)
            for (ux, uy), (x1, y1), (x2, y2) in arcs:
                self._draw_arc(drawing, op_id, ux, uy, r, x1, y1, x2, y2)
        finally:
            entity.EndEdit()
            entity.Update()
        self._sketch_probe.setdefault(sketch, (right, cy))

    # ── 3D Формообразование ──────────────────────────────────────────────────

    def feature_extrude(
        self,
        op_id: str,
        *,
        sketch: str,
        depth: float,
        direction: str = "normal",
        mode: str = "new",
        profile: int | str = 0,
        depth2: float = 0.0,
        draft: float = 0.0,
        to_face: str | None = None,
        new_body: bool = False,
    ) -> None:
        part = self._require_part(op_id)
        entity = self._sketches.get(sketch)
        if entity is None:
            raise DriverError(f"Эскиз {sketch!r} не найден", op_id)
        if direction == "inward":
            if mode != "cut" or depth2 or sketch not in self._face_cut_directions:
                raise DriverError("inward доступно для одностороннего выреза из эскиза face_target", op_id)
            direction = self._face_cut_directions[sketch]

        kind = K["cut_extrusion"] if mode == "cut" else K["boss_extrusion"]
        # В КОМПАС-3D API7 у операции выреза (o3d_cutExtrusion) прямое направление
        # нормали (dtNormal) направлено навстречу нормали эскиза (-Z), а обратное
        # (dtReverse) — вдоль положительной нормали (+Z).
        if mode == "cut":
            dt, side = {
                "normal": (K["dtReverse"], False),
                "reverse": (K["dtNormal"], True),
                "symmetric": (K["dtMiddlePlane"], True),
            }[direction]
        else:
            dt, side = {
                "normal": (K["dtNormal"], True),
                "reverse": (K["dtReverse"], False),
                "symmetric": (K["dtMiddlePlane"], True),
            }[direction]

        draft_deg = abs(float(draft))
        draft_outward = float(draft) < 0.0
        stop = self._inspection_topology.get(to_face) if to_face else None
        if to_face and stop is None:
            raise DriverError("Возьмите опорную грань из свежего просмотра топологии", op_id)

        try:
            container = CastTo(part, "IModelContainer")
            raw = container.Extrusions.Add(kind)
            op = CastTo(raw, "IExtrusion")
            op.Sketch = entity
            if float(depth2) > 0.0:
                op.Direction = K["dtBoth"]
                op.SetSideParameters(side, K["etBlind"], float(depth), draft_deg, draft_outward, None)
                op.SetSideParameters(not side, K["etBlind"], float(depth2), draft_deg, draft_outward, None)
            else:
                op.Direction = dt
                end = K["etUpToSurfaceTo"] if to_face else K["etBlind"]
                accepted = op.SetSideParameters(side, end, float(depth), draft_deg, draft_outward, stop)
                if to_face and not accepted:
                    raise DriverError("КОМПАС отклонил окончание выреза до грани", op_id)
            if new_body:
                self._cast(raw, "IExtrusion1", op_id).OperationResult = 1  # ksOperationNewBody
            if not self._update(raw, op):
                raise DriverError("КОМПАС отказался строить выдавливание" + self._explain_error(raw, op), op_id)
        except DriverError:
            raise
        except Exception as exc:
            raise DriverError(f"Выдавливание не удалось: {exc}", op_id) from exc

        self._features[op_id] = op
        self._extrude_sketch[op_id] = sketch
        if not to_face and sketch in self._sketch_plane_offset:
            plane, offset = self._sketch_plane_offset[sketch]
            self._mark_support(
                op_id, plane=plane, offset=offset, depth=float(depth), direction=direction, depth2=float(depth2)
            )

    def feature_revolve(
        self,
        op_id: str,
        *,
        sketch: str,
        axis: str = "Z",
        angle: float = 360.0,
        mode: str = "new",
    ) -> None:
        part = self._require_part(op_id)
        entity = self._sketches.get(sketch)
        if entity is None:
            raise DriverError(f"Эскиз {sketch!r} не найден", op_id)

        axis_const = {"X": K["axisOX"], "Y": K["axisOY"], "Z": K["axisOZ"]}[axis]
        kind = K["cut_rotated"] if mode == "cut" else K["boss_rotated"]
        try:
            container = CastTo(part, "IModelContainer")
            axis_obj = part.DefaultObject(axis_const)
            raw = container.Rotateds.Add(kind)
            op = CastTo(raw, "IRotated")
            op.Profile = entity
            op.Axis = axis_obj
            op.SetAngle(True, float(angle))
            try:
                op.ToroidShapeType = True
            except Exception:
                pass
            ok = self._update(raw, op)
            if not ok or not bool(getattr(op, "Valid", True)):
                try:
                    op.ToroidShapeType = False
                except Exception:
                    pass
                ok = self._update(raw, op)
            if not ok:
                raise DriverError("КОМПАС отказался строить вращение" + self._explain_error(raw, op), op_id)
        except DriverError:
            raise
        except Exception as exc:
            raise DriverError(f"Вращение не удалось: {exc}", op_id) from exc

        self._features[op_id] = op
        self._extrude_sketch[op_id] = sketch

    def feature_loft(
        self,
        op_id: str,
        *,
        sketches: Sequence[str],
        mode: str = "new",
        guides: Sequence[str] = (),
        couplings: Sequence[Sequence[Sequence[float]]] = (),
        new_body: bool = False,
    ) -> None:
        part = self._require_part(op_id)
        sk_objs = []
        for s_id in sketches:
            sk = self._sketches.get(s_id)
            if sk is None:
                raise DriverError(f"Эскиз {s_id!r} для loft не найден", op_id)
            sk_objs.append(sk)

        if guides or couplings or new_body:
            raw = self._container(op_id).Lofts.Add(K["boss_loft"])
            op = self._cast(raw, "ILoft", op_id)
            op.Sketchs = sk_objs
            if guides:
                op.DirectionalLines = [self._features[key] for key in guides]
            if new_body:
                op.OperationResult = 1  # ksOperationNewBody
            for chain in couplings:
                coupling = op.AddCoupling()
                for index, point in enumerate(chain):
                    if not coupling.SetPoint(index, *point):
                        raise DriverError(f"Точка цепочки не задана на сечении {index + 1}", op_id)
            if not self._update(raw, op) or not self._cast(raw, "IModelObject", op_id).Valid:
                raise DriverError("КОМПАС отклонил loft" + self._explain_error(raw, op), op_id)
            self._features[op_id] = op
            return

        kind = K["cut_loft"] if mode == "cut" else K["base_loft"]
        built_op = None
        last_err = ""
        # 1. Пробуем через API7 ILoft
        try:
            container = CastTo(part, "IModelContainer")
            raw = container.Lofts.Add(kind)
            if raw is not None:
                op = CastTo(raw, "ILoft")
                op.Sketchs = sk_objs
                if self._update(raw, op) and bool(getattr(op, "Valid", True)):
                    built_op = op
        except Exception as exc:
            last_err = str(exc)

        # 2. Надёжный резерв через API5 (o3d_baseLoft=30 / o3d_cutLoft=32)
        if built_op is None:
            try:
                api5 = self._connect_api5()
                part5 = api5.TransferInterface(part, 1, 0)
                e = part5.NewEntity(kind)
                d = e.GetDefinition()
                d.SetLoftParam(False, False, True)
                sk_arr = d.Sketchs()
                for sk in sk_objs:
                    sk5 = api5.TransferInterface(sk, 1, 0)
                    sk_arr.Add(sk5)
                if not bool(e.Create()):
                    raise RuntimeError("API5 Loft Create() вернул False")
                part.RebuildModel(True)
                built_op = e
            except Exception as exc:
                raise DriverError(f"Операция по сечениям (loft) не удалась: {exc} ({last_err})", op_id) from exc

        self._features[op_id] = built_op

    def curve_spline3d(self, op_id: str, *, points) -> None:
        part = self._require_part(op_id)
        model = self._container(op_id)
        aux = self._cast(part, "IAuxiliaryGeomContainer", op_id)
        curve = self._cast(aux.Splines3D.Add(), "ISpline3D", op_id)
        for index, xyz in enumerate(points):
            point = self._cast(model.Points3D.Add(), "IPoint3D", op_id)
            point.X, point.Y, point.Z = xyz
            if not self._update(point):
                raise DriverError(f"КОМПАС отклонил точку кривой {index + 1}", op_id)
            vertex = curve.AddVertex(index)
            vertex.BuildingType = 0  # ksLBTByPoint
            vertex.AssociationVertex = point
        if not self._update(curve):
            raise DriverError("КОМПАС отклонил пространственный сплайн", op_id)
        self._features[op_id] = curve

    @staticmethod
    def result_bodies(feature) -> tuple:
        bodies = CastTo(feature, "IFeature7").ResultBodies
        if isinstance(bodies, (tuple, list)):
            return tuple(bodies)
        return (bodies,) if bodies is not None else ()

    def feature_boolean(self, op_id: str, *, base: str, tools: Sequence[str], operation: str) -> None:
        part = self._require_part(op_id)
        if self._doc.DocumentType != K["doc_part"]:
            raise DriverError("Булева операция доступна для тел детали", op_id)
        def identity(body):
            return int(CastTo(body, "IKompasAPIObject").Reference)

        current = {identity(body): body for body in self.result_bodies(part)}
        references = []
        for key in (base, *tools):
            target = self._inspection_topology.get(key)
            candidates = (target,) if target is not None else self.result_bodies(self._features[key])
            matching = {identity(body) for body in candidates} & current.keys()
            if len(matching) != 1:
                raise DriverError(f"Цель {key!r} должна указывать на одно действующее тело", op_id)
            references.append(matching.pop())
        if len(set(references)) != len(references):
            raise DriverError("Булева операция требует разных тел", op_id)

        raw = self._container(op_id).Booleans.Add()
        op = self._cast(raw, "IBoolean", op_id)
        op.BooleanType = {"intersect": 1, "subtract": 2, "union": 3}[operation]
        op.BaseObject = current[references[0]]
        op.ModifyObjects = [current[key] for key in references[1:]]
        op.SaveCopyBaseObject = False
        op.SaveCopyModifyObjects = False
        if not self._update(raw, op) or not self._cast(raw, "IModelObject", op_id).Valid:
            raise DriverError("КОМПАС отклонил булеву операцию" + self._explain_error(raw, op), op_id)
        self._features[op_id] = op

    def feature_sweep(
        self,
        op_id: str,
        *,
        profile: str,
        path: str,
        mode: str = "new",
    ) -> None:
        part = self._require_part(op_id)
        prof_obj = self._sketches.get(profile)
        if prof_obj is None:
            raise DriverError(f"Эскиз сечения {profile!r} для sweep не найден", op_id)
        path_obj = self._sketches.get(path)
        if path_obj is None:
            raise DriverError(f"Эскиз траектории {path!r} для sweep не найден", op_id)

        kind = K["cut_evolution"] if mode == "cut" else K["base_evolution"]
        built_op = None
        last_err = ""
        # 1. Пробуем через API5 (проверенный способ из recipes §6 с PathPartArray)
        try:
            api5 = self._connect_api5()
            part5 = api5.TransferInterface(part, 1, 0)
            prof5 = api5.TransferInterface(prof_obj, 1, 0)
            path5 = api5.TransferInterface(path_obj, 1, 0)
            e = part5.NewEntity(kind)
            d = e.GetDefinition()
            d.SetSketch(prof5)
            d.PathPartArray().Add(path5)
            d.sketchShiftType = 2
            if bool(e.Create()):
                part.RebuildModel(True)
                built_op = e
        except Exception as exc:
            last_err = str(exc)

        # 2. Пробуем через API7 IEvolution
        if built_op is None:
            try:
                container = CastTo(part, "IModelContainer")
                raw = container.Evolutions.Add(kind)
                op = CastTo(raw, "IEvolution")
                op.Sketch = prof_obj
                op.SketchShiftType = 2
                for attr in ("PathObjects", "Path", "Edges"):
                    try:
                        setattr(op, attr, [path_obj])
                        break
                    except Exception:
                        pass
                if self._update(raw, op) and bool(getattr(op, "Valid", True)):
                    built_op = op
            except Exception as exc:
                raise DriverError(
                    f"Кинематическая операция (sweep) не удалась: {exc} ({last_err})", op_id
                ) from exc

        if built_op is None:
            raise DriverError(f"Кинематическая операция (sweep) не удалась ({last_err})", op_id)
        self._features[op_id] = built_op

    def feature_hole(
        self,
        op_id: str,
        *,
        diameter: float,
        depth: float | None = None,
        plane: str = "XY",
        offset: float = 0.0,
        on_face_of: str | None = None,
        face: str = "top",
        center: tuple[float, float] = (0.0, 0.0),
        counterbore_diameter: float | None = None,
        counterbore_depth: float | None = None,
    ) -> None:
        through = depth is None
        ops_built = []
        try:
            if counterbore_diameter and counterbore_depth:
                ops_built.append(
                    self._drill(
                        op_id,
                        "cb",
                        plane,
                        offset,
                        on_face_of,
                        face,
                        counterbore_diameter,
                        counterbore_depth,
                        center,
                        through=False,
                    )
                )
            ops_built.append(
                self._drill(
                    op_id,
                    "h",
                    plane,
                    offset,
                    on_face_of,
                    face,
                    diameter,
                    depth or 0.0,
                    center,
                    through=through,
                )
            )
        except DriverError:
            raise
        except Exception as exc:
            raise DriverError(f"Отверстие не удалось просверлить: {exc}", op_id) from exc
        self._features[op_id] = ops_built[-1]

    def _drill(
        self,
        op_id: str,
        tag: str,
        plane: str,
        offset: float,
        on_face_of: str | None,
        face: str,
        diameter: float,
        depth: float,
        center: tuple[float, float],
        *,
        through: bool,
    ) -> Any:
        sk_id = f"{op_id}:{tag}"
        self.sketch_create(sk_id, plane=plane, offset=offset, on_face_of=on_face_of, face=face)
        self.sketch_circle(sk_id, sketch=sk_id, diameter=diameter, center=center)

        container = self._container(op_id)
        raw = container.Extrusions.Add(K["cut_extrusion"])
        op = self._cast(raw, "IExtrusion", op_id)
        op.Sketch = self._sketches[sk_id]
        # Если сверлим с верхней грани (face="top" при on_face_of или offset > 0),
        # материал находится в направлении -Z (для cut_extrusion это dtNormal, side=True).
        # Если сверлим от базовой плоскости XY (offset == 0, on_face_of is None),
        # материал находится в направлении +Z (для cut_extrusion это dtReverse, side=False).
        into_minus_z = (on_face_of is not None and face == "top") or (on_face_of is None and offset > 0)
        end_type = K["etThroughAll"] if through else K["etBlind"]

        if through and on_face_of is None:
            # Для сквозного отверстия от конструктивной плоскости режем в обе стороны (dtBoth),
            # чтобы гарантированно пройти сквозь симметричное или смещённое тело.
            op.Direction = K["dtBoth"]
            op.SetSideParameters(True, K["etThroughAll"], 0.0, 0.0, False, None)
            op.SetSideParameters(False, K["etThroughAll"], 0.0, 0.0, False, None)
            if self._update(raw, op) and bool(getattr(op, "Valid", True)):
                return op

        op.Direction = K["dtNormal"] if into_minus_z else K["dtReverse"]
        op.SetSideParameters(into_minus_z, end_type, float(depth), 0.0, False, None)
        if self._update(raw, op) and bool(getattr(op, "Valid", True)):
            return op

        # Автоматический разворот направления, если тело находится по другую сторону эскиза
        alt_side = not into_minus_z
        op.Direction = K["dtNormal"] if alt_side else K["dtReverse"]
        op.SetSideParameters(alt_side, end_type, float(depth), 0.0, False, None)
        if self._update(raw, op) and bool(getattr(op, "Valid", True)):
            return op

        if through:
            op.Direction = K["dtBoth"]
            op.SetSideParameters(True, K["etThroughAll"], 0.0, 0.0, False, None)
            op.SetSideParameters(False, K["etThroughAll"], 0.0, 0.0, False, None)
            if self._update(raw, op):
                return op

        raise DriverError("КОМПАС отказался сверлить отверстие" + self._explain_error(raw, op), op_id)

    # ── Массивы ──────────────────────────────────────────────────────────────

    def _require_feature(self, op_id: str, of: str) -> Any:
        feat = self._features.get(of)
        if feat is None:
            raise DriverError(f"Исходная операция {of!r} не найдена для размножения", op_id)
        return feat

    def _build_pattern(self, op_id: str, kind_key: str, interface: str, configure_fn) -> Any:
        container = self._container(op_id)
        raw = container.FeaturePatterns.Add(K[kind_key])
        if raw is None:
            raise DriverError(f"Массив {kind_key} не создаётся текущей сборкой КОМПАС", op_id)
        pattern = self._cast(raw, interface, op_id)
        configure_fn(pattern)
        if not self._update(raw, pattern):
            raise DriverError(
                f"КОМПАС отказался строить массив {kind_key}" + self._explain_error(raw, pattern), op_id
            )
        if not bool(getattr(pattern, "Valid", True)):
            raise DriverError(
                f"Массив {kind_key} построился, но помечен вырожденным" + self._explain_error(raw, pattern),
                op_id,
            )
        self._features[op_id] = pattern
        return pattern

    def feature_pattern_circular(
        self,
        op_id: str,
        *,
        of: str,
        count: int,
        axis: str = "Z",
        angle: float = 360.0,
    ) -> None:
        source_op = self._require_feature(op_id, of)
        axis_obj = self._require_part(op_id).DefaultObject(K[f"axisO{axis}"])
        full_circle = abs(angle - 360.0) < 1e-9

        def configure(pat):
            pat.InitialObjects = [source_op]
            pat.Axis = axis_obj
            pat.Count1 = 1
            pat.Step1 = 0.0
            pat.Count2 = int(count)
            pat.Step2 = float(angle) / (count if full_circle else max(count - 1, 1))
            pat.SaveInitialOrientation = True
            for attr, val in (("BuildingType", K["ksCPSaveAll"]), ("GeometryPattern", False)):
                try:
                    setattr(pat, attr, val)
                except Exception:
                    pass

        self._build_pattern(op_id, "circular_pattern", "ICircularPattern", configure)

    def feature_pattern_linear(
        self,
        op_id: str,
        *,
        of: str,
        count: int,
        step: float,
        axis: str = "X",
        count2: int = 1,
        step2: float = 0.0,
        axis2: str = "Y",
    ) -> None:
        source_op = self._require_feature(op_id, of)
        part = self._require_part(op_id)

        def configure(pat):
            pat.InitialObjects = [source_op]
            pat.Axis1 = part.DefaultObject(K[f"axisO{axis}"])
            pat.Count1 = int(count)
            pat.Step1 = float(step)
            pat.Direction1 = True
            if count2 > 1:
                pat.Axis2 = part.DefaultObject(K[f"axisO{axis2}"])
                pat.Count2 = int(count2)
                pat.Step2 = float(step2)
                pat.Direction2 = True
            else:
                pat.Count2 = 1
            for attr, val in (("BuildingType", K["ksLPSaveAll"]), ("GeometryPattern", False)):
                try:
                    setattr(pat, attr, val)
                except Exception:
                    pass

        self._build_pattern(op_id, "linear_pattern", "ILinearPattern", configure)

    def feature_mirror(self, op_id: str, *, of: str, plane: str = "YZ", offset: float = 0.0) -> None:
        source_op = self._require_feature(op_id, of)
        part = self._require_part(op_id)
        plane_obj = part.DefaultObject(K[_PLANE_KEY[plane]])
        if offset:
            plane_obj = self._offset_plane(plane_obj, float(offset), op_id)

        def configure(pat):
            pat.InitialObjects = [source_op]
            pat.Plane = plane_obj
            pat.SaveInitialObjects = True

        self._build_pattern(op_id, "mirror_pattern", "IMirrorPattern", configure)

    def feature_mirror_body(self, op_id: str, *, plane: str = "YZ", offset: float = 0.0) -> None:
        part = self._require_part(op_id)
        plane_obj = part.DefaultObject(K[_PLANE_KEY[plane]])
        if offset:
            plane_obj = self._offset_plane(plane_obj, float(offset), op_id)

        # 1. Пробуем через API5 (o3d_mirrorAllOperation = 49, recipes §5)
        try:
            api5 = self._connect_api5()
            part5 = api5.TransferInterface(part, 1, 0)
            plane5 = api5.TransferInterface(plane_obj, 1, 0)
            e = part5.NewEntity(K["mirror_all"])
            d = e.GetDefinition()
            d.SetPlane(plane5)
            if bool(e.Create()):
                part.RebuildModel(True)
                self._features[op_id] = e
                return
        except Exception:
            pass

        # 2. Резерв через API7 FeaturePatterns.Add(49)
        def configure(pat):
            pat.Plane = plane_obj
            try:
                pat.SaveInitialObjects = True
            except Exception:
                pass

        self._build_pattern(op_id, "mirror_all", "IMirrorPattern", configure)

    # ── Скругления, фаски, оболочка, рёбра, уклон ────────────────────────────

    @staticmethod
    def _edge_endpoints(edge_raw: Any) -> tuple[tuple[float, float, float], tuple[float, float, float]] | None:
        try:
            edge = CastTo(edge_raw, "IEdge")
            p1 = edge.GetPoint(True)
            p2 = edge.GetPoint(False)
        except Exception:
            return None
        if not p1 or not p2:
            return None
        v1 = list(p1)
        v2 = list(p2)
        c1 = v1[-3:] if len(v1) >= 3 else None
        c2 = v2[-3:] if len(v2) >= 3 else None
        if not c1 or not c2:
            return None
        return (float(c1[0]), float(c1[1]), float(c1[2])), (float(c2[0]), float(c2[1]), float(c2[2]))

    @staticmethod
    def _split_normal_uv(plane: str, pt: tuple[float, float, float]) -> tuple[float, float, float]:
        x, y, z = pt
        if plane == "XY":
            return z, x, y
        if plane == "XZ":
            return y, x, z
        return x, y, z  # YZ

    def _faces_at_coord(self, op_id: str, support: FaceSupport, u: float, v: float, coord: float) -> list:
        part = self._require_part(op_id)
        place = {
            "XY": lambda n: (u, v, n),
            "XZ": lambda n: (u, n, v),
            "YZ": lambda n: (n, u, v),
        }[support.plane]
        x, y, z = place(coord)
        try:
            found = part.FindObjectsByPointEx(x, y, z, True, 0.1)
        except Exception:
            found = ()
        faces = [CastTo(obj, "IFace") for obj in (found or ()) if getattr(obj, "ModelObjectType", None) == K["face"]]
        if faces:
            return faces

        # Координатный резерв: ищем плоские грани тела, лежащие на высоте coord (pitfalls #64)
        try:
            container = CastTo(part, "IModelContainer")
            all_faces = container.Objects(K["face"])
            if not isinstance(all_faces, (list, tuple)):
                all_faces = [all_faces] if all_faces is not None else []
        except Exception:
            all_faces = []

        matched = []
        for f_raw in all_faces:
            try:
                f = CastTo(f_raw, "IFace")
                if not getattr(f, "IsPlanar", True):
                    continue
                lim = f.LimitingEdges
                edges = list(lim) if isinstance(lim, tuple) else ([lim] if lim is not None else [])
                if not edges:
                    continue
                normals = []
                for e in edges:
                    pts = self._edge_endpoints(e)
                    if pts:
                        n1, _, _ = self._split_normal_uv(support.plane, pts[0])
                        n2, _, _ = self._split_normal_uv(support.plane, pts[1])
                        normals.extend((n1, n2))
                if normals and all(abs(n - coord) < 0.2 for n in normals):
                    matched.append(f)
            except Exception:
                continue
        if matched:
            return matched

        raise DriverError(
            f"Грань не найдена на координате {coord:g} (точка ({x:g}, {y:g}, {z:g}))", op_id
        )

    def _resolve_faces(self, op_id: str, selector: EdgeSelector | Any) -> list:
        support = self._supports.get(selector.of)
        if support is None:
            raise DriverError(
                f"Операция {selector.of!r} не оставила плоской грани, выбирать грани не на чем", op_id
            )
        sketch_id = self._extrude_sketch.get(selector.of)
        u, v = self._sketch_probe.get(sketch_id, (0.0, 0.0))  # type: ignore[arg-type]
        collected: list = []
        if selector.where in ("top", "all", "horizontal"):
            collected += self._faces_at_coord(op_id, support, u, v, support.top)
        if selector.where in ("bottom", "all", "horizontal"):
            collected += self._faces_at_coord(op_id, support, u, v, support.bottom)
        return collected

    def _resolve_edges(self, op_id: str, edges: EdgeSelector | Any) -> list:
        part = self._require_part(op_id)
        support = self._supports.get(edges.of)
        if support is None:
            raise DriverError(
                f"Операция {edges.of!r} не оставила плоской грани, выбирать рёбра не на чем", op_id
            )
        if edges.where not in ("top", "bottom", "all", "horizontal", "vertical"):
            raise DriverError(
                f"Выбор рёбер where={edges.where!r} не поддержан (доступны top, bottom, all, horizontal, vertical)",
                op_id,
            )

        sketch_id = self._extrude_sketch.get(edges.of)
        u, v = self._sketch_probe.get(sketch_id, (0.0, 0.0))  # type: ignore[arg-type]

        def edges_at_coord(coord: float) -> list:
            faces = self._faces_at_coord(op_id, support, u, v, coord)
            out: list = []
            for f in faces:
                lim = f.LimitingEdges
                out.extend(list(lim) if isinstance(lim, tuple) else ([lim] if lim is not None else []))
            return out

        if edges.where == "vertical":
            try:
                container = CastTo(part, "IModelContainer")
                all_faces = container.Objects(K["face"])
                if not isinstance(all_faces, (list, tuple)):
                    all_faces = [all_faces] if all_faces is not None else []
            except Exception as exc:
                raise DriverError(f"Не удалось получить грани тела для поиска вертикальных рёбер: {exc}", op_id) from exc

            n_min = min(support.bottom, support.top)
            n_max = max(support.bottom, support.top)
            vertical_edges: list = []
            seen_midpoints: set[tuple[float, float, float]] = set()
            for f_raw in all_faces:
                try:
                    f = CastTo(f_raw, "IFace")
                    lim = f.LimitingEdges
                    f_edges = list(lim) if isinstance(lim, tuple) else ([lim] if lim is not None else [])
                except Exception:
                    continue
                for e_raw in f_edges:
                    try:
                        edge = CastTo(e_raw, "IEdge")
                        if not getattr(edge, "IsStraight", True):
                            continue
                    except Exception:
                        edge = e_raw
                    pts = self._edge_endpoints(e_raw)
                    if not pts:
                        continue
                    p1, p2 = pts
                    n1, u1, v1 = self._split_normal_uv(support.plane, p1)
                    n2, u2, v2 = self._split_normal_uv(support.plane, p2)
                    if abs(u1 - u2) < 0.15 and abs(v1 - v2) < 0.15:
                        lo, hi = min(n1, n2), max(n1, n2)
                        if abs(lo - n_min) < 0.5 and abs(hi - n_max) < 0.5 and (hi - lo) > 0.2:
                            mid = (
                                round((p1[0] + p2[0]) / 2, 2),
                                round((p1[1] + p2[1]) / 2, 2),
                                round((p1[2] + p2[2]) / 2, 2),
                            )
                            if mid not in seen_midpoints:
                                seen_midpoints.add(mid)
                                vertical_edges.append(e_raw)
            if not vertical_edges:
                raise DriverError(
                    f"Вертикальные рёбра операции {edges.of!r} в диапазоне [{n_min:g}, {n_max:g}] не найдены",
                    op_id,
                )
            return vertical_edges

        collected: list = []
        if edges.where in ("top", "all", "horizontal"):
            collected += edges_at_coord(support.top)
        if edges.where in ("bottom", "all", "horizontal"):
            collected += edges_at_coord(support.bottom)
        return collected

    def feature_fillet(self, op_id: str, *, edges: EdgeSelector | Any, radius: float) -> None:
        if isinstance(edges, InspectedEdges):
            base_edges = [self._inspection_topology[key] for key in edges.target_ids]
        else:
            base_edges = self._resolve_edges(op_id, edges)
        container = self._container(op_id)
        try:
            raw = container.Fillets.Add()
            fillet = self._cast(raw, "IFillet", op_id)
            fillet.BaseObjects = base_edges
            fillet.Radius1 = float(radius)
            if not self._update(raw, fillet):
                raise DriverError("КОМПАС отказался строить скругление" + self._explain_error(raw, fillet), op_id)
        except DriverError:
            raise
        except Exception as exc:
            raise DriverError(f"Скругление не удалось: {exc}", op_id) from exc
        self._features[op_id] = fillet

    def feature_chamfer(
        self, op_id: str, *, edges: EdgeSelector | Any, distance: float, angle: float = 45.0
    ) -> None:
        base_edges = self._resolve_edges(op_id, edges)
        container = self._container(op_id)
        try:
            raw = container.Chamfers.Add()
            chamfer = self._cast(raw, "IChamfer", op_id)
            chamfer.BaseObjects = base_edges
            chamfer.Distance1 = float(distance)
            try:
                chamfer.Angle = float(angle)
                chamfer.ChamferType = 0
            except Exception:
                pass
            if not self._update(raw, chamfer):
                raise DriverError("КОМПАС отказался строить фаску" + self._explain_error(raw, chamfer), op_id)
        except DriverError:
            raise
        except Exception as exc:
            raise DriverError(f"Фаска не удалась: {exc}", op_id) from exc
        self._features[op_id] = chamfer

    def feature_shell(self, op_id: str, *, thickness: float, open_faces: EdgeSelector | Any | None = None) -> None:
        faces = self._resolve_faces(op_id, open_faces) if open_faces else []
        container = self._container(op_id)
        try:
            raw = container.AddObject(K["shell"])
            shell = self._cast(raw, "IShell", op_id)
            shell.Thickness = float(thickness)
            try:
                shell.ThinType = True
            except Exception:
                pass
            if faces:
                try:
                    shell.Faces = faces
                except Exception:
                    shell.BaseObjects = faces
            if not self._update(raw, shell):
                raise DriverError("КОМПАС отказался строить оболочку" + self._explain_error(raw, shell), op_id)
        except DriverError:
            raise
        except Exception as exc:
            raise DriverError(f"Оболочка не удалась: {exc}", op_id) from exc
        self._features[op_id] = shell

    def feature_rib(self, op_id: str, *, sketch: str, thickness: float, symmetric: bool = True) -> None:
        sk = self._sketches.get(sketch)
        if sk is None:
            raise DriverError(f"Эскиз {sketch!r} не найден", op_id)
        container = self._container(op_id)
        try:
            raw = container.AddObject(K["rib"])
            rib = self._cast(raw, "IRib", op_id)
            rib.Sketch = sk
            rib.Thickness1 = float(thickness)
            rib.MiddlePlane = bool(symmetric)
            if not self._update(raw, rib):
                raise DriverError("КОМПАС отказался строить ребро" + self._explain_error(raw, rib), op_id)
        except DriverError:
            raise
        except Exception as exc:
            raise DriverError(f"Ребро жёсткости не удалось: {exc}", op_id) from exc
        self._features[op_id] = rib

    def feature_draft(
        self, op_id: str, *, faces: EdgeSelector | Any, angle: float, neutral_plane: str = "XY"
    ) -> None:
        face_objs = self._resolve_faces(op_id, faces)
        part = self._require_part(op_id)
        container = self._container(op_id)
        try:
            raw = container.AddObject(K["incline"])
            draft = self._cast(raw, "IIncline", op_id)
            try:
                draft.Faces = face_objs
            except Exception:
                draft.BaseObjects = face_objs
            draft.NeutralPlane = part.DefaultObject(K[_PLANE_KEY[neutral_plane]])
            draft.Angle = float(angle)
            if not self._update(raw, draft):
                raise DriverError("КОМПАС отказался строить уклон" + self._explain_error(raw, draft), op_id)
        except DriverError:
            raise
        except Exception as exc:
            raise DriverError(f"Уклон не удался: {exc}", op_id) from exc
        self._features[op_id] = draft

    # ── Измерения и диагностика геометрии ────────────────────────────────────

    def _bbox(self, part=None) -> BBox | None:
        model = self._part if part is None else part
        if model is None:
            return None
        try:
            res = model.GetGabarit(False, True)
        except Exception:
            return None
        if not res:
            return None
        values = list(res)
        if len(values) == 7:
            ok, *coords = values
            if not ok:
                return None
        elif len(values) == 6:
            coords = values
        else:
            return None
        x1, y1, z1, x2, y2, z2 = (float(v) for v in coords)
        if any(not math.isfinite(value) or abs(value) >= 1e299 for value in (x1, y1, z1, x2, y2, z2)):
            return None
        return BBox(
            min=(min(x1, x2), min(y1, y2), min(z1, z2)),
            max=(max(x1, x2), max(y1, y2), max(z1, z2)),
        )

    @staticmethod
    def _prop(obj: Any, name: str) -> float | None:
        try:
            val = getattr(obj, name)
        except Exception:
            return None
        return float(val) if isinstance(val, (int, float)) else None

    def _mass_props(self) -> Any | None:
        part = self._part
        if part is None:
            return None
        try:
            part.RebuildModel(True)
        except Exception:
            pass
        try:
            if self._doc is not None:
                try:
                    self._doc.RebuildDocument()
                except Exception:
                    pass
                part = self._doc.TopPart
                self._part = part
        except Exception:
            part = self._part

        try:
            mp = CastTo(part, "IMassInertiaParam7")
            mp.Calculate()
            return mp
        except Exception:
            return None

    def _broken_ops(self) -> tuple[str, ...] | None:
        if not self._features:
            return ()
        bad: list[str] = []
        checked = 0
        for op_id, feat in self._features.items():
            try:
                valid = bool(CastTo(feat, "IModelObject").Valid)
            except Exception:
                try:
                    valid = bool(feat.Valid)
                except Exception:
                    continue
            checked += 1
            if not valid:
                bad.append(op_id)
        return tuple(bad) if checked else None

    def _body_count(self) -> int | None:
        try:
            # Bodies are results of the part, not always members of Objects().
            return len(self.result_bodies(self._part))
        except Exception:
            pass
        try:
            container = CastTo(self._part, "IModelContainer")
            try:
                objs = container.GetObjects(K["body"])
            except AttributeError:
                prop = container.Objects
                objs = prop(K["body"]) if callable(prop) else prop[K["body"]]
        except Exception:
            return 1 if self._features else 0
        try:
            return len(list(objs)) if objs is not None else 0
        except TypeError:
            return 1 if objs is not None else 0

    def measure(self) -> Measurements:
        if self._part is None:
            return Measurements(bodies=0, source="kompas-api7")

        mp = self._mass_props()
        mass = (self._prop(mp, "CalculateMass") or self._prop(mp, "Mass")) if mp else None
        density = self._prop(mp, "Density") if mp else None
        area = self._prop(mp, "Area") if mp else None
        raw_vol = self._prop(mp, "Volume") if mp else None

        if mass and density:
            volume = mass / density * CM3_TO_MM3
        elif raw_vol is not None and raw_vol > 0:
            volume = raw_vol * CM3_TO_MM3
        else:
            volume = None

        inertia = None
        if mp is not None:
            principal = [self._prop(mp, name) for name in ("Jx0", "Jy0", "Jz0")]
            if all(v is not None for v in principal):
                inertia = tuple(sorted(round(float(v), 3) for v in principal))  # type: ignore[assignment]

        is_assembly = getattr(self._doc, "DocumentType", K["doc_part"]) == K["doc_assembly"]
        parts_count = None
        if is_assembly:
            try:
                parts_count = int(self._part.Parts.Count)
            except Exception:
                parts_count = None

        return Measurements(
            bbox=self._bbox(),
            volume_mm3=volume,
            area_mm2=area,
            mass_g=mass if mass is not None else self._prop(self._part, "Mass"),
            bodies=parts_count if is_assembly and parts_count is not None else self._body_count(),
            parts=parts_count,
            broken_operations=self._broken_ops(),
            inertia=inertia,
            source=f"kompas-api7 {self.cad_version}".strip(),
        )

    def close_current(self) -> None:
        if self._doc is not None:
            try:
                self._doc.Close(0)
            except Exception:
                pass
            self._doc = None
            self._part = None
        self._components.clear()

    # ── Контрольные точки (Checkpoints) ──────────────────────────────────────

    def checkpoint(self) -> str:
        if self._doc is None:
            return ""
        self._n += 1
        token = f"cp{self._n}"
        path = self.workdir / f".{self.document}.{token}.m3d"
        try:
            self._doc.SaveAs(str(path))
        except Exception:
            return ""
        self._checkpoints[token] = path
        return token

    def restore(self, token: str) -> None:
        path = self._checkpoints.get(token)
        if path is None or not path.exists() or self._app is None:
            return
        try:
            if self._doc is not None:
                self._doc.Close(0)
            doc = self._app.Documents.Open(str(path), self.visible, False)
            try:
                doc = CastTo(doc, "IKompasDocument3D")
            except Exception:
                pass
            self._doc = doc
            self._part = doc.TopPart
        except Exception as exc:
            log.error("Откат к контрольной точке %s не удался: %s", token, exc)
