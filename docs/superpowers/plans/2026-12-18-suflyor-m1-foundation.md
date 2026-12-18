# Суфлёр — Этап 1 «Фундамент» Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Монорепо с работающим скелетом всех трёх частей: невидимый для захвата экрана оверлей показывает уровень системного звука и умеет записывать фрагменты созвона в WAV 16 кГц моно — ими пользователь запишет тестовые фразы для выбора сервиса распознавания (этап 2).

**Architecture:** Tauri 2 (Rust, тонкий слой: окна, трей, горячая клавиша, запуск движка) + React/TS (Vite, multi-page) + Python-движок (asyncio, `websockets`), общение по WebSocket на 127.0.0.1 с токеном. Контракт сообщений — JSON Schema в `protocol/`, из неё генерируются типы TS и pydantic-модели Python.

**Tech Stack:** Tauri 2, Rust stable, React 19 + TypeScript + Vite, Zustand, Vitest + Testing Library; Python 3.12 (uv), websockets ≥14, pydantic 2, numpy, soxr, PyAudioWPatch; pytest + pytest-asyncio, ruff, pyright; json-schema-to-typescript, datamodel-code-generator; GitHub Actions.

**Spec:** `docs/specs/2026-12-18-suflyor-design.md`

## Дорожная карта v1 (каждый этап — отдельный план, пишется после предыдущего)

| Этап | Результат |
|---|---|
| **1. Фундамент** (этот план) | Монорепо, протокол, скрытый оверлей, трей, движок, захват звука, запись фрагментов, CI |
| 2. Распознавание | Сравнение STT на записях пользователя → адаптер выбранного провайдера; живая расшифровка в оверлее; ключи в keyring; мастер первого запуска (ключи + проверка звука) |
| 3. Ответы | Профили и файлы (PDF/DOCX/TXT/MD/PNG/JPG), детектор вопросов (Haiku), ответы (Sonnet, стриминг, кэш промпта), карточки, режимы «Все вопросы / Только мне», «ответь на последнее», выбор моделей |
| 4. Экран | Оверлей выделения области, снимок всего экрана, ответы по скриншотам |
| 5. Полировка и релиз | Строка состояния конвейера и все ошибки §7.9, переназначение клавиш, история, установщик в Releases, README для знакомых |

## Global Constraints

