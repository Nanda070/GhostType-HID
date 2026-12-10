# Протокол обмена ESP32-HID-Bridge (v1)

Документ фиксирует контракт обмена сообщениями между сервером (`backend`) и микроконтроллером ESP32-S3 (`firmware`) или локальным симулятором (`simulator`).

- **Версия протокола (`protocol_version`):** `1`
- **Кодировка:** UTF-8, текстовые WebSocket-кадры с JSON-объектами (рекомендуется компактная сериализация без лишних пробелов).

---

## 1. Транспорт и авторизация

- **URL подключения:** `ws://<HOST>:<HTTP_PORT><WS_PATH>` (по умолчанию `ws://<HOST>:8080/ws`, либо `wss://` за TLS-терминирующим прокси).
- **Заголовок авторизации:** при WebSocket handshake устройство обязано передать заголовок:
  ```http
  Authorization: Bearer <DEVICE_AUTH_TOKEN>
  ```
- **Обработка неверного токена:** если заголовок отсутствует, токен не совпадает с `DEVICE_AUTH_TOKEN` на сервере (сравнение в постоянном времени) или серверный токен пуст:
  1. сервер принимает handshake (`accept`),
  2. отправляет текстовый JSON-кадр:
     ```json
     {"type": "error", "code": "unauthorized", "message": "Invalid or missing bearer token"}
     ```
  3. закрывает соединение с WebSocket-кодом **`1008`** (Policy Violation).
- **Модель одного устройства:** в любой момент активно не более одного подключения устройства. Если подключается новое устройство с валидным токеном, сервер вытесняет предыдущее соединение, закрывая старое с кодом **`4000`** и причиной `"replaced"`.

---

## 2. Конверт сообщений и состояния устройства

Каждое сообщение — JSON-объект с обязательным полем `"type"`.

- Все **команды сервер → устройство** (кроме `error`) содержат поле `"id"` — уникальную строку из 12 шестнадцатеричных символов (например `"a1b2c3d4e5f6"`).
- На каждую команду устройство отвечает сообщением **`ack`** с полем `"ref"`, равным `"id"` исходной команды.

### Конечный автомат состояний (`state`)

| Состояние | Описание |
| --- | --- |
| `idle` | Буфер пуст, печать не выполняется. |
| `loading` | Идёт приём чанков `load_buffer` (получен `chunk_index == 0`, но ещё не получен последний чанк). |
| `loaded` | Буфер полностью загружен в PSRAM и готов к запуску. |
| `typing` | Выполняется печать HID-команд. |
| `paused` | Печать приостановлена на границе символа/клавиши, все клавиши отпущены. |
| `done` | Печать текущего буфера завершена до 100%, буфер сохранён (можно повторно запустить `start`). |

---

## 3. Компактные HID-команды (`commands`)

Скрипт печати представляет собой упорядоченный массив компактных объектов-операций (`ops`), передаваемых в поле `commands` команды `load_buffer`.

### 3.1. `type_text` — ввод строки печатного ASCII

```json
{"c": "type_text", "v": "def hello():"}
```

- `v` — строка из печатных символов ASCII в диапазоне `0x20..0x7E` (без `\n`, `\r`, `\t`).
- Максимальная длина `v` в одной операции: **512** символов.

### 3.2. `key_press` — нажатие спецклавиши или комбинации

```json
{"c": "key_press", "k": "ENTER", "m": 0, "n": 1}
```

- `k` — символьное имя клавиши (см. таблицу ниже).
- `m` — битовая маска модификаторов (по умолчанию `0`):
  - `1` (`0x01`) — `CTRL` (`KEY_LEFT_CTRL`)
  - `2` (`0x02`) — `SHIFT` (`KEY_LEFT_SHIFT`)
  - `4` (`0x04`) — `ALT` (`KEY_LEFT_ALT`)
  - `8` (`0x08`) — `GUI` (`KEY_LEFT_GUI`)
- `n` — число повторений нажатия (целое число `>= 1`, по умолчанию `1`).

Пример двойного `Shift+Tab` (уменьшение отступа на 2 уровня в IDE):

```json
{"c": "key_press", "k": "TAB", "m": 2, "n": 2}
```

### 3.3. `delay` — явная пауза

```json
{"c": "delay", "ms": 250}
```

- `ms` — длительность задержки в миллисекундах (`0..10000`).

### 3.4. Таблица соответствия клавиш `USBHIDKeyboard`

