/* GENERATED from protocol/messages.schema.json by scripts/gen-protocol.mjs. Do not edit. */

export type Command =
  | AudioStartCommand
  | AudioStopCommand
  | RecordStartCommand
  | RecordStopCommand
  | PingCommand
  | KeysSetCommand
  | KeysCheckCommand
  | SettingsSetCommand
  | AnswerLastCommand
  | ScreenSolveCommand
  | ProfilesSaveCommand
  | ProfilesDuplicateCommand
  | ProfilesDeleteCommand
  | ProfilesSelectCommand
  | ProfilesAddFileCommand
  | ProfilesRemoveFileCommand
  | ModelsRefreshCommand;
export type KeyProvider = "soniox" | "gladia" | "anthropic";
export type SttProvider = "soniox" | "gladia";
export type SttLanguage = "ru" | "uk" | "en";
export type OverlaySize = "small" | "medium" | "large";
export type ProfileMode = "all" | "only_me";
export type Event =
  | EngineReadyEvent
  | AudioStateEvent
  | AudioLevelEvent
  | RecordStateEvent
  | RecordSavedEvent
  | ErrorEvent
  | PongEvent
  | TranscriptPartialEvent
  | TranscriptFinalEvent
  | TranscriptHistoryEvent
  | SttStateEvent
  | KeysStateEvent
  | KeysCheckedEvent
  | SettingsStateEvent
  | SessionStartedEvent
  | AnswerStartedEvent
  | AnswerDeltaEvent
  | AnswerCheckEvent
  | AnswerSlowEvent
  | AnswerDoneEvent
  | AnswerFailedEvent
  | AnswerHistoryEvent
  | QuestionSkippedEvent
  | AnswersStateEvent
  | ProfilesStateEvent
  | ModelsStateEvent;
export type ErrorCode =
  | "AUDIO_NO_DEVICE"
  | "AUDIO_SILENCE"
  | "BAD_MESSAGE"
  | "RECORD_FAILED"
  | "STT_NO_KEY"
  | "STT_BAD_KEY"
  | "STT_NO_BALANCE"
  | "STT_RATE_LIMIT"
  | "STT_NETWORK"
  | "STT_FAILED"
  | "LLM_NO_KEY"
  | "LLM_BAD_KEY"
  | "LLM_NO_BALANCE"
  | "LLM_RATE_LIMIT"
  | "LLM_NETWORK"
  | "LLM_OVERLOADED"
  | "LLM_REFUSED"
  | "LLM_BAD_MODEL"
  | "LLM_REJECTED"
  | "LLM_FAILED"
  | "NOTHING_TO_ANSWER"
  | "SCREEN_FAILED"
  | "PROFILE_NOT_FOUND"
  | "PROFILE_SAVE_FAILED"
  | "PROFILE_TOO_BIG"
  | "FILE_TOO_BIG"
  | "FILE_UNSUPPORTED"
  | "FILE_PASSWORD"
  | "FILE_BROKEN"
  | "FILE_EMPTY"
  | "SETTINGS_SAVE_FAILED"
  | "KEY_SAVE_FAILED";
export type Source = "them" | "me";
export type AnswerKind = "speech" | "screen";
export type AnswerLang = "ru" | "uk" | "en" | "other";
/**
 * `start`, `result` and `code` come only for a task on the screen
 */
export type AnswerPart = "start" | "result" | "bullets" | "code" | "body";
/**
 * A quick answer to a task on the screen is looked at again: `checking`, then one of the others
 */
export type AnswerCheckState = "checking" | "confirmed" | "corrected" | "failed";
export type SkipReason = "not_question" | "other_person" | "check_failed";

