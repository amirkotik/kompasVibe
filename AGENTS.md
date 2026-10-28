# Инструкция для ИИ-агента: Проектирование 3D-моделей и сборок в КОМПАС-3D (ТОЛЬКО ЧЕРЕЗ MCP)

> **СТРОГИЕ ПРАВИЛА РАБОТЫ (ПРОЧИТАЙ ПЕРЕД ПЕРВЫМ ДЕЙСТВИЕМ):**
> 1. **РАБОТАЙ ИСКЛЮЧИТЕЛЬНО ЧЕРЕЗ MCP-ИНСТРУМЕНТЫ (`ServerName="kompas-3d"`).**
> 2. **КАТЕГОРИЧЕСКИ ЗАПРЕЩЕНО:**
>    - вызывать `write_file` для создания `.py` или `.json` скриптов на диске;
>    - вызывать `run_command` / `Bash` / `ls` / `python3`;
>    - искать исходники сервера.
> 3. **КАК СТРОИТЬ МОДЕЛИ И СБОРКИ В ОДИН ШАГ:**
>    При создании новой модели не вызывай предварительно `kompas_status` — сразу вызывай MCP-инструмент **`kompas_run_script`**, передавая код на английском DSL (`Part`, `Assembly`) в аргументе `script`. Для исправления текущей модели или сборки сначала используй `kompas_inspect_model`, затем `kompas_edit_model`; добавления выполняй через `Part.current(target_id)` / `Assembly.current(target_id)` в `kompas_run_script` (см. раздел 5):
>    - `ServerName`: `"kompas-3d"`
>    - `ToolName`: `"kompas_run_script"`
>    - `Arguments`: `{"script": "<Python-код на базе классов Part и Assembly>", "task": "<краткое описание>"}`

---

## 1. Доступные MCP-инструменты (`ServerName="kompas-3d"`)

| Инструмент (`ToolName`) | Аргументы (`Arguments`) | Назначение |
| :--- | :--- | :--- |
| **`kompas_run_script`** *(основной)* | `{"script": "...", "task": "..."}` | **Главный инструмент.** Выполняет параметрический скрипт на базе классов `Part` и `Assembly`. Позволяет за один вызов построить одну или несколько 3D-деталей (`.m3d`) и собрать их в 3D-сборку (`.a3d`). |
| **`kompas_build_assembly`** | `{"name": "...", "parts": [{"file": "...", "x": 0, "y": 0, "z": 0, "rx": 0, "ry": 0, "rz": 0, "fixed": true}], "filename": "..."}` | Создание 3D-сборки (`.a3d`) из уже сохранённых деталей `.m3d`. |
| **`kompas_build_from_text`** | `{"description": "фланец ⌀100 толщиной 8..."}` | Быстрое построение простых типовых деталей по текстовому описанию. |
| **`kompas_measure`** | `{}` | Снять точные физические характеристики активной детали или сборки (габариты, объём, масса, моменты инерции, число тел/компонентов). |
| **`kompas_save`** | `{"filename": "model.m3d"}` | Сохранить активную деталь (`.m3d`) или сборку (`.a3d`). |
| **`kompas_status`** | `{}` | Проверить соединение с КОМПАС-3D (вызывать только при диагностике). |
| **`kompas_inspect_model`** | `{"filename": "part.m3d"}` или `{}` | Открыть существующую деталь или прочитать активную: дерево, параметры, габариты и временные `feature_id`. |
| **`kompas_edit_extrusion`** | `{"feature_id": "...", "depth": 18, "side": "normal", "expected_bbox": [100, 60, 18]}` | Изменить глубину существующего выдавливания/выреза с проверкой и откатом. |
| **`kompas_edit_model`** | `{"changes": [{"target_id": "...", "parameters": {"IFillet.Radius1": 2}}], "expected_bbox": [100, 60, 18]}` | Пакетная правка доступных параметров операций, эскизов, переменных, ссылок и компонентов сборки. |
| **`kompas_list_interfaces`** | `{"query": "Mate"}` | Найти интерфейс установленного API7 для дополнительного типа операции. |

---