- Windows 10 2004+ / Windows 11. Все окна приложения — `contentProtected: true` (WDA_EXCLUDEFROMCAPTURE) и `skipTaskbar: true`; приложение живёт в трее.
- WebSocket движка слушает **только** `127.0.0.1`, порт выбирает Rust, подключение без верного токена отклоняется на рукопожатии (HTTP 401).
- Данные приложения — `%APPDATA%\Suflyor\`; записи — `%APPDATA%\Suflyor\recordings\`.
- Ключи API никогда не пишутся в файлы (в этом этапе ключей ещё нет).
- Python 3.12, менеджер — `uv`. Node 22 LTS. Tauri 2.
- Логика Python — в `core/` без импорта `adapters/`; внешнее — в `adapters/` за интерфейсами. Rust без бизнес-логики.
- Тексты интерфейса — на русском, все в `app/ui/strings.ts` (чтобы позже добавить uk/en). **[решение плана]**
- Записи созвонов содержат чужие голоса → `tests/fixtures/audio/*.wav` в `.gitignore`, в git только `README.md` с описанием набора. **[решение плана]**
- Пакет Python лежит в `engine/suflyor_engine/{adapters,core,server}` (папка-пакет нужна для импорта; в остальном — структура из spec §7.11).

## Review Focus

1. **Смена устройства вывода посреди сеанса** (воткнули наушники, подключили Bluetooth) → захват перезапускается сам ≤3 с, в оверлее новое имя устройства, уровень снова идёт. Тест — Task 4 `test_restarts_on_device_lost`.
2. **В созвоне тишина** — WASAPI loopback вообще не присылает кадры, когда ничего не играет → индикатор падает в минимум, предупреждение о тишине срабатывает по часам, а не по кадрам, запись не «сжимается» по времени. Тесты — Task 2 `test_watchdog_fires_without_feed`, Task 4 `test_silence_without_chunks_*`.
3. **Нестандартный формат устройства** (48 кГц стерео, 44.1 кГц 6 каналов) → WAV всегда 16 кГц моно int16 правильной длительности. Тест — Task 2 `test_to_mono_16k_*`.
4. **Движок упал или был убит** → Rust перезапускает его, оверлей пишет «Движок перезапускается…» и переподключается сам, а не замирает. Тесты — Task 6 `backoff_*`, Task 7 `reconnects_after_close`.
5. **Мусор в сокете** (чужой процесс без токена, битый JSON, неизвестный `type`) → чужой отклонён, на мусор — событие `error/BAD_MESSAGE`, движок продолжает работать для остальных. Тесты — Task 5 `test_rejects_wrong_token`, `test_bad_message_keeps_server_alive`.

---

## Протокол (общий для задач 1, 5, 7)

Конверт: JSON-объект с полем-дискриминатором `type`.

**Команды (UI → движок):**

| type | поля |
|---|---|
| `audio.start` | — |
| `audio.stop` | — |
| `record.start` | `label?: string` (часть имени файла) |
| `record.stop` | — |
| `ping` | — |

**События (движок → UI, рассылаются всем подключённым клиентам):**

| type | поля | когда |
|---|---|---|
| `engine.ready` | `version: string` | сразу после подключения клиента |
| `audio.state` | `running: boolean`, `device: string \| null` | старт/стоп/смена устройства |
| `audio.level` | `db: number` (dBFS, −120…0) | не чаще 10 раз/с, пока `running` |
| `record.state` | `recording: boolean`, `seconds: number` | старт/стоп и раз в секунду при записи |
| `record.saved` | `path: string`, `seconds: number` | после `record.stop` |
| `error` | `code: ErrorCode`, `details?: {device?: string, seconds?: number}`, `debug: string` | см. ниже |
| `pong` | — | ответ на `ping` |

`ErrorCode` = `AUDIO_NO_DEVICE | AUDIO_SILENCE | BAD_MESSAGE | RECORD_FAILED`. Текст для пользователя UI берёт из `strings.ts` по коду; `debug` — только в лог.

---

### Task 1: Каркас монорепо и протокол с генерацией типов

**Files:**
- Create: `.gitignore`, `.editorconfig`, `README.md` (кратко: что это, как запустить dev)
- Create: `package.json` (корневой: vite, react, tauri cli, тесты, скрипты), `tsconfig.json`, `vite.config.ts`
- Create: `protocol/messages.schema.json`
- Create: `scripts/gen-protocol.mjs`
- Create: `engine/pyproject.toml`, `engine/suflyor_engine/__init__.py`, `engine/suflyor_engine/{adapters,core,server}/__init__.py`
- Generated: `engine/suflyor_engine/server/protocol_models.py`, `app/lib/ws/protocol.ts`
- Create: `tests/fixtures/audio/README.md`
- Test: `engine/tests/test_protocol_models.py`, `app/lib/ws/protocol.test.ts`

**Interfaces:**
- Produces (Python, `suflyor_engine.server.protocol_models`): pydantic-модели для каждого сообщения из таблицы протокола + корневые `Command` и `Event` (RootModel с discriminated union по `type`), enum `ErrorCode`.
- Produces (TS, `app/lib/ws/protocol.ts`): `type Command`, `type Event`, `type ErrorCode` — union-типы с литералом `type`.
- Produces: `npm run gen:protocol` — перегенерирует оба файла; `npm run check:protocol` — генерирует и падает, если `git diff` не пуст.

- [ ] **Step 1:** `git init`, создать `.gitignore` (node_modules, dist, target, .venv, `__pycache__`, `src-tauri/binaries/*`, `tests/fixtures/audio/*.wav`), `.editorconfig`.
- [ ] **Step 2:** `engine/pyproject.toml`: `requires-python = ">=3.12,<3.13"`; deps `websockets>=14`, `pydantic>=2.9`, `numpy`, `soxr`, `PyAudioWPatch; sys_platform == 'win32'`; dev-группа `pytest`, `pytest-asyncio` (`asyncio_mode = "auto"`), `ruff`, `pyright`, `datamodel-code-generator`, `pyinstaller`. Выполнить `uv sync --project engine` — ожидается успешная установка.
- [ ] **Step 3:** Корневой `package.json` + `vite.config.ts` (`root: "app"`, multi-page input `windows/overlay/index.html`, `windows/main/index.html`, `build.outDir: "dist"` → `app/dist`, `server.port: 5173`, `strictPort: true`), Vitest с `environment: "jsdom"`. Выполнить `npm install`.
- [ ] **Step 4:** Написать `protocol/messages.schema.json` (draft 2020-12) ровно по таблице протокола; у каждого сообщения `type` — `const`, `additionalProperties: false`.
- [ ] **Step 5:** `scripts/gen-protocol.mjs`: вызывает `json-schema-to-typescript` → `app/lib/ws/protocol.ts` и `uv run --project engine datamodel-codegen --input protocol/messages.schema.json --input-file-type jsonschema --output-model-type pydantic_v2.BaseModel --use-annotated --enum-field-as-literal all --output engine/suflyor_engine/server/protocol_models.py`. Скрипты `gen:protocol`, `check:protocol` в `package.json`. Запустить `npm run gen:protocol`.
- [ ] **Step 6: Тесты**

```python
# engine/tests/test_protocol_models.py
from suflyor_engine.server.protocol_models import Command, Event

def test_parses_record_start_with_label():
    cmd = Command.model_validate_json('{"type":"record.start","label":"ru-en"}')
    assert cmd.root.type == "record.start" and cmd.root.label == "ru-en"

def test_rejects_unknown_type():
    import pytest, pydantic
    with pytest.raises(pydantic.ValidationError):
        Command.model_validate_json('{"type":"nope"}')

def test_error_event_roundtrip():
    raw = '{"type":"error","code":"AUDIO_SILENCE","details":{"device":"Наушники","seconds":10},"debug":"x"}'
    assert Event.model_validate_json(raw).root.details.seconds == 10
```

```ts
// app/lib/ws/protocol.test.ts
import { expectTypeOf, test } from "vitest";
import type { Command, Event } from "./protocol";
test("command union is discriminated", () => {
  expectTypeOf<Extract<Command, { type: "record.start" }>>().toHaveProperty("label");
  expectTypeOf<Extract<Event, { type: "audio.level" }>["db"]>().toEqualTypeOf<number>();
});
```

- [ ] **Step 7:** `uv run --project engine pytest` и `npx vitest run` — PASS; `npm run check:protocol` — exit 0.
- [ ] **Step 8:** Commit `chore: monorepo skeleton and message protocol`.

---

### Task 2: Аудио-математика ядра (уровень, ресемплинг, сторож тишины)

**Files:**
- Create: `engine/suflyor_engine/core/audio_math.py`, `engine/suflyor_engine/core/silence.py`
- Test: `engine/tests/core/test_audio_math.py`, `engine/tests/core/test_silence.py`

**Interfaces:**
- Produces: `rms_dbfs(samples: np.ndarray) -> float` — float32 в [−1, 1], любая форма; пусто/ноль → `-120.0`; результат обрезан снизу до `-120.0`.
- Produces: `to_mono_16k(samples: np.ndarray, rate: int) -> np.ndarray` — вход float32 формы `(n, channels)`, выход int16 1-D на 16000 Гц (усреднение каналов, `soxr.resample`, клип в int16).
- Produces: `class SilenceWatchdog(threshold_db: float = -50.0, timeout_s: float = 10.0)` с `feed(db: float, now: float) -> None`, `check(now: float) -> bool` (True **один раз** за период тишины), `reset(now: float) -> None`.

- [ ] **Step 1: Тесты**

```python
def test_rms_full_scale_sine_is_about_minus_3():
    t = np.arange(16000) / 16000
    assert abs(rms_dbfs(np.sin(2*np.pi*440*t).astype(np.float32)) - (-3.01)) < 0.1

def test_rms_silence_is_floor():
    assert rms_dbfs(np.zeros(100, np.float32)) == -120.0
    assert rms_dbfs(np.zeros(0, np.float32)) == -120.0

def test_to_mono_16k_from_48k_stereo():
    out = to_mono_16k(np.zeros((48000, 2), np.float32), 48000)
    assert out.dtype == np.int16 and out.ndim == 1 and abs(len(out) - 16000) <= 16

def test_to_mono_16k_from_44100_six_channels():
    out = to_mono_16k(np.full((44100, 6), 0.5, np.float32), 44100)
    assert abs(len(out) - 16000) <= 16 and abs(int(out[8000]) - 16384) < 200

def test_watchdog_fires_once_after_timeout():
    w = SilenceWatchdog(); w.reset(0.0)
    w.feed(-80, 1.0)
    assert not w.check(9.9) and w.check(10.1) and not w.check(15.0)

def test_watchdog_fires_without_feed():          # loopback молчит — кадров нет вообще
    w = SilenceWatchdog(); w.reset(0.0)
    assert w.check(10.5)

def test_watchdog_rearms_after_sound():
    w = SilenceWatchdog(); w.reset(0.0)
    assert w.check(11); w.feed(-20, 12); assert not w.check(21); assert w.check(22.5)
```

- [ ] **Step 2:** Запустить `uv run --project engine pytest engine/tests/core -v` — FAIL (нет модулей).
- [ ] **Step 3:** Реализовать функции/класс в указанных файлах с указанными сигнатурами.
- [ ] **Step 4:** Тесты — PASS; `uv run --project engine ruff check` и `pyright` — без ошибок.
- [ ] **Step 5:** Commit `feat(engine): audio level, resampling, silence watchdog`.

---

### Task 3: Запись WAV-фрагментов

**Files:**
- Create: `engine/suflyor_engine/core/recorder.py`
- Test: `engine/tests/core/test_recorder.py`

**Interfaces:**
- Consumes: ничего, кроме stdlib `wave`.
- Produces: `class WavRecorder(directory: Path)`; `start(label: str | None, now: datetime) -> Path` — файл `YYYY-MM-DD_HH-MM-SS[_label].wav`, label санитизируется до `[A-Za-z0-9_-]`, при совпадении имени добавляется `_2`, `_3`; `write(pcm16k: np.ndarray) -> None`; `write_silence(seconds: float) -> None`; `seconds: float` (свойство); `stop() -> RecordResult`; `recording: bool`. `@dataclass(frozen=True) class RecordResult: path: Path; seconds: float`. Формат: 16000 Гц, 1 канал, 16 бит. Ошибки ввода-вывода пробрасываются как `RecordError(Exception)`.

- [ ] **Step 1: Тесты**

```python
def test_writes_16k_mono_wav(tmp_path):
    r = WavRecorder(tmp_path); p = r.start("ru-en", datetime(2026,12,18,10,0,0))
    r.write(np.zeros(16000, np.int16)); r.write_silence(0.5); res = r.stop()
    assert p.name == "2026-12-18_10-00-00_ru-en.wav" and abs(res.seconds - 1.5) < 0.01
    with wave.open(str(p)) as w:
        assert (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (16000, 1, 2)

def test_label_is_sanitized_and_names_dont_collide(tmp_path):
    r = WavRecorder(tmp_path); now = datetime(2026,12,18,10,0,0)
    a = r.start("укр/рус?", now); r.stop(); b = r.start("укр/рус?", now); r.stop()
    assert a != b and all(ch.isascii() for ch in a.name)

def test_stop_without_start_raises(tmp_path):
    with pytest.raises(RecordError): WavRecorder(tmp_path).stop()
```

- [ ] **Step 2:** Запустить — FAIL.
- [ ] **Step 3:** Реализовать `WavRecorder`. Не-ASCII метки транслитерировать не нужно — небуквенные/не-ASCII символы заменяются на `_`, повторы схлопываются.
- [ ] **Step 4:** PASS.
- [ ] **Step 5:** Commit `feat(engine): wav recorder for test fragments`.

---

### Task 4: Источник звука и сервис захвата

**Files:**
- Create: `engine/suflyor_engine/adapters/audio/base.py` (интерфейс + ошибки), `adapters/audio/fake.py`, `adapters/audio/wasapi_loopback.py`
- Create: `engine/suflyor_engine/core/audio_service.py`
- Test: `engine/tests/core/test_audio_service.py`

**Interfaces:**
- Produces (`adapters/audio/base.py`): `@dataclass(frozen=True) class AudioChunk: samples: np.ndarray  # float32 (n, channels)`, `rate: int`; `class AudioSource(Protocol): device_name: str | None; def chunks(self) -> AsyncIterator[AudioChunk]; async def close(self) -> None`; исключения `NoDevice(Exception)`, `DeviceLost(Exception)`.
- Produces (`adapters/audio/fake.py`): `FakeAudioSource(device_name: str, chunks: list[AudioChunk | Exception], delay_s: float = 0.0)` — отдаёт по очереди, исключение в списке — бросает.
- Produces (`adapters/audio/wasapi_loopback.py`): `WasapiLoopbackSource()` — loopback устройства вывода по умолчанию через PyAudioWPatch (`get_default_wasapi_loopback`), блоки по ~100 мс читаются в потоке и передаются в asyncio через `asyncio.Queue`; раз в 2 с сверяет устройство по умолчанию и при смене бросает `DeviceLost`; нет устройства → `NoDevice`.
- Produces (`core/audio_service.py`):
  ```python
  class AudioService:
      def __init__(self, source_factory: Callable[[], AudioSource], sink: AudioSink,
                   recorder: WavRecorder, clock: Callable[[], float] = time.monotonic,
                   restart_delay_s: float = 0.5, no_device_retry_s: float = 2.0) -> None
      async def start(self) -> None; async def stop(self) -> None
      def start_recording(self, label: str | None) -> None; def stop_recording(self) -> RecordResult
      async def tick(self) -> None  # вызывается каждые 0.25 с извне
  class AudioSink(Protocol):
      def level(self, db: float) -> None
      def state(self, running: bool, device: str | None) -> None
      def record_state(self, recording: bool, seconds: float) -> None
      def error(self, code: str, details: dict, debug: str) -> None
  ```
  Правила: уровень в sink не чаще 1 раза в 100 мс; `tick()` — если кадров не было >300 мс, отправляет уровень `-120.0` и (при записи) дописывает тишину за прошедший промежуток; проверяет `SilenceWatchdog` → `error("AUDIO_SILENCE", {"device", "seconds": 10})`; при записи раз в секунду `record_state`. `DeviceLost` → закрыть источник, через `restart_delay_s` создать новый, `state(True, новое_имя)`. `NoDevice` → `error("AUDIO_NO_DEVICE", ...)` и повтор каждые `no_device_retry_s`. Core импортирует только `adapters.audio.base` (интерфейс).

- [ ] **Step 1: Тесты** (с `FakeAudioSource` и подменяемыми часами; sink — простой класс-записыватель)

```python
async def test_emits_state_and_throttled_levels(): ...
    # 20 чанков по 10 мс за 200 мс времени → в sink не больше 2–3 вызовов level, первый state(True, "Колонки")

async def test_restarts_on_device_lost():
    # фабрика отдаёт сначала Fake("Колонки", [chunk, DeviceLost()]), потом Fake("Наушники", [chunk])
    # → sink.states == [(True, "Колонки"), (True, "Наушники")], ошибок нет

async def test_no_device_reports_and_retries():
    # фабрика 1 раз бросает NoDevice, потом отдаёт рабочий источник
    # → sink.errors[0].code == "AUDIO_NO_DEVICE", затем state(True, ...)

async def test_silence_without_chunks_reports_after_10s():
    # источник не отдаёт ничего; часы двигаем до 10.5 с, вызывая tick()
    # → level(-120.0) был, errors содержит AUDIO_SILENCE ровно один раз

async def test_silence_without_chunks_is_padded_in_recording(tmp_path):
    # запись 2 с «реального» времени без кадров → RecordResult.seconds ≈ 2.0 (±0.3)
```

Реализатор пишет тела тестов по этим комментариям; утверждения — как в комментариях.

- [ ] **Step 2:** Запустить — FAIL.
- [ ] **Step 3:** Реализовать `base.py`, `fake.py`, `AudioService`.
- [ ] **Step 4:** PASS.
- [ ] **Step 5:** Реализовать `WasapiLoopbackSource`. Проверка вручную (тестов нет — нужен реальный звук): `uv run --project engine python -m suflyor_engine.adapters.audio.wasapi_loopback` (добавить `if __name__ == "__main__"`: печатает имя устройства и dBFS 5 раз/с) → при играющем YouTube уровни −40…−10, при паузе источник молчит (кадров нет — это ожидаемо), при переключении на наушники печатается новое устройство.
- [ ] **Step 6:** Commit `feat(engine): audio capture service with device switching and silence handling`.

---

### Task 5: WebSocket-сервер движка и точка входа

**Files:**
- Create: `engine/suflyor_engine/server/app.py`, `engine/suflyor_engine/__main__.py`, `engine/suflyor_engine/paths.py`
- Test: `engine/tests/server/test_app.py`

**Interfaces:**
- Consumes: `Command`, `Event` (Task 1); `AudioService`, `AudioSink` (Task 4); `WavRecorder` (Task 3).
- Produces: `paths.data_dir() -> Path` = `%APPDATA%\Suflyor` (создаёт при необходимости), `paths.recordings_dir() -> Path`.
- Produces: `class EngineServer(token: str, service_factory: Callable[[AudioSink], AudioService], version: str)`; `async def serve(self, port: int) -> None` (слушает `127.0.0.1`), реализует `AudioSink` — каждое событие сериализует в `Event` и рассылает всем клиентам. Рукопожатие: query `?token=` не совпал → HTTP 401 через `process_request`. Новому клиенту сразу `engine.ready` и текущий `audio.state`. Невалидный JSON/команда → `error/BAD_MESSAGE` только этому клиенту. Каждые 0.25 с вызывает `service.tick()`.
- Produces: `python -m suflyor_engine --port P --token T` — запускает сервер с `WasapiLoopbackSource`, после начала прослушивания печатает в stdout строку `READY` (flush), логирует в `%APPDATA%\Suflyor\logs\engine.log` (ротация 5×1 МБ).

- [ ] **Step 1: Тесты** (сервер на свободном порту, `FakeAudioSource`, клиент `websockets.asyncio.client.connect`)

```python
async def test_rejects_wrong_token(server):
    with pytest.raises(websockets.InvalidStatus) as e:
        await connect(f"ws://127.0.0.1:{server.port}/?token=bad")
    assert e.value.response.status_code == 401

async def test_ready_on_connect(client):
    assert json.loads(await client.recv())["type"] == "engine.ready"

async def test_ping_pong(client): ...                       # → {"type":"pong"}
async def test_bad_message_keeps_server_alive(client):
    await client.send("{not json"); # → error BAD_MESSAGE; затем ping → pong
async def test_record_start_stop_emits_saved(client, tmp_path):
    # audio.start, record.start, ждём record.state recording=true, record.stop
    # → record.saved с path в tmp_path и seconds > 0
async def test_events_broadcast_to_two_clients(server): ... # оба получают audio.state
```

- [ ] **Step 2:** FAIL → **Step 3:** реализовать → **Step 4:** PASS.
- [ ] **Step 5:** Вручную: `uv run --project engine python -m suflyor_engine --port 8765 --token t` печатает `READY`; `npx wscat -c "ws://127.0.0.1:8765/?token=t"` получает `engine.ready`; отправка `{"type":"audio.start"}` даёт поток `audio.level`.
- [ ] **Step 6:** Commit `feat(engine): websocket server and entrypoint`.

---

### Task 6: Оболочка Tauri — окна, защита от захвата, трей, клавиша, запуск движка

**Files:**
- Create: `src-tauri/Cargo.toml`, `src-tauri/build.rs`, `src-tauri/tauri.conf.json`, `src-tauri/tauri.release.conf.json`, `src-tauri/capabilities/default.json`, `src-tauri/icons/*`
- Create: `src-tauri/src/main.rs`, `src-tauri/src/lib.rs`, `src-tauri/src/windows.rs`, `src-tauri/src/hotkeys.rs`, `src-tauri/src/sidecar.rs`, `src-tauri/src/engine_conn.rs`
- Test: unit-тесты внутри `engine_conn.rs`, `sidecar.rs`

**Interfaces:**
- Produces (`engine_conn.rs`): `#[derive(Serialize, Clone)] pub struct EngineConn { pub port: u16, pub token: String }`; `pub fn pick_free_port() -> u16` (bind `127.0.0.1:0`, взять порт, закрыть); `pub fn generate_token() -> String` (32 hex-символа из `rand`); Tauri-команда `engine_connection() -> EngineConn`.
- Produces (`sidecar.rs`): `pub fn backoff_delay(attempt: u32) -> Duration` — 1, 2, 4, 8, 10, 10… с; `pub fn spawn_engine(app: AppHandle, conn: EngineConn)` — в debug (`cfg!(debug_assertions)`) запускает `uv run --project {CARGO_MANIFEST_DIR}/../engine python -m suflyor_engine --port --token`, в release — sidecar `engine` через `tauri-plugin-shell`; ждёт `READY` в stdout; при завершении процесса перезапускает с `backoff_delay(attempt)`, счётчик сбрасывается после 60 с стабильной работы. Шлёт Tauri-событие `engine://status` с payload `"starting" | "ready" | "restarting"`. При выходе из приложения убивает процесс движка.
- Produces (окна, `tauri.conf.json`):
  - `overlay`: `url: "windows/overlay/index.html"`, 420×260, `decorations: false`, `transparent: true`, `shadow: false`, `alwaysOnTop: true`, `skipTaskbar: true`, `contentProtected: true`, `resizable: true`, `focus: false`, `visible: true`.
  - `main`: `url: "windows/main/index.html"`, 900×640, `visible: false`, `skipTaskbar: true`, `contentProtected: true`; крестик скрывает окно, а не закрывает приложение.
  - `build`: `devUrl: http://localhost:5173`, `frontendDist: "../app/dist"`, `beforeDevCommand: "npm run dev"`, `beforeBuildCommand: "npm run build"`. `externalBin: ["binaries/engine"]` — **только** в `tauri.release.conf.json` (чтобы debug-сборка и CI не требовали готового exe).
- Produces: трей с пунктами «Открыть Суфлёр», «Показать/скрыть подсказки», «Выход»; глобальная `Ctrl+Shift+Space` → показать/скрыть оверлей (`tauri-plugin-global-shortcut`; переназначение — этап 5); позиция и размер оверлея запоминаются (`tauri-plugin-window-state`).

- [ ] **Step 1: Тесты**

```rust
#[test] fn token_is_32_hex() { let t = generate_token(); assert_eq!(t.len(), 32); assert!(t.chars().all(|c| c.is_ascii_hexdigit())); }
#[test] fn tokens_differ() { assert_ne!(generate_token(), generate_token()); }
#[test] fn free_port_is_bindable() { let p = pick_free_port(); assert!(std::net::TcpListener::bind(("127.0.0.1", p)).is_ok()); }
#[test] fn backoff_sequence() {
    let s: Vec<u64> = (0..7).map(|a| backoff_delay(a).as_secs()).collect();
    assert_eq!(s, vec![1, 2, 4, 8, 10, 10, 10]);
}
```

- [ ] **Step 2:** `cargo test --manifest-path src-tauri/Cargo.toml` — FAIL.
- [ ] **Step 3:** Реализовать модули и конфиги. Временный `app/dist/` не нужен: `npm run build` в `beforeBuildCommand`; для `cargo test` в CI предварительно выполняется `npm run build` (Task 8).
- [ ] **Step 4:** `cargo test` — PASS; `cargo clippy -- -D warnings` — чисто.
- [ ] **Step 5:** `npm run tauri dev` — появляется пустой прозрачный оверлей поверх окон, иконка в трее, в панели задач приложения нет, в логе Rust `engine ready`. `Ctrl+Shift+Space` прячет/показывает оверлей. Убить `python.exe` движка в Диспетчере задач → через ~1 с он снова запущен.
- [ ] **Step 6:** Commit `feat(shell): tauri windows, tray, hotkey, engine supervisor`.

---

### Task 7: Интерфейс — клиент движка, состояние, оверлей

**Files:**
- Create: `app/lib/ws/client.ts`, `app/features/engine/store.ts`, `app/features/overlay-status/OverlayStatus.tsx`, `app/ui/strings.ts`, `app/ui/LevelMeter.tsx`
- Create: `app/windows/overlay/index.html`, `app/windows/overlay/main.tsx`, `app/windows/main/index.html`, `app/windows/main/main.tsx`
- Test: `app/lib/ws/client.test.ts`, `app/features/engine/store.test.ts`, `app/features/overlay-status/OverlayStatus.test.tsx`

**Interfaces:**
- Consumes: `Command`, `Event`, `ErrorCode` (Task 1); Tauri-команда `engine_connection` и событие `engine://status` (Task 6).
- Produces (`client.ts`):
  ```ts
  export interface WebSocketLike { readyState: number; send(d: string): void; close(): void;
    onopen: (() => void) | null; onclose: (() => void) | null; onmessage: ((e: { data: string }) => void) | null; }
  export type ConnState = "connecting" | "open" | "closed";
  export class EngineClient {
    constructor(opts: { url: string; wsFactory?: (url: string) => WebSocketLike; retryMs?: number[] });
    connect(): void; close(): void;
    send(cmd: Command): boolean;                       // false, если не open
    onEvent(h: (e: Event) => void): () => void;
    onState(h: (s: ConnState) => void): () => void;
  }
  ```
  Переподключение по `retryMs` (по умолчанию `[250, 500, 1000, 2000]`, дальше 2000) до `close()`.
- Produces (`store.ts`): `type EngineView = { conn: ConnState; engine: "starting" | "ready" | "restarting"; audio: { running: boolean; device: string | null; db: number }; record: { recording: boolean; seconds: number; lastSaved: string | null }; error: { code: ErrorCode; details?: { device?: string; seconds?: number } } | null }`; чистая `reduce(s: EngineView, e: Event): EngineView`; Zustand-хук `useEngine()`.
- Produces (`strings.ts`) — точные тексты:
  - `AUDIO_NO_DEVICE`: «Не нашёл устройство вывода звука. Проверь, что колонки или наушники подключены.»
  - `AUDIO_SILENCE`: «Не слышу звук {seconds} с. Проверь, что звук созвона идёт на «{device}».»
  - `BAD_MESSAGE`: «Внутренняя ошибка связи с движком. Подробности — в логе.»
  - `RECORD_FAILED`: «Не удалось сохранить запись. Подробности — в логе.»
  - `engineRestarting`: «Движок перезапускается…»; `connecting`: «Подключаюсь к движку…»
  - кнопки: «Слушать», «Стоп», «● Запись», «■ Стоп {m:ss}»; после сохранения: «Сохранено: {имя файла}».
- Оверлей: тёмная полупрозрачная панель с областью перетаскивания (`data-tauri-drag-region`) сверху; строка устройства; `LevelMeter` (ширина = `(db + 60) / 60`, обрезка 0…1); кнопки; строка состояния/ошибки. `AUDIO_SILENCE` пропадает при следующем `audio.level > -50`.
- Главное окно — заглушка: заголовок «Суфлёр» и строка «Профили и настройки появятся на следующих этапах».

- [ ] **Step 1: Тесты**

```ts
test("sends only when open", ...)                 // до onopen send() === false, после — true и JSON ушёл
test("reconnects_after_close", ...)               // fake timers: onclose → через 250 мс новый wsFactory-вызов, затем 500
test("close() stops reconnecting", ...)
test("reduce: audio.state sets device and running", ...)
test("reduce: error then loud level clears AUDIO_SILENCE", ...)
test("reduce: record.saved stores lastSaved and stops recording", ...)
test("OverlayStatus shows silence text with device and seconds", ...)
  // render со store { error: AUDIO_SILENCE, details: {device:"Наушники", seconds:10} }
  // → getByText("Не слышу звук 10 с. Проверь, что звук созвона идёт на «Наушники».")
test("OverlayStatus record button sends record.start then shows timer", ...)
```

- [ ] **Step 2:** `npx vitest run` — FAIL → **Step 3:** реализовать → **Step 4:** PASS; `npx tsc --noEmit` — чисто.
- [ ] **Step 5:** `npm run tauri dev`: включить YouTube, нажать «Слушать» — индикатор двигается, видно имя устройства; «● Запись» 5 с → «■ Стоп» → «Сохранено: …wav», файл в `%APPDATA%\Suflyor\recordings\` проигрывается. Выключить звук на 10 с → появляется текст про тишину.
- [ ] **Step 6:** Commit `feat(app): engine client, state and overlay status`.

---

### Task 8: CI, сборка движка и релиз

**Files:**
- Create: `.github/workflows/ci.yml`, `.github/workflows/release.yml`, `scripts/build-engine.ps1`, `engine/engine.spec` (PyInstaller)

**Interfaces:**
- Produces: `scripts/build-engine.ps1` — `uv run --project engine pyinstaller engine/engine.spec` (onefile, без консоли) и копирование в `src-tauri/binaries/engine-x86_64-pc-windows-msvc.exe`.
- Produces: `ci.yml` на каждый PR и push в main, три job:
  - `engine` (windows-latest): `astral-sh/setup-uv`, `uv sync`, `ruff check`, `ruff format --check`, `pyright`, `pytest`.
  - `app` (ubuntu-latest, Node 22): `npm ci`, `npm run check:protocol` (нужен uv — `setup-uv`), `tsc --noEmit`, `vitest run`, `npm run build`.
  - `shell` (windows-latest): `npm ci && npm run build`, `cargo fmt --check`, `cargo clippy -- -D warnings`, `cargo test` (кэш `Swatinem/rust-cache`).
- Produces: `release.yml` по тегу `v*` (windows-latest): build-engine → `tauri-apps/tauri-action` с `args: --config src-tauri/tauri.release.conf.json`, создаёт **черновик** релиза с NSIS-установщиком.

- [ ] **Step 1:** Написать `build-engine.ps1` и `engine.spec`; выполнить локально → `src-tauri/binaries/engine-x86_64-pc-windows-msvc.exe` существует; `npm run tauri build -- --config src-tauri/tauri.release.conf.json` → установщик в `src-tauri/target/release/bundle/nsis/`.
- [ ] **Step 2:** Установить его на этом ПК → приложение стартует из меню Пуск, движок поднимается (индикатор работает), значит sidecar упакован верно.
- [ ] **Step 3:** Написать `ci.yml`, `release.yml`. Commit `ci: checks on PR and draft release on tag`.
- [ ] **Step 4 (с согласия пользователя):** создать приватный репозиторий на GitHub, `git push`, убедиться, что все три job CI зелёные.

---

### Task 9: Приёмка этапа (ручная, с пользователем)

**Files:**
- Create: `docs/checklists/capture-hiding.md`, `docs/checklists/audio-devices.md` (чек-листы с отметками результата)

- [ ] **Step 1: Скрытие от захвата.** Оверлей и главное окно открыты; проверить, что их **нет** в: OBS (захват экрана и захват окна), демонстрации экрана Zoom, Teams, Google Meet (Chrome), Discord, «Ножницы» Windows. Записать результат в `capture-hiding.md`. Ожидается: окна невидимы везде (на их месте фон/чёрное).
- [ ] **Step 2: Устройства.** Во время звука: переключить колонки ↔ проводные наушники ↔ Bluetooth; ожидается автопереключение ≤3 с с новым именем в оверлее. Записать в `audio-devices.md`.
- [ ] **Step 3: Тестовые записи (делает пользователь).** Через реальный созвон (Zoom/Meet с другим человеком или вторым устройством) записать ~15 фрагментов по 10–30 с: только ru, только uk, только en, переходы ru↔en и uk↔ru посреди фразы, вопросы и болтовня. Метки: `ru`, `uk`, `en`, `ru-en`, `uk-ru`, `q` (вопрос), `chat`. Скопировать в `tests/fixtures/audio/` (в git не попадают), описать набор в `tests/fixtures/audio/README.md`. Это вход для этапа 2.
- [ ] **Step 4:** Commit `docs: stage 1 acceptance checklists`.
