/* GENERATED from protocol/messages.schema.json by scripts/gen-protocol.mjs. Do not edit. */

export type Command =
  | AudioStartCommand
  | AudioStopCommand
  | RecordStartCommand
  | RecordStopCommand
  | PingCommand
  | KeysSetCommand
  | KeysCheckCommand
  | SettingsSetCommand;
export type SttProvider = "soniox" | "gladia";
export type SttLanguage = "ru" | "uk" | "en";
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
  | SettingsStateEvent;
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
  | "STT_FAILED";
export type Source = "them" | "me";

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
  provider: SttProvider;
  key: string;
}
export interface KeysCheckCommand {
  type: "keys.check";
  provider: SttProvider;
}
export interface SettingsSetCommand {
  type: "settings.set";
  stt_provider?: SttProvider;
  /**
   * @minItems 1
   */
  stt_languages?: [SttLanguage, ...SttLanguage[]];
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
  provider?: SttProvider;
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
}
export interface KeysCheckedEvent {
  type: "keys.checked";
  provider: SttProvider;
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
}