## 2. Справочник `kompas_run_script` (English API: `Part` & `Assembly`)

Код в `Arguments["script"]` выполняется в безопасном окружении сервера, где **уже доступны без импорта** классы `Part`, `Assembly`, модуль `math` и справочные функции.

### 2.1. Class `Part` — 3D Solid Modeling (`.m3d`):
```python
part = Part("Part Name")

# --- 1. Sketch creation ---
# plane: "XY" | "XZ" | "YZ"
# on_face: reference to a previous extrude operation (face: "top" — far end, "bottom" — near end)
s = part.sketch(plane="XY", offset=0.0, on_face=None, face="top")

# --- 2. 2D Sketch primitives ---
part.rect(s, width, height, center=(0.0, 0.0))
part.circle(s, diameter, center=(0.0, 0.0))
part.regular_polygon(s, sides=6, diameter=20.0, inscribed=False, center=(0.0, 0.0), angle=0.0)
part.hex(s, flat_to_flat=13.0, center=(0.0, 0.0), angle=0.0)  # hexagon by wrench flat-to-flat size S
part.polygon(s, points)                  # closed polygon from list of [(x1, y1), (x2, y2), ...]
part.line(s, points)                     # open polyline [(x1, y1), (x2, y2), ...] for sweep path or rib
part.slot(s, length, width, center=(0.0, 0.0), angle=0.0)
part.rounded_rect(s, width, height, radius, center=(0.0, 0.0))
part.ellipse(s, width, height, center=(0.0, 0.0), angle=0.0)
part.arc(s, diameter, center=(0.0, 0.0), start_angle=0.0, end_angle=180.0)

# --- 3. 3D Features ---
# First base operation MUST use mode="new". Add material: mode="join", subtract: mode="cut".
# direction: "normal" (+normal), "reverse" (-normal), "symmetric" (both sides, total depth)
# depth2 > 0 extrudes asymmetrically in both directions; draft sets draft angle in degrees
e = part.extrude(s, depth, mode="new", direction="normal", depth2=0.0, draft=0.0)
rv = part.revolve(s, axis="Z", angle=360.0, mode="new")
lf = part.loft(sketches=[s1, s2], mode="new")       # loft between 2+ cross-section sketches
sw = part.sweep(profile=s_prof, path=s_path, mode="new")  # sweep profile along path sketch

# --- 4. Holes, Patterns, Fillets, Chamfers, Shell, Ribs ---
# depth=None creates a through-all hole
h = part.hole(diameter, depth=None, plane="XY", offset=0.0,
              on_face=e, face="top", center=(0.0, 0.0),
              cbore_dia=None, cbore_depth=None)

part.circular_pattern(h, count=6, axis="Z", angle=360.0)
part.linear_pattern(h, count=4, step=20.0, axis="X", count2=1, step2=0.0, axis2="Y")
part.mirror(h, plane="YZ", offset=0.0)
part.mirror_body(plane="YZ", offset=0.0)            # mirror entire solid body across plane

# where: "top" | "bottom" | "all" | "horizontal" | "vertical"
part.fillet(e, radius=2.0, where="top")
part.chamfer(e, distance=1.0, where="top", angle=45.0)
part.shell(thickness=2.0, feature=e, where="top")
part.rib(s, thickness=3.0, symmetric=True)

# --- 5. Material, Save (.m3d / .step / .stl) & Verification (required!) ---
part.material("Steel 45", density=7.85)
part.save("part_name.m3d")                          # also supports .step / .stp / .stl
part.expect(bbox=(X, Y, Z), volume=None, bodies=1, tol=0.02)
```

### 2.2. Class `Assembly` — Multi-Part 3D Assemblies (`.a3d`):
In a single `kompas_run_script` call, you can build multiple `Part(...)` objects and immediately assemble them in `Assembly(...)`:
```python
asm = Assembly("Assembly Name")

# add() accepts either a Part object or an .m3d filename:
# x, y, z — world coordinates in mm
# rx, ry, rz — rotation angles around X, Y, Z axes in degrees (right-hand rule)
# fixed=True — fixes the base component in space
asm.add(base_part, x=0.0, y=0.0, z=0.0, rx=0.0, ry=0.0, rz=0.0, fixed=True)
asm.add(second_part, x=0.0, y=0.0, z=20.0, rx=90.0, ry=0.0, rz=0.0)

asm.save("my_assembly.a3d")
asm.expect(bbox=(X, Y, Z), parts=2, tol=0.02)
```

