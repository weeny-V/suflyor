# Суфлёр

Настольное приложение для Windows (Tauri 2 + React/TS + Python-движок): оверлей, невидимый для захвата экрана.

## Dev

```
npm install
uv sync --project engine
npm run gen:protocol   # типы TS и модели Python из protocol/messages.schema.json
npm run dev            # Vite на :5173
npm test
uv run --project engine pytest
```
