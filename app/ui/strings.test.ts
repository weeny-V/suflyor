import { describe, expect, test } from "vitest";
import type { ErrorCode } from "../lib/ws/protocol";
import { actionErrorText, detectorHint, errorText, modelHint, strings } from "./strings";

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
