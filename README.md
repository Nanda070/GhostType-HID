# GhostType-HID (ESP32-HID-Bridge)

![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115%2B-009688?logo=fastapi&logoColor=white)
![aiogram](https://img.shields.io/badge/aiogram-3.x-2CA5E0?logo=telegram&logoColor=white)
![ESP32-S3](https://img.shields.io/badge/ESP32--S3-N16R8%20%7C%20PSRAM-E7352C?logo=espressif&logoColor=white)
![PlatformIO](https://img.shields.io/badge/PlatformIO-Arduino-FF7F00?logo=platformio&logoColor=white)

Программно-аппаратный комплекс для генерации и отправки фрагментов кода, шаблонов и текстовых макросов из **Telegram** на ПК через микроконтроллер **ESP32-S3-N16R8**, работающий как стандартная **USB HID клавиатура** с тактильным виброоткликом и аппаратным энкодером.

Полная спецификация WebSocket-протокола вынесена в [PROTOCOL.md](PROTOCOL.md).

---

## Возможности

- **Генерация через Claude API:** отправьте в Telegram текстовый запрос, скриншот кода или фото диаграммы — бот сгенерирует чистый код без Markdown-обёрток (` ``` `).
- **Умный нормализатор отступов (`ide_normalizer.py`):** учитывает автоотступ современных IDE (VS Code, PyCharm, CLion) — вычисляет дельту отступа и автоматически отправляет `Shift+Tab` при выходе из вложенных блоков. Для свободного текста предусмотрен режим `Raw Text` (кнопка или слово `raw` в запросе).
- **Буферизация в PSRAM и неблокирующая прошивка:** скрипт печати чанками загружается в OPI PSRAM (8 MB), вся прошивка построена на конечных автоматах и `millis()` без `delay()`.
- **Тактильная отдача и аппаратный энкодер:**
  - Удержание кнопки (`>= 1500 мс`) — старт / пауза / возобновление печати;
  - Тройной клик (`< 400 мс`) — очистка буфера PSRAM;
  - Вращение энкодера — регулировка скорости (`40..180 WPM` с шагом `10`);
  - Вибросигналы: `1×120 мс` (загружен/старт), `2×100 мс` (очищен/готово), `3×80 мс` (ошибка сети/авторизации).
- **iOS Personal Hotspot Keep-Alive:** отключение сна Wi-Fi (`WiFi.setSleep(false)`), максимальная мощность TX (`19.5 dBm`), прикладная JSON-телеметрия каждые 15 секунд и быстрый неблокирующий реконнект Wi-Fi.
- **Локальный симулятор:** полноценный Python-эмулятор ESP32-S3 (`simulator/sim_esp32.py`) для отладки без железа.

---

## Архитектура

```mermaid
flowchart LR
    TG["Telegram User"] -->|Текст / скриншот / кнопки| BOT["Telegram Bot (aiogram 3)"]
    BOT -->|Промпт / изображение| CLAUDE["Anthropic Claude API"]
    CLAUDE -->|Чистый код / текст| NORM["IDE Normalizer"]
    BOT --> NORM
    NORM -->|Компактные HID-команды| WS["FastAPI WebSocket Manager"]
    WS <-->|"WS + Bearer Token (JSON)"| ESP["ESP32-S3-N16R8 / Simulator"]
    ESP -->|PSRAM Buffer + FSM| HID["TinyUSB HID Keyboard"]
    ESP --> HAP["Вибромотор (LEDC PWM)"]
    ENC["Энкодер + Кнопка"] --> ESP
    HID -->|USB Type-C OTG| PC["Целевой ПК (IDE / Редактор)"]
```

---

## Структура монорепозитория

```text
.
├── PROTOCOL.md                     # Контракт WebSocket-протокола v1 и HID-команд
├── README.md                       # Документация проекта
├── docker-compose.yml              # Развёртывание backend на Ubuntu VPS
├── pytest.ini                      # Конфигурация pytest для всего репозитория
├── backend/
│   ├── .env.example                # Шаблон конфигурации backend
│   ├── Dockerfile
│   ├── pyproject.toml
│   ├── requirements.txt
│   ├── requirements-dev.txt
│   ├── app/
│   │   ├── config.py               # pydantic-settings + валидация плейсхолдеров
│   │   ├── protocol.py             # HID-команды, валидация, чанкинг load_buffer
│   │   ├── ide_normalizer.py       # Нормализатор отступов для IDE с автоотступом
│   │   ├── claude_client.py        # Клиент Anthropic Claude + очистка code fences
│   │   ├── ws_manager.py           # Менеджер WebSocket-сессии, ACK, heartbeat
│   │   ├── services.py             # Сценарий normalize -> load_buffer
│   │   ├── snippets.py             # LRU-хранилище сниппетов для inline-кнопок
│   │   ├── main.py                 # FastAPI, /ws, /health, /api/*
│   │   └── bot/                    # aiogram 3: middleware, клавиатуры, handlers, /status
│   └── tests/                      # Unit-тесты backend и эталонная EditorModel
├── simulator/
│   ├── sim_esp32.py                # Автономный Python-симулятор ESP32-S3
│   └── requirements.txt
├── firmware/                       # Проект PlatformIO (ESP32-S3-DevKitC-1 N16R8)
│   ├── platformio.ini
│   ├── include/
│   │   ├── config.h                # Пины, тайминги и дефолты
│   │   ├── secrets.h.example       # Шаблон локальных секретов (скопировать в secrets.h)
│   │   ├── json_alloc.h            # Кастомный ArduinoJson v7 аллокатор в PSRAM
│   │   ├── haptics.h               # Неблокирующий LEDC-контроллер виброотклика
│   │   ├── encoder.h               # ISR-квадратурный энкодер + жесты кнопки
│   │   ├── script_buffer.h         # Буфер HID-скрипта в PSRAM
│   │   ├── hid_engine.h            # Неблокирующий движок USBHIDKeyboard
│   │   └── ws_link.h               # Wi-Fi + Hotspot Keep-Alive + WebSocket
│   └── src/
│       ├── main.cpp
│       ├── haptics.cpp
│       ├── encoder.cpp
│       ├── script_buffer.cpp
│       ├── hid_engine.cpp
│       └── ws_link.cpp
└── tests/
    ├── test_e2e_backend_simulator.py  # Сквозные тесты backend <-> simulator
    └── test_firmware_static.py        # Статические проверки прошивки
```

---

## Схема подключения (ESP32-S3-DevKitC-1 N16R8)

Пины выбраны с обходом strapping-пинов (`0, 3, 45, 46`), нативного USB (`19, 20`), OPI PSRAM (`35–37`) и UART0 (`43, 44`):

| Компонент | Контакт | GPIO ESP32-S3 | Примечание |
| --- | --- | --- | --- |
| Вибромотор (ERM/LRA) | Затвор MOSFET / PWM драйвера | `GPIO 4` (`PIN_VIBRO`) | LEDC PWM 20 кГц, 8 бит |
| Энкодер EC11 | Канал A (CLK) | `GPIO 5` (`PIN_ENC_A`) | `INPUT_PULLUP`, замыкание на `GND` |
| Энкодер EC11 | Канал B (DT) | `GPIO 6` (`PIN_ENC_B`) | `INPUT_PULLUP`, замыкание на `GND` |
| Энкодер EC11 | Кнопка (SW) | `GPIO 7` (`PIN_ENC_BTN`) | `INPUT_PULLUP`, активный `LOW` |
| Энкодер EC11 | Общие (C / GND) | `GND` | Общая земля |

**Рекомендации по подключению вибромотора:**
- **ERM-мотор:** подключайте через логический N-канальный MOSFET (`AO3400` / `2N7002`), резистор 100–220 Ом на затвор, 10 кОм pull-down на `GND` и обратный диод Шоттки (`1N5819`) параллельно мотору.
- **LRA-мотор:** используйте драйвер (например `DRV2605L` в режиме PWM-входа) на `GPIO 4`.

---

## Быстрый старт Backend (локально)

1. Скопируйте шаблон конфигурации и заполните ключи:
   ```bash
   cp backend/.env.example backend/.env
   # Сгенерировать 64-hex DEVICE_AUTH_TOKEN:
   python -c "import secrets; print(secrets.token_hex(32))"
   ```
2. Установите зависимости и запустите сервер:
   ```bash
   python -m venv .venv
   # Windows: .\.venv\Scripts\python -m pip install -r backend/requirements-dev.txt -r simulator/requirements.txt
   # Linux/macOS: .venv/bin/python -m pip install -r backend/requirements-dev.txt -r simulator/requirements.txt

   cd backend
   ../.venv/bin/python -m app
   ```

---

## Деплой на Ubuntu VPS (Docker)

```bash
git clone https://github.com/Nanda070/GhostType-HID.git
cd GhostType-HID
cp backend/.env.example backend/.env
nano backend/.env   # укажите TELEGRAM_BOT_TOKEN, ANTHROPIC_API_KEY, ALLOWED_USER_IDS, DEVICE_AUTH_TOKEN

docker compose up -d --build
docker compose logs -f backend
```

### Настройка фаервола

Откройте входящий **TCP-порт `8080`**:
1. В Security List / Security Group облачного провайдера (`0.0.0.0/0 → TCP 8080`).
2. В ОС (`ufw` / `iptables`):
   ```bash
   sudo ufw allow 8080/tcp
   # или для iptables (Oracle Cloud Ubuntu):
   sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 8080 -j ACCEPT
   sudo netfilter-persistent save
   ```

Для `wss://` рекомендуется настроить Nginx с TLS-сертификатом Let's Encrypt перед контейнером, проксировать `/ws` с `Upgrade`/`Connection` и выставить `#define WS_USE_SSL 1` (порт `443`) в прошивке.

---

## Использование Telegram-бота

Доступ ограничен белым списком `ALLOWED_USER_IDS`.

- **Текст или скриншот (фото/изображение):** при `REQUIRE_ONLINE_FOR_AI=True` (по умолчанию) сначала проверяется подключение ESP32 — если плата офлайн, бот сразу отвечает `device offline` без обращения к Claude API. Когда устройство онлайн, ответ очищается от случайных бэктиков и при `AUTO_PUSH_TO_DEVICE=True` (по умолчанию) сразу автоматически загружается в буфер ESP32-S3 (`fast` + `ide`). Под сниппетом отображается одна строка из 4 кнопок:
  - `🔄 Буфер` — принудительно очищает и перезаливает сниппет в буфер ESP32;
  - `▶️ Старт` / `⏸ Пауза` — запуск, пауза или возобновление печати;
  - `🗑 Сброс` — остановка печати и очистка буфера PSRAM;
  - `💻 IDE` / `📝 Raw` — переключение режима автоотступов с авто-перезаливкой буфера.
- **Флаг `raw`:** добавьте отдельное слово `raw` в текст или подпись к фото для отправки без нормализации отступов.
- **`/type <текст>`:** создать сниппет напрямую без AI (и сразу загрузить в буфер, если ESP32 онлайн).
- **`/speed fast` | `/speed smooth 80`:** ручное переключение профиля скорости печати.
- **`/status`:** статус ESP32 (`Online`/`Offline`, аптайм, свободная PSRAM, RSSI) с живым прогресс-баром (`0% -> 100%`).

---

## REST API

Все эндпоинты `/api/*` требуют заголовок `Authorization: Bearer <DEVICE_AUTH_TOKEN>`:

```bash
curl http://<VPS_IP>:8080/health

curl -H "Authorization: Bearer $DEVICE_AUTH_TOKEN" \
  http://<VPS_IP>:8080/api/device

curl -X POST http://<VPS_IP>:8080/api/snippet \
  -H "Authorization: Bearer $DEVICE_AUTH_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"text":"def hello():\n    return 42","mode":"ide","profile":"smooth","wpm":80,"autostart":true}'

curl -X POST -H "Authorization: Bearer $DEVICE_AUTH_TOKEN" \
  http://<VPS_IP>:8080/api/device/pause
```

---

## Локальный симулятор ESP32-S3

```bash
python simulator/sim_esp32.py --time-scale 0.2 --auto-start
```

---

## Прошивка ESP32-S3 (PlatformIO)

1. Скопируйте шаблон секретов и пропишите Wi-Fi, IP сервера и тот же `DEVICE_AUTH_TOKEN`, что в `backend/.env`:
   ```bash
   cp firmware/include/secrets.h.example firmware/include/secrets.h
   ```
2. Подключите ESP32-S3-DevKitC-1 к ПК через порт **`UART`** для прошивки (порт **`USB`** используется для эмуляции HID-клавиатуры):
   ```bash
   pio run -d firmware
   pio run -d firmware -t upload
   pio device monitor -d firmware -b 115200
   ```

---

## Советы по целевой IDE и ограничения

- Переключайте раскладку целевого ПК на **US English (QWERTY)** перед запуском печати.
- При вставке кода в IDE желательно временно отключать `Auto Closing Brackets` / `Format On Type`, чтобы редактор не дублировал закрывающие скобки.
- Протокол передаёт печатный **ASCII (`0x20..0x7E`)**: типографские кавычки и тире автоматически заменяются на ASCII, прочие символы (кириллица, эмодзи) отбрасываются нормализатором.

---

## Автотесты

```bash
# Полный прогон из корня (unit + E2E backend<->simulator + статические проверки прошивки)
pytest -v

# Автономный прогон из директории backend/
cd backend && pytest -v
```
