# Суфлёр — Этап 2 «Распознавание речи» Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Пока включено «Слушать», оверлей показывает живую расшифровку собеседника на ru/uk/en со сменой языка посреди фразы; сервис распознавания выбран по записям пользователя; ключи лежат в Диспетчере учётных данных Windows и вводятся в главном окне (мастер первого запуска).

**Architecture:** Звук, уже снимаемый `AudioService`, приводится к 16 кГц моно int16 и уходит в `TranscriptService` (core), который держит один поток распознавания на источник через интерфейс `SttStream`. Адаптеры Soniox и Gladia (adapters/stt) приводят ответы провайдера к общим событиям; core склеивает их в реплики с `source`, языком и временем. Источник в этом этапе один — `them`, но всё, от протокола до хранения реплик, устроено как набор источников (spec §7.3 п. 6, этап 3б — микрофон).

**Tech Stack:** то же, что этап 1, плюс Python: `websockets` (клиент), `httpx` (проверка ключа, init Gladia), `keyring` (Windows Credential Manager).

**Spec:** `docs/specs/2026-12-18-suflyor-design.md` (§2, §5, §7.1–7.3, §7.8, §7.9, §8). План этапа 1: `docs/superpowers/plans/2026-12-18-suflyor-m1-foundation.md`.

## Дорожная карта v1 (обновлена 2026-12-18)

| Этап | Результат |
|---|---|
| 1. Фундамент | ✅ принят, PR #2 |
| **2. Распознавание** (этот план) | Сравнение STT на записях → выбор; живая расшифровка `them`; ключи в keyring; мастер первого запуска |
| 3. Ответы | Профили и файлы, детектор вопросов, ответы, карточки, режимы, «ответь на последнее», выбор моделей |
| 3б. Мой микрофон как контекст | Источник `me`: захват микрофона → свой поток STT → реплики только как контекст для детектора и ответов; защита от эха |
| 4. Экран | Выделение области, снимок экрана, ответы по скриншотам |
| 5. Полировка и релиз | Строка состояния конвейера и все ошибки §7.9, переназначение клавиш, история, Releases, README |

## Исходные данные о провайдерах (документация прочитана 2026-12-18)

- **Soniox**: `wss://stt-rt.soniox.com/transcribe-websocket`; ключ — заголовок `Authorization: Bearer <key>` (поле `api_key` в конфиге устарело, с 15.01.2027 отклоняется — **не использовать**). Первое сообщение — JSON-конфиг: `model: "stt-rt-v6"`, `audio_format: "pcm_s16le"`, `sample_rate: 16000`, `num_channels: 1`, `language_hints: ["ru","uk","en"]`, `enable_language_identification: true`, `enable_endpoint_detection: true`, `max_endpoint_delay_ms: 1000`. Аудио — бинарные кадры (≤ 2 097 144 байт). Конец потока — **пустой текстовый кадр**, дальше ждать ответ с `finished: true`. Ответ: `{"tokens":[{text,start_ms,end_ms,is_final,language,…}],…}`; конец реплики — финальный токен с текстом `"<end>"`. Ошибка: `error_code` (HTTP-статус) + `error_type`. Проверка ключа: `GET https://api.soniox.com/v1/models` с тем же заголовком. Цена ≈ $0,12/ч; бесплатных кредитов для API нет с октября 2025 — только оплата по факту (проверено 2026-12-18). Список языков `stt-rt-v6` в документации не найден (ru/uk есть у v3/v4) — проверяется в Task 9.
- **Gladia** (запасной): `POST https://api.gladia.io/v2/live`, заголовок `x-gladia-key`, тело `{"encoding":"wav/pcm","bit_depth":16,"sample_rate":16000,"channels":1,"language_config":{"languages":["ru","uk","en"],"code_switching":true},"endpointing":0.5,"messages_config":{"receive_partial_transcripts":true}}` → `{"url": "wss://…?token=…"}`. Аудио — бинарные кадры. Стоп — `{"type":"stop_recording"}`, конец — сообщение `end_session`. Реплика — `{"type":"transcript","data":{"is_final":bool,"utterance":{"text","language","start","end"}}}` (секунды). 401 — неверный ключ, 429 — лимит. Вместо 10 бесплатных часов в месяц теперь разовый подарок 50 € при регистрации (≈ 70 ч в реальном времени, действует год), потом ≈ $0,75/ч (проверено 2026-12-18; прежняя запись «0,35–0,43 €/ч» устарела).
- **AssemblyAI исключён**: в его потоковом распознавании нет украинского.
- **Deepgram не берём** (проверено 2026-12-18): несмотря на $200 при регистрации, в его списке языков для смешанной речи нет украинского.
- **Выбор** **[решение пользователя, 2026-12-18]**: провайдер по умолчанию — **Gladia** (работает на подарочном кредите 50 €; ключ проверен в приложении без пополнения). Soniox остаётся в приложении вторым вариантом: минимальное пополнение у него 10 $, пока не пополняем. Task 9 проверяет на записях пользователя только Gladia; Soniox — когда пользователь его пополнит, и тогда же решается, кто основной. (Заменяет более раннее решение того же дня «Soniox — основной».)
- **Whisper (локально) исключён** (решение пользователя 2026-12-18): нет потокового распознавания, задержка 2–4 с, слабая смена языка посреди фразы, на AMD/CPU медленнее реального времени.

