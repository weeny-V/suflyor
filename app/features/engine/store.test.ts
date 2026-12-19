import { describe, expect, test } from "vitest";
import type { AnswerCheckState, AnswerPart, Event } from "../../lib/ws/protocol";
import { initialView, isHearing, isListening, reduce, type EngineView } from "./store";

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

  test("a key that could not be saved is shown in the main window, not as an STT error", () => {
    const s = reduce(initialView, error("KEY_SAVE_FAILED"));
    expect(s.actionError).toMatchObject({ code: "KEY_SAVE_FAILED" });
    expect(s.error).toBeNull();
    expect(s.sttError.them).toBeNull();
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
    expect(reduce(base, { type: "keys.state", soniox: true, gladia: false, anthropic: false, verdicts: [] }).sttError.them).toEqual({
      code: "STT_NO_KEY",
    });
    expect(reduce(base, { type: "keys.state", soniox: false, gladia: true, anthropic: false, verdicts: [] }).sttError.them).toBeNull();
    expect(
      reduce(sttErr("STT_BAD_KEY"), { type: "keys.state", soniox: true, gladia: true, anthropic: false, verdicts: [] }).sttError.them,
    ).toEqual({ code: "STT_BAD_KEY" });
  });

  test("listening stops: STT errors clear; running keeps them", () => {
    expect(reduce(sttErr("STT_BAD_KEY"), { type: "audio.state", running: false, device: null }).sttError.them).toBeNull();
    expect(reduce(sttErr("STT_NO_KEY"), { type: "audio.state", running: false, device: null }).sttError.them).toBeNull();
    expect(reduce(sttErr("STT_NETWORK"), { type: "audio.state", running: true, device: "A" }).sttError.them).toEqual({
      code: "STT_NETWORK",
    });
  });

  test("a crash after a recording alone does not claim that listening was cut off", () => {
    let s = reduce(initialView, { type: "record.state", recording: true, seconds: 0 });
    s = reduce(s, { type: "audio.state", running: true, device: "A" });
    expect(reduce(s, { type: "engine.ready", version: "0" }).notice).toBe("recordingInterrupted");
    s = reduce(s, { type: "record.state", recording: false, seconds: 3 });
    s = reduce(s, { type: "record.saved", path: "C:\\r\\call.wav", seconds: 3 });
    s = reduce(s, { type: "audio.state", running: false, device: null });
    expect(reduce(s, { type: "engine.ready", version: "0" }).notice).toBeNull();
    expect(s.record.lastSaved).toBe("C:\\r\\call.wav");
  });

  test("isListening: answers are on or any stream is not off; isHearing: capture counts as well", () => {
    expect(isListening(initialView)).toBe(false);
    expect(isHearing(initialView)).toBe(false);
    const capture = { ...initialView, audio: { running: true, device: "A", db: -30 } };
    expect(isListening(capture)).toBe(false); // a recording alone does that too
    expect(isHearing(capture)).toBe(true);
    for (const state of ["ready", "blocked"] as const) {
      expect(isListening({ ...initialView, answersState: { state, code: null } })).toBe(true);
    }
    for (const state of ["connecting", "live", "reconnecting", "stopped"] as const) {
      const view = { ...initialView, stt: { ...initialView.stt, them: { state, provider: "soniox" as const } } };
      expect(isListening(view)).toBe(true);
      expect(isHearing(view)).toBe(true);
    }
  });

  test("keys.state and settings.state are stored", () => {
    let s = reduce(initialView, { type: "keys.state", soniox: true, gladia: false, anthropic: false, verdicts: [] });
    s = reduce(s, { type: "settings.state", stt_provider: "gladia", stt_languages: ["ru", "uk", "en"], answer_model: "claude-sonnet-5-5", detector_model: "claude-haiku-5-5", screen_model: "claude-sonnet-5-5", overlay_size: "medium" });
    expect(s.keys).toEqual({ soniox: true, gladia: false, anthropic: false });
    expect(s.settings.sttProvider).toBe("gladia");
    expect(s.settings.sttLanguages).toEqual(["ru", "uk", "en"]);
    s = reduce(s, { type: "settings.state", stt_provider: "gladia", stt_languages: ["uk"], answer_model: "claude-sonnet-5-5", detector_model: "claude-haiku-5-5", screen_model: "claude-sonnet-5-5", overlay_size: "medium" });
    expect(s.settings.sttLanguages).toEqual(["uk"]);
  });

  test("received flags turn on with the first keys.state / settings.state", () => {
    expect(initialView.received).toEqual({ keys: false, settings: false });
    let s = reduce(initialView, { type: "keys.state", soniox: false, gladia: false, anthropic: false, verdicts: [] });
    expect(s.received).toEqual({ keys: true, settings: false });
    s = reduce(s, { type: "settings.state", stt_provider: "soniox", stt_languages: ["ru", "uk", "en"], answer_model: "claude-sonnet-5-5", detector_model: "claude-haiku-5-5", screen_model: "claude-sonnet-5-5", overlay_size: "medium" });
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
    let s = reduce(initialView, { type: "keys.state", soniox: true, gladia: false, anthropic: false, verdicts: [] });
    s = reduce(s, { type: "keys.checked", provider: "soniox", ok: true });
    expect(reduce(s, { type: "keys.state", soniox: true, gladia: true, anthropic: false, verdicts: [] }).keyCheck).toEqual({
      provider: "soniox",
      ok: true,
    });
    expect(reduce(s, { type: "keys.state", soniox: false, gladia: false, anthropic: false, verdicts: [] }).keyCheck).toBeNull();
  });

  test("keys.state for a replaced key drops the result of the old one", () => {
    const state = { type: "keys.state", soniox: true, gladia: false, anthropic: false, verdicts: [] } as const;
    let s = reduce(initialView, { ...state, verdicts: [] });
    s = reduce(s, { type: "keys.checked", provider: "soniox", ok: true });
    expect(reduce(s, { ...state, verdicts: [], changed: "gladia" }).keyCheck).not.toBeNull();
    expect(reduce(s, { ...state, verdicts: [], changed: "soniox" }).keyCheck).toBeNull();
  });

  test("keys.state tells what is known about each key, and what is not any more", () => {
    const state = { type: "keys.state", soniox: true, gladia: true, anthropic: false } as const;
    const verdicts = [
      { provider: "gladia" as const, ok: true, at: 5 },
      { provider: "soniox" as const, ok: false, at: 6 },
    ];
    const s = reduce(initialView, { ...state, verdicts });
    expect(s.keyVerdicts).toEqual({ gladia: { ok: true, at: 5 }, soniox: { ok: false, at: 6 } });
    expect(reduce(s, { ...state, verdicts: [] }).keyVerdicts).toEqual({});
  });

  test("a failed check is outdated once the provider has said something new", () => {
    const state = { type: "keys.state", soniox: true, gladia: false, anthropic: false } as const;
    const said = (ok: boolean, at: number) => ({ ...state, verdicts: [{ provider: "soniox" as const, ok, at }] });
    let s = reduce(initialView, said(false, 5));
    s = reduce(s, { type: "keys.checked", provider: "soniox", ok: false, code: "STT_BAD_KEY" });
    expect(reduce(s, said(false, 5)).keyCheck).not.toBeNull();
    expect(reduce(s, said(true, 9)).keyCheck).toBeNull();
    expect(reduce(s, said(true, 5)).keyCheck).toBeNull(); // within the same second
  });

  test("clearKeyCheck action drops the result", async () => {
    const { useEngine } = await import("./store");
    useEngine.getState().apply({ type: "keys.checked", provider: "soniox", ok: true });
    useEngine.getState().clearKeyCheck();
    expect(useEngine.getState().keyCheck).toBeNull();
  });
});

