import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import type { OverlaySize } from "../ws/protocol";

export type EngineStatus = "starting" | "ready" | "restarting";

export function getEngineConnection(): Promise<{ port: number; token: string }> {
  return invoke<{ port: number; token: string }>("engine_connection");
}

/** Quits the whole app, the same as the tray's «Выход». */
export function quitApp(): Promise<void> {
  return invoke("quit_app");
}

/** Shows the main window, e.g. from the overlay's «Настроить». */
export function openMainWindow(): Promise<void> {
  return invoke("open_main_window");
}

/** Resizes the overlay (360×420, 420×600 or 520×780); its top-left corner stays unless it would leave the screen. */
export function setOverlaySize(size: OverlaySize): Promise<void> {
  return invoke("set_overlay_size", { size });
}

export type HotkeyAction = "answer-last" | "toggle-listening";

/** Subscribes to the hotkeys that the shell passes to the overlay only; returns an unsubscribe. */
export async function onHotkey(cb: (action: HotkeyAction) => void): Promise<() => void> {
  return listen<HotkeyAction>("hotkey", (e) => cb(e.payload));
}

/** An unsubscribe that can be called before the subscription is in place. */
function later(subscription: Promise<() => void>): () => void {
  let stopped = false;
  let unlisten: (() => void) | null = null;
  subscription.then(
    (u) => {
      if (stopped) u();
      else unlisten = u;
    },
    () => {},
  );
  return () => {
    stopped = true;
    unlisten?.();
  };
}

/** Subscribes to `engine://status`; returns a synchronous unsubscribe. */
export function onEngineStatus(cb: (s: EngineStatus) => void): () => void {
  return later(listen<EngineStatus>("engine://status", (e) => cb(e.payload)));
}

/** The user has closed the main window; the shell only hides it, and the page goes on. */
export function onMainWindowClosed(cb: () => void): () => void {
  const target = { kind: "WebviewWindow", label: "main" } as const;
  return later(listen("tauri://close-requested", cb, { target }));
}