export interface ProtocolRoot {
  command?: Command;
  event?: Event;
}
export interface AudioStartCommand {
  type: "audio.start";
}
export interface AudioStopCommand {
  type: "audio.stop";
}
export interface RecordStartCommand {
  type: "record.start";
  label?: string;
}
export interface RecordStopCommand {
  type: "record.stop";
}
export interface PingCommand {
  type: "ping";
}
export interface KeysSetCommand {
  type: "keys.set";
  provider: KeyProvider;
  key: string;
}
export interface KeysCheckCommand {
  type: "keys.check";
  provider: KeyProvider;
}
export interface SettingsSetCommand {
  type: "settings.set";
  stt_provider?: SttProvider;
  /**
   * @minItems 1
   */
  stt_languages?: [SttLanguage, ...SttLanguage[]];
  answer_model?: string;
  detector_model?: string;
  screen_model?: string;
  overlay_size?: OverlaySize;
}
export interface AnswerLastCommand {
  type: "answer.last";
}
export interface ScreenSolveCommand {
  type: "screen.solve";
  rect: ScreenRect;
}
/**
 * In physical pixels of the virtual screen; a monitor to the left of or above the main one has negative x or y
 */
export interface ScreenRect {
  x: number;
  y: number;
  width: number;
  height: number;
}
export interface ProfilesSaveCommand {
  type: "profiles.save";
  id: string | null;
  name: string;
  note: string;
  mode: ProfileMode;
  /**
   * @maxItems 10
   */
  names:
    | []
    | [string]
    | [string, string]
    | [string, string, string]
    | [string, string, string, string]
    | [string, string, string, string, string]
    | [string, string, string, string, string, string]
    | [string, string, string, string, string, string, string]
    | [string, string, string, string, string, string, string, string]
    | [string, string, string, string, string, string, string, string, string]
    | [string, string, string, string, string, string, string, string, string, string];
  answer_model: string | null;
}
export interface ProfilesDuplicateCommand {
  type: "profiles.duplicate";
  id: string;
}
export interface ProfilesDeleteCommand {
  type: "profiles.delete";
  id: string;
}
export interface ProfilesSelectCommand {
  type: "profiles.select";
  id: string | null;
}
export interface ProfilesAddFileCommand {
  type: "profiles.add_file";
  id: string;
  name: string;
  data: string;
}
export interface ProfilesRemoveFileCommand {
  type: "profiles.remove_file";
  id: string;
  file_id: string;
}
export interface ModelsRefreshCommand {
  type: "models.refresh";
}
export interface EngineReadyEvent {
  type: "engine.ready";
  version: string;
}
export interface AudioStateEvent {
  type: "audio.state";
  running: boolean;
  device: string | null;
}
export interface AudioLevelEvent {
  type: "audio.level";
  db: number;
}
export interface RecordStateEvent {
  type: "record.state";
  recording: boolean;
  seconds: number;
}
export interface RecordSavedEvent {
  type: "record.saved";
  path: string;
  seconds: number;
}
export interface ErrorEvent {
  type: "error";
  code: ErrorCode;
  details?: ErrorDetails;
  debug: string;
}
export interface ErrorDetails {
  device?: string;
  seconds?: number;
  provider?: KeyProvider;
  file?: string;
}
export interface PongEvent {
  type: "pong";
}
export interface TranscriptPartialEvent {
  type: "transcript.partial";
  source: Source;
  text: string;
  lang: string | null;
}
export interface TranscriptFinalEvent {
  type: "transcript.final";
  source: Source;
  id: number;
  text: string;
  lang: string | null;
  start_ms: number;
  end_ms: number;
}
export interface TranscriptHistoryEvent {
  type: "transcript.history";
  items: TranscriptFinalEvent[];
}
export interface SttStateEvent {
  type: "stt.state";
  source: Source;
  state: "off" | "connecting" | "live" | "reconnecting" | "stopped";
  provider: SttProvider | null;
  retry_in_s?: number;
}
export interface KeysStateEvent {
  type: "keys.state";
  soniox: boolean;
  gladia: boolean;
  anthropic: boolean;
  /**
   * At most one per provider, only for saved keys that a provider has accepted or refused
   */
  verdicts: KeyVerdict[];
  /**
   * The key of this provider has just been saved or deleted. Absent in a snapshot and when only a verdict is new
   */
  changed?: "soniox" | "gladia" | "anthropic";
}
/**
 * What the provider last said about the saved key, and when (Unix time in seconds)
 */