### 2.3. Built-in Helper Functions (available in `script` without import):
- `involute_gear(module, teeth, pressure_angle=20, points_per_tooth=8)` — returns closed 2D tooth profile `[(x, y), ...]` for a spur gear (pitch diameter $d = m \cdot z$, tip diameter $d_a = m \cdot (z + 2)$).
- `bolt_circle(count, diameter, start_angle=0)` — returns list of `(x, y)` hole centers on a bolt circle.
- ISO Metric Fasteners (`M1.6`–`M20`):
  - `clearance_hole("M6") -> 6.6`, `clearance_hole("M8") -> 9.0` (ISO 273 through-hole for bolt)
  - `tap_drill("M6") -> 5.0`, `tap_drill("M8") -> 6.8` (pilot drill diameter before tapping)
  - `counterbore("M6") -> (11.0, 6.8)`, `counterbore("M8") -> (14.0, 9.0)` (socket head cap screw counterbore `(cbore_dia, cbore_depth)`)
  - `countersink("M8")`, `hex_width("M8")`, `boss_dia("M6") -> 12.0`
- Standard Python `math` module (`math.sin`, `math.cos`, `math.radians`, `math.pi`, `math.hypot`).

---

## 3. Инженерные правила проектирования

1. **Единица длины — миллиметр**, углы в градусах.
2. **Цельность тела (`bodies=1`)**: все части одной детали должны соприкасаться/пересекаться и объединяться через `mode="join"`, а полости и отверстия — вычитаться через `mode="cut"`.
3. **Заявка `expect(...)` обязательна**: всегда указывай расчётный габарит `bbox=(X, Y, Z)` и `bodies=1` (или `parts=N` для сборок).


---

## 4. Примеры скриптов для передачи в `kompas_run_script(script=...)`

### Пример 1: Прямозубое зубчатое колесо ($m=2.5, z=20$) со ступицей и фаской
```python
part = Part("Spur Gear m2.5 z20")
s1 = part.sketch("XY")
pts = involute_gear(module=2.5, teeth=20)
part.polygon(s1, pts)
rim = part.extrude(s1, depth=12)

s2 = part.sketch(on_face=rim, face="top")
part.circle(s2, diameter=30)
hub = part.extrude(s2, depth=8, mode="join")

part.hole(diameter=16, on_face=hub, face="top")
part.chamfer(hub, distance=1.0, where="top")
part.save("gear_m2_5_z20.m3d")

span_x = max(x for x, _ in pts) - min(x for x, _ in pts)
span_y = max(y for _, y in pts) - min(y for _, y in pts)
part.expect(bbox=(span_x, span_y, 20.0), bodies=1)
```

### Пример 2: Мультидетальная 3D-сборка (`.m3d` + `.a3d`) за один вызов `kompas_run_script`
```python
# 1. Part 1: Gearbox Base
base = Part("Gearbox Base")
s1 = base.sketch("XY")
base.rounded_rect(s1, width=180, height=100, radius=10)
body = base.extrude(s1, depth=12)
base.hole(diameter=16, on_face=body, face="top", center=(-42, 0))
base.hole(diameter=16, on_face=body, face="top", center=(42, 0))
base.save("gearbox_base.m3d")
base.expect(bbox=(180, 100, 12), bodies=1)

# 2. Part 2: Gear Shaft
shaft = Part("Gear Shaft")
s2 = shaft.sketch("XY")
shaft.circle(s2, diameter=16)
sh_body = shaft.extrude(s2, depth=36)
shaft.chamfer(sh_body, distance=1.0, where="top")
shaft.save("gearbox_shaft.m3d")
shaft.expect(bbox=(16, 16, 36), bodies=1)

# 3. Part 3: Spur Gear m=3, z=28 (pitch diameter 84 mm)
gear = Part("Spur Gear m3 z28")
s3 = gear.sketch("XY")
pts = involute_gear(module=3.0, teeth=28)
gear.polygon(s3, pts)
g_rim = gear.extrude(s3, depth=14)
gear.hole(diameter=16, on_face=g_rim, face="top")
gear.save("gear_m3_z28.m3d")
gear.expect(bodies=1)

# 4. 3D Assembly (.a3d): base + 2 shafts + 2 meshing gears
asm = Assembly("Gear Drive Assembly")
asm.add(base, x=0, y=0, z=0, fixed=True)
asm.add(shaft, x=-42, y=0, z=0)
asm.add(shaft, x=42, y=0, z=0)
asm.add(gear, x=-42, y=0, z=12, rz=0.0)
asm.add(gear, x=42, y=0, z=12, rz=360.0 / (2 * 28))
asm.save("gear_drive_assembly.a3d")
asm.expect(parts=5)
```

