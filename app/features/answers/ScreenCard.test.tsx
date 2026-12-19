import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test } from "vitest";
import type { AnswerCheckState, AnswerHistoryItem, AnswerPart, ErrorCode, Event } from "../../lib/ws/protocol";
import { errorText } from "../../ui/strings";
import { initialView, useEngine } from "../engine/store";
import { AnswerList } from "./AnswerList";

beforeEach(() => useEngine.setState({ ...initialView }));
afterEach(cleanup);

const apply = (...events: Event[]) => act(() => events.forEach((e) => useEngine.getState().apply(e)));
const started = (id: number): Event => ({
  type: "answer.started",
  kind: "screen",
  id,
  utterance_ids: [],
  question: "",
  lang: "other",
  forced: false,
  replaces: null,
});
const part = (id: number, p: AnswerPart, text: string): Event => ({ type: "answer.delta", id, part: p, text });
const failed = (id: number, code: ErrorCode): Event => ({ type: "answer.failed", id, code });
const list = () => screen.getByRole("region", { name: "Ответы" });
const before = (a: Node, b: Node) => Boolean(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING);
const header = () => screen.getByRole("button", { name: /Задача с экрана/ });

describe("a task on the screen: the parts and their order", () => {
  test("start, result, steps, code and the spoken part come in this order, and stay in it", () => {
    render(<AnswerList />);
    // the parts arrive in an order of their own: the card does not follow it
    apply(
      started(1),
      part(1, "body", "Значит, ответ десять."),
      part(1, "code", "x = 10"),
      part(1, "bullets", "Берём **закон** сохранения"),
      part(1, "result", "10 м/с"),
      part(1, "start", "Начну с условия"),
    );
    const at = (text: string) => screen.getByText(text, { exact: false });
    const order = [
      screen.getByText("С чего начать"),
      at("Начну с условия"),
      screen.getByText("Ответ"),
      at("10 м/с"),
      screen.getByRole("listitem"),
      at("x = 10"),
      screen.getByText("Что сказать дальше"),
      at("Значит, ответ десять."),
    ];
    order.slice(1).forEach((node, i) => expect(before(order[i]!, node), `${i}`).toBe(true));
  });

  test("a card of one part shows that part alone, with no empty headings", () => {
    render(<AnswerList />);
    apply(started(1), part(1, "start", "Начну с условия"));
    expect(screen.getByText("С чего начать")).toBeTruthy();
    for (const label of ["Ответ", "Что сказать дальше"]) expect(screen.queryByText(label)).toBeNull();
    expect(document.querySelector("pre")).toBeNull();
    expect(screen.queryByRole("listitem")).toBeNull();
  });

  test("the card is open and named «Задача с экрана», the older cards are collapsed", () => {
    render(<AnswerList />);
    apply(started(1), part(1, "result", "Один"), started(2), part(2, "result", "Два"));
    expect(screen.getAllByRole("button").map((b) => b.getAttribute("aria-expanded"))).toEqual(["true", "false"]);
    expect(screen.getByText("Два")).toBeTruthy();
    expect(screen.queryByText("Один", { selector: ".screen-result p" })).toBeNull();
    fireEvent.click(screen.getAllByRole("button")[1]!);
    expect(screen.getByText("Один", { selector: ".screen-result p" })).toBeTruthy();
  });

  test("every part but the code has bold without its marks, and powers with their stars", () => {
    render(<AnswerList />);
    apply(
      started(1),
      part(1, "start", "Начну с **условия**"),
      part(1, "result", "**B**\nk = 2**10 = 1024"),
      part(1, "bullets", "Берём **закон Ома**\nПодставляем"),
      part(1, "body", "Ну, **вот**, это `x**2`"),
    );
    expect([...document.querySelectorAll("p, li")].map((x) => x.textContent)).toEqual([
      "Начну с условия",
      "B",
      "k = 2**10 = 1024",
      "Берём закон Ома",
      "Подставляем",
      "Ну, вот, это x**2",
    ]);
    expect([...document.querySelectorAll("strong")].map((x) => x.textContent)).toEqual([
      "условия",
      "B",
      "закон Ома",
      "вот",
    ]);
  });

  test("half a mark at the end of the part being written waits; in a finished part it is a star", () => {
    render(<AnswerList />);
    const last = () => [...document.querySelectorAll("p, li")].at(-1)?.textContent;
    apply(started(1), part(1, "start", "Начну *"));
    expect(last()).toBe("Начну ");
    apply(part(1, "result", "SELECT *"));
    expect(screen.getByText("Начну *")).toBeTruthy();
    expect(last()).toBe("SELECT ");
    apply(part(1, "body", "Вот *"));
    expect(screen.getByText("SELECT *")).toBeTruthy();
    expect(last()).toBe("Вот ");
    apply({ type: "answer.done", id: 1, sources: [] });
    expect(last()).toBe("Вот *");
  });

  test("the result in the header of a collapsed card has no marks either", () => {
    render(<AnswerList />);
    apply(started(1), part(1, "result", "**B**, 2**10"));
    fireEvent.click(header());
    expect(header().textContent).toBe("Задача с экрана — B, 2**10");
  });

  test("the code is shown as it came: tabs, indents, markers, html and stars", () => {
    render(<AnswerList />);
    const code = "def f(x):\n    if x < 1:  # <b>\n\treturn **x**\n---\n- x\n@@ -1 +1 @@\nx = 1 * 2 ** 3";
    apply(started(1), part(1, "code", code.slice(0, 20)), part(1, "code", code.slice(20)));
    const pre = document.querySelector("pre");
    expect(pre?.textContent).toBe(code);
    expect(pre?.querySelector("strong, b")).toBeNull();
  });

  test("code of many lines and long lines stays in one block", () => {
    render(<AnswerList />);
    const code = Array.from({ length: 25 }, (_, i) => `    value_${i} = compute(${"argument, ".repeat(12)})`).join(
      "\n",
    );
    apply(started(1), part(1, "code", code));
    expect(document.querySelectorAll("pre")).toHaveLength(1);
    expect(document.querySelector("pre")?.textContent).toBe(code);
  });

  test("sources are shown at the end like in a voice answer", () => {
    render(<AnswerList />);
    apply(started(1), part(1, "body", "Конец"), {
      type: "answer.done",
      id: 1,
      sources: [{ kind: "general", name: null }],
    });
    const source = screen.getByText("из общих знаний");
    expect(before(screen.getByText("Конец"), source)).toBe(true);
  });
});

