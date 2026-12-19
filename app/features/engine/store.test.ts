import { describe, expect, test } from "vitest";
import type { Event } from "../../lib/ws/protocol";
import { initialView, isListening, reduce, type EngineView } from "./store";

describe("reduce", () => {
  test("audio.state sets device and running", () => {
    const s = reduce(initialView, { type: "audio.state", running: true, device: "Наушники" });
    expect(s.audio).toMatchObject({ running: true, device: "Наушники" });
  });

  test("stage 3 events leave the view unchanged until the UI tasks use them", () => {
    const events: Event[] = [
      { type: "session.started" },
      { type: "answer.slow", id: 1 },
      { type: "answer.failed", id: 1, code: "LLM_FAILED" },
      { type: "answers.state", state: "blocked", code: "LLM_NO_KEY" },
      { type: "profiles.state", items: [], active_id: null },
      { type: "models.state", items: [] },
    ];
    for (const e of events) expect(reduce(initialView, e)).toBe(initialView);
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

describe("reduce: transcript and stt", () => {
  const fin = (id: number, text: string, source: "them" | "me" = "them") =>
    ({ type: "transcript.final", source, id, text, lang: "ru", start_ms: 0, end_ms: 1 }) as const;

  test("initial view has both sources", () => {
    expect(Object.keys(initialView.stt).sort()).toEqual(["me", "them"]);
    expect(Object.keys(initialView.transcript).sort()).toEqual(["me", "them"]);
    expect(initialView.stt.me).toEqual({ state: "off", provider: null });
  });

  test("final stores the utterance and clears that source's partial", () => {
    let s = reduce(initialView, { type: "transcript.partial", source: "them", text: "при", lang: "ru" });
    s = reduce(s, { type: "transcript.partial", source: "me", text: "my", lang: "en" });
    s = reduce(s, fin(1, "привет"));
    expect(s.transcript.them).toEqual({ finals: [{ id: 1, text: "привет", lang: "ru" }], partial: "" });
    expect(s.transcript.me.partial).toBe("my");
  });

  test("keeps only the last 2 finals; a repeated id does not duplicate", () => {
    let s = reduce(initialView, fin(1, "a"));
    s = reduce(s, fin(2, "b"));
    s = reduce(s, fin(2, "b"));
    s = reduce(s, fin(3, "c"));
    expect(s.transcript.them.finals.map((u) => u.text)).toEqual(["b", "c"]);
  });

  test("a me utterance does not land in them", () => {
    const s = reduce(initialView, fin(1, "mine", "me"));
    expect(s.transcript.them.finals).toEqual([]);
    expect(s.transcript.me.finals).toHaveLength(1);
  });

  test("history fills the last 2 per source", () => {
    const s = reduce(initialView, {
      type: "transcript.history",
      items: [fin(1, "a"), fin(2, "b"), fin(3, "c"), fin(4, "m", "me")],
    });
    expect(s.transcript.them.finals.map((u) => u.id)).toEqual([2, 3]);
    expect(s.transcript.me.finals.map((u) => u.id)).toEqual([4]);
  });

  test("engine.ready clears partials but keeps finals", () => {
    let s = reduce(initialView, fin(1, "a"));
    s = reduce(s, { type: "transcript.partial", source: "them", text: "tail", lang: null });
    s = reduce(s, { type: "engine.ready", version: "0" });
    expect(s.transcript.them).toEqual({ finals: [{ id: 1, text: "a", lang: "ru" }], partial: "" });
  });

  test("stt.state stores state, provider and retry_in_s", () => {
    let s = reduce(initialView, { type: "stt.state", source: "them", state: "reconnecting", provider: "soniox", retry_in_s: 5 });
    expect(s.stt.them).toEqual({ state: "reconnecting", provider: "soniox", retryIn: 5 });
    s = reduce(s, { type: "stt.state", source: "them", state: "live", provider: "soniox" });
    expect(s.stt.them).toEqual({ state: "live", provider: "soniox" });
    expect(s.stt.me.state).toBe("off");
  });

  type SttCode = "STT_NO_KEY" | "STT_NETWORK" | "STT_BAD_KEY" | "STT_NO_BALANCE";
  const sttErr = (code: SttCode): EngineView => ({
    ...initialView,
    sttError: { them: { code }, me: null },
  });
  const error = (code: string) =>
    ({ type: "error", code, details: { provider: "soniox" }, debug: "d" }) as Parameters<typeof reduce>[1];

  test("STT errors go to the them stream's slot, not the shared one", () => {
    const s = reduce(initialView, error("STT_BAD_KEY"));
    expect(s.sttError.them).toEqual({ code: "STT_BAD_KEY", details: { provider: "soniox" } });
    expect(s.sttError.me).toBeNull();
    expect(s.error).toBeNull();
    const silence = reduce(s, error("AUDIO_SILENCE"));
    expect(silence.error?.code).toBe("AUDIO_SILENCE");
    expect(silence.sttError.them?.code).toBe("STT_BAD_KEY");
  });

  test("a key that could not be saved is not an STT error and goes away when a key is saved", () => {
    const s = reduce(initialView, error("KEY_SAVE_FAILED"));
    expect(s.error?.code).toBe("KEY_SAVE_FAILED");
    expect(s.sttError.them).toBeNull();
    const saved = { type: "keys.state", soniox: true, gladia: false, anthropic: false } as const;
    expect(reduce(s, saved).error).toBeNull();
    expect(reduce(reduce(s, error("AUDIO_SILENCE")), saved).error?.code).toBe("AUDIO_SILENCE");
  });

  test.each(["STT_NO_KEY", "STT_BAD_KEY", "STT_NO_BALANCE"] as const)(
    "%s survives a silence error and the sound coming back",
    (code) => {
      let s = reduce(initialView, { type: "audio.state", running: true, device: "A" });
      s = reduce(s, error(code));
      s = reduce(s, { type: "stt.state", source: "them", state: code === "STT_NO_KEY" ? "off" : "stopped", provider: null });
      s = reduce(s, { type: "error", code: "AUDIO_SILENCE", details: { device: "A", seconds: 10 }, debug: "d" });
      s = reduce(s, { type: "audio.level", db: -20 });
      expect(s.error).toBeNull();
      expect(s.sttError.them?.code).toBe(code);
    },
  );

  test("STT errors clear on connecting and live of their source; others stay", () => {
    for (const state of ["connecting", "live"] as const) {
      expect(
        reduce(sttErr("STT_NETWORK"), { type: "stt.state", source: "them", state, provider: "soniox" }).sttError.them,
      ).toBeNull();
    }
    expect(
      reduce(sttErr("STT_NETWORK"), { type: "stt.state", source: "me", state: "live", provider: "soniox" }).sttError
        .them,
    ).toEqual({ code: "STT_NETWORK" });
    expect(
      reduce(sttErr("STT_NETWORK"), { type: "stt.state", source: "them", state: "off", provider: null }).sttError.them,
    ).toEqual({ code: "STT_NETWORK" });
    expect(
      reduce(sttErr("STT_BAD_KEY"), { type: "stt.state", source: "them", state: "stopped", provider: "soniox" })
        .sttError.them,
    ).toEqual({ code: "STT_BAD_KEY" });
    const silence: EngineView = { ...initialView, error: { code: "AUDIO_SILENCE" } };
    expect(
      reduce(silence, { type: "stt.state", source: "them", state: "live", provider: "soniox" }).error,
    ).toEqual({ code: "AUDIO_SILENCE" });
  });

  test("STT_NO_KEY clears on keys.state with a key for the current provider only", () => {
    const base = { ...sttErr("STT_NO_KEY"), settings: { sttProvider: "gladia" as const, sttLanguages: ["ru", "uk", "en"] as ("ru" | "uk" | "en")[] } };
    expect(reduce(base, { type: "keys.state", soniox: true, gladia: false, anthropic: false }).sttError.them).toEqual({
      code: "STT_NO_KEY",
    });
    expect(reduce(base, { type: "keys.state", soniox: false, gladia: true, anthropic: false }).sttError.them).toBeNull();
    expect(
      reduce(sttErr("STT_BAD_KEY"), { type: "keys.state", soniox: true, gladia: true, anthropic: false }).sttError.them,
    ).toEqual({ code: "STT_BAD_KEY" });
  });

  test("listening stops: STT errors clear; running keeps them", () => {
    expect(reduce(sttErr("STT_BAD_KEY"), { type: "audio.state", running: false, device: null }).sttError.them).toBeNull();
    expect(reduce(sttErr("STT_NO_KEY"), { type: "audio.state", running: false, device: null }).sttError.them).toBeNull();
    expect(reduce(sttErr("STT_NETWORK"), { type: "audio.state", running: true, device: "A" }).sttError.them).toEqual({
      code: "STT_NETWORK",
    });
  });

  test("isListening: capture runs or any stream is not off", () => {
    expect(isListening(initialView)).toBe(false);
    expect(isListening({ ...initialView, audio: { running: true, device: "A", db: -30 } })).toBe(true);
    for (const state of ["connecting", "live", "reconnecting", "stopped"] as const) {
      expect(isListening({ ...initialView, stt: { ...initialView.stt, them: { state, provider: "soniox" } } })).toBe(
        true,
      );
    }
  });

  test("keys.state and settings.state are stored", () => {
    let s = reduce(initialView, { type: "keys.state", soniox: true, gladia: false, anthropic: false });
    s = reduce(s, { type: "settings.state", stt_provider: "gladia", stt_languages: ["ru", "uk", "en"], answer_model: "claude-sonnet-5-5", detector_model: "claude-haiku-5-5", overlay_size: "medium" });
    expect(s.keys).toEqual({ soniox: true, gladia: false, anthropic: false });
    expect(s.settings.sttProvider).toBe("gladia");
    expect(s.settings.sttLanguages).toEqual(["ru", "uk", "en"]);
    s = reduce(s, { type: "settings.state", stt_provider: "gladia", stt_languages: ["uk"], answer_model: "claude-sonnet-5-5", detector_model: "claude-haiku-5-5", overlay_size: "medium" });
    expect(s.settings.sttLanguages).toEqual(["uk"]);
  });

  test("received flags turn on with the first keys.state / settings.state", () => {
    expect(initialView.received).toEqual({ keys: false, settings: false });
    let s = reduce(initialView, { type: "keys.state", soniox: false, gladia: false, anthropic: false });
    expect(s.received).toEqual({ keys: true, settings: false });
    s = reduce(s, { type: "settings.state", stt_provider: "soniox", stt_languages: ["ru", "uk", "en"], answer_model: "claude-sonnet-5-5", detector_model: "claude-haiku-5-5", overlay_size: "medium" });
    expect(s.received).toEqual({ keys: true, settings: true });
  });

  test("keys.checked is stored as keyCheck", () => {
    expect(initialView.keyCheck).toBeNull();
    let s = reduce(initialView, { type: "keys.checked", provider: "soniox", ok: true });
    expect(s.keyCheck).toEqual({ provider: "soniox", ok: true });
    s = reduce(s, { type: "keys.checked", provider: "gladia", ok: false, code: "STT_BAD_KEY" });
    expect(s.keyCheck).toEqual({ provider: "gladia", ok: false, code: "STT_BAD_KEY" });
  });

  test("keys.state clears keyCheck only when the key of that provider changed", () => {
    let s = reduce(initialView, { type: "keys.state", soniox: true, gladia: false, anthropic: false });
    s = reduce(s, { type: "keys.checked", provider: "soniox", ok: true });
    expect(reduce(s, { type: "keys.state", soniox: true, gladia: true, anthropic: false }).keyCheck).toEqual({
      provider: "soniox",
      ok: true,
    });
    expect(reduce(s, { type: "keys.state", soniox: false, gladia: false, anthropic: false }).keyCheck).toBeNull();
  });

  test("clearKeyCheck action drops the result", async () => {
    const { useEngine } = await import("./store");
    useEngine.getState().apply({ type: "keys.checked", provider: "soniox", ok: true });
    useEngine.getState().clearKeyCheck();
    expect(useEngine.getState().keyCheck).toBeNull();
  });
});
