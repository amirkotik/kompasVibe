"""Native KOMPAS sketch constraints for explicitly dimensioned profiles."""

from .driver import CastTo, DriverError


def sketch_constraints_state(sketch):
    return {
        0: "unknown",
        1: "fully_defined",
        2: "underdefined",
        3: "conflicting",
    }.get(int(sketch.ConstraintsState), "unknown")


def _constraint(obj, kind, op_id, **properties):
    constraint = CastTo(obj, "IDrawingObject1").NewConstraint()
    constraint.ConstraintType = kind
    for name, value in properties.items():
        setattr(constraint, name, value)
    if not constraint.Create():
        variable = properties.get("Variable")
        detail = f" для переменной {variable!r}. Проверьте уникальность имени и формулу" if variable else ""
        raise DriverError(f"Не удалось задать ограничение эскиза ({kind}){detail}", op_id)


def _update_dimension(dimension, name, expression, op_id):
    _constraint(dimension, 14, op_id)  # fixed dimension
    properties = {"Variable": name}
    if expression is not None:
        properties["Expression"] = expression
    _constraint(dimension, 13, op_id, **properties)


def drive_rectangle(drawing, lines, center, names, expressions, op_id):
    for i, line in enumerate(lines):
        _constraint(line, 3 if i % 2 == 0 else 4, op_id)  # horizontal / vertical
        _constraint(line, 11, op_id, Index=1, Partner=lines[(i + 1) % 4], PartnerIndex=0)

    # Fix the center while opposite corners move with the width and height.
    diagonal = CastTo(drawing.LineSegments.Add(), "ILineSegment")
    diagonal.X1, diagonal.Y1 = lines[0].X1, lines[0].Y1
    diagonal.X2, diagonal.Y2 = lines[2].X1, lines[2].Y1
    diagonal.Style = 3  # construction line
    if not diagonal.Update():
        raise DriverError("Не удалось создать вспомогательную диагональ", op_id)
    _constraint(diagonal, 11, op_id, Index=0, Partner=lines[0], PartnerIndex=0)
    _constraint(diagonal, 11, op_id, Index=1, Partner=lines[2], PartnerIndex=0)
    point = CastTo(drawing.Points.Add(), "IPoint")
    point.X, point.Y = center
    point.Style = 0
    if not point.Update():
        raise DriverError("Не удалось создать точку центра", op_id)
    _constraint(point, 1, op_id, Index=0)
    _constraint(point, 20, op_id, Index=0, Partner=diagonal)  # midpoint

    symbols = CastTo(drawing, "ISymbols2DContainer")
    for line, name, expression in zip(lines[:2], names, expressions):
        dim = CastTo(symbols.LineDimensions.Add(), "ILineDimension")
        dim.X1, dim.Y1, dim.X2, dim.Y2 = line.X1, line.Y1, line.X2, line.Y2
        dim.X3, dim.Y3 = line.X2 + 10, line.Y2 + 10
        if not dim.Update():
            raise DriverError(f"Не удалось создать размер {name!r}", op_id)
        _constraint(dim, 12, op_id, Index=0, Partner=line, PartnerIndex=0)
        _update_dimension(dim, name, expression, op_id)


def drive_circle(drawing, circle, name, expression, op_id):
    _constraint(circle, 1, op_id, Index=0)  # fix center
    symbols = CastTo(drawing, "ISymbols2DContainer")
    dim = CastTo(symbols.DiametralDimensions.Add(), "IDiametralDimension")
    dim.BaseObject = circle
    dim.Angle = 45.0
    if not dim.Update():
        raise DriverError(f"Не удалось создать размер {name!r}", op_id)
    _update_dimension(dim, name, expression, op_id)