| Имя `k` в протоколе | Константа `USBHIDKeyboard` (ESP32-S3) | Описание |
| --- | --- | --- |
| `ENTER` | `KEY_RETURN` | Перевод строки / подтверждение |
| `TAB` | `KEY_TAB` | Табуляция (с `m=2` — `Shift+Tab`) |
| `BACKSPACE` | `KEY_BACKSPACE` | Удаление символа слева |
| `ESC` | `KEY_ESC` | Escape |
| `DELETE` | `KEY_DELETE` | Удаление символа справа |
| `HOME` | `KEY_HOME` | В начало строки |
| `END` | `KEY_END` | В конец строки |
| `UP` | `KEY_UP_ARROW` | Стрелка вверх |
| `DOWN` | `KEY_DOWN_ARROW` | Стрелка вниз |
| `LEFT` | `KEY_LEFT_ARROW` | Стрелка влево |
| `RIGHT` | `KEY_RIGHT_ARROW` | Стрелка вправо |
| `SPACE` | `' '` (`0x20`) | Пробел |

### 3.5. Подсчёт единиц прогресса (`units`)

Для расчёта процента выполнения каждая операция вносит вклад:

- `type_text`: `len(v)`
- `key_press`: `n`
- `delay`: `0`

Общее число единиц буфера `total_units` равно сумме вкладов всех операций.

---

## 4. Команды: сервер → устройство

### 4.1. `load_buffer`

Передаёт скрипт печати в PSRAM устройства. Если сериализованный JSON превышает `MAX_CHUNK_BYTES` (по умолчанию **8192** байт), сервер разбивает `commands` на последовательные чанки. Чанки отправляются строго по одному: следующий чанк уходит только после получения `ack` с `ok: true` на предыдущий.

```json
{
  "type": "load_buffer",
  "id": "1a2b3c4d5e6f",
  "buffer_id": "buf-9f8e7d6c",
  "chunk_index": 0,
  "chunk_count": 2,
  "profile": "fast",
  "wpm": 80,
  "format": "ide",
  "total_units": 42,
  "commands": [
    {"c": "type_text", "v": "def add(a, b):"},
    {"c": "key_press", "k": "ENTER", "m": 0, "n": 1},
    {"c": "type_text", "v": "    return a + b"}
  ]
}
```

Правила обработки на устройстве:

- Если устройство находится в состоянии `typing` или `paused`, команда отклоняется: `ack` с `ok: false`, `error: "busy"`.
- При `chunk_index == 0` устройство сбрасывает текущий буфер, сохраняет метаданные (`buffer_id`, `profile`, `wpm`, `format`, `total_units`) и переходит в `loading`.
- При получении некорректной команды возвращается `ack` с `ok: false`, `error: "bad_command"`; при переполнении буфера PSRAM — `error: "buffer_full"`.
- После успешной обработки последнего чанка (`chunk_index == chunk_count - 1`) устройство переходит в `loaded`, подаёт 1 виброимпульс (120 мс) и отвечает `ack` с дополнительными полями `ops` и `units`.

### 4.2. `start`

Запускает или возобновляет печать из буфера.

```json
{"type": "start", "id": "2b3c4d5e6f7a"}
```

Правила переходов:

- Из `loaded` или `done`: сброс курсора в начало, переход в `typing`, отправка `progress` с `percent: 0`, 1 виброимпульс (120 мс).
- Из `paused`: возобновление с текущей позиции, переход в `typing`, 1 виброимпульс (120 мс).
- Из `typing`: операция-пустышка (no-op), `ack` с `ok: true`.
- Из `idle` или `loading`: отказ, `ack` с `ok: false`, `error: "empty"`.

### 4.3. `pause`

Приостанавливает активную печать.

```json
{"type": "pause", "id": "3c4d5e6f7a8b"}
```

- Из `typing`: переводит устройство в `paused` на ближайшей границе отпускания клавиши (`releaseAll()`).
- Из любого другого состояния: no-op, `ack` с `ok: true`.

### 4.4. `clear`

Полностью очищает буфер и немедленно останавливает печать.

```json
{"type": "clear", "id": "4d5e6f7a8b9c"}
```

- Из любого состояния: отпускает все клавиши (`releaseAll()`), очищает буфер в PSRAM, переходит в `idle`, подаёт 2 виброимпульса (100 мс × 2), отвечает `ack` с `ok: true`.

### 4.5. `set_speed`

Меняет профиль печати и целевую скорость WPM (можно вызывать до или во время печати).

```json
{"type": "set_speed", "id": "5e6f7a8b9c0d", "profile": "smooth", "wpm": 100}
```

- `profile`: `"fast"` или `"smooth"`.
- `wpm`: целое число от `40` до `180`, кратное `10` (сервер ограничивает и округляет значение перед отправкой; устройство дополнительно выполняет clamp).

### 4.6. `ping`

Проверка живости соединения на уровне приложения (дополнительно к WebSocket ping/pong).

```json
{"type": "ping", "id": "6f7a8b9c0d1e", "ts": 1733840000123}
```

Устройство отвечает `ack` с `ok: true` и тем же полем `"ts"`.

### 4.7. `error`

Отправляется сервером только перед принудительным закрытием соединения (например при отказе авторизации). Не содержит `id` и не требует `ack`.

