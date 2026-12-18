import { create } from "zustand";
import type { ConnState } from "../../lib/ws/client";
import type { ErrorCode, Event } from "../../lib/ws/protocol";

export type EngineStatus = "starting" | "ready" | "restarting";

export type EngineView = {
  conn: ConnState;
  engine: EngineStatus;
  audio: { running: boolean; device: string | null; db: number };
  record: { recording: boolean; seconds: number; lastSaved: string | null };
  error: { code: ErrorCode; details?: { device?: string; seconds?: number } } | null;
};

export const SILENCE_CLEAR_DB = -50;
const FLOOR_DB = -120;

export const initialView: EngineView = {
  conn: "connecting",
  engine: "starting",
  audio: { running: false, device: null, db: FLOOR_DB },
  record: { recording: false, seconds: 0, lastSaved: null },
  error: null,
};

export function reduce(s: EngineView, e: Event): EngineView {
  switch (e.type) {
    case "engine.ready":
      return { ...s, engine: "ready" };
    case "audio.state":
      return {
        ...s,
        audio: { running: e.running, device: e.device, db: e.running ? s.audio.db : FLOOR_DB },
        error: e.running && s.error?.code === "AUDIO_NO_DEVICE" ? null : s.error,
      };
    case "audio.level":
      return {
        ...s,
        audio: { ...s.audio, db: e.db },
        error: s.error?.code === "AUDIO_SILENCE" && e.db > SILENCE_CLEAR_DB ? null : s.error,
      };
    case "record.state":
      return {
        ...s,
        record: { ...s.record, recording: e.recording, seconds: e.seconds },
        error: e.recording && s.error?.code === "RECORD_FAILED" ? null : s.error,
      };
    case "record.saved":
      return { ...s, record: { recording: false, seconds: 0, lastSaved: e.path } };
    case "error":
      return { ...s, error: e.details ? { code: e.code, details: e.details } : { code: e.code } };
    case "pong":
      return s;
  }
}

type Actions = {
  apply: (e: Event) => void;
  setConn: (c: ConnState) => void;
  setEngine: (s: EngineStatus) => void;
};

export const useEngine = create<EngineView & Actions>()((set) => ({
  ...initialView,
  apply: (e) => set((s) => reduce(s, e)),
  setConn: (conn) => set({ conn }),
  setEngine: (engine) => set({ engine }),
}));
