import { create } from "zustand";
import type { ConnState } from "../../lib/ws/client";
import type {
  AnswerHistoryItem,
  AnswerPart,
  AnswersStateEvent,
  Command,
  ErrorCode,
  Event,
  KeyProvider,
  ModelInfo,
  OverlaySize,
  Profile,
  SkipReason,
  SttLanguage,
  SttProvider,
  Source,
  SttStateEvent,
  TranscriptFinalEvent,
} from "../../lib/ws/protocol";
import {
  answeredBy,
  isActionError,
  rejected,
  withoutContent,
  type ActionError,
  type Ended,
  type EngineError,
  type Outcome,
  type Pending,
} from "./pending";

export type { ActionError, EngineError } from "./pending";
export type EngineStatus = "starting" | "ready" | "restarting";
/** One-line hint after an engine restart cut off what the user was doing. */
export type Notice = "recordingInterrupted" | "listeningInterrupted";

export type Utterance = Pick<TranscriptFinalEvent, "id" | "text" | "lang">;
export type SttView = { state: SttStateEvent["state"]; provider: SttProvider | null; retryIn?: number };
export type TranscriptView = { finals: Utterance[]; partial: string };
/** An answer card, or the card of a task on the screen (`kind`). `code` is the error, the code of
 * a solution is `code_text`. "slow": still no first words after a long wait. */
export type AnswerView = Omit<AnswerHistoryItem, "state"> & { state: AnswerHistoryItem["state"] | "slow" };
/** Why the phrase `utteranceId` got no answer. */
export type SkippedView = { utteranceId: number; reason: SkipReason; addressee: string | null };

const SOURCES: Source[] = ["them", "me"];
const KEEP_FINALS = 2;
const KEEP_ANSWERS = 20; // as many as the engine keeps

type KnownVerdict = { ok: boolean; at: number };

export type EngineView = {
  conn: ConnState;
  engine: EngineStatus;
  audio: { running: boolean; device: string | null; db: number };
  record: { recording: boolean; seconds: number; lastSaved: string | null };
  /** The last problem outside speech recognition (audio, recording, protocol). */
  error: EngineError | null;
  /** Why the last command about profiles, settings, keys or models failed; for the main window. */
  actionError: ActionError | null;
  /** Commands of this window on their way, the oldest first; see `request`. */
  pending: Pending[];
  notice: Notice | null;
  /** Both sources are always present; the overlay renders only `them`. */
  stt: Record<Source, SttView>;
  /** The speech-recognition problem of each source, kept apart from `error` so that
   * a later audio error cannot hide why recognition stopped. */
  sttError: Record<Source, EngineError | null>;
  transcript: Record<Source, TranscriptView>;
  /** The newest first. Untouched cards keep their identity from one event to the next. */
  answers: AnswerView[];
  skipped: SkippedView | null;
  answersState: Pick<AnswersStateEvent, "state" | "code">;
  profiles: { items: Profile[]; activeId: string | null };
  models: ModelInfo[];
  keys: Record<KeyProvider, boolean>;
  /** What the providers last said about the saved keys; none: not checked yet. */
  keyVerdicts: Partial<Record<KeyProvider, KnownVerdict>>;
  settings: { sttProvider: SttProvider; sttLanguages: SttLanguage[] };
  /** Model ids from the settings; null until the engine has told them. They may be missing
   * from `models`, which is not saved by the engine. */
  chosenModels: { answer: string; detector: string; screen: string } | null;
  /** The size of the overlay chosen by the user; null until the engine has told it. */
  overlaySize: OverlaySize | null;
  /** True once the engine has sent the first `keys.state` / `settings.state` of this connection. */
  received: { keys: boolean; settings: boolean };
  /** Result of the last «check the key» request; dropped when a new check starts or the key changes. */
  keyCheck: { provider: KeyProvider; ok: boolean; code?: ErrorCode } | null;
};

export const SILENCE_CLEAR_DB = -50;
const FLOOR_DB = -120;

export const initialView: EngineView = {
  conn: "connecting",
  engine: "starting",
  audio: { running: false, device: null, db: FLOOR_DB },
  record: { recording: false, seconds: 0, lastSaved: null },
  error: null,
  actionError: null,
  pending: [],
  notice: null,
  stt: { them: { state: "off", provider: null }, me: { state: "off", provider: null } },
  sttError: { them: null, me: null },
  transcript: { them: { finals: [], partial: "" }, me: { finals: [], partial: "" } },
  answers: [],
  skipped: null,
  answersState: { state: "off", code: null },
  profiles: { items: [], activeId: null },
  models: [],
  keys: { soniox: false, gladia: false, anthropic: false },
  keyVerdicts: {},
  settings: { sttProvider: "gladia", sttLanguages: ["ru", "uk", "en"] },
  chosenModels: null,
  overlaySize: null,
  received: { keys: false, settings: false },
  keyCheck: null,
};

