import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test } from "vitest";
import type { AnswerLang, AnswerPart, AnswerSource, Event } from "../../lib/ws/protocol";
import { errorText } from "../../ui/strings";
import { initialView, useEngine } from "../engine/store";
import { AnswerList } from "./AnswerList";

beforeEach(() => useEngine.setState({ ...initialView }));
afterEach(cleanup);

const apply = (...events: Event[]) => act(() => events.forEach((e) => useEngine.getState().apply(e)));
const started = (id: number, lang: AnswerLang = "ru", replaces: number | null = null): Event => ({
  type: "answer.started",
  kind: "speech",
  id,
  utterance_ids: [id],
  question: `Вопрос ${id}?`,
  lang,
  forced: false,
  replaces,
});
const delta = (id: number, part: "bullets" | "body", text: string): Event => ({ type: "answer.delta", id, part, text });
const done = (id: number, sources: AnswerSource[] = []): Event => ({ type: "answer.done", id, sources });
/** A whole answer whose text is «Ответ <id>». */
const answer = (id: number): Event[] => [started(id), delta(id, "body", `Ответ ${id}`), done(id)];

const header = (id: number) => screen.getByRole("button", { name: new RegExp(`«Вопрос ${id}\\?»`) });
const isOpen = (id: number, written = true) => {
  const open = header(id).getAttribute("aria-expanded") === "true";
  if (written) expect(screen.queryByText(`Ответ ${id}`) !== null).toBe(open);
  return open;
};
const list = () => screen.getByRole("region", { name: "Ответы" });
const scrollTo = (top: number) => {
  list().scrollTop = top;
  fireEvent.scroll(list());
};

describe("AnswerList: which cards are open", () => {
  test("newest card is open, older ones are collapsed", () => {
    render(<AnswerList />);
    apply(...answer(1));
    expect(isOpen(1)).toBe(true);
    apply(...answer(2));
    expect(isOpen(2)).toBe(true);
    expect(isOpen(1)).toBe(false);
    expect(screen.getAllByRole("button").map((b) => b.textContent)).toEqual(["«Вопрос 2?»", "«Вопрос 1?»"]);
  });

  test("a click opens and closes a card", () => {
    render(<AnswerList />);
    apply(...answer(1), ...answer(2));
    fireEvent.click(header(1));
    expect(isOpen(1)).toBe(true);
    fireEvent.click(header(1));
    expect(isOpen(1)).toBe(false);
    fireEvent.click(header(2));
    expect(isOpen(2)).toBe(false);
  });

  test("a card opened by the user stays open when a new one arrives", () => {
    render(<AnswerList />);
    apply(...answer(1), ...answer(2));
    fireEvent.click(header(1));
    apply(...answer(3));
    expect([isOpen(3), isOpen(2), isOpen(1)]).toEqual([true, false, true]);
  });

  test("a new answer is in view at once, also when the user has scrolled down", () => {
    render(<AnswerList />);
    apply(...answer(1), ...answer(2));
    scrollTo(120);
    apply(started(3));
    expect(list().scrollTop).toBe(0);
    expect([isOpen(3, false), isOpen(2), isOpen(1)]).toEqual([true, false, false]);
  });

  test("text that comes to the answer being read does not move it", () => {
    render(<AnswerList />);
    apply(started(1), delta(1, "bullets", "Пункт"));
    scrollTo(120);
    apply(delta(1, "body", "Ответ 1"), done(1));
    expect(list().scrollTop).toBe(120);
    expect(isOpen(1)).toBe(true);
  });

  test("an answer that replaces the newest one is in view at once", () => {
    render(<AnswerList />);
    apply(...answer(1));
    scrollTo(120);
    apply(started(2, "ru", 1));
    expect(list().scrollTop).toBe(0);
  });

  test("a task on the screen among the answers breaks nothing", () => {
    render(<AnswerList />);
    const text = (part: AnswerPart, text: string): Event => ({ type: "answer.delta", id: 2, part, text });
    apply(...answer(1), { ...started(2, "other"), kind: "screen", utterance_ids: [], question: "" } as Event);
    apply(text("start", "Начну с"), text("result", "10"), text("code", "x = 1"), text("body", "Значит, десять."));
    expect(screen.getByText("Значит, десять.")).toBeTruthy();
    apply({ type: "answer.failed", id: 2, code: "SCREEN_FAILED" });
    expect(screen.getByText(errorText.SCREEN_FAILED())).toBeTruthy();
    expect(isOpen(1)).toBe(false);
  });

  test("after a reconnect the cards opened by the user are still open, without duplicates", () => {
    render(<AnswerList />);
    apply(...answer(1), ...answer(2), ...answer(3));
    fireEvent.click(header(1));
    const item = (id: number) => ({
      id,
      kind: "speech" as const,
      question: `Вопрос ${id}?`,
      lang: "ru" as const,
      start: "",
      result: "",
      code_text: "",
      check: null,
      fix_result: "",
      fix_why: "",
      bullets: "",
      body: `Ответ ${id}`,
      sources: [],
      state: "done" as const,
      code: null,
    });
    apply({ type: "engine.ready", version: "0" }, { type: "answer.history", items: [1, 2, 3, 4].map(item) });
    expect(screen.getAllByRole("button")).toHaveLength(4);
    expect([isOpen(4), isOpen(3), isOpen(2), isOpen(1)]).toEqual([true, false, false, true]);
  });

  test("a new engine, whose ids start over, gets no open cards from the old one", () => {
    render(<AnswerList />);
    apply(...answer(1), ...answer(2));
    fireEvent.click(header(1));
    scrollTo(50);
    apply({ type: "answer.history", items: [] });
    expect(screen.queryByRole("button")).toBeNull();
    apply(...answer(1), ...answer(2));
    expect([isOpen(2), isOpen(1)]).toEqual([true, false]);
  });

  test("a card that replaces another one takes its place, open", () => {
    render(<AnswerList />);
    apply(...answer(1), ...answer(2), started(3, "ru", 2), delta(3, "body", "Ответ 3"));
    expect(screen.getAllByRole("button").map((b) => b.textContent)).toEqual(["«Вопрос 3?»", "«Вопрос 1?»"]);
    expect(isOpen(3)).toBe(true);
  });

  test("new answer does not move focus", () => {
    render(
      <>
        <input aria-label="поле" />
        <AnswerList />
      </>,
    );
    const field = screen.getByLabelText("поле");
    field.focus();
    apply(...answer(1), ...answer(2));
    expect(document.activeElement).toBe(field);
  });
});

