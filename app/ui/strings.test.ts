import { describe, expect, test } from "vitest";
import type { ErrorCode } from "../lib/ws/protocol";
import { errorText } from "./strings";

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