function clearIf(error: EngineView["error"], code: ErrorCode): EngineView["error"] {
  return error?.code === code ? null : error;
}

/** The date alone does not tell: it is in whole seconds. */
function sameVerdict(a?: KnownVerdict, b?: KnownVerdict): boolean {
  return a?.ok === b?.ok && a?.at === b?.at;
}

const NO_STT_ERRORS: EngineView["sttError"] = { them: null, me: null };

/** «Слушать» is on. The state of the answers tells that: it is "off" exactly when the engine
 * does not listen. A speech stream that is still closing counts too. Capture does not: it
 * runs for a recording alone as well. */
export function isListening(s: Pick<EngineView, "answersState" | "stt">): boolean {
  return s.answersState.state !== "off" || SOURCES.some((source) => s.stt[source].state !== "off");
}

/** Sound is taken in or recognized, whether for listening or for a recording alone (a stream
 * runs even while capture has no device, and then sends silence). */
export function isHearing(s: Pick<EngineView, "audio" | "stt">): boolean {
  return s.audio.running || SOURCES.some((source) => s.stt[source].state !== "off");
}

function lastFinals(items: Utterance[]): Utterance[] {
  return items.slice(-KEEP_FINALS);
}

/** Where each part of a card is kept. */
const FIELD = {
  start: "start",
  result: "result",
  bullets: "bullets",
  code: "code_text",
  body: "body",
} as const satisfies Record<AnswerPart, keyof AnswerView>;

function hasText(a: AnswerView): boolean {
  return Object.values(FIELD).some((field) => a[field] !== "");
}

function isWriting(a: AnswerView): boolean {
  return a.state === "writing" || a.state === "slow";
}

/** Changes the card `id` while it is being written; a card that is gone or finished
 * leaves the view as it is. */
function updateWriting(s: EngineView, id: number, change: (a: AnswerView) => Partial<AnswerView>): EngineView {
  if (!s.answers.some((a) => a.id === id && isWriting(a))) return s;
  return { ...s, answers: s.answers.map((a) => (a.id === id ? { ...a, ...change(a) } : a)) };
}

function withoutEnded(pending: Pending[], ended: Ended[]): Pending[] {
  return ended.length === 0 ? pending : pending.filter((p) => !ended.some((x) => x.id === p.id));
}

/** The commands that will get no answer any more. */
function unanswered(s: EngineView, lost: Pending[], why: ActionError): EngineView {
  if (lost.length === 0) return s;
  const shown = lost.some((p) => p.cmd.type !== "profiles.add_file");
  return {
    ...s,
    pending: s.pending.filter((p) => !lost.includes(p)),
    actionError: shown ? why : s.actionError,
  };
}

export function reduce(s: EngineView, e: Event): EngineView {
  const pending = withoutEnded(s.pending, answeredBy(s.pending, e, s.profiles.items));
  return apply(pending === s.pending ? s : { ...s, pending }, e, s.pending);
}

