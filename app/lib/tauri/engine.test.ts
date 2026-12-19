import { beforeEach, expect, it, vi } from "vitest";

const invoke = vi.fn();
const listen = vi.fn();
vi.mock("@tauri-apps/api/core", () => ({ invoke: (...a: unknown[]) => invoke(...a) }));
vi.mock("@tauri-apps/api/event", () => ({ listen: (...a: unknown[]) => listen(...a) }));

import { onHotkey, onMainWindowClosed, setOverlaySize } from "./engine";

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