describe("a task on the screen: the look shared with the voice answers", () => {
  const classes = () => [...(header().closest("article")?.classList ?? [])];

  // the station on the line is drawn from these classes
  test("the station: open, being written, folded", () => {
    render(<AnswerList />);
    apply(started(1));
    expect(classes()).toEqual(["card", "screen-card", "open", "writing"]);
    apply({ type: "answer.slow", id: 1 });
    expect(classes()).toContain("writing");
    fireEvent.click(header());
    expect(classes()).toEqual(["card", "screen-card", "writing"]);
    apply({ type: "answer.done", id: 1, sources: [] });
    expect(classes()).toEqual(["card", "screen-card"]);
    fireEvent.click(header());
    expect(classes()).toEqual(["card", "screen-card", "open"]);
  });

  test("a card that failed is not being written", () => {
    render(<AnswerList />);
    apply(started(1), part(1, "start", "Начну"), failed(1, "LLM_NETWORK"));
    expect(classes()).toEqual(["card", "screen-card", "open"]);
  });

  test("what is read aloud has a sentence to a line, the result stays as it came", () => {
    render(<AnswerList />);
    apply(
      started(1),
      part(1, "start", "Так, тело падает. Начну с энергии."),
      part(1, "result", "Вариант B. Это 10 м/с"),
      part(1, "body", "Масса сокращается. Остаётся корень."),
    );
    expect([...document.querySelectorAll("p")].map((x) => x.textContent)).toEqual([
      "Так, тело падает.",
      "Начну с энергии.",
      "Вариант B. Это 10 м/с",
      "Масса сокращается.",
      "Остаётся корень.",
    ]);
  });

  test("the steps are a numbered list", () => {
    render(<AnswerList />);
    apply(started(1), part(1, "bullets", "Один\nДва"));
    expect(screen.getByRole("list").tagName).toBe("OL");
    expect(screen.getAllByRole("listitem").map((x) => x.textContent)).toEqual(["Один", "Два"]);
  });
});