## Global Constraints

- Всё из Global Constraints этапа 1 остаётся в силе (окна, 127.0.0.1 + токен, `%APPDATA%\Suflyor\`, `core/` без `adapters/`, тексты в `app/ui/strings.ts`, записи созвонов не в git).
- **Ключи API — только в Диспетчере учётных данных Windows** через `keyring`, служба `Suflyor`, имя пользователя = id провайдера (`soniox`, `gladia`). Ключ не пишется ни в файлы, ни в лог, ни в события протокола; движок сообщает UI только «есть/нет» и результат проверки.
- Распознавание идёт **только пока включено «Слушать»** (деньги за минуты). Выключили — поток закрыт за ≤ 2 с.
- Каждая реплика несёт `source: "them" | "me"`; в этом этапе создаётся только `them`. Ни один тип/функция не должна предполагать, что источник один.
- Ошибки — понятным текстом с действием, без кодов (spec §7.9): нет ключа, неверный ключ, кончились деньги, превышен лимит, нет связи (переподключение с отсчётом). Для ключа и денег — ссылка на консоль провайдера.
- Протокол — единственный источник правды: правка `protocol/messages.schema.json` → `npm run gen:protocol`; `npm run check:protocol` в CI ловит расхождение.
- Коммиты без строк `Co-Authored-By: Claude…` и без «Generated with Claude Code» — решение пользователя.

## Review Focus

1. **Долгая тишина в созвоне** — WASAPI вообще не присылает кадры, провайдер рвёт поток по простою (Soniox — 20 с) → поток жив: недостающее время заполняется тишиной по часам. Тест — Task 3 `test_pads_silence_when_no_audio`.
2. **Интернет пропал посреди созвона** → `stt.state` = `reconnecting` с секундами до попытки, повторы 1, 2, 5, 10, 10… с, после восстановления расшифровка идёт дальше без перезапуска «Слушать». Тест — Task 3 `test_reconnects_with_backoff`.
3. **Ключ неверный или кончились деньги посреди сеанса** → одна понятная ошибка, **без** бесконечных переподключений (для `bad_key` и `no_balance` повторов нет). Тест — Task 3 `test_no_retry_on_bad_key`.
4. **Смена устройства вывода посреди фразы** → поток распознавания не переоткрывается, реплика не рвётся. Тест — Task 3 `test_device_switch_keeps_stream`.
5. **«Стоп» и сразу «Слушать»**, или выход из приложения при открытом потоке → не появляется два потока, закрытие не висит дольше 2 с. Тесты — Task 3 `test_restart_does_not_duplicate_stream`, `test_close_is_bounded`.

---

## Протокол: добавления (Task 1)

**Общие типы:** `Source` = `"them" | "me"`; `SttProvider` = `"soniox" | "gladia"`.

**Команды:**

| type | поля |
|---|---|
| `keys.set` | `provider: SttProvider`, `key: string` (пустая строка = удалить) |
| `keys.check` | `provider: SttProvider` |
| `settings.set` | `stt_provider: SttProvider` |

**События** (кроме `keys.checked` — всем клиентам; при подключении клиент сразу получает снимки `stt.state`, `keys.state`, `settings.state` и `transcript.history`):

| type | поля | когда |
|---|---|---|
| `transcript.partial` | `source`, `text: string`, `lang: string \| null` | непроверенный хвост текущей реплики, не чаще 10 раз/с |
| `transcript.final` | `source`, `id: integer`, `text`, `lang: string \| null`, `start_ms`, `end_ms` (от начала сеанса) | реплика закончена |
| `transcript.history` | `items: transcript.final[]` (последние 20) | при подключении |
| `stt.state` | `source`, `state: "off" \| "connecting" \| "live" \| "reconnecting" \| "stopped"`, `provider: SttProvider \| null`, `retry_in_s?: number` | смена состояния |
| `keys.state` | `soniox: boolean`, `gladia: boolean` (ключ сохранён) | при подключении и после `keys.set` |
| `keys.checked` | `provider`, `ok: boolean`, `code?: ErrorCode` | ответ только спросившему |
| `settings.state` | `stt_provider: SttProvider` | при подключении и после `settings.set` |

`ErrorCode` дополняется: `STT_NO_KEY`, `STT_BAD_KEY`, `STT_NO_BALANCE`, `STT_RATE_LIMIT`, `STT_NETWORK`, `STT_FAILED`. `ErrorDetails` дополняется `provider?: SttProvider`.

---

### Task 1: Протокол этапа 2

**Files:**
- Modify: `protocol/messages.schema.json`
- Regenerate: `app/lib/ws/protocol.ts`, `engine/suflyor_engine/server/protocol_models.py` (`npm run gen:protocol`)
- Test: `engine/tests/test_protocol_models.py`; TS-сторону проверяют `npm run check:protocol` и `npm run typecheck`

**Interfaces:**
- Produces: все сообщения из таблиц выше, с теми же именами полей; pydantic-модели `KeysSetCommand`, `KeysCheckCommand`, `SettingsSetCommand`, `TranscriptPartialEvent`, `TranscriptFinalEvent`, `TranscriptHistoryEvent`, `SttStateEvent`, `KeysStateEvent`, `KeysCheckedEvent`, `SettingsStateEvent`; TS-типы с теми же именами из генератора.

- [ ] **Step 1: Тесты моделей** — `test_transcript_final_roundtrip` (`source="them"`, `id=1`, `lang=None` сериализуется как `null`), `test_keys_set_rejects_unknown_provider` (`provider="assemblyai"` → `ValidationError`), `test_stt_state_retry_optional`, `test_source_me_is_valid` (схема принимает `"me"` уже сейчас).
- [ ] **Step 2:** `cd engine; uv run pytest tests/test_protocol_models.py -v` — FAIL (моделей нет).
- [ ] **Step 3:** Дописать схему (все `additionalProperties: false`, дискриминатор `type`), `npm run gen:protocol`.
- [ ] **Step 4:** pytest — PASS; `npm run check:protocol` и `npm run typecheck` — без ошибок (новые события TS-редьюсер пока возвращает `s` без изменений, чтобы `switch` оставался исчерпывающим).
- [ ] **Step 5:** Коммит `feat(protocol): transcript, stt state, keys and settings messages`.

---

### Task 2: Ключи и настройки (adapters/storage)

**Files:**
- Create: `engine/suflyor_engine/adapters/storage/{__init__.py,keys.py,settings.py}`
- Modify: `engine/pyproject.toml` (`keyring>=25`), `engine/suflyor_engine/paths.py` (`settings_file() -> Path` = `%APPDATA%\Suflyor\settings.json`)
- Test: `engine/tests/adapters/test_storage.py`

**Interfaces:**
- Produces (`keys.py`): `class KeyStore(Protocol): def get(self, provider: str) -> str | None; def set(self, provider: str, key: str) -> None; def delete(self, provider: str) -> None`; `class KeyringKeyStore` (служба `"Suflyor"`); `class MemoryKeyStore` (для тестов). Интерфейс `KeyStore` — в `core/stt_types.py` (Task 3), здесь только реализации.
- Produces (`settings.py`): `@dataclass Settings(stt_provider: str = "soniox")`; `class SettingsStore: def __init__(self, path: Path); def load(self) -> Settings; def save(self, s: Settings) -> None`.

- [ ] **Step 1: Тесты** — `test_memory_keystore_set_get_delete`; `test_keyring_store_uses_service_name` (подменить backend `keyring` на in-memory через `keyring.set_keyring`, проверить `get_password("Suflyor","soniox")`); `test_settings_default_when_missing`; `test_settings_corrupt_file_falls_back_to_default` (битый JSON → `Settings()` и предупреждение в лог, файл не падает); `test_settings_never_contains_keys` (после `save` в файле нет ключа, записанного в KeyStore).
- [ ] **Step 2:** pytest — FAIL.
- [ ] **Step 3:** Реализация. `settings.json` пишется атомарно (временный файл + `os.replace`). `KeyringKeyStore.set` с пустым ключом = `delete`.
- [ ] **Step 4:** pytest — PASS; `uv run ruff check`, `uv run pyright` — чисто.
- [ ] **Step 5:** Коммит `feat(engine): API keys in Windows Credential Manager, settings file`.

---

### Task 3: Ядро распознавания (core)

**Files:**
- Create: `engine/suflyor_engine/core/stt_types.py`, `engine/suflyor_engine/core/transcript.py`, `engine/suflyor_engine/core/transcript_service.py`
- Modify: `engine/suflyor_engine/core/audio_service.py` (выход 16 кГц моно для слушателей)
- Create: `engine/suflyor_engine/adapters/stt/{__init__.py,fake.py}`
- Test: `engine/tests/core/test_transcript.py`, `engine/tests/core/test_transcript_service.py`, `engine/tests/core/test_audio_service.py` (дополнить)

**Interfaces:**
- Produces (`stt_types.py`, без внешних зависимостей):
  - `Source = Literal["them", "me"]`
  - `@dataclass(frozen=True) class SttUpdate: final: str; pending: str; lang: str | None; end_ms: int | None` — `final` = текст, ставший окончательным в этом сообщении (дописывается к реплике); `pending` = текущий неокончательный хвост целиком.
  - `@dataclass(frozen=True) class SttEndpoint: pass` — реплика закончена.
  - `class SttError(Exception): kind: Literal["bad_key", "no_balance", "rate_limit", "network", "failed"]; retryable: bool` (`retryable` = `kind in {"rate_limit","network","failed"}`).
  - `class SttStream(Protocol): async def send(self, pcm: bytes) -> None; def events(self) -> AsyncIterator[SttUpdate | SttEndpoint]; async def finish(self) -> None; async def close(self) -> None` — `finish` досылает конец потока и даёт провайдеру выдать последние слова; `close` рвёт сразу.
  - `SttConnect = Callable[[str], Awaitable[SttStream]]` — аргумент: ключ.
  - `class KeyStore(Protocol)` — как в Task 2.
- Produces (`transcript.py`): `@dataclass(frozen=True) class Utterance: source: Source; id: int; text: str; lang: str | None; start_ms: int; end_ms: int`; `class TranscriptAssembler: def __init__(self, source: Source); def feed(self, ev: SttUpdate | SttEndpoint) -> tuple[str | None, Utterance | None]` → (новый partial-текст или None, законченная реплика или None). Язык реплики — язык большинства окончательных символов; пустая реплика (только пробелы) не выдаётся.
- Produces (`transcript_service.py`): `class TranscriptSink(Protocol): def partial(self, source, text, lang) -> None; def final(self, u: Utterance) -> None; def stt_state(self, source, state, provider, retry_in_s) -> None; def error(self, code, details, debug) -> None`; `class TranscriptService: def __init__(self, source: Source, connect_for: Callable[[str], SttConnect], keys: KeyStore, provider: Callable[[], str], sink: TranscriptSink, clock=time.monotonic); async def start(self); async def stop(self); def feed(self, pcm16k: np.ndarray, now: float); async def tick(self, now: float); @property history -> list[Utterance]` (последние 20).
- Produces (`audio_service.py`): `AudioService.add_pcm_listener(cb: Callable[[np.ndarray, float], None]) -> None` — каждому слушателю идут 16 кГц моно int16 и время прихода, пока идёт захват (ресемплер работает всегда, если есть слушатель или запись).
- Consumes: `Mono16kStream` из `core/audio_math.py`.

Поведение `TranscriptService` **[решения плана]**:
- `start()` без ключа выбранного провайдера → `error STT_NO_KEY {provider}` и `stt.state off`; поток не открывается.
- Пока поток открывается, звук копится в буфере до 5 с (старое отбрасывается), потом досылается — начало фразы не теряется.
- `tick()`: если кадров не было > 0,3 с, досылается тишина до текущего времени (часы провайдера = настенные часы).
- Ошибка с `retryable` → `stt.state reconnecting retry_in_s=N`, задержки 1, 2, 5, 10, 10… с; успешное подключение сбрасывает счётчик. `bad_key` → `STT_BAD_KEY`, `no_balance` → `STT_NO_BALANCE`, повторов нет, `stt.state stopped`.
- `stop()`: `finish()` с тайм-аутом 1,5 с, затем `close()`; незаконченная реплика выдаётся как final; всего ≤ 2 с.
- В лог на каждую реплику: `stt utterance id=… lang=… latency_ms=…`, где задержка = время получения конца реплики − (начало сеанса + `end_ms`). Текст реплик в лог **не** пишется.

- [ ] **Step 1: Тесты сборщика** — `test_partial_then_final_builds_utterance` (обновления `final="Привет "`, `pending="как"`, затем `final="как дела?"`, `SttEndpoint` → одна реплика `"Привет как дела?"`, `id=1`); `test_language_is_majority_of_final_text` (ru 20 символов + en 5 → `ru`); `test_mid_sentence_switch_keeps_one_utterance`; `test_empty_utterance_is_skipped`; `test_ids_increase_per_source`.
- [ ] **Step 2: Тесты сервиса** на `FakeSttStream` (`adapters/stt/fake.py`: сценарий событий, запись отправленных байтов, управляемые ошибки) и подставных часах: `test_no_key_reports_stt_no_key`; `test_buffers_audio_while_connecting`; `test_pads_silence_when_no_audio` (30 с без `feed` → отправлено ≈ 30 с тишины, поток не закрывался); `test_reconnects_with_backoff` (две `network`-ошибки → задержки 1 и 2 с, третья попытка успешна, `stt.state live`); `test_no_retry_on_bad_key`; `test_device_switch_keeps_stream` (смена формата входа в `AudioService` → тот же объект потока); `test_restart_does_not_duplicate_stream` (`stop()`+`start()` подряд → ровно одно открытое соединение); `test_close_is_bounded` (поток, который не отвечает на `finish`, закрывается ≤ 2 с); `test_log_has_no_transcript_text` (caplog).
- [ ] **Step 3: Тест `AudioService`** — `test_pcm_listener_gets_16k_mono` (48 кГц стерео на входе → слушатель получает int16 моно, длительность совпадает ±10 мс) и `test_pcm_listener_without_recording`.
- [ ] **Step 4:** pytest — FAIL.
- [ ] **Step 5:** Реализация.
- [ ] **Step 6:** pytest всего движка — PASS (65 старых тестов тоже); ruff, pyright — чисто.
- [ ] **Step 7:** Коммит `feat(engine): transcript service with source-aware utterances`.

---

### Task 4: Адаптер Soniox

**Files:**
- Create: `engine/suflyor_engine/adapters/stt/soniox.py`
- Modify: `engine/pyproject.toml` (`httpx>=0.27`)
- Test: `engine/tests/adapters/test_soniox.py`

**Interfaces:**
- Consumes: `SttStream`, `SttUpdate`, `SttEndpoint`, `SttError` (Task 3).
- Produces: `async def connect_soniox(key: str, *, url: str = SONIOX_WS_URL) -> SttStream`; `async def check_soniox_key(key: str, *, base: str = SONIOX_API) -> None` (бросает `SttError`); константы `SONIOX_WS_URL`, `SONIOX_API = "https://api.soniox.com/v1"`, `SONIOX_CONFIG` (значения из «Исходных данных»).

Отображение ответа: окончательные токены (кроме `"<end>"`) → `SttUpdate.final`, неокончательные → `pending`, язык — `language` токенов; токен `"<end>"` → `SttEndpoint`. Ошибки по `error_type`: `unauthenticated`/`permission_denied` → `bad_key`; `organization_balance_exhausted`/`*_monthly_budget_exhausted` → `no_balance`; `limit_exceeded`/`max_concurrent_connections_reached` → `rate_limit`; `request_timeout`/`max_duration_reached`/`service_unavailable`/обрыв соединения/ошибка DNS → `network`; прочее → `failed`.

- [ ] **Step 1: Тесты** на локальном WebSocket-сервере (`websockets.serve` на 127.0.0.1, сценарий ответов): `test_sends_bearer_header_and_config_without_api_key` (заголовок `Authorization: Bearer k`, в конфиге нет `api_key`, есть `model="stt-rt-v6"`, `audio_format="pcm_s16le"`); `test_audio_is_binary_frames`; `test_maps_tokens_to_updates_and_endpoint`; `test_finish_sends_empty_text_frame_and_waits_finished`; `test_error_types_map_to_kinds` (параметризовано по таблице выше); `test_connection_refused_is_network`; `test_check_key_401_is_bad_key` (`httpx.MockTransport`); `test_key_not_in_logs` (caplog).
- [ ] **Step 2:** pytest — FAIL. **Step 3:** реализация. **Step 4:** pytest, ruff, pyright — PASS.
- [ ] **Step 5:** Коммит `feat(engine): Soniox real-time STT adapter`.

---

### Task 5: Адаптер Gladia

**Files:**
- Create: `engine/suflyor_engine/adapters/stt/gladia.py`
- Test: `engine/tests/adapters/test_gladia.py`

**Interfaces:**
- Produces: `async def connect_gladia(key: str, *, api: str = GLADIA_API) -> SttStream`; `async def check_gladia_key(key: str, *, api: str = GLADIA_API) -> None`; `GLADIA_API = "https://api.gladia.io/v2"`, `GLADIA_INIT_BODY` (из «Исходных данных»).

Отображение: `transcript` с `is_final=false` → `SttUpdate(final="", pending=text)`; с `is_final=true` → `SttUpdate(final=text, pending="")`, затем `SttEndpoint` (у Gladia окончательная реплика = конец реплики). Время — секунды × 1000. Ошибки init: 401 → `bad_key`, 402 → `no_balance` (код в документации не найден — уточнить в Task 9), 429 → `rate_limit`, 5xx/сеть → `network`. Проверка ключа — `POST /v2/live` без подключения к сокету **[решение плана; проверить в Task 9, что такой сеанс не стоит денег, иначе заменить на другой запрос из документации]**.

- [ ] **Step 1: Тесты** — `test_init_uses_x_gladia_key_and_pcm_body` (`httpx.MockTransport`), `test_partial_and_final_mapping`, `test_finish_sends_stop_recording_and_waits_end_session`, `test_init_errors_map_to_kinds`, `test_key_not_in_logs`.
- [ ] **Step 2–4:** FAIL → реализация → PASS, ruff, pyright.
- [ ] **Step 5:** Коммит `feat(engine): Gladia real-time STT adapter`.

---

### Task 6: Сервер и запуск движка

**Files:**
- Modify: `engine/suflyor_engine/server/app.py`, `engine/suflyor_engine/__main__.py`, `engine/engine.spec` (скрытые импорты `keyring.backends.Windows`, `httpx`, `certifi`-сертификаты для `wss`)
- Test: `engine/tests/server/test_app.py`, `engine/tests/test_main.py`

**Interfaces:**
- Consumes: `TranscriptService`, `TranscriptSink`, `KeyStore`, `SettingsStore`, `connect_soniox`/`connect_gladia`, `check_*_key`.
- Produces: `EngineServer` реализует `TranscriptSink`; `run(..., key_store: KeyStore = KeyringKeyStore(), connectors: dict[str, SttConnect] | None = None, checkers: dict[str, Callable[[str], Awaitable[None]]] | None = None)` — подмены для тестов.

Поведение: `audio.start` запускает и захват, и `TranscriptService("them")`; `audio.stop` и выход останавливают оба. `keys.set` сохраняет/удаляет ключ и рассылает `keys.state`; если сейчас идёт «Слушать» с этим провайдером и поток в `stopped` из-за ключа — перезапускает поток. `keys.check` отвечает `keys.checked` только спросившему. `settings.set` сохраняет и рассылает `settings.state`; при идущем «Слушать» поток переоткрывается с новым провайдером.

- [ ] **Step 1: Тесты** (фейковые источник звука, KeyStore и `FakeSttStream`): `test_snapshot_on_connect_has_stt_keys_settings_history`; `test_audio_start_opens_stt_stream_and_streams_transcript`; `test_keys_set_never_echoes_key` (ни одно событие не содержит строку ключа); `test_keys_checked_goes_only_to_requester`; `test_settings_switch_reopens_stream`; `test_shutdown_closes_stt_within_2s`.
- [ ] **Step 2–4:** FAIL → реализация → PASS; весь движок — PASS; ruff, pyright.
- [ ] **Step 5:** `powershell -ExecutionPolicy Bypass -File scripts/build-engine.ps1`, затем дымовая проверка собранного exe: READY, `audio.start` без ключа → `error STT_NO_KEY` и `stt.state off`, `SHUTDOWN` → код 0.
- [ ] **Step 6:** Коммит `feat(engine): live transcription wired to listening`.

---

### Task 7: Расшифровка и ошибки в оверлее

**Files:**
- Modify: `app/features/engine/store.ts` (+ тесты), `app/features/overlay-status/OverlayStatus.tsx`, `app/features/overlay-status/overlay.css`, `app/ui/strings.ts`, `src-tauri/tauri.conf.json` (высота оверлея 260 → 320)
- Create: `app/features/transcript/TranscriptLine.tsx`
- Test: `app/features/engine/store.test.ts`, `app/features/transcript/TranscriptLine.test.tsx`

**Interfaces:**
- Consumes: события Task 1.
- Produces: в `EngineView` — `transcript: Record<Source, { finals: Utterance[] /* последние 2 */; partial: string }>` и `stt: Record<Source, { state; provider; retryIn?: number }>`, `keys: { soniox: boolean; gladia: boolean }`, `settings: { sttProvider }`. Оверлей показывает только `them`.

Показ **[решения плана]**: над индикатором — последние 2 окончательные реплики собеседника и серым неокончательный хвост; длинный текст обрезается с начала (видны последние слова). Ошибки STT — в строке статуса текстом из `strings.ts`; `reconnecting` → «Нет связи с распознаванием, повтор через N с…» (отсчёт тикает в UI). `STT_NO_KEY` → «Нужен ключ распознавания — Ctrl+Shift+Alt+O». Курсор и прочие правила оверлея этапа 1 не меняются (никаких курсоров, кроме стрелки).

- [ ] **Step 1: Тесты редьюсера** — `transcript.final` кладёт реплику и очищает partial своего источника; хранится не больше 2 реплик; `transcript.history` при подключении заполняет последние 2; реплика `me` не попадает в `them`; `stt.state` с `retry_in_s`; `engine.ready` очищает partial.
- [ ] **Step 2: Тест компонента** — `TranscriptLine` показывает окончательный текст и хвост с классом `pending`; пустое состояние — пусто, без «заглушки».
- [ ] **Step 3: Тексты ошибок** для 6 новых кодов в `errorText` — с действием; для `STT_BAD_KEY`/`STT_NO_BALANCE` упоминается консоль провайдера (`console.soniox.com` / `app.gladia.io`).
- [ ] **Step 4:** `npm test`, `npm run typecheck` — PASS.
- [ ] **Step 5:** Коммит `feat(overlay): live transcript of the other side`.

---

### Task 8: Ключи, провайдер и мастер первого запуска в главном окне

**Files:**
- Create: `app/features/settings/SttSettings.tsx`, `app/features/settings/FirstRun.tsx` (+ тесты)
- Modify: `app/windows/main/main.tsx` (подключение к движку как у оверлея через `features/engine/start.ts`), `app/ui/strings.ts`, `src-tauri/src/windows.rs` + `src-tauri/src/lib.rs` (команда `open_main_window`, чтобы оверлей мог открыть главное окно)
- Test: `app/features/settings/SttSettings.test.tsx`, `app/features/settings/FirstRun.test.tsx`

**Interfaces:**
- Consumes: `keys.state`, `keys.checked`, `settings.state`; команды `keys.set`, `keys.check`, `settings.set`.
- Produces: главное окно: если `keys.state` без ключа выбранного провайдера — мастер (шаг 1: ключ со ссылкой на консоль и кнопкой «Проверить», шаг 2: «Включи любое видео» + индикатор уровня + «Готово»); иначе — раздел «Распознавание речи»: выбор провайдера, поле ключа (`type="password"`, после сохранения очищается и показывает «Ключ сохранён»), «Проверить ключ», «Удалить ключ». Ниже — список клавиш и «Выйти» из этапа 1. В оверлее при `STT_NO_KEY` — кнопка «Настроить» → `open_main_window`.

- [ ] **Step 1: Тесты** — ввод ключа отправляет `keys.set` и очищает поле (ключ не остаётся в DOM); «Проверить» показывает «Ключ работает» / текст ошибки по `keys.checked`; смена провайдера шлёт `settings.set`; мастер показывается без ключа и скрывается после `keys.state` с ключом.
- [ ] **Step 2–4:** FAIL → реализация → `npm test`, `npm run typecheck`, `cargo test`, `cargo clippy --all-targets -- -D warnings` — PASS.
- [ ] **Step 5:** Коммит `feat(main): speech recognition keys, provider choice and first-run wizard`.

---

### Task 8b: Языки собеседника (добавлено после проверки на записях)

**[решение пользователя, 2026-12-18]** Проверка 2026-12-18 на двух минутных украинских записях: с `languages: ["ru","uk","en"]` Gladia записала 13 из 15 фраз одного видео как русские и исказила текст; с `["uk","en"]` и `["uk"]` — тот же фрагмент верно на украинском. Задержка во всех прогонах ≤ 1,49 с (медиана 0,15–0,45 с). Решение: пользователь сам выбирает языки собеседника.

- Настройка `stt_languages` — непустое подмножество `ru`/`uk`/`en`, по умолчанию все три, хранится в `settings.json`, в каноническом порядке `ru, uk, en`.
- Протокол: `SttLanguage` = `ru|uk|en`; `settings.set` несёт `stt_provider` и/или `stt_languages` (хотя бы одно); `settings.state` всегда несёт оба.
- Gladia: `language_config = {"languages": <выбор>, "code_switching": <выбрано больше одного>}`. Soniox: `language_hints = <выбор>` (подсказки у Soniox мягкие — строгость проверяется, когда пополним Soniox).
- Смена языков во время «Слушать» перезапускает поток, как смена провайдера.
- Главное окно (настройки распознавания): группа галочек «На каких языках говорит собеседник»; последнюю отмеченную снять нельзя; пояснение — снять русский перед украинским созвоном.
- Один источник настроек на все источники речи (`them`, позже `me`); на этапе 3б пересмотреть, нужны ли пользователю свои языки.
- Коммит: `feat: let the user choose the call languages`.

### Task 9: Сравнение провайдеров на записях пользователя (с пользователем)

> **Перенесено на этап 3** **[решение пользователя, 2026-12-18]**: сравнивать пока не с чем (Soniox не пополнен), Gladia проверена вживую на видео (см. Task 8b и чек-лист этапа 2). Набор записей и замер точности по `.ref.txt` — в `docs/checklists/stage-3.md`, «Перенесено с этапа 2».

**Files:**
- Create: `engine/tools/compare_stt.py`, `docs/stt-comparison.md` (отчёт), `tests/fixtures/audio/README.md` (описание набора, пишет пользователь со мной)
- Modify: `.gitignore` — `tests/fixtures/audio/*.ref.txt` (дословный текст чужой речи, как и WAV, в git не попадает)

**Interfaces:**
- Consumes: `connect_soniox`, `connect_gladia`, `TranscriptAssembler`, `KeyringKeyStore`.
- Produces: `uv run python tools/compare_stt.py ../tests/fixtures/audio --providers soniox gladia` → отчёт: для каждой записи и провайдера — реплики с языком, задержка конца реплики (медиана и максимум), время до первого текста; если рядом с WAV лежит `<имя>.ref.txt` — доля ошибок в словах (WER). Звук подаётся в реальном времени (иначе задержки бессмысленны).

- [ ] **Step 1 (пользователь):** записать ~15 фрагментов по таблице `docs/checklists/stage-2.md`, скопировать в `tests/fixtures/audio/`, для 5 из них (по одному на метку) записать дословный текст в `.ref.txt`.
- [ ] **Step 2 (пользователь):** зарегистрироваться в Gladia (подарочные 50 €), ввести ключ в главном окне (Task 8) и выбрать там Gladia. Soniox пока не пополняем (минимум 10 $) **[решение пользователя, 2026-12-18]**.
- [ ] **Step 3:** Тест скрипта на `FakeSttStream`: `test_report_has_latency_and_wer` — затем прогон на записях.
- [ ] **Step 4:** Для Gladia — что проверка ключа не создаёт платный сеанс. Проверка украинского у Soniox `stt-rt-v6` (иначе — `stt-rt-v5`) откладывается до пополнения Soniox.
- [ ] **Step 5:** **[решение пользователя, 2026-12-18]** Gladia — по умолчанию; пока Soniox не пополнен, Gladia оценивается по критериям на соответствие целям (без сравнения), Soniox — когда будет пополнен. Вместе с пользователем сверить по критериям: критерии по порядку — правильный язык и слова на переходах ru↔en и uk↔ru, задержка конца реплики (цель ≤ 1 с, предел 1,5 с — остальное бюджета §7.3 уйдёт на ответ), цена. Записать выбор и цифры в `docs/stt-comparison.md`; если после сравнения победит Soniox — сменить значение `Settings.stt_provider` по умолчанию (и начальное `settings.sttProvider` в `app/features/engine/store.ts`, и порядок в `providerNames`).
- [ ] **Step 6:** Коммит `docs: STT comparison on user recordings` (без аудио и без расшифровок чужой речи — в отчёт идут только цифры и выдержки, согласованные с пользователем).

---

### Task 10: Приёмка этапа (ручная, с пользователем)

- [ ] **Step 1:** Собрать движок и установщик (`scripts/build-engine.ps1`, `npm run tauri build -- --config src-tauri/tauri.release.conf.json`), отдать пользователю.
- [ ] **Step 2:** Добавить в `docs/checklists/stage-2.md` и пройти: первый запуск без ключа → мастер; живая расшифровка в Zoom/Meet/Discord на ru, uk, en и с переходами посреди фразы; задержка «на глаз» ≤ 1–1,5 с; выключить Wi-Fi на 20 с → отсчёт и восстановление; неверный ключ → понятная ошибка без повторов; смена наушников во время речи; «Стоп» — поток закрыт (в консоли провайдера сеанс закончился); оверлей с расшифровкой по-прежнему не виден в демонстрации экрана.
- [ ] **Step 3:** Пройти пункты, перенесённые с этапа 1 (там же).
- [ ] **Step 4:** Коммит `docs: stage 2 acceptance results`.