/** `asked`: the commands that were on their way when the event came. */
function apply(s: EngineView, e: Event, asked: Pending[]): EngineView {
  switch (e.type) {
    case "engine.ready":
      // a (possibly new) engine: its own audio.state / record.state snapshots follow,
      // and they clear the notice again if the same engine is still running
      return {
        ...s,
        engine: "ready",
        record: { recording: false, seconds: 0, lastSaved: s.record.lastSaved },
        error: clearIf(s.error, "AUDIO_SILENCE"),
        transcript: {
          them: { ...s.transcript.them, partial: "" },
          me: { ...s.transcript.me, partial: "" },
        },
        notice: s.record.recording ? "recordingInterrupted" : s.audio.running ? "listeningInterrupted" : s.notice,
      };
    case "audio.state":
      return {
        ...s,
        audio: { running: e.running, device: e.device, db: e.running ? s.audio.db : FLOOR_DB },
        error: e.running ? clearIf(s.error, "AUDIO_NO_DEVICE") : clearIf(s.error, "AUDIO_SILENCE"),
        sttError: e.running ? s.sttError : NO_STT_ERRORS,
        notice: e.running ? null : s.notice,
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
        record: {
          recording: e.recording,
          seconds: e.seconds,
          lastSaved: e.recording ? null : s.record.lastSaved,
        },
        error: e.recording && s.error?.code === "RECORD_FAILED" ? null : s.error,
        notice: e.recording ? null : s.notice,
      };
    case "record.saved":
      return { ...s, record: { recording: false, seconds: 0, lastSaved: e.path } };
    case "error": {
      const error: EngineError = e.details ? { code: e.code, details: e.details } : { code: e.code };
      // errors carry no source yet: every STT error is about the only stream, `them` (stage 3b adds `me`)
      if (e.code.startsWith("STT_")) return { ...s, sttError: { ...s.sttError, them: error } };
      if (isActionError(e.code, asked)) {
        // a file shows its own error; one that was not understood may be a file or not
        const ofFile =
          e.details?.file !== undefined ||
          (e.code === "BAD_MESSAGE" && rejected(asked).every((p) => p.cmd.type === "profiles.add_file"));
        return ofFile ? s : { ...s, actionError: error };
      }
      return { ...s, error };
    }
    case "pong":
      return s;
    case "keys.checked": {
      const keyCheck: NonNullable<EngineView["keyCheck"]> = { provider: e.provider, ok: e.ok };
      if (e.code !== undefined) keyCheck.code = e.code;
      return { ...s, keyCheck };
    }
    case "transcript.partial":
      return { ...s, transcript: { ...s.transcript, [e.source]: { ...s.transcript[e.source], partial: e.text } } };
    case "transcript.final": {
      const prev = s.transcript[e.source].finals.filter((u) => u.id !== e.id);
      const finals = lastFinals([...prev, { id: e.id, text: e.text, lang: e.lang }]);
      const view = { ...s, transcript: { ...s.transcript, [e.source]: { finals, partial: "" } } };
      if (e.source !== "them") return view; // what is answered or skipped is always theirs
      return {
        ...view,
        skipped: s.skipped?.utteranceId === e.id ? s.skipped : null,
        error: clearIf(s.error, "NOTHING_TO_ANSWER"),
      };
    }
    case "transcript.history": {
      const transcript = { ...s.transcript };
      for (const source of SOURCES) {
        const items = e.items
          .filter((u) => u.source === source)
          .map((u): Utterance => ({ id: u.id, text: u.text, lang: u.lang }));
        transcript[source] = { ...s.transcript[source], finals: lastFinals(items) };
      }
      const last = transcript.them.finals.at(-1);
      return { ...s, transcript, skipped: last && s.skipped?.utteranceId === last.id ? s.skipped : null };
    }
    case "stt.state": {
      const view: SttView = { state: e.state, provider: e.provider };
      if (e.state === "reconnecting" && e.retry_in_s !== undefined) view.retryIn = e.retry_in_s;
      const recovered = e.state === "connecting" || e.state === "live";
      return {
        ...s,
        stt: { ...s.stt, [e.source]: view },
        sttError: recovered ? { ...s.sttError, [e.source]: null } : s.sttError,
      };
    }
    case "keys.state": {
      const keys = { soniox: e.soniox, gladia: e.gladia, anthropic: e.anthropic };
      const keyVerdicts: EngineView["keyVerdicts"] = {};
      for (const { provider, ok, at } of e.verdicts) keyVerdicts[provider] = { ok, at };
      // a result is out of date with another key, a failure also with a newer verdict
      const { provider, ok } = s.keyCheck ?? {};
      const outdated =
        provider !== undefined &&
        (provider === e.changed ||
          keys[provider] !== s.keys[provider] ||
          (!ok && !sameVerdict(keyVerdicts[provider], s.keyVerdicts[provider])));
      return {
        ...s,
        keys,
        keyVerdicts,
        received: { ...s.received, keys: true },
        keyCheck: outdated ? null : s.keyCheck,
        sttError: keys[s.settings.sttProvider]
          ? { them: clearIf(s.sttError.them, "STT_NO_KEY"), me: clearIf(s.sttError.me, "STT_NO_KEY") }
          : s.sttError,
      };
    }
    case "settings.state":
      return {
        ...s,
        settings: { sttProvider: e.stt_provider, sttLanguages: [...e.stt_languages] },
        chosenModels: { answer: e.answer_model, detector: e.detector_model, screen: e.screen_model },
        overlaySize: e.overlay_size,
        received: { ...s.received, settings: true },
      };
    case "session.started":
      return {
        ...s,
        transcript: initialView.transcript,
        answers: [],
        skipped: null,
        error: clearIf(s.error, "NOTHING_TO_ANSWER"),
      };
    case "answer.started": {
      if (s.answers.some((a) => a.id === e.id)) return s;
      const card: AnswerView = {
        id: e.id,
        kind: e.kind,
        question: e.question,
        lang: e.lang,
        start: "",
        result: "",
        code_text: "",
        bullets: "",
        body: "",
        check: null,
        fix_result: "",
        fix_why: "",
        sources: [],
        state: "writing",
        code: null,
      };
      return {
        ...s,
        answers: [card, ...s.answers.filter((a) => a.id !== e.replaces)].slice(0, KEEP_ANSWERS),
        skipped: e.kind === "screen" ? s.skipped : null, // the phrase still has no answer
        error: clearIf(s.error, "NOTHING_TO_ANSWER"),
      };
    }
    case "answer.delta": {
      const field = FIELD[e.part];
      return updateWriting(s, e.id, (a) => ({ [field]: a[field] + e.text, state: "writing" }));
    }
    case "answer.check": {
      const card = s.answers.find((a) => a.id === e.id);
      if (!card) return s;
      // a verdict is final: a repeated «checking» does not take it back, nor wake a finished card
      if (e.state === "checking" && (card.check !== null || !isWriting(card))) return s;
      const checked: AnswerView = { ...card, check: e.state, fix_result: e.result, fix_why: e.why };
      return { ...s, answers: s.answers.map((a) => (a === card ? checked : a)) };
    }
    case "answer.slow":
      if (s.answers.some((a) => a.id === e.id && hasText(a))) return s;
      return updateWriting(s, e.id, () => ({ state: "slow" }));
    case "answer.done":
      return updateWriting(s, e.id, () => ({ state: "done", sources: e.sources }));
    case "answer.failed":
      return updateWriting(s, e.id, () => ({ state: "failed", code: e.code }));
    case "answer.history":
      return { ...s, answers: e.items.slice(-KEEP_ANSWERS).reverse() };
    case "question.skipped":
      // while answers are blocked, the status line tells why there is none
      if (s.answersState.state === "blocked") return s;
      return { ...s, skipped: { utteranceId: e.utterance_id, reason: e.reason, addressee: e.addressee } };
    case "answers.state":
      return {
        ...s,
        answersState: { state: e.state, code: e.code },
        skipped: e.state === "blocked" ? null : s.skipped,
      };
    case "profiles.state":
      return { ...s, profiles: { items: e.items, activeId: e.active_id } };
    case "models.state":
      return { ...s, models: e.items };
  }
}

