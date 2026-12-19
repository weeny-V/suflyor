import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import type { Command, Event } from "../../lib/ws/protocol";
import { useState, type ComponentProps } from "react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { initialView, useEngine } from "../engine/store";
import { FirstRun } from "./FirstRun";
import type { WizardStep } from "./WizardSteps";

beforeEach(() => {
  useEngine.setState({ ...initialView, received: { keys: true, settings: true } });
  Object.assign(Element.prototype, { scrollIntoView: vi.fn() }); // jsdom has none
});
afterEach(cleanup);

const apply = (e: Event) => act(() => useEngine.getState().apply(e));
const button = (name: string) => screen.getByRole("button", { name }) as HTMLButtonElement;
const closed = vi.hoisted(() => ({ fire: () => {} }));
vi.mock("../../lib/tauri/engine", () => ({
  onMainWindowClosed: (cb: () => void) => {
    closed.fire = cb;
    return () => (closed.fire = () => {});
  },
}));

const profile = {
  id: "p1",
  name: "Экзамен",
  note: "",
  mode: "all" as const,
  names: [],
  answer_model: null,
  files: [],
  tokens: 0,
};

/** The step is kept by the window. */
function Wizard(props: Omit<ComponentProps<typeof FirstRun>, "step" | "onStep">) {
  const [step, setStep] = useState<WizardStep>("stt");
  return <FirstRun {...props} step={step} onStep={setStep} />;
}

function step2(send = vi.fn((_cmd: Command) => true), onDone = vi.fn()) {
  render(<Wizard send={send} onDone={onDone} />);
  fireEvent.change(screen.getByLabelText("Ключ API"), { target: { value: "k" } });
  fireEvent.click(screen.getByRole("button", { name: "Проверить" }));
  act(() => useEngine.getState().apply({ type: "keys.checked", provider: "gladia", ok: true }));
  return { send, onDone };
}

