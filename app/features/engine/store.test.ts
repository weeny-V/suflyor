import { describe, expect, test } from "vitest";
import { initialView, reduce, type EngineView } from "./store";

describe("reduce", () => {
  test("audio.state sets device and running", () => {
    const s = reduce(initialView, { type: "audio.state", running: true, device: "Наушники" });
    expect(s.audio).toMatchObject({ running: true, device: "Наушники" });
  });

  test("audio.level stores db", () => {
    expect(reduce(initialView, { type: "audio.level", db: -33 }).audio.db).toBe(-33);
  });

  test("error then loud level clears AUDIO_SILENCE", () => {
    let s = reduce(initialView, {
      type: "error",
      code: "AUDIO_SILENCE",
      details: { device: "Наушники", seconds: 10 },
      debug: "d",
    });
    expect(s.error).toEqual({ code: "AUDIO_SILENCE", details: { device: "Наушники", seconds: 10 } });
    s = reduce(s, { type: "audio.level", db: -60 });
    expect(s.error?.code).toBe("AUDIO_SILENCE");
    s = reduce(s, { type: "audio.level", db: -40 });
    expect(s.error).toBeNull();
  });

  test("audio.state running=true clears AUDIO_NO_DEVICE only", () => {
    const err: EngineView = { ...initialView, error: { code: "AUDIO_NO_DEVICE" } };
    expect(reduce(err, { type: "audio.state", running: true, device: "A" }).error).toBeNull();
    const other: EngineView = { ...initialView, error: { code: "RECORD_FAILED" } };
    expect(reduce(other, { type: "audio.state", running: true, device: "A" }).error).toEqual({
      code: "RECORD_FAILED",
    });
  });

  test("record.state updates recording and seconds", () => {
    const s = reduce(initialView, { type: "record.state", recording: true, seconds: 3 });
    expect(s.record).toMatchObject({ recording: true, seconds: 3 });
  });

  test("record.saved stores lastSaved and stops recording", () => {
    const rec = reduce(initialView, { type: "record.state", recording: true, seconds: 5 });
    const s = reduce(rec, { type: "record.saved", path: "C:\\r\\a.wav", seconds: 5 });
    expect(s.record).toEqual({ recording: false, seconds: 0, lastSaved: "C:\\r\\a.wav" });
  });

  test("engine.ready marks engine ready", () => {
    expect(initialView.engine).toBe("starting");
    expect(reduce(initialView, { type: "engine.ready", version: "0" }).engine).toBe("ready");
  });

  test("engine.ready resets the recording but keeps lastSaved", () => {
    const s: EngineView = {
      ...initialView,
      engine: "restarting",
      record: { recording: true, seconds: 42, lastSaved: "C:\\r\\a.wav" },
    };
    expect(reduce(s, { type: "engine.ready", version: "0" }).record).toEqual({
      recording: false,
      seconds: 0,
      lastSaved: "C:\\r\\a.wav",
    });
  });

  test("engine.ready clears a stale AUDIO_SILENCE only", () => {
    const silence: EngineView = { ...initialView, error: { code: "AUDIO_SILENCE" } };
    expect(reduce(silence, { type: "engine.ready", version: "0" }).error).toBeNull();
    const other: EngineView = { ...initialView, error: { code: "AUDIO_NO_DEVICE" } };
    expect(reduce(other, { type: "engine.ready", version: "0" }).error).toEqual({ code: "AUDIO_NO_DEVICE" });
  });

  test("audio.state running=false clears AUDIO_SILENCE", () => {
    const s: EngineView = {
      ...initialView,
      audio: { running: true, device: "A", db: -90 },
      error: { code: "AUDIO_SILENCE", details: { device: "A", seconds: 10 } },
    };
    expect(reduce(s, { type: "audio.state", running: false, device: null }).error).toBeNull();
  });

  test("a new recording clears the previous «Сохранено»", () => {
    const s: EngineView = { ...initialView, record: { recording: false, seconds: 0, lastSaved: "C:\\r\\a.wav" } };
    expect(reduce(s, { type: "record.state", recording: true, seconds: 0 }).record.lastSaved).toBeNull();
    expect(reduce(s, { type: "record.state", recording: false, seconds: 0 }).record.lastSaved).toBe("C:\\r\\a.wav");
  });

  describe("notice after an engine restart", () => {
    const ready = { type: "engine.ready", version: "0" } as const;

    test("recording interrupted", () => {
      const s: EngineView = {
        ...initialView,
        engine: "ready",
        audio: { running: true, device: "A", db: -30 },
        record: { recording: true, seconds: 9, lastSaved: null },
      };
      let r = reduce(s, ready);
      expect(r.notice).toBe("recordingInterrupted");
      r = reduce(r, { type: "audio.state", running: false, device: null });
      r = reduce(r, { type: "record.state", recording: false, seconds: 0 });
      expect(r.notice).toBe("recordingInterrupted"); // the new engine's snapshots keep it
    });

    test("listening interrupted", () => {
      const s: EngineView = { ...initialView, engine: "ready", audio: { running: true, device: "A", db: -30 } };
      expect(reduce(s, ready).notice).toBe("listeningInterrupted");
    });

    test("nothing was running: no notice", () => {
      expect(reduce(initialView, ready).notice).toBeNull();
    });

    test("same engine still running (plain reconnect) clears it at once", () => {
      const s: EngineView = {
        ...initialView,
        engine: "ready",
        audio: { running: true, device: "A", db: -30 },
        record: { recording: true, seconds: 9, lastSaved: null },
      };
      let r = reduce(s, ready);
      r = reduce(r, { type: "audio.state", running: true, device: "A" });
      r = reduce(r, { type: "record.state", recording: true, seconds: 10 });
      expect(r.notice).toBeNull();
      expect(r.record).toMatchObject({ recording: true, seconds: 10 });
    });

    test("record.state recording=true clears a listening notice", () => {
      const s: EngineView = { ...initialView, notice: "listeningInterrupted" };
      expect(reduce(s, { type: "record.state", recording: true, seconds: 0 }).notice).toBeNull();
    });
  });

  test("pong leaves state untouched", () => {
    expect(reduce(initialView, { type: "pong" })).toBe(initialView);
  });
});