const check = (id: number, state: AnswerCheckState, result = "", why = ""): Event => ({
  type: "answer.check",
  id,
  state,
  result,
  why,
});
const done = (id: number): Event => ({ type: "answer.done", id, sources: [] });

describe("a task on the screen: an answer without a start", () => {
  const headings = () => screen.queryAllByRole("heading").map((h) => h.textContent);
  const quick = (id = 1) => [
    started(id),
    part(id, "result", "C. is cooking"),
    part(id, "body", "Тут є слово now. Отже, зараз."),
  ];

  test("no headings: the result and why, a sentence to a line", () => {
    render(<AnswerList />);
    apply(...quick());
    expect(headings()).toEqual([]);
    expect([...document.querySelectorAll("p")].map((x) => x.textContent)).toEqual([
      "C. is cooking",
      "Тут є слово now.",
      "Отже, зараз.",
    ]);
  });

  test("the steps and the code of a test stand between them, as in any solution", () => {
    render(<AnswerList />);
    apply(started(1), part(1, "body", "Бо так."), part(1, "bullets", "Шаг"), part(1, "result", "C"));
    expect(headings()).toEqual([]);
    expect(before(screen.getByText("C"), screen.getByRole("listitem"))).toBe(true);
    expect(before(screen.getByRole("listitem"), screen.getByText("Бо так."))).toBe(true);
  });

  test("the check has a line below the answer, the card is being written until it ends", () => {
    render(<AnswerList />);
    apply(...quick());
    expect(screen.queryByText(/Перепровер/)).toBeNull();
    apply(check(1, "checking"));
    expect(before(screen.getByText("Отже, зараз."), screen.getByText("Перепроверяю…"))).toBe(true);
    expect(header().closest("article")?.classList.contains("writing")).toBe(true);
    const answer = screen.getByText("C. is cooking");
    apply(check(1, "confirmed"), done(1));
    expect(screen.queryByText("Перепроверяю…")).toBeNull();
    expect(screen.getByText("Перепроверено")).toBeTruthy();
    expect(screen.getByText("C. is cooking")).toBe(answer);
    expect(header().closest("article")?.classList.contains("writing")).toBe(false);
  });

  test("an answer being checked is whole: a star at its end is a star", () => {
    render(<AnswerList />);
    apply(started(1), part(1, "result", "SELECT *"));
    expect(screen.queryByText("SELECT *")).toBeNull();
    apply(check(1, "checking"));
    expect(screen.getByText("SELECT *")).toBeTruthy();
  });

  test("a check that failed says so and leaves the answer", () => {
    render(<AnswerList />);
    apply(...quick(), check(1, "checking"), check(1, "failed"), done(1));
    expect(screen.getByText("Перепроверить не вышло")).toBeTruthy();
    expect(screen.getByText("C. is cooking").closest("del, s")).toBeNull();
  });

  test("a wrong answer is struck through in its place, the right one is below", () => {
    render(<AnswerList />);
    apply(...quick(), check(1, "checking"), check(1, "corrected", "B. cooks\n2 — A", "Це щоранку."), done(1));
    for (const text of ["C. is cooking", "Отже, зараз."]) {
      expect(screen.getByText(text).closest("del"), text).not.toBeNull();
    }
    expect(screen.getByRole("deletion")).toBeTruthy();
    expect(headings()).toEqual(["Поправка"]);
    const order = ["Отже, зараз.", "Поправка", "B. cooks", "2 — A", "Це щоранку."].map((x) => screen.getByText(x));
    order.slice(1).forEach((node, i) => expect(before(order[i]!, node), `${i}`).toBe(true));
    for (const node of order.slice(1)) expect(node.closest("del")).toBeNull();
    expect(screen.queryByText(/Перепровер/)).toBeNull();
  });

  test("of several answers only the wrong ones are struck through and corrected", () => {
    render(<AnswerList />);
    apply(
      started(1),
      part(1, "result", "1 — B. is\n2 — A. went\n3 — **C.** the"),
      check(1, "corrected", "1 — B. is\n2 — B. goes\n3 — **D.** an", "Бо every day."),
      done(1),
    );
    expect(screen.getAllByRole("deletion").map((x) => x.textContent)).toEqual(["2 — A. went", "3 — C. the"]);
    expect([...document.querySelectorAll("p")].map((x) => x.textContent)).toEqual([
      "1 — B. is",
      "2 — A. went",
      "3 — C. the",
      "2 — B. goes",
      "3 — D. an",
      "Бо every day.",
    ]);
    expect(headings()).toEqual(["Поправка"]);
  });

  test("why of the wrong answers goes with them", () => {
    render(<AnswerList />);
    apply(started(1), part(1, "result", "1 — B\n2 — A"), part(1, "body", "Бо так."));
    apply(check(1, "corrected", "1 — B\n2 — C"));
    expect(screen.getAllByRole("deletion").map((x) => x.textContent)).toEqual(["2 — A", "Бо так."]);
  });

  test("an answer that was missed is added, and nothing is struck through", () => {
    render(<AnswerList />);
    apply(started(1), part(1, "result", "1 — B\n3 — A"), part(1, "body", "Бо так."));
    apply(check(1, "corrected", "1 — B\n3 — A\n2 — C"));
    expect(screen.queryByRole("deletion")).toBeNull();
    expect(before(screen.getByText("Поправка"), screen.getByText("2 — C"))).toBe(true);
    expect(screen.getAllByText("1 — B")).toHaveLength(1);
  });

  test("one wrong, one missed", () => {
    render(<AnswerList />);
    apply(started(1), part(1, "result", "1 — B\n3 — A"), check(1, "corrected", "1 — B\n3 — D\n2 — C"));
    expect(screen.getAllByRole("deletion").map((x) => x.textContent)).toEqual(["3 — A"]);
    expect([...document.querySelectorAll("p")].map((x) => x.textContent)).toEqual(["1 — B", "3 — A", "3 — D", "2 — C"]);
  });

  test("a part of the answer was too much: it is struck through, the right answer is told", () => {
    render(<AnswerList />);
    apply(started(1), part(1, "result", "x = 2\nx = 3"), check(1, "corrected", "x = 2"));
    expect(screen.getAllByRole("deletion").map((x) => x.textContent)).toEqual(["x = 3"]);
    expect(screen.getAllByText("x = 2")).toHaveLength(2);
  });

  test("an option that was too much: only it is struck through, the others are told", () => {
    render(<AnswerList />);
    apply(started(1), part(1, "result", "1. GET\n2. POST\n3. PUT"), check(1, "corrected", "1. GET\n3. PUT"));
    expect(screen.getAllByRole("deletion").map((x) => x.textContent)).toEqual(["2. POST"]);
    expect(screen.getAllByText("3. PUT")).toHaveLength(2);
  });

  test("the folded title tells the line that was corrected, not the first one", () => {
    render(<AnswerList />);
    apply(started(1), part(1, "result", "1 — B\n3 — A"), check(1, "corrected", "1 — B\n3 — B. since"), done(1));
    fireEvent.click(header());
    expect(header().textContent).toBe("Задача с экрана — поправка: 3 — B. since");
  });

  test("the folded title tells the right answer", () => {
    render(<AnswerList />);
    apply(...quick(), check(1, "checking"));
    fireEvent.click(header());
    expect(header().textContent).toBe("Задача с экрана — C. is cooking");
    apply(check(1, "corrected", "**B.** cooks", "Це щоранку."));
    expect(header().textContent).toBe("Задача с экрана — поправка: B. cooks");
  });
});