describe("FirstRun", () => {
  test("step 1: check saves the key, asks for the check and clears the field", () => {
    const send = vi.fn(() => true);
    render(<Wizard send={send} onDone={vi.fn()} />);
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
    render(<Wizard send={vi.fn(() => true)} onDone={vi.fn()} />);
    const radios = screen.getAllByRole("radio") as HTMLInputElement[];
    expect(radios.map((r) => r.parentElement?.textContent)).toEqual(["Gladia", "Soniox"]);
    expect(radios[0].checked).toBe(true);
  });

  test("step 1: check is disabled while the field is empty", () => {
    render(<Wizard send={vi.fn(() => true)} onDone={vi.fn()} />);
    expect((screen.getByRole("button", { name: "Проверить" }) as HTMLButtonElement).disabled).toBe(true);
  });

  test("step 1: a failed check shows the error text and stays on step 1", () => {
    render(<Wizard send={vi.fn(() => true)} onDone={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("Ключ API"), { target: { value: "bad" } });
    fireEvent.click(screen.getByRole("button", { name: "Проверить" }));
    act(() => useEngine.getState().apply({ type: "keys.checked", provider: "gladia", ok: false, code: "STT_BAD_KEY" }));
    expect(screen.getByRole("status").textContent).toContain("app.gladia.io");
    expect(screen.queryByText("Включи любое видео")).toBeNull();
  });

  test("a stale result from before is not taken for the new check", () => {
    useEngine.setState({ keyCheck: { provider: "gladia", ok: true } });
    render(<Wizard send={vi.fn(() => true)} onDone={vi.fn()} />);
    expect(screen.queryByText("Включи любое видео")).toBeNull();
  });

  test("a working key moves to step 2 with the level meter", () => {
    step2();
    expect(screen.getByText("Включи любое видео")).toBeTruthy();
    act(() => useEngine.getState().apply({ type: "audio.state", running: true, device: "A" }));
    act(() => useEngine.getState().apply({ type: "audio.level", db: -30 }));
    expect(screen.getByRole("meter").getAttribute("aria-valuenow")).toBe("-30");
  });

  test("step 2: when not listening, Слушать starts it and Дальше stops what it started", () => {
    const { send } = step2();
    fireEvent.click(screen.getByRole("button", { name: "Слушать" }));
    expect(send).toHaveBeenLastCalledWith({ type: "audio.start" });
    act(() => useEngine.getState().apply({ type: "audio.state", running: true, device: "A" }));
    expect(screen.queryByRole("button", { name: "Слушать" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Дальше" }));
    expect(send).toHaveBeenLastCalledWith({ type: "audio.stop" });
    expect(screen.getByText("Добавь ключ Claude")).toBeTruthy();
  });

  test("step 2: Дальше does not stop listening the wizard did not start", () => {
    useEngine.setState({ audio: { running: true, device: "A", db: -40 } });
    const { send } = step2();
    expect(screen.queryByRole("button", { name: "Слушать" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Дальше" }));
    expect(send.mock.calls.some(([c]) => c.type === "audio.stop")).toBe(false);
  });

  test("step 2: Слушать is back when a recording made in the overlay ends", () => {
    const { send } = step2();
    act(() => useEngine.getState().apply({ type: "record.state", recording: true, seconds: 0 }));
    act(() => useEngine.getState().apply({ type: "audio.state", running: true, device: "A" }));
    expect(screen.queryByRole("button", { name: "Слушать" })).toBeNull();
    act(() => useEngine.getState().apply({ type: "record.state", recording: false, seconds: 3 }));
    act(() => useEngine.getState().apply({ type: "audio.state", running: false, device: null }));
    fireEvent.click(screen.getByRole("button", { name: "Слушать" }));
    expect(send).toHaveBeenLastCalledWith({ type: "audio.start" });
    act(() => useEngine.getState().apply({ type: "audio.state", running: true, device: "A" }));
    fireEvent.click(screen.getByRole("button", { name: "Дальше" }));
    expect(send).toHaveBeenLastCalledWith({ type: "audio.stop" });
  });

  test("step 2: Дальше without listening sends nothing more", () => {
    const { send } = step2();
    const before = send.mock.calls.length;
    fireEvent.click(screen.getByRole("button", { name: "Дальше" }));
    expect(send.mock.calls.length).toBe(before);
  });

  test("retry after a network failure sends only keys.check, without retyping", () => {
    const send = vi.fn((_cmd: Command) => true);
    render(<Wizard send={send} onDone={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("Ключ API"), { target: { value: "good" } });
    fireEvent.click(screen.getByRole("button", { name: "Проверить" }));
    act(() =>
      useEngine
        .getState()
        .apply({ type: "keys.state", soniox: false, gladia: true, anthropic: false, verdicts: [], changed: "gladia" }),
    );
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
    render(<Wizard send={send} onDone={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("Ключ API"), { target: { value: "   " } });
    fireEvent.click(screen.getByRole("button", { name: "Проверить" }));
    expect(send.mock.calls).toEqual([[{ type: "keys.check", provider: "gladia" }]]);
  });

  test("step 2: a stream running without capture counts as listening", () => {
    const { send } = step2();
    act(() => useEngine.getState().apply({ type: "stt.state", source: "them", state: "live", provider: "gladia" }));
    expect(screen.queryByRole("button", { name: "Слушать" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Дальше" }));
    expect(send.mock.calls.some(([c]) => c.type === "audio.stop")).toBe(false);
  });

  test.each(["STT_NETWORK", "STT_RATE_LIMIT", "STT_FAILED"] as const)(
    "a failed check (%s) does not promise a reconnect",
    (code) => {
      render(<Wizard send={vi.fn(() => true)} onDone={vi.fn()} />);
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
    render(<Wizard send={send} onDone={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("Ключ API"), { target: { value: "bad" } });
    fireEvent.click(screen.getByRole("button", { name: "Проверить" }));
    act(() =>
      useEngine
        .getState()
        .apply({ type: "keys.state", soniox: false, gladia: true, anthropic: false, verdicts: [], changed: "gladia" }),
    );
    act(() => useEngine.getState().apply({ type: "keys.checked", provider: "gladia", ok: false, code: "STT_BAD_KEY" }));
    fireEvent.click(screen.getByRole("button", { name: "Удалить ключ" }));
    expect(send).toHaveBeenLastCalledWith({ type: "keys.set", provider: "gladia", key: "" });
    act(() =>
      useEngine
        .getState()
        .apply({ type: "keys.state", soniox: false, gladia: false, anthropic: false, verdicts: [], changed: "gladia" }),
    );
    expect(screen.getByLabelText("Ключ API")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Удалить ключ" })).toBeNull();
    expect((screen.getByRole("button", { name: "Проверить" }) as HTMLButtonElement).disabled).toBe(true);
  });

  test("a key that could not be saved does not move on, even if the old one works", () => {
    render(<Wizard send={vi.fn(() => true)} onDone={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("Ключ API"), { target: { value: "new" } });
    fireEvent.click(button("Проверить"));
    apply({ type: "error", code: "KEY_SAVE_FAILED", details: { provider: "gladia" }, debug: "" });
    apply({ type: "keys.checked", provider: "gladia", ok: true });
    expect(screen.queryByText("Включи любое видео")).toBeNull();
  });

  test("a key typed for one provider is never sent for the other", () => {
    const send = vi.fn((_cmd: Command) => true);
    render(<Wizard send={send} onDone={vi.fn()} />);
    const input = () => screen.getByLabelText("Ключ API") as HTMLInputElement;
    fireEvent.change(input(), { target: { value: "gladia-key" } });
    const soniox = screen.getByRole("radio", { name: "Soniox" });
    soniox.focus();
    fireEvent.click(soniox);
    expect(input().value).toBe("");
    expect(document.activeElement).toBe(screen.getByRole("radio", { name: "Soniox" })); // the arrows go on
    fireEvent.click(screen.getByRole("radio", { name: "Gladia" }));
    expect(input().value).toBe("");
  });

  const submitted = (code: "STT_NETWORK" | "STT_NO_BALANCE" | "STT_BAD_KEY") => {
    render(<Wizard send={vi.fn(() => true)} onDone={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("Ключ API"), { target: { value: "k" } });
    fireEvent.click(button("Проверить"));
    apply({ type: "keys.state", soniox: false, gladia: true, anthropic: false, verdicts: [], changed: "gladia" });
    expect(screen.queryByRole("button", { name: "Продолжить с сохранённым ключом" })).toBeNull();
    apply({ type: "keys.checked", provider: "gladia", ok: false, code });
  };

  test.each(["STT_NETWORK", "STT_NO_BALANCE"] as const)("a key that cannot be checked (%s) can be kept", (code) => {
    submitted(code);
    expect(button("Удалить ключ")).toBeTruthy(); // or changed
    fireEvent.click(button("Продолжить с сохранённым ключом"));
    expect(screen.getByText("Включи любое видео")).toBeTruthy();
  });

  test("a key that the service has refused cannot", () => {
    submitted("STT_BAD_KEY");
    expect(screen.queryByRole("button", { name: "Продолжить с сохранённым ключом" })).toBeNull();
  });

  test("the result of a check is brought into view, and the focus stays", () => {
    render(<Wizard send={vi.fn(() => true)} onDone={vi.fn()} />);
    const { scrollIntoView } = Element.prototype;
    fireEvent.change(screen.getByLabelText("Ключ API"), { target: { value: "k" } });
    expect(scrollIntoView).not.toHaveBeenCalled(); // there is nothing to see yet
    button("Проверить").focus();
    fireEvent.click(button("Проверить"));
    expect(scrollIntoView).toHaveBeenCalledTimes(1);
    apply({ type: "keys.checked", provider: "gladia", ok: false, code: "STT_NETWORK" });
    expect(scrollIntoView).toHaveBeenCalledTimes(2);
    expect(scrollIntoView).toHaveBeenLastCalledWith({ block: "nearest" });
    expect(vi.mocked(scrollIntoView).mock.contexts.at(-1)).toBe(screen.getByRole("status"));
    expect(document.activeElement).toBe(button("Проверить"));
  });

  test("a check cut off by a lost connection does not lock the step", async () => {
    render(<Wizard send={vi.fn(() => true)} onDone={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("Ключ API"), { target: { value: "k" } });
    fireEvent.click(button("Проверить"));
    apply({ type: "keys.state", soniox: false, gladia: true, anthropic: false, verdicts: [], changed: "gladia" });
    act(() => useEngine.getState().setConn("closed"));
    fireEvent.click(button("Продолжить с сохранённым ключом"));
    expect(screen.getByText("Включи любое видео")).toBeTruthy();
  });

  test("step 2 tells why nothing is heard", () => {
    step2();
    apply({ type: "error", code: "AUDIO_NO_DEVICE", debug: "" });
    expect(screen.getByRole("status").textContent).toContain("Не нашёл устройство вывода звука");
  });
});

describe("the sound step and a window that goes away", () => {
  const listen = () => {
    const all = step2();
    fireEvent.click(button("Слушать"));
    apply({ type: "audio.state", running: true, device: "A" });
    all.send.mockClear();
    return all;
  };

  const starts = () => apply({ type: "audio.state", running: true, device: "A" });

  test("a double click on «Слушать» does not go on: «Дальше» stands before it and does not move", () => {
    step2();
    const order = button("Дальше").compareDocumentPosition(button("Слушать"));
    expect(order & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  test("«Слушать» hands the focus on when it goes away", () => {
    step2();
    button("Слушать").focus();
    fireEvent.click(button("Слушать"));
    apply({ type: "audio.level", db: -20 }); // not before
    expect(document.activeElement).toBe(button("Слушать"));
    starts();
    expect(document.activeElement).toBe(button("Дальше"));
  });

  test("a focus that is elsewhere stays there", () => {
    step2();
    const title = screen.getByRole("heading", { name: "Включи любое видео" });
    expect(document.activeElement).toBe(title);
    starts(); // Ctrl+Shift+L
    expect(document.activeElement).toBe(title);
  });

  test("wizard stops listening when the window hides", () => {
    const { send } = listen();
    vi.spyOn(document, "visibilityState", "get").mockReturnValueOnce("hidden");
    fireEvent(document, new window.Event("visibilitychange"));
    expect(send.mock.calls).toEqual([[{ type: "audio.stop" }]]);
    apply({ type: "audio.state", running: false, device: null });
    expect(button("Слушать")).toBeTruthy(); // still there when the window comes back
  });

  test("the close button only hides the window, and that counts too", () => {
    const { send } = listen();
    act(() => closed.fire());
    act(() => closed.fire());
    expect(send.mock.calls).toEqual([[{ type: "audio.stop" }]]);
  });

  test("listening turned on by the user, not by the wizard, goes on", () => {
    useEngine.setState({ audio: { running: true, device: "A", db: -40 } });
    const { send } = step2();
    send.mockClear();
    act(() => closed.fire());
    expect(send).not.toHaveBeenCalled();
  });

  test("what the wizard started and the user has restarted since is the user's", () => {
    const { send } = listen();
    apply({ type: "audio.state", running: false, device: null });
    apply({ type: "audio.state", running: true, device: "A" }); // Ctrl+Shift+L, twice
    fireEvent.click(button("Дальше"));
    expect(send).not.toHaveBeenCalled();
  });

  describe("when the connection is lost", () => {
    const snapshot = (running: boolean, stream: "live" | "off" = "off") => {
      apply({ type: "engine.ready", version: "0" });
      apply({ type: "audio.state", running, device: running ? "A" : null });
      apply({ type: "stt.state", source: "them", state: stream, provider: stream === "off" ? null : "gladia" });
      apply({
        type: "settings.state",
        stt_provider: "gladia",
        stt_languages: ["ru"],
        answer_model: "a",
        detector_model: "d",
        screen_model: "s",
        overlay_size: "medium",
      });
    };
    const stops = (send: ReturnType<typeof listen>["send"]) =>
      send.mock.calls.filter(([c]) => c.type === "audio.stop").length;
    const conn = (c: "open" | "closed") => act(() => useEngine.getState().setConn(c));
    /** «Дальше» while nothing can be sent. */
    const leaveOffline = () => {
      const all = listen();
      conn("closed");
      all.send.mockReturnValue(false);
      fireEvent.click(button("Дальше"));
      all.send.mockClear();
      all.send.mockReturnValue(true);
      return all;
    };

    test("listening stops as soon as the engine can be told", () => {
      const { send } = leaveOffline();
      conn("open");
      expect(stops(send)).toBe(0); // what the engine does now is not known yet
      snapshot(true);
      expect(stops(send)).toBe(1);
      apply({ type: "audio.state", running: false, device: null });
      apply({ type: "audio.state", running: true, device: "A" }); // now it is the user
      snapshot(true);
      expect(stops(send)).toBe(1);
    });

    test("a stream without a sound device is listening too", () => {
      const { send } = leaveOffline();
      conn("open");
      snapshot(false, "live");
      expect(stops(send)).toBe(1);
    });

    test("if it is off already, a later start is the user's", () => {
      const { send } = leaveOffline();
      conn("open");
      snapshot(false);
      apply({ type: "audio.state", running: true, device: "A" });
      snapshot(true);
      expect(stops(send)).toBe(0);
    });

    test("a new engine does not listen by itself: if it does, the user has started it", () => {
      const { send } = leaveOffline();
      act(() => useEngine.getState().setEngine("restarting")); // the overlay is back first
      conn("open");
      snapshot(true);
      expect(stops(send)).toBe(0);
    });

    test("the same while the step is still open", () => {
      const { send } = listen();
      conn("closed");
      act(() => useEngine.getState().setEngine("restarting"));
      conn("open");
      snapshot(true);
      fireEvent.click(button("Дальше"));
      expect(stops(send)).toBe(0);
    });
  });

  test("the wizard taken away stops it", () => {
    const { send } = listen();
    cleanup();
    expect(send.mock.calls).toEqual([[{ type: "audio.stop" }]]);
  });
});

describe("Claude and the first profile", () => {
  const step3 = () => {
    const all = step2();
    fireEvent.click(button("Дальше"));
    all.send.mockClear();
    return all;
  };

  test("wizard can skip Claude and profile", () => {
    const { send, onDone } = step3();
    expect(screen.getByText("Ключ берётся в консоли platform.claude.com")).toBeTruthy();
    fireEvent.click(button("Пропустить"));
    expect(screen.getByText("Создай первый профиль")).toBeTruthy();
    expect(onDone).not.toHaveBeenCalled();
    fireEvent.click(button("Пропустить"));
    expect(onDone).toHaveBeenCalledTimes(1);
    expect(send).not.toHaveBeenCalled();
  });

  test("the Claude key is checked the same way", () => {
    const { send } = step3();
    fireEvent.change(screen.getByLabelText("Ключ API"), { target: { value: "sk" } });
    fireEvent.click(button("Проверить"));
    expect(send.mock.calls).toEqual([
      [{ type: "keys.set", provider: "anthropic", key: "sk" }],
      [{ type: "keys.check", provider: "anthropic" }],
    ]);
    apply({ type: "keys.state", soniox: false, gladia: true, anthropic: true, verdicts: [], changed: "anthropic" });
    expect(screen.getByRole("status").textContent).toBe("Проверяю ключ…");
    apply({ type: "keys.checked", provider: "anthropic", ok: false, code: "LLM_BAD_KEY" });
    expect(screen.getByRole("status").textContent).toContain("platform.claude.com");
    fireEvent.click(button("Проверить"));
    apply({ type: "keys.checked", provider: "anthropic", ok: true });
    expect(screen.getByText("Создай первый профиль")).toBeTruthy();
  });

  test("what is already there is not asked for", () => {
    const keys = { soniox: false, gladia: true, anthropic: true };
    useEngine.setState({ keys, profiles: { items: [profile], activeId: null } });
    const { onDone } = step2();
    fireEvent.click(button("Готово"));
    expect(onDone).toHaveBeenCalledTimes(1);
  });

  test("the first profile is selected without asking", async () => {
    const { send, onDone } = step3();
    fireEvent.click(button("Пропустить"));
    fireEvent.change(screen.getByLabelText("Название"), { target: { value: "Экзамен" } });
    fireEvent.click(button("Сохранить"));
    expect(send).toHaveBeenLastCalledWith(expect.objectContaining({ type: "profiles.save", id: null }));
    await act(async () => useEngine.getState().apply({ type: "profiles.state", items: [profile], active_id: null }));
    expect(send).toHaveBeenLastCalledWith({ type: "profiles.select", id: "p1" });
    await act(async () => useEngine.getState().apply({ type: "profiles.state", items: [profile], active_id: "p1" }));
    expect(screen.queryByText(/ещё не выбран/)).toBeNull();
    fireEvent.click(button("Готово"));
    expect(onDone).toHaveBeenCalledTimes(1);
  });

  test("the first profile is selected also if its answer was lost with the connection", async () => {
    const { send } = step3();
    fireEvent.click(button("Пропустить"));
    fireEvent.change(screen.getByLabelText("Название"), { target: { value: "Экзамен" } });
    fireEvent.click(button("Сохранить"));
    await act(async () => useEngine.getState().setConn("closed"));
    await act(async () => useEngine.getState().setConn("open"));
    await act(async () => useEngine.getState().apply({ type: "profiles.state", items: [profile], active_id: null }));
    expect(send).toHaveBeenLastCalledWith({ type: "profiles.select", id: "p1" });
    expect(send.mock.calls.filter(([c]) => c.type === "profiles.select")).toHaveLength(1);
  });

  test("each step takes the focus, so the keyboard goes on from its beginning", () => {
    step3();
    expect(document.activeElement).toBe(screen.getByRole("heading", { name: "Добавь ключ Claude" }));
  });
});
