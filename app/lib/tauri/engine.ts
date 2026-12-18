import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";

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

/** Subscribes to `engine://status`; returns a synchronous unsubscribe. */
export function onEngineStatus(cb: (s: EngineStatus) => void): () => void {
  let stopped = false;
  let unlisten: (() => void) | null = null;
  listen<EngineStatus>("engine://status", (e) => cb(e.payload)).then(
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