describe("a task on the screen: waiting", () => {
  test("«Разбираюсь с задачей…» until the start, then «Решаю задачу…» below the start", () => {
    render(<AnswerList />);
    apply(started(1));
    expect(screen.getByText("Разбираюсь с задачей…")).toBeTruthy();
    expect(screen.queryByText("Решаю задачу…")).toBeNull();
    apply(part(1, "start", "Начну с условия"));
    expect(screen.queryByText("Разбираюсь с задачей…")).toBeNull();
    // under the start: what is being read does not move when the placeholder goes
    expect(before(screen.getByText("Начну с условия"), screen.getByText("Решаю задачу…"))).toBe(true);
    apply(part(1, "start", ", потом считаем"));
    expect(screen.getByText("Начну с условия, потом считаем")).toBeTruthy();
    apply(part(1, "result", "42"));
    expect(screen.queryByText("Решаю задачу…")).toBeNull();
    expect(screen.getByText("Начну с условия, потом считаем")).toBeTruthy();
  });

  test("the start keeps its element when the placeholder is replaced", () => {
    render(<AnswerList />);
    apply(started(1), part(1, "start", "Начну"));
    const start = screen.getByText("Начну");
    apply(part(1, "result", "42"), part(1, "bullets", "Шаг"), part(1, "code", "x"), part(1, "body", "Итак"));
    expect(screen.getByText("Начну")).toBe(start);
  });

  test("a slow start says so; no placeholder when the card is done", () => {
    render(<AnswerList />);
    apply(started(1), { type: "answer.slow", id: 1 });
    expect(screen.getByText("Claude отвечает медленно…")).toBeTruthy();
    apply(part(1, "start", "Начну"), { type: "answer.done", id: 1, sources: [] });
    expect(screen.queryByText("Решаю задачу…")).toBeNull();
  });
});

