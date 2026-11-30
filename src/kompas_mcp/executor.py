"""Транзакционный исполнитель планов построения в КОМПАС-3D."""

from __future__ import annotations

import time
from .driver import KompasDriver, DriverError
from .schemas import Plan, Outcome, check_expectation

_OP_METHODS = {
    "document.new": "document_new",
    "document.save": "document_save",
    "document.rebuild": "document_rebuild",
    "document.material": "document_material",
    "assembly.new": "assembly_new",
    "assembly.add_part": "assembly_add_part",
    "assembly.mate_dependent": "assembly_mate_dependent",
    "assembly.mate": "assembly_mate",
    "sketch.create": "sketch_create",
    "sketch.line": "sketch_line",
    "sketch.rectangle": "sketch_rectangle",
    "sketch.circle": "sketch_circle",
    "sketch.require_defined": "sketch_require_defined",
    "sketch.polygon": "sketch_polygon",
    "sketch.regular_polygon": "sketch_regular_polygon",
    "sketch.arc": "sketch_arc",
    "sketch.ellipse": "sketch_ellipse",
    "sketch.slot": "sketch_slot",
    "sketch.rounded_rect": "sketch_rounded_rect",
    "feature.extrude": "feature_extrude",
    "feature.revolve": "feature_revolve",
    "feature.loft": "feature_loft",
    "curve.spline3d": "curve_spline3d",
    "feature.boolean": "feature_boolean",
    "feature.sweep": "feature_sweep",
    "feature.fillet": "feature_fillet",
    "feature.chamfer": "feature_chamfer",
    "feature.hole": "feature_hole",
    "feature.pattern.circular": "feature_pattern_circular",
    "feature.pattern.linear": "feature_pattern_linear",
    "feature.mirror": "feature_mirror",
    "feature.mirror_body": "feature_mirror_body",
    "feature.shell": "feature_shell",
    "feature.rib": "feature_rib",
    "feature.draft": "feature_draft",
}

_SKIP_FIELDS = {"op", "id"}


def _get_kwargs(op) -> dict:
    return {k: v for k, v in op.__dict__.items() if k not in _SKIP_FIELDS}


def execute(plan: Plan, driver: KompasDriver, *, measure: bool = True, checkpoint: bool = True) -> Outcome:
    """Применить пакет операций к открытому КОМПАС-3D с контролем ошибок, приёмкой и откатом."""
    if plan.edit_target:
        raise ValueError("Existing-document plans require the checked editor via kompas_run_script")
    started = time.monotonic()
    out = Outcome()

    starts_new_doc = bool(plan.ops) and plan.ops[0].op in ("document.new", "assembly.new")
    token = driver.checkpoint() if (checkpoint and not starts_new_doc) else ""
    pending_saves = []

    for op in plan.ops:
        if measure and op.op == "document.save":
            pending_saves.append(op)
            continue
        method_name = _OP_METHODS.get(op.op)
        if not method_name or not hasattr(driver, method_name):
            out.status = "failed"
            out.error = f"Операция {op.op} пока не поддерживается текущей версией драйвера"
            out.failed_op = op.id
            break

        method = getattr(driver, method_name)
        try:
            method(op.id, **_get_kwargs(op))
        except DriverError as exc:
            out.status = "failed"
            out.error = str(exc)
            out.failed_op = exc.op_id or op.id
            break
        except Exception as exc:
            out.status = "failed"
            out.error = f"{type(exc).__name__}: {exc}"
            out.failed_op = op.id
            break

        out.applied += 1

    if out.status == "ok" and measure:
        try:
            out.measurements = driver.measure()
            out.verdict = check_expectation(out.measurements, plan.expect)
            if not out.verdict.ok:
                out.status = "failed"
                out.failed_op = "expect"
                out.error = out.verdict.summary()
        except Exception as exc:
            out.status = "failed"
            out.failed_op = "measure"
            out.error = f"Не удалось измерить результат: {exc}"

    if out.status == "ok":
        for op in pending_saves:
            try:
                driver.document_save(op.id, op.filename)
                out.applied += 1
            except Exception as exc:
                out.status = "failed"
                out.failed_op = op.id
                out.error = str(exc)
                break
    if out.status == "failed":
        if starts_new_doc and out.applied > 0:
            driver.close_current()
        elif checkpoint and token:
            driver.restore(token)

    out.duration_ms = int((time.monotonic() - started) * 1000)
    return out
