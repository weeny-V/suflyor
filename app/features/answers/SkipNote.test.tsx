import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, test } from "vitest";
import type { SkipReason } from "../../lib/ws/protocol";
import { SkipNote } from "./SkipNote";

afterEach(cleanup);

test.each<[SkipReason, string | null, string]>([
  ["not_question", null, "Не похоже на вопрос. Ответить всё равно — Ctrl+Shift+A"],
  [
    "other_person",
    "Марина",
    "Вопрос адресован другому: Марина (режим „Только мне“). Ответить всё равно — Ctrl+Shift+A",
  ],
  ["other_person", null, "Вопрос адресован не тебе (режим „Только мне“). Ответить всё равно — Ctrl+Shift+A"],
  ["check_failed", null, "Не удалось понять, вопрос ли это. Ответить — Ctrl+Shift+A"],
])("skip texts: %s, %s", (reason, addressee, text) => {
  render(<SkipNote skipped={{ utteranceId: 1, reason, addressee }} />);
  expect(screen.getByText(text)).toBeTruthy();
});

test("«Только мне»: the mode is named, it may be the reason", () => {
  render(<SkipNote onlyMe skipped={{ utteranceId: 1, reason: "not_question", addressee: null }} />);
  expect(
    screen.getByText("Режим „Только мне“: имя не прозвучало или это не вопрос. Ответить всё равно — Ctrl+Shift+A"),
  ).toBeTruthy();
});

test("a very long name is cut, the hotkey stays", () => {
  const addressee = "Александра Константиновна Верещагина-Преображенская из отдела сопровождения проектов";
  render(<SkipNote skipped={{ utteranceId: 1, reason: "other_person", addressee }} />);
  expect(
    screen.getByText(
      "Вопрос адресован другому: Александра Константиновна Верещ… (режим „Только мне“). Ответить всё равно — Ctrl+Shift+A",
    ),
  ).toBeTruthy();
});

test("nothing without a skipped phrase", () => {
  const { container } = render(<SkipNote skipped={null} />);
  expect(container.firstChild).toBeNull();
});
