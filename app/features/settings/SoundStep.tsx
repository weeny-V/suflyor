import { useCallback, useEffect, useRef } from "react";
import { useShallow } from "zustand/react/shallow";
import { onMainWindowClosed } from "../../lib/tauri/engine";
import { LevelMeter } from "../../ui/LevelMeter";
import { errorText, strings } from "../../ui/strings";
import type { Send } from "../engine/request";
import { isListening, useEngine } from "../engine/store";
import { StepTitle } from "./StepTitle";

/** Turns listening on for the check of the sound, and off again when the user leaves the
 * step or the window is hidden: recognition costs money, and nobody would see that it runs.
 * Listening that the user has turned on in another way is left alone. */
function useListeningHere(send: Send): () => void {
  const mine = useRef(false);

  const stop = useCallback(() => {
    if (mine.current) send({ type: "audio.stop" });
    mine.current = false;
  }, [send]);

  useEffect(() => {
    const onVisibility = () => {
      if (document.visibilityState === "hidden") stop();
    };
    document.addEventListener("visibilitychange", onVisibility);
    // the page of a window that was only hidden may still count as visible
    const offClosed = onMainWindowClosed(stop);
    // turned off by somebody else: if it comes on again, it is theirs
    const offStore = useEngine.subscribe((now, before) => {
      if (isListening(before) && !isListening(now)) mine.current = false;
    });
    return () => {
      document.removeEventListener("visibilitychange", onVisibility);
      offClosed();
      offStore();
      stop();
    };
  }, [stop]);

  return () => {
    mine.current = send({ type: "audio.start" });
    useEngine.getState().setActionError(mine.current ? null : "noConnection");
  };
}

/** The second step of the wizard: is the call heard? */
export function SoundStep({ send, last, onNext }: { send: Send; last: boolean; onNext: () => void }) {
  const { audio, stt, error, sttProblem, provider } = useEngine(
    useShallow((s) => ({
      audio: s.audio,
      stt: s.stt,
      error: s.error,
      sttProblem: s.sttError.them,
      provider: s.settings.sttProvider,
    })),
  );
  const listen = useListeningHere(send);
  const problem = error?.code.startsWith("AUDIO_") ? error : sttProblem;

  return (
    <section className="section">
      <StepTitle focus>{strings.wizardStep2}</StepTitle>
      <p className="hint">{strings.wizardStep2Hint}</p>
      <LevelMeter db={audio.db} />
      <div className="row">
        {!isListening({ audio, stt }) && (
          <button type="button" onClick={listen}>
            {strings.listen}
          </button>
        )}
        <button type="button" onClick={onNext}>
          {last ? strings.wizardDone : strings.wizardNext}
        </button>
      </div>
      <div role="status" className="result error">
        {problem ? errorText[problem.code]({ provider, ...problem.details }) : ""}
      </div>
    </section>
  );
}
