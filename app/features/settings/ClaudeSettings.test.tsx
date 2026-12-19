import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import type { Command, Event, ModelInfo } from "../../lib/ws/protocol";
import { initialView, useEngine } from "../engine/store";
import { ClaudeSettings } from "./ClaudeSettings";

const model = (id: string, name: string, line: string | null, can_detect = true): ModelInfo => ({
  id,
  name,
  line,
  can_detect,
});
const models = [
  model("s", "Sonnet 5.5", "sonnet"),
  model("o", "Opus 5.5", "opus", false),
  model("h", "Haiku 5.5", "haiku"),
];

beforeEach(() =>
  useEngine.setState({
    ...initialView,
    conn: "open",
    received: { keys: true, settings: true },
    keys: { soniox: false, gladia: true, anthropic: true },
    models,
    chosenModels: { answer: "s", detector: "h", screen: "s" },
    overlaySize: "medium",
  }),
);
afterEach(cleanup);

const apply = (e: Event) => act(() => useEngine.getState().apply(e));
const setup = (send = vi.fn((_cmd: Command) => true)) => {
  render(<ClaudeSettings send={send} />);
  return send;
};
const answers = () => screen.getByRole("combobox", { name: /^Модель ответов/ });
const detector = () => screen.getByRole("combobox", { name: /^Модель проверки/ });
const options = () => screen.getAllByRole("option").map((o) => o.firstChild?.textContent);

describe("the key", () => {
  test("where to get it and how to paste it", () => {
    setup();
    expect(screen.getByText("Ключ берётся в консоли platform.claude.com")).toBeTruthy();
    expect(screen.getByText(/Ctrl\+V/)).toBeTruthy();
  });

  test("a failed check tells the reason without hotkeys", () => {
    const send = setup();
    fireEvent.click(screen.getByRole("button", { name: "Проверить ключ" }));
    expect(send).toHaveBeenCalledWith({ type: "keys.check", provider: "anthropic" });
    expect(screen.getByText("Проверяю ключ…")).toBeTruthy();
    apply({ type: "keys.checked", provider: "anthropic", ok: false, code: "LLM_NETWORK" });
    expect(screen.getByText("Нет связи с Claude. Проверь интернет и попробуй ещё раз.")).toBeTruthy();
    expect(screen.queryByText("Проверяю ключ…")).toBeNull();
  });
});

describe("the models", () => {
  test("choosing one for the answers sends it and shows it at once", () => {
    const send = setup();
    fireEvent.click(answers());
    expect(options()).toEqual(["Sonnet 5.5", "Opus 5.5", "Haiku 5.5"]);
    expect(screen.getByText("умнее, но медленнее и вдвое дороже")).toBeTruthy();
    fireEvent.click(screen.getByRole("option", { name: /Opus/ }));
    expect(send).toHaveBeenCalledWith({ type: "settings.set", answer_model: "o" });
    expect(answers().textContent).toContain("Opus");
    apply({ type: "error", code: "SETTINGS_SAVE_FAILED", debug: "" });
    expect(answers().textContent).toContain("Sonnet");
  });

  test("detector list hides models that cannot detect", () => {
    const send = setup();
    fireEvent.click(detector());
    expect(options()).toEqual(["Sonnet 5.5", "Haiku 5.5"]);
    fireEvent.click(screen.getByRole("option", { name: /Sonnet/ }));
    expect(send).toHaveBeenCalledWith({ type: "settings.set", detector_model: "s" });
  });

  test("the model for tasks on the screen is its own list, with a hint", () => {
    const send = setup();
    const screenModel = screen.getByRole("combobox", { name: /^Модель для задач с экрана/ });
    expect(screenModel.textContent).toContain("Sonnet");
    expect(screen.getByText("думает дольше, зато точнее; снимок стоит несколько центов")).toBeTruthy();
    fireEvent.click(screenModel);
    expect(options()).toEqual(["Sonnet 5.5", "Opus 5.5", "Haiku 5.5"]);
    fireEvent.click(screen.getByRole("option", { name: /Opus/ }));
    expect(send).toHaveBeenCalledWith({ type: "settings.set", screen_model: "o" });
    expect(screenModel.textContent).toContain("Opus");
    expect(answers().textContent).toContain("Sonnet");
    apply({ type: "error", code: "SETTINGS_SAVE_FAILED", debug: "" });
    expect(screenModel.textContent).toContain("Sonnet");
  });

  test("unknown saved model stays visible in the list", () => {
    useEngine.setState({ chosenModels: { answer: "claude-next", detector: "claude-tiny", screen: "s" } });
    setup();
    expect(answers().textContent).toContain("claude-next");
    expect(detector().textContent).toContain("claude-tiny");
    fireEvent.click(answers());
    expect(options()).toEqual(["Sonnet 5.5", "Opus 5.5", "Haiku 5.5", "claude-next"]);
    expect(screen.getByRole("option", { selected: true }).textContent).toContain("claude-next");
  });

  test("refreshing the list shows that it is under way, and ends", () => {
    const send = setup();
    fireEvent.click(screen.getByRole("button", { name: "Обновить список моделей" }));
    expect(send).toHaveBeenCalledWith({ type: "models.refresh" });
    fireEvent.click(screen.getByRole("button", { name: "Обновляю список…" }));
    expect(send).toHaveBeenCalledTimes(1);
    apply({ type: "models.state", items: [model("n", "Новая", null)] });
    expect(screen.getByRole("button", { name: "Обновить список моделей" })).toBeTruthy();
    fireEvent.click(detector());
    expect(options()).toEqual(["Новая", "h"]);
  });

  test("without a key there is nothing to ask the list with", () => {
    useEngine.setState({ keys: { soniox: false, gladia: true, anthropic: false } });
    const send = setup();
    expect((screen.getByRole("button", { name: "Обновить список моделей" }) as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText(/когда появится ключ/)).toBeTruthy();
    expect(send).not.toHaveBeenCalled();
  });
});

test("overlay size is sent", () => {
  const send = setup();
  const size = (name: string) => screen.getByRole("radio", { name }) as HTMLInputElement;
  expect(size("Среднее").checked).toBe(true);
  fireEvent.click(size("Большое"));
  expect(send).toHaveBeenCalledWith({ type: "settings.set", overlay_size: "large" });
  expect(size("Большое").checked).toBe(true);
});

test("what the size is about is written next to the choice", () => {
  render(<ClaudeSettings send={vi.fn(() => true)} />);
  expect(screen.getByText("Размер")).toBeTruthy();
  expect(screen.getByRole("radiogroup", { name: "Размер" })).toBeTruthy();
});
