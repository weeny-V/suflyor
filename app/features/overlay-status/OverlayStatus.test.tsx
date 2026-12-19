import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import type { Event, OverlaySize } from "../../lib/ws/protocol";
import { errorText } from "../../ui/strings";
import { initialView, useEngine } from "../engine/store";
import { OverlayStatus } from "./OverlayStatus";

type Press = (action: "answer-last" | "toggle-listening") => void;
type Capture = (rect: { x: number; y: number; width: number; height: number }) => void;
const { openMainWindow, setOverlaySize, onHotkey, offHotkey, onCapture, offCapture } = vi.hoisted(() => {
  const offHotkey = vi.fn();
  const offCapture = vi.fn();
  return {
    offCapture,
    onCapture: vi.fn((_cb: Capture) => Promise.resolve(offCapture)),
    openMainWindow: vi.fn(() => Promise.resolve()),
    setOverlaySize: vi.fn((_size: string) => Promise.resolve()),
    offHotkey,
    onHotkey: vi.fn((_cb: Press) => Promise.resolve(offHotkey)),
  };
});
vi.mock("../../lib/tauri/engine", () => ({ openMainWindow, setOverlaySize, onHotkey, onCapture }));
const capture: Capture = (rect) => act(() => onCapture.mock.lastCall?.[0](rect));
/** Presses a hotkey as the shell reports it. */
const press: Press = (action) => act(() => onHotkey.mock.lastCall?.[0](action));

const open = { conn: "open" as const, engine: "ready" as const };

