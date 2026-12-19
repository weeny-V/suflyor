import { describe, expect, test } from "vitest";
import type { ErrorCode } from "../lib/ws/protocol";
import {
  actionErrorText,
  detectorHint,
  errorText,
  keyCheckText,
  keyStateText,
  modelHint,
  refusedKeyHint,
  strings,
} from "./strings";

describe("errorText", () => {
  const codes = Object.keys(errorText) as ErrorCode[];

  test("every error text has no code and no Latin enum name", () => {
    for (const code of codes) {
      const text = errorText[code]({ device: "Наушники", seconds: 10, provider: "anthropic", file: "cv.pdf" });
      expect(text, code).not.toContain("_");
      expect(text, code).not.toContain("LLM");
      expect(text, code).not.toContain(code);
      expect(text.length, code).toBeGreaterThan(0);
    }
  });

  test("a key that could not be saved or deleted: one text for both", () => {
    expect(errorText.KEY_SAVE_FAILED()).toBe(
      "Не удалось сохранить или удалить ключ в Windows. Попробуй ещё раз; подробности — в логе.",
    );
  });

  test("a refused key: what to do is the same everywhere, the hotkey only in the overlay", () => {
    const todo = "Проверь его в консоли app.gladia.io и введи заново";
    expect(refusedKeyHint("gladia")).toBe(`${todo}.`);
    expect(keyCheckText("STT_BAD_KEY", "gladia")).toBe(`Ключ не подошёл. ${todo}.`);
    const overlay = `Ключ распознавания не подошёл. ${todo} (Ctrl+Shift+Alt+O).`;
    expect(errorText.STT_BAD_KEY({ provider: "gladia" })).toBe(overlay);
  });

  test("the Claude key texts point at the Claude console", () => {
    expect(errorText.LLM_BAD_KEY()).toContain("platform.claude.com");
    expect(errorText.LLM_NO_KEY()).toBe("Чтобы получать ответы, добавь ключ Claude — Ctrl+Shift+Alt+O");
  });
});

describe("the main window", () => {
  test("no error there sends to a hotkey", () => {
    for (const code of Object.keys(errorText) as ErrorCode[]) {
      if (!/^(LLM|PROFILE|FILE|SETTINGS|KEY)_/.test(code)) continue;
      const text = actionErrorText({ code });
      expect(text, code).not.toContain("Ctrl+");
      expect(text, code).not.toContain("_");
    }
    expect(actionErrorText("noConnection")).toBe("Нет связи с движком, попробуй ещё раз");
  });

  test("each list of models calls its own default the default", () => {
    expect(modelHint("sonnet")).toBe("быстро и умно — по умолчанию");
    expect(modelHint("haiku")).toBe("быстрее и дешевле всего");
    expect(detectorHint("haiku")).toContain("по умолчанию");
    expect(detectorHint("sonnet")).not.toContain("по умолчанию");
    expect(modelHint("opus")).toBe("умнее, но медленнее и вдвое дороже");
    expect(modelHint("mythos")).toBe("самая умная, медленная и дорогая");
    expect(modelHint(null)).toBe("цена — на claude.com/pricing");
    expect(modelHint("something new")).toBe("цена — на claude.com/pricing");
  });

  test("the size of files", () => {
    expect(strings.tokens(12_345)).toBe("≈ 12 тыс. токенов");
    expect(strings.tokens(420)).toBe("меньше 1 тыс. токенов");
  });
});

describe("the state of a key", () => {
  const today = new Date(2026, 11, 19, 14, 30);
  const at = (...time: [number, number, number, number, number]) => new Date(...time).getTime() / 1000;

  test("no key, and one that nobody has checked", () => {
    expect(keyStateText({ state: "none" }, today)).toBe("Ключа нет");
    expect(keyStateText({ state: "unchecked" }, today)).toBe("Ключ сохранён, но ещё не проверен");
  });

  test("the date: today with the time, then the day, then with the year", () => {
    const works = (time: number) => keyStateText({ state: "works", at: time }, today);
    expect(works(at(2026, 11, 19, 9, 5))).toBe("Ключ работает, проверен сегодня в 09:05");
    expect(works(at(2026, 11, 18, 23, 59))).toBe("Ключ работает, проверен 18 декабря");
    expect(works(at(2025, 11, 19, 14, 30))).toBe("Ключ работает, проверен 19 декабря 2025");
    expect(keyStateText({ state: "refused", at: at(2026, 4, 2, 1, 1) }, today)).toBe("Ключ не подошёл, проверен 2 мая");
  });
});
