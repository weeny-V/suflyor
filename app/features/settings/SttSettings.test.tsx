import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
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
    expect(screen.getByText("Ключ сохранён")).toBeTruthy();
    act(() =>
      useEngine.getState().apply({
        type: "settings.state",
        stt_provider: "gladia",
        stt_languages: ["ru", "uk", "en"],
        answer_model: "claude-sonnet-5-5",
        detector_model: "claude-haiku-5-5",
        overlay_size: "medium",
      }),
    );
    expect(screen.queryByText("Ключ сохранён")).toBeNull();
    expect(screen.getByText("Ключа нет")).toBeTruthy();
  });

  test("check sends keys.check and shows the working result", () => {
    const send = vi.fn(() => true);
    render(<SttSettings send={send} />);
    fireEvent.click(screen.getByRole("button", { name: "Проверить ключ" }));
    expect(send).toHaveBeenCalledWith({ type: "keys.check", provider: "soniox" });
    act(() => useEngine.getState().apply({ type: "keys.checked", provider: "soniox", ok: true }));
    expect(screen.getByText("Ключ работает")).toBeTruthy();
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

  test("a new check clears the previous result", () => {
    useEngine.setState({ keyCheck: { provider: "soniox", ok: true } });
    render(<SttSettings send={vi.fn(() => true)} />);
    expect(screen.getByText("Ключ работает")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Проверить ключ" }));
    expect(screen.queryByText("Ключ работает")).toBeNull();
  });

  test("a result of another provider is not shown", () => {
    useEngine.setState({ keyCheck: { provider: "gladia", ok: true } });
    render(<SttSettings send={vi.fn(() => true)} />);
    expect(screen.queryByText("Ключ работает")).toBeNull();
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

  test("saving and checking show that they are under way, and end", () => {
    const send = vi.fn(() => true);
    render(<SttSettings send={send} />);
    fireEvent.change(screen.getByLabelText("Ключ API"), { target: { value: "k" } });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить ключ" }));
    expect(screen.getByRole("status").textContent).toBe("Сохраняю…");
    act(() => useEngine.getState().apply({ type: "keys.state", soniox: true, gladia: false, anthropic: false }));
    expect(screen.getByRole("status").textContent).toBe("");
    fireEvent.click(screen.getByRole("button", { name: "Проверить ключ" }));
    fireEvent.click(screen.getByRole("button", { name: "Проверить ключ" }));
    expect(send).toHaveBeenCalledTimes(2); // the second click while it is being checked is nothing
    expect(screen.getByRole("status").textContent).toBe("Проверяю ключ…");
    act(() => useEngine.getState().setConn("closed"));
    expect(screen.getByRole("status").textContent).toBe("");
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
      const state = { stt_provider: "soniox", answer_model: "a", detector_model: "d", overlay_size: "medium" } as const;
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
      expect(screen.getByText(/сними «Русский»/)).toBeTruthy();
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