type Actions = {
  apply: (e: Event) => void;
  setConn: (c: ConnState) => void;
  setEngine: (s: EngineStatus) => void;
  clearNotice: () => void;
  clearKeyCheck: () => void;
  setActionError: (e: ActionError | null) => void;
  /** Use `request` instead: these two are its halves. */
  begin: (cmd: Command) => { id: number; outcome: Promise<Outcome> };
  giveUp: (id: number, why: "noConnection" | "noAnswer") => void;
};

let lastId = 0;
const waiting = new Map<number, (outcome: Outcome) => void>();

function tell(ended: Ended[]): void {
  for (const { id, outcome } of ended) {
    waiting.get(id)?.(outcome);
    waiting.delete(id);
  }
}

export const useEngine = create<EngineView & Actions>()((set, get) => {
  const giveUpAll = (lost: Pending[], why: ActionError) => {
    set((s) => unanswered(s, lost, why));
    tell(lost.map(({ id }) => ({ id, outcome: { ok: false, error: why } })));
  };
  return {
    ...initialView,
    apply: (e) => {
      const ended = answeredBy(get().pending, e, get().profiles.items);
      set((s) => reduce(s, e));
      tell(ended);
    },
    setConn: (conn) => {
      set({ conn });
      if (conn !== "open") giveUpAll(get().pending, "noConnection");
    },
    setEngine: (engine) => set({ engine }),
    clearNotice: () => set({ notice: null }),
    clearKeyCheck: () => set({ keyCheck: null }),
    setActionError: (actionError) => set({ actionError }),
    begin: (cmd) => {
      const id = ++lastId;
      const outcome = new Promise<Outcome>((resolve) => waiting.set(id, resolve));
      set((s) => ({
        pending: [...s.pending, { id, cmd: withoutContent(cmd) }],
        // files follow each other by themselves: the user has not acted
        actionError: cmd.type === "profiles.add_file" ? s.actionError : null,
      }));
      return { id, outcome };
    },
    giveUp: (id, why) => {
      const lost = get().pending.filter((p) => p.id === id);
      giveUpAll(lost, why);
    },
  };
});
