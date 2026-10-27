# 🏗️ KOMPAS-3D Model Context Protocol (MCP) Server

[![Python](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/)
[![KOMPAS-3D](https://img.shields.io/badge/KOMPAS--3D-v21--v25-red.svg)](https://ascon.ru/products/kompas-3d/)
[![Protocol](https://img.shields.io/badge/MCP-Model%20Context%20Protocol-green.svg)](https://modelcontextprotocol.io/)
[![License: Proprietary](https://img.shields.io/badge/License-Proprietary%20%2F%20All%20Rights%20Reserved-red.svg)](LICENSE)

Полнофункциональный локальный MCP-сервер для прямого управления и 3D-моделирования в **КОМПАС-3D** (v21–v25) через протокол **Model Context Protocol (MCP)**.

Позволяет современным ИИ-ассистентам (**Cursor, Antigravity, Claude Desktop, OpenCode, VS Code / Cline, Codex**) проектировать машиностроительные детали, строить эскизы, выдавливать тела, создавать массивы отверстий, собирать 3D-сборки (`.a3d`) и контролировать физические характеристики прямо в открытом окне САПР.

---

## 📑 Содержание

1. [Возможности и особенности](#-возможности-и-особенности)
2. [Сценарий 1: Запуск чисто на Windows (Native Windows)](#-сценарий-1-запуск-чисто-на-windows-native-windows)
3. [Сценарий 2: Запуск на macOS / Linux («Норм система») + Windows в виртуалке](#-сценарий-2-запуск-на-macos--linux-норм-система--windows-в-виртуалке)
4. [Доступные MCP-инструменты](#-доступные-mcp-инструменты)
5. [Язык моделирования (DSL для ИИ-агентов)](#-язык-моделирования-dsl-для-ии-агентов)
6. [Устранение неполадок (FAQ / Troubleshooting)](#-устранение-неполадок-faq--troubleshooting)

---

## ⚡ Возможности и особенности

* **Прямое управление через COM API7**: надёжное взаимодействие с КОМПАС-3D без сторонних утилит и облачных сервисов.
* **Транзакционность и страховка от сбоев**:
  * Автосохранение (`Auto-save insurance`) и повторные попытки при файловых коллизиях (`SaveAs retry`).
  * Механизм строгой валидации геометрии `expect(bbox=(X, Y, Z), bodies=1)`.
* **Поддержка 3D-сборок (`.a3d`)**: добавление компонентов в мировых координатах $(x, y, z)$ с углами Эйлера $(rx, ry, rz)$ и фиксацией в пространстве.
* **Двойной транспорт (Stdio + SSE)**:
  * `stdio` — для локального запуска на Windows.
  * `sse` (Server-Sent Events) — для удалённого управления через локальную сеть или между хостом и виртуальной машиной.
* **Универсальный мост `mcp_proxy.py`**: прозрачный прокси-клиент для работы из macOS / Linux хоста с КОМПАС-3D внутри виртуальной машины (Parallels Desktop, VMware, VirtualBox, KVM).
* **100% конфиденциальность**: вся геометрия и чертежи обрабатываются локально на вашем оборудовании.

---

## 🪟 Сценарий 1: Запуск чисто на Windows (Native Windows)

Этот сценарий подходит, если ваша основная рабочая станция работает под управлением Windows 10/11, и на ней же установлены КОМПАС-3D и ваш редактор с ИИ-агентом.

### 1. Системные требования
* **ОС**: Windows 10 / 11 (x64 или ARM64)
* **САПР**: КОМПАС-3D v21, v22, v23, v24 или v25 (должен быть установлен и запущен)
* **Python**: 3.11 или новее (убедитесь, что отмечена галочка *«Add python.exe to PATH»*)

### 2. Установка
Откройте терминал (PowerShell или CMD) и выполните:
```cmd
git clone https://github.com/your-username/kompas-mcp.git
cd kompas-mcp

:: Создание и активация виртуального окружения (рекомендуется)
python -m venv .venv
.venv\Scripts\activate

:: Установка зависимостей
pip install -e .
pip install pywin32
```

### 3. Запуск сервера

#### Вариант A: Быстрый запуск в 1 клик (SSE режим)
Просто дважды кликните по файлу **`start_server.bat`** в папке проекта.  
Скрипт автоматически запустит сервер на порту `8000`:
```
========================================================
  KOMPAS-3D Model Context Protocol (MCP) Server
  Режим: SSE (Server-Sent Events) :: Порт: 8000
========================================================
[INFO] SSE transport running at http://0.0.0.0:8000
[INFO] Connect your MCP clients to http://localhost:8000/sse
```

#### Вариант B: Запуск через командную строку
* **Прямой локальный режим (`stdio`)** — когда ИИ-клиент сам порождает процесс сервера:
  ```cmd
  python run_server.py --transport stdio
  ```
* **Сетевой режим (`sse`)**:
  ```cmd
  python run_server.py --transport sse --port 8000 --host 0.0.0.0
  ```

---

### 4. Подключение к ИИ-клиентам на Windows

#### 🔹 Cursor (`.cursor/mcp.json` или Settings → Features → MCP)
```json
{
  "mcpServers": {
    "kompas-3d": {
      "command": "python",
      "args": ["C:\\path\\to\\kompas-mcp\\run_server.py", "--transport", "stdio"]
    }
  }
}
```

#### 🔹 Claude Desktop (`%APPDATA%\Claude\claude_desktop_config.json`)
```json
{
  "mcpServers": {
    "kompas-3d": {
      "command": "python",
      "args": ["C:\\path\\to\\kompas-mcp\\run_server.py", "--transport", "stdio"]
    }
  }
}
```

#### 🔹 Antigravity / OpenCode (`opencode.json` или реестр MCP)
```json
{
  "mcp": {
    "kompas-3d": {
      "type": "local",
      "command": ["python", "C:\\path\\to\\kompas-mcp\\run_server.py", "--transport", "stdio"],
      "enabled": true
    }
  }
}
```

---

## 🍏🐧 Сценарий 2: Запуск на macOS / Linux («Норм система») + Windows в виртуалке

> **Рекомендуемый сетап для профессиональной разработки**: вы работаете в привычной Unix-среде (macOS / Linux) со своими IDE, терминалом и ИИ-агентами, а ресурсоёмкий КОМПАС-3D изолированно запущен в виртуальной машине (**Parallels Desktop, VMware Fusion, VirtualBox, Proxmox, QEMU/KVM**).

### Архитектура связки:
```
┌─────────────────────────────────────────┐         HTTP (SSE / JSON-RPC)         ┌────────────────────────────────────────┐
│     macOS / Linux («Норм система»)      │ ────────────────────────────────────► │     Windows VM (Parallels / VMware)    │
│                                         │          порт :8000                   │                                        │
│  [ИИ-клиент: Cursor / Claude / AGY]    │                                       │  [start_server.bat (run_server.py)]    │
│                   │ (stdio)             │                                       │                   │ (COM API7)         │
│                   ▼                     │                                       │                   ▼                    │
│          [mcp_proxy.py]                 │ ◄──────────────────────────────────── │          [КОМПАС-3D v21–v25]           │
└─────────────────────────────────────────┘                                       └────────────────────────────────────────┘
```

---

### Пошаговая инструкция:

### Шаг 1. Настройка внутри Windows VM
1. Откройте виртуальную машину с Windows 10/11.
2. Запустите КОМПАС-3D.
3. Склонируйте или скопируйте папку `kompas-mcp` внутрь виртуалки (например, в `C:\Users\<user>\kompas-mcp`).
4. Установите зависимости:
   ```cmd
   pip install -e .
   pip install pywin32
   ```
5. Запустите **`start_server.bat`** (или выполните `python run_server.py --transport sse --host 0.0.0.0 --port 8000`).
6. Сервер начнёт слушать подключения на всех сетевых интерфейсах (`0.0.0.0:8000`).

---

### Шаг 2. Настройка сети и получение IP-адреса виртуалки
1. В Windows VM откройте командную строку и введите:
   ```cmd
   ipconfig
   ```
2. Найдите IPv4-адрес сетевого адаптера:
   * **Parallels Desktop (Shared Network)**: обычно диапазон `10.211.55.x` (например, `10.211.55.9`).
   * **VMware / VirtualBox (Bridged / Host-Only)**: например, `192.168.1.x` или `192.168.56.x`.
3. Проверьте связь с вашего Mac/Linux терминала:
   ```bash
   curl http://10.211.55.9:8000/sse
   ```
   *(замените `10.211.55.9` на реальный IP вашей виртуальной машины)*.  
   Если в ответ приходят события `event: endpoint`, связь настроена идеально!

> **💡 Примечание по Брандмауэру Windows**: если подключение отклоняется, разрешите входящий трафик на порт `8000` в Windows PowerShell (от имени администратора):
> ```powershell
> New-NetFirewallRule -DisplayName "KOMPAS MCP SSE" -Direction Inbound -LocalPort 8000 -Protocol TCP -Action Allow
> ```

---

### Шаг 3. Настройка ИИ-клиентов на хосте (macOS / Linux)

На хосте (macOS / Linux) склонируйте репозиторий `kompas-mcp`.  
Для подключения к серверу в виртуалке используется лёгкий zero-dependency скрипт **`mcp_proxy.py`**. Он принимает `stdio` от вашего ИИ-редактора и транслирует JSON-RPC в SSE-сервер на Windows.

#### 🔹 Cursor (`.cursor/mcp.json`)
```json
{
  "mcpServers": {
    "kompas-3d": {
      "command": "python3",
      "args": ["/Users/username/kompas-mcp/mcp_proxy.py", "--url", "http://10.211.55.9:8000"]
    }
  }
}
```

#### 🔹 Claude Desktop (`~/Library/Application Support/Claude/claude_desktop_config.json`)
```json
{
  "mcpServers": {
    "kompas-3d": {
      "command": "python3",
      "args": ["/Users/username/kompas-mcp/mcp_proxy.py", "--url", "http://10.211.55.9:8000"]
    }
  }
}
```

#### 🔹 Antigravity / OpenCode (`opencode.json` или `.mcp.json`)
```json
{
  "mcpServers": {
    "kompas-3d": {
      "command": "python3",
      "args": ["/Users/username/kompas-mcp/mcp_proxy.py", "--url", "http://10.211.55.9:8000"]
    }
  }
}
```

> **Совет**: Вы также можете задать IP через переменную окружения `KOMPAS_MCP_URL`:
> ```bash
> export KOMPAS_MCP_URL="http://10.211.55.9:8000"
> ```

---

### 🕹️ Управление из терминала Mac / Linux через CLI

`mcp_proxy.py` можно использовать не только как MCP-сервер, но и как удобную командную утилиту:

```bash
# Проверить статус КОМПАС-3D в виртуалке
python3 mcp_proxy.py --url http://10.211.55.9:8000 status

# Снять физические характеристики активной детали (МЦХ, масса, габариты)
python3 mcp_proxy.py --url http://10.211.55.9:8000 measure

# Построить деталь по текстовому описанию
python3 mcp_proxy.py --url http://10.211.55.9:8000 text "фланец диаметром 120 толщиной 12 с 6 отверстиями М8"

# Выполнить Python DSL скрипт
python3 mcp_proxy.py --url http://10.211.55.9:8000 run my_script.py

# Сохранить активную модель
python3 mcp_proxy.py --url http://10.211.55.9:8000 save part_01.m3d
```

---

## 🛠️ Доступные MCP-инструменты

При подключении к ИИ-агенту регистрируются 9 специализированных инструментов (`ServerName="kompas-3d"`):

| Инструмент | Аргументы | Назначение |
| :--- | :--- | :--- |
| **`kompas_run_script`** *(основной)* | `{"script": "...", "task": "..."}` | **Главный инструмент ИИ.** Выполняет параметрический скрипт на базе классов `Part` и `Assembly`. Позволяет за один вызов построить деталь со сложными операциями или собрать 3D-сборку. |
| **`kompas_measure`** | `{}` | Возвращает точные физические характеристики активной модели: $BBox$ ($X \times Y \times Z$), объём в $\text{мм}^3$, массу в граммах, площадь, число тел, момент инерции. |
| **`kompas_build_assembly`** | `{"name": "...", "parts": [...], "filename": "..."}` | Создание 3D-сборки (`.a3d`) из готовых файлов деталей `.m3d` с координатами и углами вращения. |
| **`kompas_save`** | `{"filename": "model.m3d"}` | Сохранить активный документ детали (`.m3d`) или сборки (`.a3d`). |
| **`kompas_build_from_text`** | `{"description": "..."}` | Экспресс-построение типовых машиностроительных деталей по русскоязычному описанию. |
| **`kompas_build_primitive`** | `{"shape": "flange", ...}` | Быстрое создание базовых геометрических примитивов (пластина, цилиндр, фланец). |
| **`kompas_execute_plan`** | `{"plan": {...}}` | Выполнение декларативного JSON-плана операций (скетчи, выдавливания, вырезы, массивы). |
| **`kompas_new_part`** | `{"name": "..."}` | Открыть новый чистый 3D-документ детали. |
| **`kompas_status`** | `{}` | Проверить состояние процесса КОМПАС-3D и версию приложения. |

---

## 📐 Язык моделирования (DSL для ИИ-агентов)

В инструменте `kompas_run_script` код выполняется в защищённой среде сервера, где **уже доступны без импорта** классы `Part`, `Assembly`, модуль `math` и инженерные функции стандартов (ISO, ГОСТ).

### 1. Твёрдотельное моделирование детали (`Part`):
```python
part = Part("Flange D100")

# 1. Создание эскиза на плоскости ("XY", "XZ", "YZ") или на грани
s1 = part.sketch(plane="XY")
part.circle(s1, diameter=100)
base = part.extrude(s1, depth=12, mode="new")

# 2. Построение бобышки на верхней грани предыдущего элемента
s2 = part.sketch(on_face=base, face="top")
part.circle(s2, diameter=50)
hub = part.extrude(s2, depth=20, mode="join")

# 3. Отверстия, фаски и массивы
part.hole(diameter=25, on_face=hub, face="top")  # сквозное центральное отверстие
h_bolt = part.hole(diameter=9, on_face=base, face="top", center=(35, 0))
part.circular_pattern(h_bolt, count=6, axis="Z", angle=360.0)

part.chamfer(hub, distance=1.5, where="top")
part.material("Steel 45", density=7.85)

# 4. Сохранение и обязательная валидация
part.save("flange_d100.m3d")
part.expect(bbox=(100, 100, 32), bodies=1)
```

### 2. Сборка нескольких деталей в 3D (`Assembly`):
```python
# За один вызов можно построить детали и сразу собрать их в сборку:
asm = Assembly("Gear Drive Assembly")

asm.add("gearbox_base.m3d", x=0, y=0, z=0, fixed=True)
asm.add("gearbox_shaft.m3d", x=-42, y=0, z=12)
asm.add("gearbox_shaft.m3d", x=42, y=0, z=12)

asm.save("gearbox_assembly.a3d")
asm.expect(parts=3)
```

### 3. Встроенные вспомогательные функции:
* `involute_gear(module, teeth, pressure_angle=20)` — контур эвольвентного прямозубого зубчатого колеса.
* `bolt_circle(count, diameter, start_angle=0)` — центры отверстий на делительной окружности.
* Метрический крепёж по ISO/ГОСТ:
  * `clearance_hole("M8") -> 9.0` (проходное отверстие под болт)
  * `tap_drill("M8") -> 6.8` (диаметр сверла под резьбу)
  * `counterbore("M8") -> (14.0, 9.0)` (диаметр и глубина цековки)

---

## ❓ Устранение неполадок (FAQ / Troubleshooting)

### 1. `Не удалось подключиться к http://<IP>:8000/sse`
* Проверьте, запущен ли `start_server.bat` в Windows. В окне консоли сервера должна быть строка `SSE transport running at http://0.0.0.0:8000`.
* Проверьте IP-адрес виртуалки через `ipconfig`. Если виртуальная машина перезагружалась, её IP мог измениться.
* Убедитесь, что брандмауэр Windows не блокирует порт 8000 (см. правило в [Шаге 2](#шаг-2-настройка-сети-и-получение-ip-адреса-виртуалки)).

### 2. `КОМПАС-3D не отвечает или завис`
* Если в КОМПАСе открыто модальное диалоговое окно (например, предупреждение о сохранении или окно параметров), COM API блокируется. Закройте диалоговое окно в интерфейсе КОМПАС-3D.
* Если процесс завис, перезапустите САПР и перезапустите `start_server.bat`.

### 3. `Файл заблокирован другим процессом при сохранении`
* Если файл детали открыт в другой вкладке КОМПАС-3D, сервер автоматически выполняет повторные попытки с защитой `SaveAs retry`. Если файл заблокирован намертво сторонней программой, укажите новое имя в `part.save("new_name.m3d")`.

---

## 📄 Лицензия

**Проприетарная закрытая лицензия (All Rights Reserved).**  
Все права защищены. Любое копирование, распространение, зеркалирование, модификация, декомпиляция или коммерческое использование данного программного обеспечения и документации без предварительного письменного разрешения правообладателя строго запрещены.  
Подробные условия и ограничения приведены в файле [LICENSE](LICENSE).
