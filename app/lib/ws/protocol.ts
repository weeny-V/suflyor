/* GENERATED from protocol/messages.schema.json by scripts/gen-protocol.mjs. Do not edit. */

export type Command = AudioStartCommand | AudioStopCommand | RecordStartCommand | RecordStopCommand | PingCommand;
export type Event =
  EngineReadyEvent | AudioStateEvent | AudioLevelEvent | RecordStateEvent | RecordSavedEvent | ErrorEvent | PongEvent;
export type ErrorCode = "AUDIO_NO_DEVICE" | "AUDIO_SILENCE" | "BAD_MESSAGE" | "RECORD_FAILED";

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
}
export interface PongEvent {
  type: "pong";
}
