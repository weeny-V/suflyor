import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import type { Command, SttProvider } from "../../lib/ws/protocol";
import { initialView, useEngine } from "../engine/store";
import { SttSettings } from "./SttSettings";

const loaded = {
  received: { keys: true, settings: true },
  keys: { soniox: true, gladia: false, anthropic: false },
  // Pinned rather than relying on the default provider (Gladia).
  settings: { sttProvider: "soniox" as const, sttLanguages: ["ru", "uk", "en"] as ("ru" | "uk" | "en")[] },
};

beforeEach(() => useEngine.setState({ ...initialView, ...loaded }));
afterEach(cleanup);

const now = () => Math.floor(Date.now() / 1000);
const state = { type: "keys.state" as const, soniox: true, gladia: false, anthropic: false, verdicts: [] };
const knows = (provider: SttProvider, ok: boolean) =>
  act(() => useEngine.getState().apply({ ...state, verdicts: [{ provider, ok, at: now() }] }));

describe("SttSettings", () => {
  test("saving sends keys.set and clears the field at once", () => {
    const send = vi.fn(() => true);
    render(<SttSettings send={send} />);
    const input = screen.getByLabelText("Ключ API") as HTMLInputElement;
    expect(input.type).toBe("password");
    expect(input.autocomplete).toBe("off");
    fireEvent.change(input, { target: { value: "  secret-123  " } });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить ключ" }));
    expect(send).toHaveBeenCalledWith({ type: "keys.set", provider: "soniox", key: "  secret-123  " });
    expect(input.value).toBe("");
    expect(document.body.innerHTML).not.toContain("secret-123");
  });

  test("a key typed for one provider is never sent for the other", () => {
    const send = vi.fn(() => true);
    render(<SttSettings send={send} />);
    fireEvent.change(screen.getByLabelText("Ключ API"), { target: { value: "soniox-key" } });
    fireEvent.click(screen.getByRole("radio", { name: "Gladia" }));
    expect((screen.getByLabelText("Ключ API") as HTMLInputElement).value).toBe("");
    expect((screen.getByRole("button", { name: "Сохранить ключ" }) as HTMLButtonElement).disabled).toBe(true);
  });

  test("save is disabled while the field is empty", () => {
    render(<SttSettings send={vi.fn(() => true)} />);
    expect((screen.getByRole("button", { name: "Сохранить ключ" }) as HTMLButtonElement).disabled).toBe(true);
  });

  test("shows whether a key is saved for the chosen provider", () => {
    render(<SttSettings send={vi.fn(() => true)} />);
    expect(screen.getByText("Ключ сохранён, но ещё не проверен")).toBeTruthy();
    act(() =>
      useEngine.getState().apply({
        type: "settings.state",
        stt_provider: "gladia",
        stt_languages: ["ru", "uk", "en"],
        answer_model: "claude-sonnet-5-5",
        detector_model: "claude-haiku-5-5",
        screen_model: "claude-sonnet-5-5",
        overlay_size: "medium",
      }),
    );
    expect(screen.queryByText(/Ключ сохранён/)).toBeNull();
    expect(screen.getByText("Ключа нет")).toBeTruthy();
  });

  test("check sends keys.check, and what it has shown stays", () => {
    const send = vi.fn(() => true);
    render(<SttSettings send={send} />);
    fireEvent.click(screen.getByRole("button", { name: "Проверить ключ" }));
    expect(send).toHaveBeenCalledWith({ type: "keys.check", provider: "soniox" });
    knows("soniox", true);
    act(() => useEngine.getState().apply({ type: "keys.checked", provider: "soniox", ok: true }));
    act(() => useEngine.getState().clearKeyCheck());
    expect(screen.getByText(/^Ключ работает, проверен сегодня в \d\d:\d\d$/)).toBeTruthy();
    expect(screen.getByRole("status").textContent).toBe("");
  });

  test("a failed check shows the error text with the provider console", () => {
    render(<SttSettings send={vi.fn(() => true)} />);
    act(() => useEngine.getState().apply({ type: "keys.checked", provider: "soniox", ok: false, code: "STT_BAD_KEY" }));
    expect(screen.getByRole("status").textContent).toContain("console.soniox.com");
  });

  test.each(["STT_NETWORK", "STT_RATE_LIMIT", "STT_FAILED", "STT_NO_KEY", "STT_BAD_KEY"] as const)(
    "a failed check (%s) names no reconnect and no hotkey to this window",
    (code) => {
      render(<SttSettings send={vi.fn(() => true)} />);
      act(() => useEngine.getState().apply({ type: "keys.checked", provider: "soniox", ok: false, code }));
      const text = screen.getByRole("status").textContent ?? "";
      expect(text).not.toBe("");
      expect(text).not.toMatch(/переподключ|Ctrl\+Shift\+Alt\+O/);
    },
  );

  test("what is under way is said above the field: below, the strip at the bottom may hide it", () => {
    render(<SttSettings send={vi.fn(() => true)} />);
    const field = screen.getByLabelText("Ключ API");
    const line = screen.getByRole("status");
    expect(line.compareDocumentPosition(field) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  test("a new check clears the error of the previous one", () => {
    useEngine.setState({ keyCheck: { provider: "soniox", ok: false, code: "STT_NETWORK" } });
    render(<SttSettings send={vi.fn(() => true)} />);
    expect(screen.getByText(/Нет связи/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Проверить ключ" }));
    expect(screen.queryByText(/Нет связи/)).toBeNull();
  });

  test("a check without an answer leaves what is known in place", () => {
    render(<SttSettings send={vi.fn(() => true)} />);
    knows("soniox", true);
    act(() => useEngine.getState().apply({ type: "keys.checked", provider: "soniox", ok: false, code: "STT_NETWORK" }));
    expect(screen.getByText(/^Ключ работает, проверен сегодня/)).toBeTruthy();
    expect(screen.getByRole("status").textContent).toContain("Нет связи");
  });

  test("a refused key says what to do, also after a restart", () => {
    render(<SttSettings send={vi.fn(() => true)} />);
    knows("soniox", false);
    expect(screen.getByText(/^Ключ не подошёл, проверен сегодня/)).toBeTruthy();
    // the line above has said already that it was refused
    const todo = "Проверь его в консоли console.soniox.com и введи заново.";
    expect(screen.getByRole("status").textContent).toBe(todo);
    act(() => useEngine.getState().apply({ type: "keys.checked", provider: "soniox", ok: false, code: "STT_BAD_KEY" }));
    expect(screen.getByRole("status").textContent).toBe(todo);
    act(() => useEngine.getState().apply({ type: "keys.checked", provider: "soniox", ok: false, code: "STT_NETWORK" }));
    expect(screen.getByRole("status").textContent).toContain("Нет связи");
  });

  test("a refusal that the line above does not tell yet is told in full", () => {
    render(<SttSettings send={vi.fn(() => true)} />);
    act(() => useEngine.getState().apply({ type: "keys.checked", provider: "soniox", ok: false, code: "STT_BAD_KEY" }));
    expect(screen.getByRole("status").textContent).toMatch(/^Ключ не подошёл\. Проверь его/);
  });

  test("what is known about the key of another provider is not shown", () => {
    useEngine.setState({ keyCheck: { provider: "gladia", ok: false, code: "STT_NETWORK" } });
    render(<SttSettings send={vi.fn(() => true)} />);
    act(() => useEngine.setState({ keyVerdicts: { gladia: { ok: true, at: now() } } }));
    expect(screen.getByText("Ключ сохранён, но ещё не проверен")).toBeTruthy();
    expect(screen.getByRole("status").textContent).toBe("");
  });

  test("a saved key shows as the same dots for every key, and the dots are never its value", () => {
    const send = vi.fn(() => true);
    render(<SttSettings send={send} />);
    const input = screen.getByLabelText("Ключ API") as HTMLInputElement;
    expect(input.placeholder).toMatch(/^•{8,}$/);
    expect(input.value).toBe("");
    expect(screen.getByText(/Ключ сохранён и скрыт/)).toBeTruthy();
    const save = screen.getByRole("button", { name: "Сохранить ключ" }) as HTMLButtonElement;
    expect(save.disabled).toBe(true);
    fireEvent.click(save);
    expect(send).not.toHaveBeenCalled();
    const dots = input.placeholder;
    act(() => useEngine.setState({ keys: { soniox: false, gladia: true, anthropic: false } }));
    expect(input.placeholder).toBe("");
    expect(screen.queryByText(/Ключ сохранён и скрыт/)).toBeNull();
    act(() => useEngine.setState({ settings: { ...loaded.settings, sttProvider: "gladia" } }));
    expect((screen.getByLabelText("Ключ API") as HTMLInputElement).placeholder).toBe(dots);
  });

  test("delete sends keys.set with an empty key", () => {
    const send = vi.fn(() => true);
    render(<SttSettings send={send} />);
    fireEvent.click(screen.getByRole("button", { name: "Удалить ключ" }));
    expect(send).toHaveBeenCalledWith({ type: "keys.set", provider: "soniox", key: "" });
  });

  test("check and delete are disabled without a saved key", () => {
    useEngine.setState({ keys: { soniox: false, gladia: false, anthropic: false } });
    render(<SttSettings send={vi.fn(() => true)} />);
    expect((screen.getByRole("button", { name: "Проверить ключ" }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole("button", { name: "Удалить ключ" }) as HTMLButtonElement).disabled).toBe(true);
  });

  test("choosing a provider sends settings.set", () => {
    const send = vi.fn(() => true);
    render(<SttSettings send={send} />);
    expect((screen.getByRole("radio", { name: "Soniox" }) as HTMLInputElement).checked).toBe(true);
    fireEvent.click(screen.getByRole("radio", { name: "Gladia" }));
    expect(send).toHaveBeenCalledWith({ type: "settings.set", stt_provider: "gladia" });
  });

  test("says how to paste the key", () => {
    render(<SttSettings send={vi.fn(() => true)} />);
    expect(screen.getByText(/Ctrl\+V/)).toBeTruthy();
  });

  test("saving a key checks it by itself, and shows what is under way", async () => {
    const send = vi.fn((_cmd: Command) => true);
    render(<SttSettings send={send} />);
    const status = () => screen.getByRole("status").textContent;
    fireEvent.change(screen.getByLabelText("Ключ API"), { target: { value: "k" } });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить ключ" }));
    expect(status()).toBe("Сохраняю…");
    expect(send).toHaveBeenCalledTimes(1); // the old key must not be checked instead
    await act(async () => useEngine.getState().apply({ ...state, changed: "soniox" }));
    expect(send).toHaveBeenLastCalledWith({ type: "keys.check", provider: "soniox" });
    expect(status()).toBe("Проверяю ключ…");
    fireEvent.click(screen.getByRole("button", { name: "Проверить ключ" }));
    expect(send).toHaveBeenCalledTimes(2); // a click while it is being checked is nothing
    act(() => useEngine.getState().setConn("closed"));
    expect(status()).toBe("");
  });

  test("a key that could not be saved, or was deleted, is not checked", async () => {
    const send = vi.fn((_cmd: Command) => true);
    render(<SttSettings send={send} />);
    fireEvent.change(screen.getByLabelText("Ключ API"), { target: { value: "k" } });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить ключ" }));
    await act(async () => useEngine.getState().apply({ type: "error", code: "KEY_SAVE_FAILED", debug: "" }));
    fireEvent.click(screen.getByRole("button", { name: "Удалить ключ" }));
    await act(async () => useEngine.getState().apply({ ...state, soniox: false, changed: "soniox" }));
    expect(send.mock.calls.map(([c]) => c.type)).toEqual(["keys.set", "keys.set"]);
    expect(screen.getByText("Ключа нет")).toBeTruthy();
  });

  describe("call languages", () => {
    const box = (name: string) => screen.getByRole("checkbox", { name }) as HTMLInputElement;

    test("language checkbox flips at once and returns on error", () => {
      render(<SttSettings send={vi.fn(() => true)} />);
      fireEvent.click(box("Русский"));
      expect(box("Русский").checked).toBe(false);
      act(() => useEngine.getState().apply({ type: "error", code: "SETTINGS_SAVE_FAILED", debug: "" }));
      expect(box("Русский").checked).toBe(true);
    });

    test("a checkbox that could not be sent returns at once", () => {
      render(<SttSettings send={vi.fn(() => false)} />);
      fireEvent.click(box("Русский"));
      expect(box("Русский").checked).toBe(true);
      expect(useEngine.getState().actionError).toBe("noConnection");
    });

    test("two quick clicks before any answer: both count", () => {
      const send = vi.fn(() => true);
      render(<SttSettings send={send} />);
      fireEvent.click(box("Русский"));
      fireEvent.click(box("Английский"));
      expect(send).toHaveBeenLastCalledWith({ type: "settings.set", stt_languages: ["uk"] });
      const state = {
        stt_provider: "soniox",
        answer_model: "a",
        detector_model: "d",
        screen_model: "s",
        overlay_size: "medium",
      } as const;
      act(() => useEngine.getState().apply({ ...state, type: "settings.state", stt_languages: ["uk", "en"] }));
      expect(box("Английский").checked).toBe(false); // the second one is still on its way
      act(() => useEngine.getState().apply({ ...state, type: "settings.state", stt_languages: ["uk"] }));
      expect([box("Русский").checked, box("Украинский").checked, box("Английский").checked]).toEqual([
        false,
        true,
        false,
      ]);
    });

    test("a group of three boxes in the fixed order reflects the store", () => {
      useEngine.setState({ settings: { sttProvider: "soniox", sttLanguages: ["uk", "en"] } });
      render(<SttSettings send={vi.fn(() => true)} />);
      expect(screen.getByRole("group", { name: "На каких языках говорит собеседник" })).toBeTruthy();
      expect(screen.getAllByRole("checkbox").map((c) => (c.parentElement as HTMLElement).textContent)).toEqual([
        "Русский",
        "Украинский",
        "Английский",
      ]);
      expect([box("Русский").checked, box("Украинский").checked, box("Английский").checked]).toEqual([
        false,
        true,
        true,
      ]);
      expect(screen.getByText(/сними «Русский».*Потом верни галочку/)).toBeTruthy();
    });

    test("unchecking sends the rest in canonical order", () => {
      const send = vi.fn(() => true);
      render(<SttSettings send={send} />);
      fireEvent.click(box("Русский"));
      expect(send).toHaveBeenCalledWith({ type: "settings.set", stt_languages: ["uk", "en"] });
    });

    test("checking one back keeps the canonical order", () => {
      useEngine.setState({ settings: { sttProvider: "soniox", sttLanguages: ["en"] } });
      const send = vi.fn(() => true);
      render(<SttSettings send={send} />);
      fireEvent.click(box("Русский"));
      expect(send).toHaveBeenCalledWith({ type: "settings.set", stt_languages: ["ru", "en"] });
    });

    test("the last checked box cannot be unchecked", () => {
      useEngine.setState({ settings: { sttProvider: "soniox", sttLanguages: ["uk"] } });
      const send = vi.fn(() => true);
      render(<SttSettings send={send} />);
      expect(box("Украинский").disabled).toBe(true);
      expect(box("Русский").disabled).toBe(false);
      fireEvent.click(box("Украинский"));
      expect(send).not.toHaveBeenCalled();
    });

    test("follows settings.state from the engine", () => {
      render(<SttSettings send={vi.fn(() => true)} />);
      act(() =>
        useEngine.getState().apply({
          type: "settings.state",
          stt_provider: "soniox",
          stt_languages: ["uk"],
          answer_model: "claude-sonnet-5-5",
          detector_model: "claude-haiku-5-5",
          screen_model: "claude-sonnet-5-5",
          overlay_size: "medium",
        }),
      );
      expect(box("Русский").checked).toBe(false);
      expect(box("Украинский").checked).toBe(true);
    });
  });

  test("names the console where the key is taken", () => {
    render(<SttSettings send={vi.fn(() => true)} />);
    expect(screen.getByText(/console\.soniox\.com/)).toBeTruthy();
  });
});
