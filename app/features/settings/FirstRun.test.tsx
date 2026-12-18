import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import type { Command } from "../../lib/ws/protocol";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { initialView, useEngine } from "../engine/store";
import { FirstRun } from "./FirstRun";

beforeEach(() => useEngine.setState({ ...initialView, received: { keys: true, settings: true } }));
afterEach(cleanup);

function step2(send = vi.fn((_cmd: Command) => true), onDone = vi.fn()) {
  render(<FirstRun send={send} onDone={onDone} />);
  fireEvent.change(screen.getByLabelText("Ключ API"), { target: { value: "k" } });
  fireEvent.click(screen.getByRole("button", { name: "Проверить" }));
  act(() => useEngine.getState().apply({ type: "keys.checked", provider: "gladia", ok: true }));
  return { send, onDone };
}

describe("FirstRun", () => {
  test("step 1: check saves the key, asks for the check and clears the field", () => {
    const send = vi.fn(() => true);
    render(<FirstRun send={send} onDone={vi.fn()} />);
    const input = screen.getByLabelText("Ключ API") as HTMLInputElement;
    expect(input.type).toBe("password");
    expect(input.autocomplete).toBe("off");
    expect(screen.getByText(/app\.gladia\.io/)).toBeTruthy();
    fireEvent.change(input, { target: { value: "secret-123" } });
    fireEvent.click(screen.getByRole("button", { name: "Проверить" }));
    expect(send.mock.calls).toEqual([
      [{ type: "keys.set", provider: "gladia", key: "secret-123" }],
      [{ type: "keys.check", provider: "gladia" }],
    ]);
    expect(input.value).toBe("");
    expect(document.body.innerHTML).not.toContain("secret-123");
  });

  test("Gladia is the default provider and comes first in the picker", () => {
    render(<FirstRun send={vi.fn(() => true)} onDone={vi.fn()} />);
    const radios = screen.getAllByRole("radio") as HTMLInputElement[];
    expect(radios.map((r) => r.parentElement?.textContent)).toEqual(["Gladia", "Soniox"]);
    expect(radios[0].checked).toBe(true);
  });

  test("step 1: check is disabled while the field is empty", () => {
    render(<FirstRun send={vi.fn(() => true)} onDone={vi.fn()} />);
    expect((screen.getByRole("button", { name: "Проверить" }) as HTMLButtonElement).disabled).toBe(true);
  });

  test("step 1: a failed check shows the error text and stays on step 1", () => {
    render(<FirstRun send={vi.fn(() => true)} onDone={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("Ключ API"), { target: { value: "bad" } });
    fireEvent.click(screen.getByRole("button", { name: "Проверить" }));
    act(() => useEngine.getState().apply({ type: "keys.checked", provider: "gladia", ok: false, code: "STT_BAD_KEY" }));
    expect(screen.getByRole("status").textContent).toContain("app.gladia.io");
    expect(screen.queryByText("Включи любое видео")).toBeNull();
  });

  test("a stale result from before is not taken for the new check", () => {
    useEngine.setState({ keyCheck: { provider: "gladia", ok: true } });
    render(<FirstRun send={vi.fn(() => true)} onDone={vi.fn()} />);
    expect(screen.queryByText("Включи любое видео")).toBeNull();
  });

  test("a working key moves to step 2 with the level meter", () => {
    step2();
    expect(screen.getByText("Включи любое видео")).toBeTruthy();
    act(() => useEngine.getState().apply({ type: "audio.state", running: true, device: "A" }));
    act(() => useEngine.getState().apply({ type: "audio.level", db: -30 }));
    expect(screen.getByRole("meter").getAttribute("aria-valuenow")).toBe("-30");
  });

  test("step 2: when not listening, Слушать starts it and Готово stops what it started", () => {
    const { send, onDone } = step2();
    fireEvent.click(screen.getByRole("button", { name: "Слушать" }));
    expect(send).toHaveBeenLastCalledWith({ type: "audio.start" });
    act(() => useEngine.getState().apply({ type: "audio.state", running: true, device: "A" }));
    expect(screen.queryByRole("button", { name: "Слушать" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Готово" }));
    expect(send).toHaveBeenLastCalledWith({ type: "audio.stop" });
    expect(onDone).toHaveBeenCalledTimes(1);
  });

  test("step 2: Готово does not stop listening the wizard did not start", () => {
    useEngine.setState({ audio: { running: true, device: "A", db: -40 } });
    const { send, onDone } = step2();
    expect(screen.queryByRole("button", { name: "Слушать" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Готово" }));
    expect(send.mock.calls.some(([c]) => c.type === "audio.stop")).toBe(false);
    expect(onDone).toHaveBeenCalledTimes(1);
  });

  test("step 2: Готово without listening sends nothing more", () => {
    const { send, onDone } = step2();
    const before = send.mock.calls.length;
    fireEvent.click(screen.getByRole("button", { name: "Готово" }));
    expect(send.mock.calls.length).toBe(before);
    expect(onDone).toHaveBeenCalledTimes(1);
  });

  test("retry after a network failure sends only keys.check, without retyping", () => {
    const send = vi.fn((_cmd: Command) => true);
    render(<FirstRun send={send} onDone={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("Ключ API"), { target: { value: "good" } });
    fireEvent.click(screen.getByRole("button", { name: "Проверить" }));
    act(() => useEngine.getState().apply({ type: "keys.state", soniox: false, gladia: true, anthropic: false }));
    act(() => useEngine.getState().apply({ type: "keys.checked", provider: "gladia", ok: false, code: "STT_NETWORK" }));
    send.mockClear();
    const check = screen.getByRole("button", { name: "Проверить" }) as HTMLButtonElement;
    expect(check.disabled).toBe(false);
    fireEvent.click(check);
    expect(send.mock.calls).toEqual([[{ type: "keys.check", provider: "gladia" }]]);
  });

  test("spaces only with a saved key: the check goes out, the saved key is not touched", () => {
    const send = vi.fn((_cmd: Command) => true);
    useEngine.setState({ keys: { soniox: false, gladia: true, anthropic: false } });
    render(<FirstRun send={send} onDone={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("Ключ API"), { target: { value: "   " } });
    fireEvent.click(screen.getByRole("button", { name: "Проверить" }));
    expect(send.mock.calls).toEqual([[{ type: "keys.check", provider: "gladia" }]]);
  });

  test("step 2: a stream running without capture counts as listening", () => {
    const { send, onDone } = step2();
    act(() => useEngine.getState().apply({ type: "stt.state", source: "them", state: "live", provider: "gladia" }));
    expect(screen.queryByRole("button", { name: "Слушать" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Готово" }));
    expect(send.mock.calls.some(([c]) => c.type === "audio.stop")).toBe(false);
    expect(onDone).toHaveBeenCalledTimes(1);
  });

  test.each(["STT_NETWORK", "STT_RATE_LIMIT", "STT_FAILED"] as const)(
    "a failed check (%s) does not promise a reconnect",
    (code) => {
      render(<FirstRun send={vi.fn(() => true)} onDone={vi.fn()} />);
      fireEvent.change(screen.getByLabelText("Ключ API"), { target: { value: "k" } });
      fireEvent.click(screen.getByRole("button", { name: "Проверить" }));
      act(() => useEngine.getState().apply({ type: "keys.checked", provider: "gladia", ok: false, code }));
      const text = screen.getByRole("status").textContent ?? "";
      expect(text).not.toBe("");
      expect(text).not.toMatch(/переподключ/);
    },
  );

  test("after a failed check the key can be deleted and step 1 stays", () => {
    const send = vi.fn((_cmd: Command) => true);
    render(<FirstRun send={send} onDone={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("Ключ API"), { target: { value: "bad" } });
    fireEvent.click(screen.getByRole("button", { name: "Проверить" }));
    act(() => useEngine.getState().apply({ type: "keys.state", soniox: false, gladia: true, anthropic: false }));
    act(() => useEngine.getState().apply({ type: "keys.checked", provider: "gladia", ok: false, code: "STT_BAD_KEY" }));
    fireEvent.click(screen.getByRole("button", { name: "Удалить ключ" }));
    expect(send).toHaveBeenLastCalledWith({ type: "keys.set", provider: "gladia", key: "" });
    act(() => useEngine.getState().apply({ type: "keys.state", soniox: false, gladia: false, anthropic: false }));
    expect(screen.getByLabelText("Ключ API")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Удалить ключ" })).toBeNull();
    expect((screen.getByRole("button", { name: "Проверить" }) as HTMLButtonElement).disabled).toBe(true);
  });
});