describe("a task on the screen: scrolling", () => {
  test("the new card is in view at once; what is written to it later does not scroll the list", () => {
    render(<AnswerList />);
    apply(started(1), part(1, "result", "Один"), started(2));
    list().scrollTop = 90;
    fireEvent.scroll(list());
    apply(part(2, "start", "Начну"), part(2, "result", "Два"), part(2, "code", "x = 1\n".repeat(30)));
    expect(list().scrollTop).toBe(90);
    apply(started(3));
    expect(list().scrollTop).toBe(0);
  });

  test("a new card replaces the one that is being written", () => {
    render(<AnswerList />);
    apply(started(1), part(1, "start", "Старое"), { ...started(2), replaces: 1 } as Event, part(2, "start", "Новое"));
    expect(screen.queryByText("Старое")).toBeNull();
    expect(screen.getByText("Новое")).toBeTruthy();
    expect(screen.getAllByRole("button")).toHaveLength(1);
  });
});

describe("a task on the screen: errors", () => {
  test("an error after the start keeps what has come, above the error", () => {
    render(<AnswerList />);
    apply(started(1), part(1, "start", "Начну с условия"), part(1, "code", "x = ("), failed(1, "LLM_NETWORK"));
    const text = "Нет связи с Claude. Проверь интернет и сними задачу ещё раз (Ctrl+Shift+S).";
    expect(screen.getByText(text)).toBeTruthy();
    expect(before(screen.getByText("Начну с условия"), screen.getByText(text))).toBe(true);
    expect(document.querySelector("pre")?.textContent).toBe("x = (");
    expect(screen.queryByText("Решаю задачу…")).toBeNull();
  });

  test("the texts are about the screen, not about the last phrase", () => {
    render(<AnswerList />);
    const wanted: Partial<Record<ErrorCode, string>> = {
      LLM_NETWORK: "Нет связи с Claude. Проверь интернет и сними задачу ещё раз (Ctrl+Shift+S).",
      LLM_OVERLOADED: "Claude сейчас перегружен. Сними задачу ещё раз (Ctrl+Shift+S).",
      LLM_RATE_LIMIT: "Слишком много запросов к Claude. Подожди минуту и сними задачу ещё раз (Ctrl+Shift+S).",
      LLM_REFUSED: "Claude отказался решать эту задачу.",
      LLM_FAILED:
        "Ответ не получился из-за внутренней ошибки. Сними задачу ещё раз (Ctrl+Shift+S); подробности — в логе.",
    };
    let id = 0;
    for (const [code, text] of Object.entries(wanted)) {
      apply(started(++id), failed(id, code as ErrorCode));
      expect(screen.getByText(text), code).toBeTruthy();
    }
    expect(document.body.textContent).not.toContain("Ctrl+Shift+A");
  });

  test("voice answers keep their texts", () => {
    expect(errorText.LLM_NETWORK()).toBe("Нет связи с Claude. Проверь интернет и нажми Ctrl+Shift+A.");
    expect(errorText.LLM_REFUSED()).toBe("Claude отказался отвечать на этот вопрос.");
    expect(errorText.LLM_OVERLOADED()).toBe("Claude сейчас перегружен. Нажми Ctrl+Shift+A, чтобы попробовать ещё раз.");
  });

  test("the other errors read the same on a screen card", () => {
    render(<AnswerList />);
    apply(started(1), failed(1, "SCREEN_FAILED"));
    expect(screen.getByText(errorText.SCREEN_FAILED())).toBeTruthy();
    expect(screen.queryByText("Разбираюсь с задачей…")).toBeNull();
  });
});

