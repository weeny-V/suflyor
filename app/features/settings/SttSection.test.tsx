import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { initialView, useEngine } from "../engine/store";
import { SttSection } from "./SttSection";

beforeEach(() => useEngine.setState({ ...initialView }));
afterEach(cleanup);

const apply = (e: Parameters<ReturnType<typeof useEngine.getState>["apply"]>[0]) =>
  act(() => useEngine.getState().apply(e));

describe("SttSection", () => {
  test("shows neither wizard nor settings before the engine snapshots arrive", () => {
    render(<SttSection send={vi.fn(() => true)} />);
    expect(screen.getByText("Подключаюсь к движку…")).toBeTruthy();
    expect(screen.queryByText("Распознавание речи")).toBeNull();
    expect(screen.queryByText(/Первый запуск/)).toBeNull();
    apply({ type: "keys.state", soniox: false, gladia: false, anthropic: false });
    expect(screen.getByText("Подключаюсь к движку…")).toBeTruthy(); // settings.state still missing
  });

  test("without a key for the chosen provider: the wizard", () => {
    render(<SttSection send={vi.fn(() => true)} />);
    apply({ type: "keys.state", soniox: false, gladia: true, anthropic: false });
    apply({
      type: "settings.state",
      stt_provider: "soniox",
      stt_languages: ["ru", "uk", "en"],
      answer_model: "claude-sonnet-5-5",
      detector_model: "claude-haiku-5-5",
      overlay_size: "medium",
    });
    expect(screen.getByText(/Первый запуск/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Удалить ключ" })).toBeNull();
  });

  test("with a key: the settings section", () => {
    render(<SttSection send={vi.fn(() => true)} />);
    apply({ type: "keys.state", soniox: true, gladia: false, anthropic: false });
    apply({
      type: "settings.state",
      stt_provider: "soniox",
      stt_languages: ["ru", "uk", "en"],
      answer_model: "claude-sonnet-5-5",
      detector_model: "claude-haiku-5-5",
      overlay_size: "medium",
    });
    expect(screen.getByRole("heading", { name: "Распознавание речи" })).toBeTruthy();
    expect(screen.queryByText(/Первый запуск/)).toBeNull();
  });

  test("the wizard leaves step 1 when keys.state reports the key", () => {
    render(<SttSection send={vi.fn(() => true)} />);
    apply({ type: "keys.state", soniox: false, gladia: false, anthropic: false });
    apply({
      type: "settings.state",
      stt_provider: "soniox",
      stt_languages: ["ru", "uk", "en"],
      answer_model: "claude-sonnet-5-5",
      detector_model: "claude-haiku-5-5",
      overlay_size: "medium",
    });
    expect(screen.getByText(/Первый запуск/)).toBeTruthy();
    apply({ type: "keys.state", soniox: true, gladia: false, anthropic: false });
    // the key is saved: the wizard stays only if the user is already past step 1
    expect(screen.queryByText(/Первый запуск/)).toBeNull();
  });

  test("on step 2 the wizard stays after the key appears, until Готово", () => {
    const send = vi.fn(() => true);
    render(<SttSection send={send} />);
    apply({ type: "keys.state", soniox: false, gladia: false, anthropic: false });
    apply({
      type: "settings.state",
      stt_provider: "soniox",
      stt_languages: ["ru", "uk", "en"],
      answer_model: "claude-sonnet-5-5",
      detector_model: "claude-haiku-5-5",
      overlay_size: "medium",
    });
    fireEvent.change(screen.getByLabelText("Ключ API"), { target: { value: "k" } });
    fireEvent.click(screen.getByRole("button", { name: "Проверить" }));
    apply({ type: "keys.state", soniox: true, gladia: false, anthropic: false });
    apply({ type: "keys.checked", provider: "soniox", ok: true });
    expect(screen.getByText("Включи любое видео")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Готово" }));
    expect(screen.queryByText("Включи любое видео")).toBeNull();
    expect(screen.getByRole("heading", { name: "Распознавание речи" })).toBeTruthy();
  });
});
