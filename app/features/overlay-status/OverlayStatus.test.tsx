import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { initialView, useEngine } from "../engine/store";
import { OverlayStatus } from "./OverlayStatus";

const open = { conn: "open" as const, engine: "ready" as const };

beforeEach(() => useEngine.setState({ ...initialView }));
afterEach(cleanup);

describe("OverlayStatus", () => {
  test("shows silence text with device and seconds", () => {
    useEngine.setState({
      ...open,
      error: { code: "AUDIO_SILENCE", details: { device: "Наушники", seconds: 10 } },
    });
    render(<OverlayStatus send={vi.fn(() => true)} />);
    expect(
      screen.getByText("Не слышу звук 10 с. Проверь, что звук созвона идёт на «Наушники»."),
    ).toBeTruthy();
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