describe("a task on the screen: from the history", () => {
  const item = (over: Partial<AnswerHistoryItem>): AnswerHistoryItem => ({
    id: 1,
    kind: "screen",
    question: "",
    lang: "other",
    start: "Начну",
    result: "7",
    code_text: "print(7)",
    check: null,
    fix_result: "",
    fix_why: "",
    bullets: "Шаг **один**",
    body: "Итого семь",
    sources: [],
    state: "done",
    code: null,
    ...over,
  });

  test("a restored card shows all its parts", () => {
    render(<AnswerList />);
    apply({ type: "answer.history", items: [item({})] });
    for (const text of ["Начну", "7", "Итого семь"]) expect(screen.getByText(text)).toBeTruthy();
    expect(document.querySelector("pre")?.textContent).toBe("print(7)");
    expect(header().getAttribute("aria-expanded")).toBe("true");
  });

  test("a corrected answer is restored with its correction", () => {
    render(<AnswerList />);
    const fixed = { start: "", bullets: "", code_text: "", check: "corrected", fix_result: "8", fix_why: "Бо так." };
    apply({ type: "answer.history", items: [item(fixed as Partial<AnswerHistoryItem>)] });
    expect(screen.getByText("7").closest("del")).not.toBeNull();
    expect(before(screen.getByText("7"), screen.getByText("8"))).toBe(true);
  });

  test("a card cut off by an error is restored with its error", () => {
    render(<AnswerList />);
    apply({ type: "answer.history", items: [item({ state: "failed", code: "LLM_OVERLOADED", body: "" })] });
    expect(screen.getByText("Claude сейчас перегружен. Сними задачу ещё раз (Ctrl+Shift+S).")).toBeTruthy();
    expect(screen.getByText("Начну")).toBeTruthy();
  });
});
