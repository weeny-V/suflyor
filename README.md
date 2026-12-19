# Суфлёр

Настольное приложение для Windows (Tauri 2 + React/TS + Python-движок): оверлей поверх всех окон,
невидимый при демонстрации экрана. Этап 1 — запись фрагментов реальных созвонов: звук системы
(WASAPI loopback устройства вывода по умолчанию) в WAV 16 кГц моно.

## Что нужно установить

- Windows 10 2004+ или Windows 11.
- [Node.js 22 LTS](https://nodejs.org/).
- [uv](https://docs.astral.sh/uv/) — ставит Python 3.12 и зависимости движка сам.
- [Rust](https://rustup.rs/) stable, toolchain `x86_64-pc-windows-msvc`.
- Visual Studio Build Tools 2022 с компонентом «Разработка классических приложений на C++»
  (MSVC и Windows SDK) — без него Rust не соберёт приложение.
- WebView2 Runtime — в Windows 11 уже есть; в Windows 10 при необходимости поставить
  [Evergreen Runtime](https://developer.microsoft.com/microsoft-edge/webview2/).

## Длинные пути

Путь к сборке Rust не должен превышать 260 символов (MAX_PATH), иначе сборка падает с ошибками
про ненайденные файлы. Либо держи репозиторий по короткому пути (например, `C:\dev\suflyor`),
либо задай короткую папку сборки перед командами `cargo`/`tauri`:

```powershell
$env:CARGO_TARGET_DIR = "C:\t\suflyor"
```

## Запуск для разработки

```powershell
npm install
uv sync --directory engine
npm run tauri dev
```

`npm run tauri dev` поднимает Vite на :5173, собирает оболочку и запускает движок из исходников
через `uv`. Оверлей появляется сразу, главное окно и выход — в меню значка в трее.
Горячие клавиши: Ctrl+Shift+Space — подсказки, Ctrl+Shift+L — «Слушать», Ctrl+Shift+A — ответить на
последнюю фразу, Ctrl+Shift+S — снять область с задачей, Ctrl+Shift+F — снять весь экран,
Ctrl+Shift+Alt+S — значок в трее, Ctrl+Shift+Alt+O — главное окно. Повторный запуск возвращает
значок и открывает главное окно.

## Проверки

```powershell
npm run check:protocol     # типы TS и модели Python совпадают с protocol/messages.schema.json
npm run typecheck
npm test
npm run build

cd engine
uv run pytest
uv run ruff check
uv run ruff format --check
uv run pyright
cd ..

cargo fmt --check --manifest-path src-tauri/Cargo.toml
cargo clippy --manifest-path src-tauri/Cargo.toml --all-targets -- -D warnings
cargo test --manifest-path src-tauri/Cargo.toml
```

После правки `protocol/messages.schema.json` — `npm run gen:protocol`.

## Сборка установщика

Сначала собрать движок в один exe (PyInstaller), потом установщик с конфигом релиза:

```powershell
powershell -ExecutionPolicy Bypass -File scripts/build-engine.ps1
npm run tauri build -- --config src-tauri/tauri.release.conf.json
```

Важно: простой `npm run tauri build` без `--config src-tauri/tauri.release.conf.json` соберёт
установщик без движка — приложение запустится, но движок не стартует никогда.

Установщик NSIS появится в `<папка сборки>\release\bundle\nsis\`.

## Где что лежит

- Записи: `%APPDATA%\Suflyor\recordings\` (имя — дата, время и метка, например
  `2026-12-18_14-03-12_ru-en.wav`).
- Логи: `%APPDATA%\Suflyor\logs\` — `engine.log` (движок) и `shell.log` (оболочка).
