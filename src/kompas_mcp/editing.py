"""Inspection and checked in-place edits of existing KOMPAS parts.

All methods run on the server's COM worker. Feature handles are valid only for
the latest inspection; documents are never saved or replaced by an edit.
"""

from __future__ import annotations

import hashlib
import json
import math
import uuid
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .driver import CastTo, DriverError, K, KompasDriver
from .schemas import Expectation, Measurements, check_expectation


class ExtrusionEdit(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    feature_id: str = Field(min_length=1)
    depth: float = Field(gt=0)
    side: Literal["normal", "reverse"] = "normal"
    expected_bbox: tuple[float, float, float]
    expected_volume: float | None = Field(default=None, gt=0)

    @field_validator("expected_bbox")
    @classmethod
    def positive_sizes(cls, values):
        if any(v <= 0 for v in values):
            raise ValueError("Все ожидаемые габариты должны быть положительными")
        return values


def _items(value: Any) -> list[Any]:
    """COM collections may return a singleton dispatch instead of SAFEARRAY."""
    if value is None:
        return []
    return list(value) if isinstance(value, (list, tuple)) else [value]


def _optional(obj: Any, name: str, default=None):
    try:
        return getattr(obj, name)
    except Exception:
        return default


def _indexed(obj: Any, name: str, index: bool):
    # pywin32 exposes indexed properties differently with/without makepy.
    try:
        return getattr(obj, "Get" + name)(index)
    except AttributeError:
        value = getattr(obj, name)
        return value(index) if callable(value) else value[index]


class ModelEditor:
    def __init__(self, driver: KompasDriver):
        self.driver = driver
        self._handles: dict[str, dict[str, Any]] = {}
        self._revision = ""
        self._document = ()
        self._bound_doc = None

    @staticmethod
    def _document_key(doc) -> tuple:
        return (str(doc.PathName), str(doc.Name), int(doc.DocumentType), _optional(doc, "Reference"))

    def _clear_builder_handles(self):
        # Geometry from an edited/reopened model invalidates builder face data.
        for name in ("_sketches", "_features", "_components", "_sketch_plane_offset", "_extrude_sketch", "_sketch_probe", "_supports"):
            getattr(self.driver, name).clear()

    def _attach(self, filename: str):
        app = self.driver.connect()
        if filename:
            path = Path(filename)
            if not path.is_absolute():
                path = self.driver.workdir / path
            path = path.resolve()
            if path.suffix.lower() != ".m3d" or not path.is_file():
                raise DriverError(f"Не найдена существующая деталь .m3d: {path}")
            doc = None
            for i in range(int(app.Documents.Count)):
                existing = app.Documents.Item(i)
                if str(existing.PathName).casefold() == str(path).casefold():
                    doc = existing
                    break
            if doc is None:
                doc = app.Documents.Open(str(path), self.driver.visible, False)
            if doc is not None:
                doc.Active = True
        else:
            doc = app.ActiveDocument
        if doc is None or int(doc.DocumentType) != K["doc_part"]:
            raise DriverError("Откройте деталь .m3d: редактирование сборок пока не поддерживается")
        doc = CastTo(doc, "IKompasDocument3D")
        key = self._document_key(doc)
        try:
            previous_key = self._document_key(self.driver._doc)
        except Exception:
            previous_key = None  # the user may have closed the previous document
        if key != previous_key:
            self._clear_builder_handles()
        self.driver._doc, self.driver._part = doc, doc.TopPart
        return doc

    def _extrusion(self, raw, kind):
        return CastTo(raw, "ICutExtrusion" if kind == K["cut_extrusion"] else "IExtrusion")

    def _feature_info(self, raw, path: str) -> dict:
        feature = CastTo(raw, "IFeature7")
        # FeatureType describes the tree wrapper (often 105), not the operation.
        try:
            kind = int(CastTo(raw, "IModelObject").ModelObjectType)
        except Exception:
            kind = int(feature.FeatureType)
        info = {
            "tree_path": path,
            "name": str(feature.Name),
            "type": kind,
            "valid": _optional(feature, "Valid"),
            "error": _optional(feature, "ObjectError"),
            "excluded": _optional(feature, "Excluded"),
            "update_stamp": _optional(feature, "UpdateStamp"),
            "editable_sides": [],
        }
        if kind in (K["boss_extrusion"], K["cut_extrusion"]):
            extrusion = self._extrusion(raw, kind)
            direction = int(extrusion.Direction)
            info["parameters"] = {"direction": direction}
            for normal, label in ((True, "normal"), (False, "reverse")):
                try:
                    parameters = {
                        "depth": float(_indexed(extrusion, "Depth", normal)),
                        "end_type": int(_indexed(extrusion, "ExtrusionType", normal)),
                        "draft": float(_indexed(extrusion, "DraftValue", normal)),
                        "draft_outward": bool(_indexed(extrusion, "DraftOutward", normal)),
                    }
                    info["parameters"][label] = parameters
                    active = direction == K["dtBoth"] or direction == (K["dtNormal"] if normal else K["dtReverse"])
                    if active and parameters["end_type"] == K["etBlind"] and not info["excluded"]:
                        info["editable_sides"].append(label)
                except Exception as exc:
                    info["parameters"][label] = {"unavailable": str(exc)}
        return info

    def _scan(self) -> list[tuple[dict, Any]]:
        root = CastTo(self.driver._part, "IFeature7")
        result = []
        seen = set()

        def visit(parent, prefix="", level=0):
            if level > 12:
                raise DriverError("Слишком глубокое дерево: просмотр прерван")
            for i, raw in enumerate(_items(parent.SubFeatures(0, True, True)), 1):
                path = f"{prefix}.{i}" if prefix else str(i)
                feature = CastTo(raw, "IFeature7")
                # Same feature may appear in several presentation branches.
                try:
                    identity = ("reference", CastTo(raw, "IKompasAPIObject").Reference)
                except Exception:
                    identity = ("path", path)
                if identity in seen:
                    continue
                seen.add(identity)
                result.append((self._feature_info(raw, path), raw))
                if len(result) > 1000:
                    raise DriverError("Более 1000 элементов: просмотр прерван")
                visit(feature, path, level + 1)

        visit(root)
        return result

    @staticmethod
    def _fingerprint(rows) -> str:
        return hashlib.sha256(json.dumps([info for info, _ in rows], ensure_ascii=False, sort_keys=True).encode()).hexdigest()

    @staticmethod
    def _require_geometry(measurement: Measurements):
        if measurement.bbox is None or measurement.bodies != 1 or not measurement.volume_mm3:
            raise DriverError("Для редактирования нужна измеримая деталь с одним телом и положительным объёмом")
        if any(not math.isfinite(v) or v <= 0 for v in (*measurement.bbox.size, measurement.volume_mm3)):
            raise DriverError("Измерения геометрии должны быть конечными и положительными")

    def inspect(self, filename: str = "") -> dict:
        self._handles.clear()
        doc = self._attach(filename)
        measurement = self.driver.measure()
        rows = self._scan()
        self._document = self._document_key(doc)
        self._bound_doc = doc
        self._revision = self._fingerprint(rows)
        snapshot = uuid.uuid4().hex[:16]
        features = []
        for i, (info, raw) in enumerate(rows):
            fid = f"{snapshot}:{i}"
            self._handles[fid] = {"info": info, "raw": raw}
            features.append({"feature_id": fid, **info})
        return {
            "status": "ok", "document": {"name": doc.Name, "filename": doc.PathName, "read_only": bool(doc.ReadOnly)},
            "measurements": measurement.model_dump(mode="json"), "features": features,
            "note": "feature_id действуют до следующего просмотра или изменения модели. После правки сохраните модель отдельным вызовом kompas_save.",
        }

    def _rebuild(self, raw):
        if not self.driver._update(raw):
            raise DriverError("КОМПАС отклонил Update операции")
        if not self.driver._part.RebuildModel(True):
            raise DriverError("КОМПАС отклонил пересчёт модели")

    def _check_tree(self):
        rows = self._scan()
        if any(info["valid"] is None for info, _ in rows if not info["excluded"]):
            raise DriverError("Не удалось проверить состояние всех элементов дерева")
        bad = [info["name"] for info, _ in rows if not info["excluded"] and (info["valid"] is False or info["error"] not in (None, 0))]
        if bad:
            raise DriverError("Ошибки дерева: " + ", ".join(bad[:8]))

    def edit_extrusion(self, **arguments) -> dict:
        edit = ExtrusionEdit.model_validate(arguments)
        handle = self._handles.get(edit.feature_id)
        if handle is None:
            raise DriverError("Устаревший или неизвестный feature_id: сначала вызовите kompas_inspect_model")
        active = self.driver.connect().ActiveDocument
        if active is None or self.driver._doc is not self._bound_doc or self._document_key(active) != self._document or self._document_key(self.driver._doc) != self._document:
            raise DriverError("Активный документ изменился: повторите kompas_inspect_model")
        if self.driver._doc.ReadOnly:
            raise DriverError("Документ открыт только для чтения")
        if self._fingerprint(self._scan()) != self._revision:
            self._handles.clear()
            raise DriverError("Модель изменилась после просмотра: повторите kompas_inspect_model")
        info, raw = handle["info"], handle["raw"]
        if edit.side not in info["editable_sides"]:
            raise DriverError("Выбрана неподдерживаемая операция или сторона: доступны только выдавливания на заданную длину")
        before = self.driver.measure()
        self._require_geometry(before)
        self._check_tree()
        extrusion = self._extrusion(raw, info["type"])
        normal = edit.side == "normal"
        original = info["parameters"][edit.side]
        old_depth = original["depth"]
        depth_object = _indexed(extrusion, "DepthObject", normal)
        expected = Expectation(size_mm=edit.expected_bbox, volume_mm3=edit.expected_volume, bodies=1)

        def set_depth(value):
            if not extrusion.SetSideParameters(normal, original["end_type"], value, original["draft"], original["draft_outward"], depth_object):
                raise DriverError("КОМПАС отклонил изменение глубины")
            self._rebuild(raw)

        self._handles.clear()
        try:
            set_depth(edit.depth)
            self._clear_builder_handles()
            after = self.driver.measure()
            self._require_geometry(after)
            self._check_tree()
            actual = float(_indexed(extrusion, "Depth", normal))
            if not math.isclose(actual, edit.depth, rel_tol=1e-8, abs_tol=1e-6):
                raise DriverError("Фактическая глубина не совпала с заданной")
            verdict = check_expectation(after, expected)
            if not verdict.ok:
                raise DriverError(verdict.summary())
        except Exception as exc:
            try:
                set_depth(old_depth)
                self._clear_builder_handles()
                restored = self.driver.measure()
                self._check_tree()
                rollback = check_expectation(restored, Expectation(size_mm=before.bbox.size, volume_mm3=before.volume_mm3, bodies=1, tol_rel=1e-6, tol_abs_mm=1e-5))
                if not rollback.ok or not math.isclose(float(_indexed(extrusion, "Depth", normal)), old_depth, abs_tol=1e-6):
                    raise DriverError("Проверка восстановления не пройдена")
            except Exception as rollback_error:
                return {"status": "rollback_failed", "error": str(exc), "rollback_error": str(rollback_error), "saved": False}
            return {"status": "rolled_back", "error": str(exc), "restored_depth": old_depth, "measurements": restored.model_dump(mode="json"), "saved": False}
        return {
            "status": "ok", "feature": info["name"], "side": edit.side,
            "previous_depth": old_depth, "depth": actual,
            "before": before.model_dump(mode="json"), "after": after.model_dump(mode="json"),
            "verification": verdict.summary(), "saved": False,
            "note": "Изменена существующая операция. Для сохранения вызовите kompas_save; перед следующей правкой повторите kompas_inspect_model.",
        }
