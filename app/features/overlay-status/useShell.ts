import { useEffect } from "react";
import { onHotkey, setOverlaySize, type HotkeyAction } from "../../lib/tauri/engine";
import type { Command } from "../../lib/ws/protocol";
import { isListening, useEngine } from "../engine/store";

/** The hotkeys that the shell passes to the overlay. They do the same as a click there
 * would: nothing without the engine, and nothing is kept for later. */
export function useHotkeys(act: (cmd: Command) => void): void {
  useEffect(() => {
    const onPress = (action: HotkeyAction) => {
      // the state right now, not the rendered one: a second press may come before a render
      const state = useEngine.getState();
      if (state.conn !== "open") return;
      if (action === "answer-last") act({ type: "answer.last" });
      else act({ type: isListening(state) ? "audio.stop" : "audio.start" });
    };
    let stopped = false;
    let unlisten: (() => void) | null = null;
    onHotkey(onPress).then(
      (off) => {
        if (stopped) off();
        else unlisten = off;
      },
      (e: unknown) => console.warn("no hotkeys in the overlay:", e),
    );
    return () => {
      stopped = true;
      unlisten?.();
    };
  }, [act]);
}

/** Gives the window the size from the settings: when the engine first tells it (the shell
 * may have restored an older one) and whenever it changes. */
export function useOverlaySize(): void {
  const size = useEngine((s) => s.overlaySize);
  useEffect(() => {
    if (size === null) return;
    setOverlaySize(size).catch((e: unknown) => console.warn("could not resize the overlay:", e));
  }, [size]);
}