```json
{"type": "error", "code": "unauthorized", "message": "Invalid or missing bearer token"}
```

---

## 5. События: устройство → сервер

### 5.1. `telemetry`

Отправляется сразу после подключения, периодически каждые **15 секунд** (`KEEPALIVE_INTERVAL_MS`, также служит прикладным keep-alive для предотвращения усыпления iOS Personal Hotspot) и при каждой смене `state` (или изменении `profile`/`wpm` с энкодера).

Допускаются частичные keep-alive фреймы (например только `type`, `free_psram`, `rssi`, `uptime_ms`) — сервер объединяет (merge) полученные поля с текущим состоянием телеметрии, не затирая ранее полученные метаданные (`fw`, `psram_size`, `state`, `buffer_id`).

```json
{
  "type": "telemetry",
  "fw": "1.0.0",
  "uptime_ms": 124560,
  "free_psram": 8192000,
  "psram_size": 8388608,
  "free_heap": 245760,
  "rssi": -54,
  "state": "loaded",
  "buffer_id": "buf-9f8e7d6c",
  "profile": "smooth",
  "wpm": 80,
  "units_total": 42,
  "units_done": 0
}
```

### 5.2. `progress`

Отправляется при старте с начала (`percent: 0`), при каждом пересечении порога, кратного 10 (`10, 20, ..., 90`), и по завершении печати (`percent: 100`, `state: "done"`).

```json
{
  "type": "progress",
  "buffer_id": "buf-9f8e7d6c",
  "percent": 40,
  "state": "typing"
}
```

### 5.3. `ack`

Подтверждение выполнения команды сервера.

Успешный ответ на последний чанк `load_buffer`:

```json
{
  "type": "ack",
  "ref": "1a2b3c4d5e6f",
  "cmd": "load_buffer",
  "ok": true,
  "error": null,
  "state": "loaded",
  "ops": 3,
  "units": 42
}
```

Успешный ответ на `ping`:

```json
{
  "type": "ack",
  "ref": "6f7a8b9c0d1e",
  "cmd": "ping",
  "ok": true,
  "error": null,
  "state": "idle",
  "ts": 1733840000123
}
```

Ответ с ошибкой (например `start` при пустом буфере):

```json
{
  "type": "ack",
  "ref": "2b3c4d5e6f7a",
  "cmd": "start",
  "ok": false,
  "error": "empty",
  "state": "idle"
}
```

---

## 6. Тайминги профилей печати

Одинаковые правила используются и в прошивке ESP32-S3, и в Python-симуляторе:

- **`fast` (Burst):**
  - Нажатие (`press`) → удержание **4 мс** → отпускание (`releaseAll`) → пауза **4 мс**.
- **`smooth` (WPM):**
  - Базовый интервал на 1 символ (из расчёта 5 символов в слове):
    $$\text{interval\_ms} = \frac{60000}{\text{wpm} \times 5}$$
  - Удержание клавиши (`hold`): **4 мс**, оставшаяся пауза после отпускания: `max(4, interval_ms - 4)` мс.
  - Дополнительные паузы для стабильной отрисовки в тяжёлых IDE:
    - после клавиши `ENTER`: **+180 мс**;
    - после символов `;`, `{`, `}`: **+90 мс**.

---

## 7. Диаграмма последовательности

```mermaid
sequenceDiagram
    participant TG as Telegram Bot
    participant SRV as Backend (FastAPI)
    participant ESP as ESP32-S3 / Simulator

    ESP->>SRV: WS Handshake (Authorization: Bearer <token>)
    SRV-->>ESP: 101 Switching Protocols
    ESP->>SRV: telemetry (state="idle", free_psram=...)

    TG->>SRV: Кнопка "Отправить в буфер ESP32"
    SRV->>ESP: load_buffer (id="...1", chunk 0/2)
    ESP-->>SRV: ack (ref="...1", ok=true, state="loading")
    SRV->>ESP: load_buffer (id="...2", chunk 1/2)
    ESP-->>SRV: ack (ref="...2", ok=true, state="loaded", ops=..., units=...)
    ESP->>SRV: telemetry (state="loaded")
    Note right of ESP: Haptic: 1 × 120 ms

    TG->>SRV: Кнопка "Старт / Пауза"
    SRV->>ESP: start (id="...3")
    ESP-->>SRV: ack (ref="...3", ok=true, state="typing")
    ESP->>SRV: progress (percent=0, state="typing")
    Note right of ESP: Haptic: 1 × 120 ms

    loop Выполнение HID-скрипта
        ESP->>SRV: progress (percent=10..90, state="typing")
    end

    ESP->>SRV: progress (percent=100, state="done")
    ESP->>SRV: telemetry (state="done")
    Note right of ESP: Haptic: 2 × 100 ms
    SRV-->>TG: Обновление сообщения /status (100%)
```