beforeEach(() => {
  useEngine.setState({ ...initialView });
  vi.clearAllMocks();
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
    fireEvent.click(screen.getByRole("button", { name: "Запись" }));
    expect(send).toHaveBeenCalledWith({ type: "record.start" });
    act(() => useEngine.getState().apply({ type: "record.state", recording: true, seconds: 65 }));
    fireEvent.click(screen.getByRole("button", { name: "Стоп 1:05" }));
    expect(send).toHaveBeenLastCalledWith({ type: "record.stop" });
  });

  test("record label is sent with record.start, trimmed", () => {
    useEngine.setState({ ...open });
    const send = vi.fn(() => true);
    render(<OverlayStatus send={send} />);
    const label = screen.getByPlaceholderText("метка, напр. ru-en") as HTMLInputElement;
    fireEvent.change(label, { target: { value: "  ru-en  " } });
    fireEvent.click(screen.getByRole("button", { name: "Запись" }));
    expect(send).toHaveBeenCalledWith({ type: "record.start", label: "ru-en" });
    act(() => useEngine.getState().apply({ type: "record.state", recording: true, seconds: 0 }));
    expect(label.disabled).toBe(true); // fixed for the running recording
  });

  test("blank record label is omitted", () => {
    useEngine.setState({ ...open });
    const send = vi.fn(() => true);
    render(<OverlayStatus send={send} />);
    fireEvent.change(screen.getByPlaceholderText("метка, напр. ru-en"), { target: { value: "   " } });
    fireEvent.click(screen.getByRole("button", { name: "Запись" }));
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
    act(() => useEngine.getState().apply({ type: "answers.state", state: "ready", code: null }));
    fireEvent.click(screen.getByRole("button", { name: "Стоп" }));
    expect(send).toHaveBeenLastCalledWith({ type: "audio.stop" });
  });

  test("listening can be stopped during a recording (the engine saves it first)", () => {
    useEngine.setState({
      ...open,
      answersState: { state: "ready", code: null },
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

  test("the level bars follow db", () => {
    useEngine.setState({ ...open, audio: { running: true, device: "A", db: -30 } });
    render(<OverlayStatus send={vi.fn(() => true)} />);
    const bar = screen.getByRole("meter");
    expect(bar.getAttribute("aria-valuenow")).toBe("-30");
    expect(bar.querySelectorAll(".on")).toHaveLength(3);
  });
});

describe("OverlayStatus: the strip and the start block", () => {
  const apply = (e: Event) => act(() => useEngine.getState().apply(e));
  const started: Event = {
    type: "answer.started",
    kind: "speech",
    id: 1,
    utterance_ids: [1],
    question: "Кто ты?",
    lang: "ru",
    forced: false,
    replaces: null,
  };

  test("the device and the label are there before listening and not during it", () => {
    useEngine.setState({ ...open, audio: { running: false, device: "Колонки", db: -120 } });
    render(<OverlayStatus send={vi.fn(() => true)} />);
    expect(screen.getByText("Не слушаю")).toBeTruthy();
    expect(screen.getByText("Колонки")).toBeTruthy();
    expect(screen.getByLabelText("Метка записи")).toBeTruthy();
    apply({ type: "answers.state", state: "ready", code: null });
    expect(screen.getByText("Слушаю")).toBeTruthy();
    expect(screen.queryByText("Колонки")).toBeNull();
    expect(screen.queryByLabelText("Метка записи")).toBeNull();
  });

  test("a label typed before listening goes with a recording started during it", () => {
    useEngine.setState({ ...open });
    const send = vi.fn(() => true);
    render(<OverlayStatus send={send} />);
    fireEvent.change(screen.getByLabelText("Метка записи"), { target: { value: "ru-en" } });
    apply({ type: "answers.state", state: "ready", code: null });
    fireEvent.click(screen.getByRole("button", { name: "Запись" }));
    expect(send).toHaveBeenLastCalledWith({ type: "record.start", label: "ru-en" });
  });

  test("no link is said in the strip", () => {
    useEngine.setState({ ...open, answersState: { state: "ready", code: null } });
    render(<OverlayStatus send={vi.fn(() => true)} />);
    apply({ type: "stt.state", source: "them", state: "reconnecting", provider: "gladia", retry_in_s: 4 });
    expect(screen.getByText("Нет связи")).toBeTruthy();
    apply({ type: "stt.state", source: "them", state: "live", provider: "gladia" });
    expect(screen.getByText("Слушаю")).toBeTruthy();
    act(() => useEngine.getState().setConn("closed"));
    expect(screen.getByText("Нет связи")).toBeTruthy();
  });

  test("there is one status line, also when a key is missing", () => {
    useEngine.setState({ ...open });
    render(<OverlayStatus send={vi.fn(() => true)} />);
    const status = screen.getByRole("status");
    apply({ type: "answers.state", state: "blocked", code: "LLM_NO_KEY" });
    expect(screen.getAllByRole("status")).toEqual([status]);
    expect(screen.getAllByRole("button", { name: "Настроить" })).toHaveLength(1);
    apply(started);
    expect(screen.getAllByRole("status")).toEqual([status]);
    expect(screen.getAllByRole("button", { name: "Настроить" })).toHaveLength(1);
  });

  test("the same when the recognition key is missing while listening", () => {
    useEngine.setState({ ...open });
    render(<OverlayStatus send={vi.fn(() => true)} />);
    const status = screen.getByRole("status");
    apply({ type: "answers.state", state: "ready", code: null });
    apply({ type: "stt.state", source: "them", state: "stopped", provider: "gladia" });
    apply({ type: "error", code: "STT_NO_KEY", debug: "d" });
    expect(screen.getAllByRole("status")).toEqual([status]);
    expect(status.textContent).toBe(errorText.STT_NO_KEY());
    expect(screen.getAllByRole("button", { name: "Настроить" })).toHaveLength(1);
  });

  test("the answers stay when listening is switched off, and can be started again", () => {
    useEngine.setState({ ...open });
    render(<OverlayStatus send={vi.fn(() => true)} />);
    apply({ type: "answers.state", state: "ready", code: null });
    apply(started);
    apply({ type: "answer.delta", id: 1, part: "body", text: "Я разработчик." });
    apply({ type: "answers.state", state: "off", code: null });
    expect(screen.getByText("Я разработчик.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Слушать" })).toBeTruthy();
    expect(screen.getByLabelText("Метка записи")).toBeTruthy();
  });

  test("the window can be dragged by the strip and by its state word, not by its buttons", () => {
    useEngine.setState({ ...open, answersState: { state: "ready", code: null } });
    render(<OverlayStatus send={vi.fn(() => true)} />);
    const word = screen.getByText("Слушаю");
    expect(word.hasAttribute("data-tauri-drag-region")).toBe(true);
    expect(word.parentElement?.hasAttribute("data-tauri-drag-region")).toBe(true);
    expect(screen.getByRole("button", { name: "Стоп" }).closest("button[data-tauri-drag-region]")).toBeNull();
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

describe("OverlayStatus: answers", () => {
  const apply = (e: Event) => act(() => useEngine.getState().apply(e));
  const settings = (overlay_size: OverlaySize): Event => ({
    type: "settings.state",
    stt_provider: "gladia",
    stt_languages: ["ru"],
    answer_model: "a",
    detector_model: "d",
    screen_model: "s",
    overlay_size,
  });
  const blocked = (code: "LLM_NO_KEY" | "LLM_BAD_KEY" | "LLM_NO_BALANCE" | "LLM_BAD_MODEL") =>
    ({ type: "answers.state", state: "blocked", code }) as const;

  test("shows the skip note and the cards", () => {
    useEngine.setState({ ...open });
    render(<OverlayStatus send={vi.fn(() => true)} />);
    apply({ type: "question.skipped", utterance_id: 1, reason: "not_question", addressee: null });
    expect(screen.getByText("Не похоже на вопрос. Ответить всё равно — Ctrl+Shift+A")).toBeTruthy();
    apply({
      type: "answer.started",
      kind: "speech",
      id: 1,
      utterance_ids: [1],
      question: "Кто ты?",
      lang: "ru",
      forced: true,
      replaces: null,
    });
    expect(screen.queryByText(/Не похоже на вопрос/)).toBeNull();
    expect(screen.getByRole("button", { name: /«Кто ты\?»/ })).toBeTruthy();
  });

  test("the skip note names «Только мне» only while the selected profile has it", () => {
    useEngine.setState({ ...open });
    render(<OverlayStatus send={vi.fn(() => true)} />);
    const profile = { id: "a", name: "Экзамен", note: "", names: ["Влад"], answer_model: null, files: [], tokens: 0 };
    const items = [
      { ...profile, mode: "only_me" as const },
      { ...profile, id: "b", mode: "all" as const },
    ];
    apply({ type: "profiles.state", items, active_id: "a" });
    apply({ type: "question.skipped", utterance_id: 1, reason: "not_question", addressee: null });
    expect(screen.getByText(/^Режим „Только мне“/)).toBeTruthy();
    apply({ type: "profiles.state", items, active_id: "b" });
    expect(screen.getByText(/^Не похоже на вопрос/)).toBeTruthy();
  });

  test.each(["LLM_NO_KEY", "LLM_BAD_KEY"] as const)("no key shows «Настроить»: %s", (code) => {
    useEngine.setState({ ...open });
    render(<OverlayStatus send={vi.fn(() => true)} />);
    apply(blocked(code));
    expect(screen.getByRole("status").textContent).toBe(errorText[code]());
    fireEvent.click(screen.getByRole("button", { name: "Настроить" }));
    expect(openMainWindow).toHaveBeenCalledTimes(1);
  });

  test.each(["LLM_NO_BALANCE", "LLM_BAD_MODEL"] as const)("%s is shown without «Настроить»", (code) => {
    useEngine.setState({ ...open });
    render(<OverlayStatus send={vi.fn(() => true)} />);
    apply(blocked(code));
    expect(screen.getByRole("status").textContent).toBe(errorText[code]());
    expect(screen.queryByRole("button", { name: "Настроить" })).toBeNull();
  });

  test("recognition problems come before blocked answers, a saved file after them", () => {
    useEngine.setState({
      ...open,
      answersState: { state: "blocked", code: "LLM_NO_BALANCE" },
      sttError: { them: { code: "STT_FAILED" }, me: null },
      record: { recording: false, seconds: 0, lastSaved: "C:\\r\\call.wav" },
    });
    render(<OverlayStatus send={vi.fn(() => true)} />);
    expect(screen.getByRole("status").textContent).toContain("Распознавание не работает");
    apply({ type: "stt.state", source: "them", state: "live", provider: "gladia" });
    expect(screen.getByRole("status").textContent).toBe(errorText.LLM_NO_BALANCE());
    apply({ type: "answers.state", state: "ready", code: null });
    expect(screen.getByRole("status").textContent).toBe("Сохранено: call.wav");
  });

  test.each(["RECORD_FAILED", "BAD_MESSAGE"] as const)("an old %s does not hide why there are no answers", (code) => {
    useEngine.setState({ ...open, error: { code } });
    render(<OverlayStatus send={vi.fn(() => true)} />);
    expect(screen.getByRole("status").textContent).toBe(errorText[code]());
    apply(blocked("LLM_NO_KEY"));
    expect(screen.getByRole("status").textContent).toBe(errorText.LLM_NO_KEY());
    expect(screen.getByRole("button", { name: "Настроить" })).toBeTruthy();
    apply({ type: "answers.state", state: "ready", code: null });
    expect(screen.getByRole("status").textContent).toBe(errorText[code]());
  });

  test("sound problems come before blocked answers", () => {
    useEngine.setState({ ...open, error: { code: "AUDIO_NO_DEVICE" } });
    render(<OverlayStatus send={vi.fn(() => true)} />);
    apply(blocked("LLM_NO_KEY"));
    expect(screen.getByRole("status").textContent).toBe(errorText.AUDIO_NO_DEVICE());
    expect(screen.queryByRole("button", { name: "Настроить" })).toBeNull();
  });

  test("nothing here opens a window of its own: no tooltips, no suggestions", () => {
    const device = "Наушники (Realtek High Definition Audio)";
    useEngine.setState({ ...open, audio: { running: true, device, db: -30 } });
    const { container } = render(<OverlayStatus send={vi.fn(() => true)} />);
    expect(screen.getByText(device)).toBeTruthy();
    expect(container.querySelector("[title]")).toBeNull();
    const label = screen.getByLabelText("Метка записи");
    expect(label.getAttribute("autocomplete")).toBe("off");
    expect(label.getAttribute("spellcheck")).toBe("false");
  });

  test("hotkey events send commands", () => {
    useEngine.setState({ ...open });
    const send = vi.fn(() => true);
    render(<OverlayStatus send={send} />);
    press("answer-last");
    expect(send).toHaveBeenLastCalledWith({ type: "answer.last" });
    press("toggle-listening");
    expect(send).toHaveBeenLastCalledWith({ type: "audio.start" });
    apply({ type: "stt.state", source: "them", state: "connecting", provider: "gladia" });
    press("toggle-listening");
    expect(send).toHaveBeenLastCalledWith({ type: "audio.stop" });
    expect(send).toHaveBeenCalledTimes(3);
  });

  test("two quick presses both follow the engine's state, not a guess", () => {
    useEngine.setState({ ...open });
    const send = vi.fn(() => true);
    render(<OverlayStatus send={send} />);
    const onPress = onHotkey.mock.lastCall?.[0];
    act(() => {
      onPress?.("toggle-listening");
      onPress?.("toggle-listening"); // the engine has not answered yet: the same command, which it ignores
      useEngine.getState().apply({ type: "answers.state", state: "ready", code: null });
      onPress?.("toggle-listening"); // nothing is rendered in between
    });
    expect(send.mock.calls).toEqual([[{ type: "audio.start" }], [{ type: "audio.start" }], [{ type: "audio.stop" }]]);
  });

  test("during a recording alone the key and the button start listening, and then end it", () => {
    useEngine.setState({ ...open });
    const send = vi.fn(() => true);
    render(<OverlayStatus send={send} />);
    apply({ type: "record.state", recording: true, seconds: 0 });
    apply({ type: "audio.state", running: true, device: "A" }); // a recording needs the sound as well
    press("toggle-listening");
    expect(send).toHaveBeenLastCalledWith({ type: "audio.start" });
    fireEvent.click(screen.getByRole("button", { name: "Слушать" }));
    expect(send).toHaveBeenLastCalledWith({ type: "audio.start" });
    apply({ type: "answers.state", state: "ready", code: null });
    expect(screen.getByRole("button", { name: "Стоп" })).toBeTruthy();
    press("toggle-listening");
    expect(send).toHaveBeenLastCalledWith({ type: "audio.stop" });
  });

  test("the sound that still runs for a moment after a recording is not listening", () => {
    useEngine.setState({ ...open });
    const send = vi.fn(() => true);
    render(<OverlayStatus send={send} />);
    apply({ type: "record.state", recording: true, seconds: 0 });
    apply({ type: "audio.state", running: true, device: "A" });
    apply({ type: "record.state", recording: false, seconds: 3 });
    press("toggle-listening");
    expect(send).toHaveBeenLastCalledWith({ type: "audio.start" });
    apply({ type: "audio.state", running: false, device: null });
    expect(screen.getByRole("button", { name: "Слушать" })).toBeTruthy();
  });

  test("listening without any key can be turned off", () => {
    useEngine.setState({ ...open });
    const send = vi.fn(() => true);
    render(<OverlayStatus send={send} />);
    apply({ type: "answers.state", state: "blocked", code: "LLM_NO_KEY" });
    apply({ type: "audio.state", running: true, device: "A" });
    apply({ type: "stt.state", source: "them", state: "off", provider: null });
    press("toggle-listening");
    expect(send).toHaveBeenLastCalledWith({ type: "audio.stop" });
  });

  test("a hotkey without the engine sends nothing, now or later", () => {
    useEngine.setState({ ...open, conn: "closed", notice: "listeningInterrupted" });
    const send = vi.fn(() => false);
    render(<OverlayStatus send={send} />);
    press("answer-last");
    press("toggle-listening");
    act(() => useEngine.getState().setConn("open"));
    expect(send).not.toHaveBeenCalled();
    expect(screen.getByText("Движок перезапустился — прослушивание остановлено.")).toBeTruthy();
  });

  test("hotkeys are subscribed once and let go on unmount, even an early one", async () => {
    useEngine.setState({ ...open });
    const { unmount } = render(<OverlayStatus send={vi.fn(() => true)} />);
    apply({ type: "audio.level", db: -20 });
    expect(onHotkey).toHaveBeenCalledTimes(1);
    unmount(); // the subscription is still on its way
    await act(async () => {});
    expect(offHotkey).toHaveBeenCalledTimes(1);
  });

  test("a captured rectangle goes to the engine as screen.solve", () => {
    useEngine.setState({ ...open });
    const send = vi.fn(() => true);
    render(<OverlayStatus send={send} />);
    capture({ x: -1920, y: 40, width: 800, height: 600 });
    expect(send).toHaveBeenCalledExactlyOnceWith({
      type: "screen.solve",
      rect: { x: -1920, y: 40, width: 800, height: 600 },
    });
  });

  test("a capture without the engine sends nothing, now or later", () => {
    useEngine.setState({ ...open, conn: "closed" });
    const send = vi.fn(() => false);
    render(<OverlayStatus send={send} />);
    capture({ x: 0, y: 0, width: 10, height: 10 });
    act(() => useEngine.getState().setConn("open"));
    expect(send).not.toHaveBeenCalled();
  });

  test("the capture is subscribed once and let go on unmount", async () => {
    useEngine.setState({ ...open });
    const { unmount } = render(<OverlayStatus send={vi.fn(() => true)} />);
    apply({ type: "audio.level", db: -20 });
    expect(onCapture).toHaveBeenCalledTimes(1);
    unmount();
    await act(async () => {});
    expect(offCapture).toHaveBeenCalledTimes(1);
  });

  test("sizes are applied from settings.state", () => {
    useEngine.setState({ ...open });
    render(<OverlayStatus send={vi.fn(() => true)} />);
    expect(setOverlaySize).not.toHaveBeenCalled();
    apply(settings("medium")); // the first one too: the shell may have restored an old size
    expect(setOverlaySize.mock.calls).toEqual([["medium"]]);
    apply(settings("medium"));
    expect(setOverlaySize).toHaveBeenCalledTimes(1);
    apply(settings("large"));
    expect(setOverlaySize.mock.calls).toEqual([["medium"], ["large"]]);
  });

  test("a size that could not be applied is only logged", async () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    setOverlaySize.mockRejectedValueOnce("no window");
    useEngine.setState({ ...open });
    render(<OverlayStatus send={vi.fn(() => true)} />);
    apply(settings("small"));
    await act(async () => {});
    expect(warn).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("status").textContent).toBe("");
    warn.mockRestore();
  });
});