export interface KeyVerdict {
  provider: KeyProvider;
  ok: boolean;
  at: number;
}
export interface KeysCheckedEvent {
  type: "keys.checked";
  provider: KeyProvider;
  ok: boolean;
  code?: ErrorCode;
}
export interface SettingsStateEvent {
  type: "settings.state";
  stt_provider: SttProvider;
  /**
   * @minItems 1
   */
  stt_languages: [SttLanguage, ...SttLanguage[]];
  answer_model: string;
  detector_model: string;
  screen_model: string;
  overlay_size: OverlaySize;
}
export interface SessionStartedEvent {
  type: "session.started";
}
export interface AnswerStartedEvent {
  type: "answer.started";
  id: number;
  kind: AnswerKind;
  utterance_ids: number[];
  question: string;
  lang: AnswerLang;
  forced: boolean;
  replaces: number | null;
}
export interface AnswerDeltaEvent {
  type: "answer.delta";
  id: number;
  part: AnswerPart;
  text: string;
}
/**
 * Comes while the card is being written; its end is told by answer.done all the same. `result` and `why` are empty unless it is corrected. `result` is then the whole right answer: its first lines stand for those of the quick result, in the same order, and only those that were wrong differ; lines beyond them are new. With fewer lines than the quick result, the lines it leaves out were wrong
 */
export interface AnswerCheckEvent {
  type: "answer.check";
  id: number;
  state: AnswerCheckState;
  result: string;
  why: string;
}
export interface AnswerSlowEvent {
  type: "answer.slow";
  id: number;
}
export interface AnswerDoneEvent {
  type: "answer.done";
  id: number;
  sources: AnswerSource[];
}
export interface AnswerSource {
  kind: "file" | "general" | "template";
  name: string | null;
}
export interface AnswerFailedEvent {
  type: "answer.failed";
  id: number;
  code: ErrorCode;
}
export interface AnswerHistoryEvent {
  type: "answer.history";
  items: AnswerHistoryItem[];
}
export interface AnswerHistoryItem {
  id: number;
  kind: AnswerKind;
  question: string;
  lang: AnswerLang;
  start: string;
  result: string;
  /**
   * The part `code`; `code` here is the error, as in the other messages
   */
  code_text: string;
  bullets: string;
  body: string;
  /**
   * null: not a quick answer, or not whole yet
   */
  check: AnswerCheckState | null;
  /**
   * As `result` of answer.check, like `fix_why` and its `why`; empty unless corrected
   */
  fix_result: string;
  fix_why: string;
  sources: AnswerSource[];
  state: "writing" | "done" | "failed";
  code: ErrorCode | null;
}
export interface QuestionSkippedEvent {
  type: "question.skipped";
  utterance_id: number;
  reason: SkipReason;
  addressee: string | null;
}
export interface AnswersStateEvent {
  type: "answers.state";
  state: "off" | "ready" | "blocked";
  code: ErrorCode | null;
}
export interface ProfilesStateEvent {
  type: "profiles.state";
  items: Profile[];
  active_id: string | null;
}
export interface Profile {
  id: string;
  name: string;
  note: string;
  mode: ProfileMode;
  names: string[];
  answer_model: string | null;
  files: ProfileFile[];
  tokens: number;
}
export interface ProfileFile {
  id: string;
  name: string;
  tokens: number;
  images: number;
  problem: ErrorCode | null;
}
export interface ModelsStateEvent {
  type: "models.state";
  items: ModelInfo[];
}
export interface ModelInfo {
  id: string;
  name: string;
  line: string | null;
  can_detect: boolean;
}