describe("reduce: answers", () => {
  const started = (id: number, over: Partial<Extract<Event, { type: "answer.started" }>> = {}): Event => ({
    type: "answer.started",
    kind: "speech",
    id,
    utterance_ids: [id],
    question: `Вопрос ${id}?`,
    lang: "ru",
    forced: false,
    replaces: null,
    ...over,
  });
  const task = (id: number, replaces: number | null = null): Event =>
    started(id, { kind: "screen", utterance_ids: [], question: "", lang: "other", replaces });
  const delta = (id: number, part: AnswerPart, text: string): Event => ({ type: "answer.delta", id, part, text });
  const item = (id: number, over: object = {}) => ({
    id,
    kind: "speech" as const,
    start: "",
    result: "",
    code_text: "",
    question: `Вопрос ${id}?`,
    lang: "ru" as const,
    bullets: "",
    body: "",
    check: null,
    fix_result: "",
    fix_why: "",
    sources: [],
    state: "writing" as const,
    code: null,
    ...over,
  });
  const final = (id: number, source: "them" | "me" = "them"): Event => ({
    type: "transcript.final",
    source,
    id,
    text: `t${id}`,
    lang: "ru",
    start_ms: 0,
    end_ms: 1,
  });
  const skip = (utterance_id: number): Event => ({
    type: "question.skipped",
    utterance_id,
    reason: "not_question",
    addressee: null,
  });
  const run = (events: Event[], from: EngineView = initialView) => events.reduce(reduce, from);
  const ids = (s: EngineView) => s.answers.map((a) => a.id);

  test("a started answer is an empty card being written, the newest first", () => {
    const s = run([started(1), started(2, { lang: "uk" })]);
    expect(ids(s)).toEqual([2, 1]);
    expect(s.answers[0]).toEqual({
      id: 2,
      kind: "speech",
      start: "",
      result: "",
      code_text: "",
      question: "Вопрос 2?",
      lang: "uk",
      bullets: "",
      body: "",
      check: null,
      fix_result: "",
      fix_why: "",
      sources: [],
      state: "writing",
      code: null,
    });
  });

  test("session.started clears finals, partial, answers and skip note", () => {
    const s = run([
      final(1),
      final(2, "me"),
      { type: "transcript.partial", source: "them", text: "хвост", lang: null },
      started(1),
      skip(1),
      { type: "error", code: "NOTHING_TO_ANSWER", debug: "d" },
      { type: "session.started" },
    ]);
    expect(s.transcript).toEqual(initialView.transcript);
    expect(s.answers).toEqual([]);
    expect(s.skipped).toBeNull();
    expect(s.error).toBeNull();
  });

  test("delta appends to the right part", () => {
    const s = run([started(1), delta(1, "bullets", "раз"), delta(1, "body", "Ну "), delta(1, "bullets", "\nдва"), delta(1, "body", "вот")]);
    expect(s.answers[0]).toMatchObject({ bullets: "раз\nдва", body: "Ну вот", state: "writing" });
  });

  test("a task on the screen: every part goes to its place, the error apart from the code", () => {
    const s = run([
      task(1),
      delta(1, "start", "Начну "),
      delta(1, "start", "с энергии."),
      delta(1, "result", "10 м/с"),
      delta(1, "bullets", "шаг"),
      delta(1, "code", "x = 1"),
      delta(1, "code", "\n  y"),
      delta(1, "body", "Значит, десять."),
    ]);
    const parts = {
      kind: "screen",
      start: "Начну с энергии.",
      result: "10 м/с",
      bullets: "шаг",
      code_text: "x = 1\n  y",
      body: "Значит, десять.",
    };
    expect(s.answers[0]).toMatchObject({ ...parts, state: "writing", code: null });
    const failed = reduce(s, { type: "answer.failed", id: 1, code: "LLM_NETWORK" });
    expect(failed.answers[0]).toMatchObject({ ...parts, state: "failed", code: "LLM_NETWORK" });
  });

  const check = (id: number, state: AnswerCheckState, result = "", why = ""): Event => ({
    type: "answer.check",
    id,
    state,
    result,
    why,
  });
  const done = (id: number): Event => ({ type: "answer.done", id, sources: [] });

  test("a quick answer is checked while its card is being written", () => {
    let s = run([task(1), delta(1, "result", "C"), check(1, "checking")]);
    expect(s.answers[0]).toMatchObject({ state: "writing", check: "checking" });
    s = run([check(1, "corrected", "B", "Бо так."), done(1)], s);
    expect(s.answers[0]).toMatchObject({
      state: "done",
      result: "C",
      check: "corrected",
      fix_result: "B",
      fix_why: "Бо так.",
    });
  });

  test("a check may come late, again or for a card that is gone", () => {
    const s = run([task(1), started(2), delta(1, "result", "C"), done(1), check(1, "confirmed")]);
    expect(s.answers.map((a) => a.check)).toEqual([null, "confirmed"]);
    expect(reduce(s, check(1, "checking"))).toBe(s);
    expect(reduce(s, check(1, "confirmed")).answers).toEqual(s.answers);
    expect(reduce(s, check(9, "confirmed"))).toBe(s);
    expect(reduce(s, check(1, "confirmed")).answers[0]).toBe(s.answers[0]);
    // nobody would ever take «checking» off a finished card
    const finished = run([task(3), done(3)]);
    expect(reduce(finished, check(3, "checking"))).toBe(finished);
  });

  test("a check goes on after a reconnect", () => {
    const saved = item(4, { kind: "screen", question: "", result: "C", check: "checking" });
    const s = run([{ type: "answer.history", items: [saved] }, check(4, "failed")]);
    expect(s.answers[0]).toMatchObject({ result: "C", check: "failed", state: "writing" });
  });

  test("a new task takes the place of the unfinished one, also when an answer is above it", () => {
    const s = run([task(1), started(2), task(3, 1), delta(1, "result", "поздний хвост")]);
    expect(ids(s)).toEqual([3, 2]);
    expect(s.answers[0].result).toBe("");
  });

  test("a task is no answer to the skipped phrase: its note stays", () => {
    const s = run([final(1), skip(1), task(1)]);
    expect(s.skipped?.utteranceId).toBe(1);
    expect(reduce(s, started(2)).skipped).toBeNull();
  });

  test("a task is restored from the history", () => {
    const saved = item(4, { kind: "screen", question: "", start: "Начну", code_text: "x", state: "writing" });
    const s = run([{ type: "answer.history", items: [saved] }, delta(4, "code", "y"), { type: "answer.slow", id: 4 }]);
    expect(s.answers[0]).toMatchObject({ kind: "screen", start: "Начну", code_text: "xy", state: "writing" });
  });

  test("a delta leaves the other cards and the list order as they were", () => {
    const before = run([started(1), started(2)]);
    const s = reduce(before, delta(2, "body", "x"));
    expect(ids(s)).toEqual([2, 1]);
    expect(s.answers[1]).toBe(before.answers[1]); // the same object: its card is not rendered again
  });

  test("delta for an unknown id is ignored", () => {
    const s = run([started(1)]);
    expect(reduce(s, delta(9, "body", "x"))).toBe(s);
    expect(reduce(s, { type: "answer.slow", id: 9 })).toBe(s);
    expect(reduce(s, { type: "answer.done", id: 9, sources: [] })).toBe(s);
    expect(reduce(s, { type: "answer.failed", id: 9, code: "LLM_FAILED" })).toBe(s);
  });

  test("replaces removes the old card in place", () => {
    const s = run([started(1), started(2), started(3, { replaces: 2 }), delta(2, "body", "поздний хвост")]);
    expect(ids(s)).toEqual([3, 1]);
    expect(s.answers[0].body).toBe("");
    // the replaced card may already be gone
    expect(ids(reduce(s, started(4, { replaces: 99 })))).toEqual([4, 3, 1]);
  });

  test("keeps the last 20 cards", () => {
    const s = run(Array.from({ length: 22 }, (_, i) => started(i + 1)));
    expect(ids(s)).toHaveLength(20);
    expect(ids(s)[0]).toBe(22);
    expect(ids(s)[19]).toBe(3);
  });

  test("slow only before the first words; the first words end it", () => {
    let s = run([started(1), { type: "answer.slow", id: 1 }]);
    expect(s.answers[0].state).toBe("slow");
    s = reduce(s, delta(1, "bullets", "a"));
    expect(s.answers[0].state).toBe("writing");
    expect(reduce(s, { type: "answer.slow", id: 1 })).toBe(s);
  });

  test("done stores the sources", () => {
    const sources = [{ kind: "file" as const, name: "cv.pdf" }];
    const s = run([started(1), delta(1, "body", "a"), { type: "answer.done", id: 1, sources }]);
    expect(s.answers[0]).toMatchObject({ state: "done", sources, code: null });
  });

  test("failed keeps the text", () => {
    const s = run([started(1), delta(1, "body", "Начало"), { type: "answer.failed", id: 1, code: "LLM_NETWORK" }]);
    expect(s.answers[0]).toMatchObject({ body: "Начало", state: "failed", code: "LLM_NETWORK" });
  });

  test("answer.history replaces the list", () => {
    const s = run([
      started(1),
      delta(1, "body", "старое"),
      started(7),
      {
        type: "answer.history",
        items: [
          item(1, { body: "старое и новое", state: "done", sources: [{ kind: "general", name: null }] }),
          item(2, { state: "failed", code: "LLM_REFUSED" }),
          item(3, { bullets: "a" }),
        ],
      },
      delta(3, "bullets", "b"),
    ]);
    expect(ids(s)).toEqual([3, 2, 1]);
    expect(s.answers.map((a) => a.state)).toEqual(["writing", "failed", "done"]);
    expect(s.answers[0].bullets).toBe("ab");
    expect(s.answers[1].code).toBe("LLM_REFUSED");
    expect(s.answers[2]).toMatchObject({ body: "старое и новое", sources: [{ kind: "general", name: null }] });
    expect(reduce(s, { type: "answer.history", items: [] }).answers).toEqual([]);
  });

  test("repeated events do not duplicate a card", () => {
    const done: Event = { type: "answer.done", id: 1, sources: [{ kind: "general", name: null }] };
    const s = run([started(1), delta(1, "body", "текст"), started(1), done, started(1), done]);
    expect(ids(s)).toEqual([1]);
    expect(s.answers[0]).toMatchObject({ body: "текст", state: "done" });
  });

  test("a finished card takes no more text", () => {
    const s = run([started(1), delta(1, "body", "a"), { type: "answer.done", id: 1, sources: [] }]);
    expect(reduce(s, delta(1, "body", "b"))).toBe(s);
  });

  test("skip note disappears on the next final", () => {
    const s = run([final(1), skip(1)]);
    expect(s.skipped).toEqual({ utteranceId: 1, reason: "not_question", addressee: null });
    expect(reduce(s, final(1)).skipped).not.toBeNull(); // the same phrase again
    expect(reduce(s, final(2, "me")).skipped).not.toBeNull(); // not the other side
    expect(reduce(s, final(2)).skipped).toBeNull();
  });

  test("an answer to the skipped phrase takes the note away", () => {
    expect(run([final(1), skip(1), started(1, { forced: true })]).skipped).toBeNull();
  });

  test("no skip note while answers are blocked", () => {
    const blocked: Event = { type: "answers.state", state: "blocked", code: "LLM_NO_KEY" };
    expect(run([final(1), skip(1), blocked]).skipped).toBeNull();
    expect(run([blocked, final(1), skip(1)]).skipped).toBeNull();
  });

  test("a snapshot keeps the note only of the last phrase", () => {
    const s = run([final(1), skip(1)]);
    const history = (...n: number[]): Event => ({
      type: "transcript.history",
      items: n.map((id) => final(id) as Extract<Event, { type: "transcript.final" }>),
    });
    expect(reduce(s, history(1)).skipped).not.toBeNull();
    expect(reduce(s, history(1, 2)).skipped).toBeNull();
    expect(reduce(s, history()).skipped).toBeNull();
  });

  test("«nothing to answer» goes away with the next phrase or answer", () => {
    const s = run([{ type: "error", code: "NOTHING_TO_ANSWER", debug: "d" }]);
    expect(s.error?.code).toBe("NOTHING_TO_ANSWER");
    expect(reduce(s, final(1)).error).toBeNull();
    expect(reduce(s, started(1)).error).toBeNull();
    const other = run([{ type: "error", code: "RECORD_FAILED", debug: "d" }, final(1), started(1)]);
    expect(other.error?.code).toBe("RECORD_FAILED");
  });

  test("answers.state, profiles.state and models.state are stored", () => {
    const profile = { id: "p", name: "A", note: "", mode: "all" as const, names: [], answer_model: null, files: [], tokens: 0 };
    const model = { id: "m", name: "M", line: "sonnet", can_detect: true };
    const s = run([
      { type: "answers.state", state: "blocked", code: "LLM_NO_BALANCE" },
      { type: "profiles.state", items: [profile], active_id: "p" },
      { type: "models.state", items: [model] },
    ]);
    expect(s.answersState).toEqual({ state: "blocked", code: "LLM_NO_BALANCE" });
    expect(s.profiles).toEqual({ items: [profile], activeId: "p" });
    expect(s.models).toEqual([model]);
  });

  test("the models and the overlay size are unknown until settings.state", () => {
    expect(initialView.overlaySize).toBeNull();
    expect(initialView.chosenModels).toBeNull();
    const s = run([
      {
        type: "settings.state",
        stt_provider: "gladia",
        stt_languages: ["ru"],
        answer_model: "a",
        detector_model: "d",
        screen_model: "s",
        overlay_size: "large",
      },
    ]);
    expect(s.overlaySize).toBe("large");
    expect(s.chosenModels).toEqual({ answer: "a", detector: "d", screen: "s" });
  });
});
