import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { initialView, useEngine } from "../engine/store";
import { OverlayStatus } from "./OverlayStatus";

const { openMainWindow } = vi.hoisted(() => ({ openMainWindow: vi.fn(() => Promise.resolve()) }));
vi.mock("../../lib/tauri/engine", () => ({ openMainWindow }));

const open = { conn: "open" as const, engine: "ready" as const };

beforeEach(() => {
  useEngine.setState({ ...initialView });
  openMainWindow.mockClear();
});
afterEach(cleanup);

describe("OverlayStatus", () => {
  test("shows silence text with device and seconds", () => {
    useEngine.setState({
      ...open,
      error: { code: "AUDIO_SILENCE", details: { device: "Наушники", seconds: 10 } },
    });
    render(<OverlayStatus send={vi.fn(() => true)} />);
    expect(screen.getByText("Не слышу звук 10 с. Проверь, что звук созвона идёт на «Наушники».")).toBeTruthy();
  });

  test("record button sends record.start then shows timer", () => {
    useEngine.setState({ ...open });
    const send = vi.fn(() => true);
    render(<OverlayStatus send={send} />);
    fireEvent.click(screen.getByRole("button", { name: "● Запись" }));
    expect(send).toHaveBeenCalledWith({ type: "record.start" });
    act(() => useEngine.getState().apply({ type: "record.state", recording: true, seconds: 65 }));
    fireEvent.click(screen.getByRole("button", { name: "■ Стоп 1:05" }));
    expect(send).toHaveBeenLastCalledWith({ type: "record.stop" });
  });

  test("record label is sent with record.start, trimmed", () => {
    useEngine.setState({ ...open });
    const send = vi.fn(() => true);
    render(<OverlayStatus send={send} />);
    const label = screen.getByPlaceholderText("метка, напр. ru-en") as HTMLInputElement;
    fireEvent.change(label, { target: { value: "  ru-en  " } });
    fireEvent.click(screen.getByRole("button", { name: "● Запись" }));
    expect(send).toHaveBeenCalledWith({ type: "record.start", label: "ru-en" });
    act(() => useEngine.getState().apply({ type: "record.state", recording: true, seconds: 0 }));
    expect(label.disabled).toBe(true); // fixed for the running recording
  });

  test("blank record label is omitted", () => {
    useEngine.setState({ ...open });
    const send = vi.fn(() => true);
    render(<OverlayStatus send={send} />);
    fireEvent.change(screen.getByPlaceholderText("метка, напр. ru-en"), { target: { value: "   " } });
    fireEvent.click(screen.getByRole("button", { name: "● Запись" }));
    expect(send).toHaveBeenCalledWith({ type: "record.start" });
  });

  test("interruption notice shows and clears on the next click", () => {
    useEngine.setState({ ...open, notice: "recordingInterrupted" });
    render(<OverlayStatus send={vi.fn(() => true)} />);
    expect(screen.getByText("Движок перезапустился — запись прервана, начни заново.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Слушать" }));
    expect(screen.queryByText(/Движок перезапустился/)).toBeNull();
  });

  test("listening interruption notice", () => {
    useEngine.setState({ ...open, notice: "listeningInterrupted" });
    render(<OverlayStatus send={vi.fn(() => true)} />);
    expect(screen.getByText("Движок перезапустился — прослушивание остановлено.")).toBeTruthy();
  });

  test("listen button toggles audio.start / audio.stop", () => {
    useEngine.setState({ ...open });
    const send = vi.fn(() => true);
    render(<OverlayStatus send={send} />);
    fireEvent.click(screen.getByRole("button", { name: "Слушать" }));
    expect(send).toHaveBeenCalledWith({ type: "audio.start" });
    act(() => useEngine.getState().apply({ type: "audio.state", running: true, device: "Колонки" }));
    expect(screen.getByText("Колонки")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Стоп" }));
    expect(send).toHaveBeenLastCalledWith({ type: "audio.stop" });
  });

  test("listening can be stopped during a recording (the engine saves it first)", () => {
    useEngine.setState({
      ...open,
      audio: { running: true, device: "A", db: -30 },
      record: { recording: true, seconds: 3, lastSaved: null },
    });
    const send = vi.fn(() => true);
    render(<OverlayStatus send={send} />);
    const stop = screen.getByRole("button", { name: "Стоп" }) as HTMLButtonElement;
    expect(stop.disabled).toBe(false);
    fireEvent.click(stop);
    expect(send).toHaveBeenCalledWith({ type: "audio.stop" });
  });

  test("shows restarting and connecting texts", () => {
    useEngine.setState({ conn: "closed", engine: "restarting" });
    const { unmount } = render(<OverlayStatus send={vi.fn(() => false)} />);
    expect(screen.getByText("Движок перезапускается…")).toBeTruthy();
    unmount();
    useEngine.setState({ conn: "connecting", engine: "ready" });
    render(<OverlayStatus send={vi.fn(() => false)} />);
    expect(screen.getByText("Подключаюсь к движку…")).toBeTruthy();
  });

  test("shows saved file name", () => {
    useEngine.setState({ ...open, record: { recording: false, seconds: 0, lastSaved: "C:\\r\\call.wav" } });
    render(<OverlayStatus send={vi.fn(() => true)} />);
    expect(screen.getByText("Сохранено: call.wav")).toBeTruthy();
  });

  test("level meter width follows db", () => {
    useEngine.setState({ ...open, audio: { running: true, device: "A", db: -30 } });
    render(<OverlayStatus send={vi.fn(() => true)} />);
    const bar = screen.getByRole("meter");
    expect(bar.getAttribute("aria-valuenow")).toBe("-30");
    expect((bar.firstElementChild as HTMLElement).style.width).toBe("50%");
  });
});