---

## 5. Исправление текущей модели и сборки

При ошибке в созданной модели или сборке **исправляй тот же документ**. Не вызывай `kompas_new_part`, `kompas_build_assembly`, `Part(...)` или `Assembly(...)` для замены результата с нуля. Новый документ создавай только по явному заданию пользователя на новую модель.

1. Вызови `kompas_inspect_model`: без `filename` используется активная деталь/сборка, с именем — существующий `.m3d`/`.a3d` в Windows. Для размеров эскизов добавь `include_geometry=true`, для выбора граней и рёбер — `include_topology=true`. Используй дерево и `targets`, а не догадки о названиях операций.
2. Передай в `kompas_edit_model` пакет `changes` с `target_id` и **точными ключами параметров из `targets[].parameters`**. Например, `ICircle.Radius`, `IFillet.Radius1`, `IChamfer.Distance1`, `IVariable7.Value`/`Expression`, `IFeature7.Excluded`. Ссылки на эскизы, оси, грани и рёбра задаются как `{"target_id":"..."}` или `{"reference":123}` из последнего просмотра. Параметры сборочного компонента `placement.position=[x,y,z]` задаются в мм, `placement.rotation=[rx,ry,rz]` — абсолютные углы вокруг X,Y,Z в градусах. Обязательно укажи итоговый `expected_bbox`, а при изменении количества тел/компонентов — `expected_bodies`/`expected_parts`.
3. Если свойства нужной операции нет в каталоге, найди интерфейс через `kompas_list_interfaces` и повтори просмотр с `interfaces=["I..."]`. Поддержка определяется реально доступными для записи свойствами API7. Не придумывай имена параметров и не считай все методы любого интерфейса автоматически поддержанными.
4. Недостающую геометрию или компонент добавляй в **тот же** документ через `kompas_run_script` с `Part.current(target_id)` / `Assembly.current(target_id)` и обязательной `expect(...)`. Обычные методы DSL работают как добавления; новый документ и автосохранение не выполняются. Ошибочную операцию можно исключить (`IFeature7.Excluded`) и добавить исправляющий элемент. Не оставляй результат с ошибками дерева или непредусмотренным числом тел.

После каждой попытки изменения заново прочитай модель: прежние `feature_id`/`target_id` недействительны. `status="rolled_back"` означает отказ с восстановлением предыдущих значений; `rollback_failed` требует остановиться и сообщить об ошибке восстановления. Не выдавай отказ за успех. Успешные изменения остаются в документе (`saved=false`); сохраняй отдельным `kompas_save` и сообщай фактический путь.

Пример добавления бобышки в существующую деталь (подставь актуальный `target_id` и размеры):
```python
part = Part.current("target_id from inspection")
s = part.sketch("XY", offset=12)
part.circle(s, diameter=10)
part.extrude(s, depth=6, mode="join")
part.expect(bbox=(100, 60, 18), bodies=1)
```
Пример добавления недостающего компонента без пересоздания сборки:
```python
asm = Assembly.current("target_id from inspection")
asm.add("shaft.m3d", x=30, y=0, z=12)
asm.expect(bbox=(100, 60, 50), parts=3)
```
