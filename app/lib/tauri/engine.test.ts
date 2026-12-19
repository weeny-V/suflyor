import { beforeEach, expect, it, vi } from "vitest";

const invoke = vi.fn();
const listen = vi.fn();
vi.mock("@tauri-apps/api/core", () => ({ invoke: (...a: unknown[]) => invoke(...a) }));
vi.mock("@tauri-apps/api/event", () => ({ listen: (...a: unknown[]) => listen(...a) }));

import {
  cancelRegion,
  finishRegion,
  onCapture,
  onHotkey,
  onMainWindowClosed,
  onRegionStart,
  setOverlaySize,
} from "./engine";

beforeEach(() => {
  invoke.mockReset();
  listen.mockReset();
});

it("asks the shell for the overlay size by name", async () => {
  invoke.mockResolvedValue(undefined);
  await setOverlaySize("large");
  expect(invoke).toHaveBeenCalledWith("set_overlay_size", { size: "large" });
});

it("passes the hotkey payload on and returns the unsubscribe", async () => {
  const unlisten = vi.fn();
  listen.mockResolvedValue(unlisten);
  const seen: string[] = [];
  const stop = await onHotkey((a) => seen.push(a));
  expect(listen.mock.calls[0]?.[0]).toBe("hotkey");
  listen.mock.calls[0]?.[1]({ payload: "answer-last" });
  expect(seen).toEqual(["answer-last"]);
  expect(stop).toBe(unlisten);
});

it("hears the closing of the main window only, and can stop before it has started to listen", async () => {
  const unlisten = vi.fn();
  listen.mockResolvedValue(unlisten);
  const closed = vi.fn();
  const stop = onMainWindowClosed(closed);
  const [event, handler, options] = listen.mock.calls[0];
  expect([event, options]).toEqual(["tauri://close-requested", { target: { kind: "WebviewWindow", label: "main" } }]);
  handler({});
  expect(closed).toHaveBeenCalledTimes(1);
  stop();
  await Promise.resolve();
  expect(unlisten).toHaveBeenCalledTimes(1);
});

it("hands over the selected rectangle with the scale of the page", async () => {
  invoke.mockResolvedValue(undefined);
  vi.stubGlobal("devicePixelRatio", 1.5);
  const rect = { x: 1, y: 2, width: 30, height: 40 };
  await finishRegion(rect);
  expect(invoke).toHaveBeenCalledWith("finish_region", { rect, scale: 1.5 });
  vi.unstubAllGlobals();
});

it("cancels the selection", async () => {
  invoke.mockResolvedValue(undefined);
  await cancelRegion();
  expect(invoke).toHaveBeenCalledWith("cancel_region");
});

it("passes the captured rectangle on and returns the unsubscribe", async () => {
  const unlisten = vi.fn();
  listen.mockResolvedValue(unlisten);
  const seen: unknown[] = [];
  const stop = await onCapture((r) => seen.push(r));
  expect(listen.mock.calls[0]?.[0]).toBe("capture");
  const rect = { x: -1905, y: -170, width: 150, height: 75 };
  listen.mock.calls[0]?.[1]({ payload: rect });
  expect(seen).toEqual([rect]);
  expect(stop).toBe(unlisten);
});

it("hears the start of a selection, and can stop before it has started to listen", async () => {
  const unlisten = vi.fn();
  listen.mockResolvedValue(unlisten);
  const started = vi.fn();
  const stop = onRegionStart(started);
  expect(listen.mock.calls[0]?.[0]).toBe("region-start");
  listen.mock.calls[0]?.[1]({ payload: null });
  expect(started).toHaveBeenCalledTimes(1);
  stop();
  await Promise.resolve();
  expect(unlisten).toHaveBeenCalledTimes(1);
});