describe("OverlayStatus: transcript and STT errors", () => {
  const sttErr = (
    code: "STT_NO_KEY" | "STT_BAD_KEY" | "STT_NO_BALANCE" | "STT_RATE_LIMIT" | "STT_NETWORK" | "STT_FAILED",
    provider?: "soniox" | "gladia",
  ) => ({ code, ...(provider ? { details: { provider } } : {}) }) as const;

  afterEach(() => vi.useRealTimers());

  test("shows the them transcript, not the me one", () => {
    useEngine.setState({
      ...open,
      transcript: {
        them: { finals: [{ id: 1, text: "Вопрос собеседника", lang: "ru" }], partial: "хвост" },
        me: { finals: [{ id: 2, text: "моя реплика", lang: "ru" }], partial: "" },
      },
    });
    render(<OverlayStatus send={vi.fn(() => true)} />);
    expect(screen.getByText("Вопрос собеседника")).toBeTruthy();
    expect(screen.getByText("хвост")).toBeTruthy();
    expect(screen.queryByText("моя реплика")).toBeNull();
  });

  test("no key text", () => {
    useEngine.setState({ ...open, sttError: { them: sttErr("STT_NO_KEY"), me: null } });
    render(<OverlayStatus send={vi.fn(() => true)} />);
    expect(screen.getByText("Нужен ключ распознавания — Ctrl+Shift+Alt+O")).toBeTruthy();
  });

  test("bad key names the console of the provider from details", () => {
    useEngine.setState({
      ...open,
      sttError: { them: sttErr("STT_BAD_KEY", "gladia"), me: null },
      settings: { sttProvider: "soniox", sttLanguages: ["ru", "uk", "en"] },
    });
    render(<OverlayStatus send={vi.fn(() => true)} />);
    expect(screen.getByRole("status").textContent).toContain("app.gladia.io");
  });

  test("no balance falls back to the current provider", () => {
    useEngine.setState({
      ...open,
      sttError: { them: sttErr("STT_NO_BALANCE"), me: null },
      settings: { sttProvider: "gladia", sttLanguages: ["ru", "uk", "en"] },
    });
    render(<OverlayStatus send={vi.fn(() => true)} />);
    expect(screen.getByRole("status").textContent).toContain("app.gladia.io");
  });

  test("reconnecting counts down every second and never goes below 0", () => {
    vi.useFakeTimers();
    useEngine.setState({
      ...open,
      stt: { ...initialView.stt, them: { state: "reconnecting", provider: "soniox", retryIn: 2 } },
      sttError: { them: sttErr("STT_NETWORK"), me: null },
    });
    render(<OverlayStatus send={vi.fn(() => true)} />);
    expect(screen.getByText("Нет связи с распознаванием, повтор через 2 с…")).toBeTruthy();
    act(() => void vi.advanceTimersByTime(1000));
    expect(screen.getByText("Нет связи с распознаванием, повтор через 1 с…")).toBeTruthy();
    act(() => void vi.advanceTimersByTime(5000));
    expect(screen.getByText("Нет связи с распознаванием, повтор через 0 с…")).toBeTruthy();
  });

  test("a new stt.state restarts the countdown", () => {
    vi.useFakeTimers();
    useEngine.setState({
      ...open,
      stt: { ...initialView.stt, them: { state: "reconnecting", provider: "soniox", retryIn: 2 } },
    });
    render(<OverlayStatus send={vi.fn(() => true)} />);
    act(() => void vi.advanceTimersByTime(2000));
    act(() =>
      useEngine
        .getState()
        .apply({ type: "stt.state", source: "them", state: "reconnecting", provider: "soniox", retry_in_s: 5 }),
    );
    expect(screen.getByText("Нет связи с распознаванием, повтор через 5 с…")).toBeTruthy();
  });

  test("rate limit shows its own text with the countdown suffix", () => {
    useEngine.setState({
      ...open,
      stt: { ...initialView.stt, them: { state: "reconnecting", provider: "soniox", retryIn: 10 } },
      sttError: { them: sttErr("STT_RATE_LIMIT"), me: null },
    });
    render(<OverlayStatus send={vi.fn(() => true)} />);
    const text = screen.getByRole("status").textContent ?? "";
    expect(text).toContain("ограничил запросы");
    expect(text).toContain("через 10 с");
  });

  test("first reconnecting render uses the real time, not the time since mount", () => {
    vi.useFakeTimers();
    useEngine.setState({ ...open, notice: "listeningInterrupted" });
    render(<OverlayStatus send={vi.fn(() => true)} />);
    act(() => void vi.advanceTimersByTime(10 * 60 * 1000));
    const status = screen.getByRole("status");
    const seen: string[] = [];
    const observer = new MutationObserver(() => {});
    observer.observe(status, { subtree: true, childList: true, characterData: true, characterDataOldValue: true });
    act(() =>
      useEngine
        .getState()
        .apply({ type: "stt.state", source: "them", state: "reconnecting", provider: "soniox", retry_in_s: 10 }),
    );
    for (const r of observer.takeRecords()) {
      if (r.type === "characterData") seen.push(r.oldValue ?? "");
      else r.addedNodes.forEach((n) => seen.push(n.textContent ?? ""));
    }
    seen.push(status.textContent ?? "");
    observer.disconnect();
    expect(seen.some((t) => t.includes("через 10 с"))).toBe(true);
    expect(seen.some((t) => /через (\d{3,}) с/.test(t))).toBe(false);
  });

  test("the countdown timer is gone after leaving reconnecting and after unmount", () => {
    vi.useFakeTimers();
    useEngine.setState({
      ...open,
      stt: { ...initialView.stt, them: { state: "reconnecting", provider: "soniox", retryIn: 5 } },
    });
    const { unmount } = render(<OverlayStatus send={vi.fn(() => true)} />);
    expect(vi.getTimerCount()).toBe(1);
    act(() => useEngine.getState().apply({ type: "stt.state", source: "them", state: "live", provider: "soniox" }));
    expect(vi.getTimerCount()).toBe(0);
    act(() =>
      useEngine
        .getState()
        .apply({ type: "stt.state", source: "them", state: "reconnecting", provider: "soniox", retry_in_s: 5 }),
    );
    expect(vi.getTimerCount()).toBe(1);
    unmount();
    expect(vi.getTimerCount()).toBe(0);
  });

  test.each(["STT_NO_KEY", "STT_BAD_KEY"] as const)("%s offers «Настроить», which opens the main window", (code) => {
    useEngine.setState({ ...open, sttError: { them: sttErr(code), me: null } });
    render(<OverlayStatus send={vi.fn(() => true)} />);
    fireEvent.click(screen.getByRole("button", { name: "Настроить" }));
    expect(openMainWindow).toHaveBeenCalledTimes(1);
  });

  test.each(["STT_NO_BALANCE", "STT_NETWORK", "STT_FAILED"] as const)("%s has no «Настроить»", (code) => {
    useEngine.setState({ ...open, sttError: { them: sttErr(code), me: null } });
    render(<OverlayStatus send={vi.fn(() => true)} />);
    expect(screen.queryByRole("button", { name: "Настроить" })).toBeNull();
  });

  const apply = (e: Parameters<ReturnType<typeof useEngine.getState>["apply"]>[0]) =>
    act(() => useEngine.getState().apply(e));

  test.each([
    ["STT_NO_KEY", "off", "Нужен ключ распознавания", true],
    ["STT_BAD_KEY", "stopped", "Ключ распознавания не подошёл", true],
    ["STT_NO_BALANCE", "stopped", "кончились деньги", false],
  ] as const)("%s stays through a silence error and the sound coming back", (code, state, text, setup) => {
    useEngine.setState({ ...open, audio: { running: true, device: "Колонки", db: -30 } });
    render(<OverlayStatus send={vi.fn(() => true)} />);
    apply({ type: "error", code, details: { provider: "soniox" }, debug: "d" });
    apply({ type: "stt.state", source: "them", state, provider: state === "off" ? null : "soniox" });
    apply({ type: "error", code: "AUDIO_SILENCE", details: { device: "Колонки", seconds: 10 }, debug: "d" });
    expect(screen.getByRole("status").textContent).toContain(text);
    expect(screen.queryByRole("button", { name: "Настроить" }) !== null).toBe(setup);
    apply({ type: "audio.level", db: -20 });
    expect(screen.getByRole("status").textContent).toContain(text);
    expect(screen.queryByRole("button", { name: "Настроить" }) !== null).toBe(setup);
  });

  test("a stopped stream after a failure does not promise a reconnect", () => {
    useEngine.setState({
      ...open,
      stt: { ...initialView.stt, them: { state: "stopped", provider: "soniox" } },
      sttError: { them: sttErr("STT_FAILED"), me: null },
    });
    render(<OverlayStatus send={vi.fn(() => true)} />);
    const text = screen.getByRole("status").textContent ?? "";
    expect(text).toContain("подробности — в логе");
    expect(text).not.toMatch(/переподключ/);
  });

  test("a silence error shows while recognition is live", () => {
    useEngine.setState({
      ...open,
      audio: { running: true, device: "Колонки", db: -30 },
      stt: { ...initialView.stt, them: { state: "live", provider: "soniox" } },
    });
    render(<OverlayStatus send={vi.fn(() => true)} />);
    apply({ type: "error", code: "AUDIO_SILENCE", details: { device: "Колонки", seconds: 10 }, debug: "d" });
    expect(screen.getByRole("status").textContent).toContain("Не слышу звук 10 с");
  });

  test("a live stream without capture (no device) reads «Стоп» and stops listening", () => {
    useEngine.setState({ ...open, stt: { ...initialView.stt, them: { state: "live", provider: "soniox" } } });
    const send = vi.fn(() => true);
    render(<OverlayStatus send={send} />);
    expect(screen.queryByRole("button", { name: "Слушать" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Стоп" }));
    expect(send).toHaveBeenCalledWith({ type: "audio.stop" });
  });

  test("a stream waiting to reconnect without capture also reads «Стоп»", () => {
    useEngine.setState({
      ...open,
      stt: { ...initialView.stt, them: { state: "reconnecting", provider: "soniox", retryIn: 5 } },
    });
    render(<OverlayStatus send={vi.fn(() => true)} />);
    expect(screen.getByRole("button", { name: "Стоп" })).toBeTruthy();
  });

  test("no «Настроить» without an error", () => {
    useEngine.setState({ ...open });
    render(<OverlayStatus send={vi.fn(() => true)} />);
    expect(screen.queryByRole("button", { name: "Настроить" })).toBeNull();
  });
});
