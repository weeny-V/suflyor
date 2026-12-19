import { useShallow } from "zustand/react/shallow";
import type { OverlaySize, SttLanguage, SttProvider } from "../../lib/ws/protocol";
import { useEngine, type EngineView } from "../engine/store";

type Wanted = {
  sttProvider: SttProvider;
  sttLanguages: SttLanguage[];
  answerModel: string | null;
  detectorModel: string | null;
  screenModel: string | null;
  overlaySize: OverlaySize | null;
};

/** The settings as the user has just set them: what the engine has told plus the changes on
 * their way to it. So a control changes at once, and goes back if the change is refused. */
function wantedSettings({ settings, chosenModels, overlaySize, pending }: EngineView): Wanted {
  const wanted: Wanted = {
    sttProvider: settings.sttProvider,
    sttLanguages: settings.sttLanguages,
    answerModel: chosenModels?.answer ?? null,
    detectorModel: chosenModels?.detector ?? null,
    screenModel: chosenModels?.screen ?? null,
    overlaySize,
  };
  for (const { cmd } of pending) {
    if (cmd.type !== "settings.set") continue;
    wanted.sttProvider = cmd.stt_provider ?? wanted.sttProvider;
    wanted.sttLanguages = cmd.stt_languages ?? wanted.sttLanguages;
    wanted.answerModel = cmd.answer_model ?? wanted.answerModel;
    wanted.detectorModel = cmd.detector_model ?? wanted.detectorModel;
    wanted.screenModel = cmd.screen_model ?? wanted.screenModel;
    wanted.overlaySize = cmd.overlay_size ?? wanted.overlaySize;
  }
  return wanted;
}

export const useWantedSettings = (): Wanted => useEngine(useShallow(wantedSettings));