describe("AnswerList: what a card shows", () => {
  test("bullets and the spoken text, bold without its markers", () => {
    render(<AnswerList />);
    apply(started(1), delta(1, "bullets", "**Процесс** — своя память\nПоток — **общ"), delta(1, "body", "Ну, **смот"));
    expect(screen.getAllByRole("listitem").map((li) => li.textContent)).toEqual([
      "Процесс — своя память",
      "Поток — общ",
    ]);
    expect(screen.getByText("Ну,", { exact: false }).textContent).toBe("Ну, смот");
    expect(document.body.textContent).not.toContain("**");
  });

  test("every sentence of the full answer is a line of its own", () => {
    render(<AnswerList />);
    apply(started(1), delta(1, "body", "Один упал. Остальные работают."), done(1));
    expect(screen.getByText("Один упал.").tagName).toBe("P");
    expect(screen.getByText("Остальные работают.").tagName).toBe("P");
  });

  test("a new piece keeps the sentences before it: the same elements, only the last one changes", () => {
    render(<AnswerList />);
    apply(started(1), delta(1, "body", "Один упал. Остальные"));
    const first = screen.getByText("Один упал.");
    const last = screen.getByText("Остальные");
    apply(delta(1, "body", " работают. Дальше"));
    expect(screen.getByText("Один упал.")).toBe(first);
    expect(screen.getByText("Остальные работают.")).toBe(last);
    expect(screen.getByText("Дальше").tagName).toBe("P");
  });

  test("a marker cut in half by the stream is not shown; a star that ends the answer is", () => {
    render(<AnswerList />);
    apply(started(1), delta(1, "bullets", "Не бери SELECT *"));
    expect(screen.getByRole("listitem").textContent).toBe("Не бери SELECT ");
    apply(delta(1, "body", "Вот *"));
    expect(screen.getByRole("listitem").textContent).toBe("Не бери SELECT *");
    expect(screen.queryByText("Вот *")).toBeNull();
    apply(done(1));
    expect(screen.getByText("Вот *")).toBeTruthy();
  });

  test("html in an answer is shown as text", () => {
    render(<AnswerList />);
    apply(started(1), delta(1, "body", "<img src=x onerror=alert(1)> <b>жирный</b>"));
    expect(screen.getByText("<img src=x onerror=alert(1)> <b>жирный</b>")).toBeTruthy();
    expect(document.querySelector("img, b")).toBeNull();
  });

  test("writing and slow text until the first words", () => {
    render(<AnswerList />);
    apply(started(1));
    expect(screen.getByText("Пишу ответ…")).toBeTruthy();
    apply({ type: "answer.slow", id: 1 });
    expect(screen.getByText("Claude отвечает медленно…")).toBeTruthy();
    expect(screen.queryByText("Пишу ответ…")).toBeNull();
    apply(delta(1, "bullets", "слово"));
    expect(screen.queryByText("Claude отвечает медленно…")).toBeNull();
    expect(screen.queryByText("Пишу ответ…")).toBeNull();
  });

  test("a failed answer keeps its text and tells why", () => {
    render(<AnswerList />);
    apply(started(1), delta(1, "body", "Начало"), { type: "answer.failed", id: 1, code: "LLM_OVERLOADED" });
    expect(screen.getByText("Начало")).toBeTruthy();
    expect(screen.getByText("Claude сейчас перегружен. Нажми Ctrl+Shift+A, чтобы попробовать ещё раз.")).toBeTruthy();
  });

  test("sources and template note", () => {
    render(<AnswerList />);
    apply(
      started(1),
      delta(1, "body", "a"),
      done(1, [
        { kind: "file", name: "resume.pdf" },
        { kind: "file", name: "вакансия.docx" },
        { kind: "general", name: null },
        { kind: "template", name: null },
      ]),
    );
    expect(screen.getByText("из: resume.pdf, вакансия.docx")).toBeTruthy();
    expect(screen.getByText("из общих знаний")).toBeTruthy();
    expect(screen.getByText("В файлах этого нет — подставь своё")).toBeTruthy();
  });

  test("an answer without known sources has no source line", () => {
    render(<AnswerList />);
    apply(started(1), delta(1, "body", "a"), done(1));
    expect(document.body.textContent).toBe("«Вопрос 1?»a");
  });

  test("the flag names the language; other languages have none", () => {
    render(<AnswerList />);
    apply(started(1, "ru"), started(2, "uk"), started(3, "en"), started(4, "other"));
    const flag = (id: number) => within(header(id)).queryByRole("img")?.getAttribute("aria-label");
    expect([1, 2, 3, 4].map(flag)).toEqual(["Русский", "Украинский", "Английский", undefined]);
  });
});
