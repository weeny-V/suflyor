import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";

export type EngineStatus = "starting" | "ready" | "restarting";

export function getEngineConnection(): Promise<{ port: number; token: string }> {
  return invoke<{ port: number; token: string }>("engine_connection");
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
