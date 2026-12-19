import { useCallback, useEffect, useRef } from "react";
import { useShallow } from "zustand/react/shallow";
import { onMainWindowClosed } from "../../lib/tauri/engine";
import { LevelMeter } from "../../ui/LevelMeter";
import { errorText, strings } from "../../ui/strings";
import type { Send } from "../engine/request";
import { isHearing, useEngine } from "../engine/store";
import { StepTitle } from "./StepTitle";
import { startListening, stopListening } from "./wizardListening";

/** Turns listening on for the check of the sound, and off again when the user leaves the
 * step or the window is hidden: recognition costs money, and nobody would see that it runs. */
function useListeningHere(send: Send): () => void {
  useEffect(() => {
    const stop = () => stopListening(send);
    const onVisibility = () => {
      if (document.visibilityState === "hidden") stop();
    };
    document.addEventListener("visibilitychange", onVisibility);
    // the page of a window that was only hidden may still count as visible
    const offClosed = onMainWindowClosed(stop);
    return () => {
      document.removeEventListener("visibilitychange", onVisibility);
      offClosed();
      stop();
    };
  }, [send]);

  return () => {
    const started = startListening(send);
    useEngine.getState().setActionError(started ? null : "noConnection");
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
  const hearing = isHearing({ audio, stt });
  const next = useRef<HTMLButtonElement>(null);
  // runs when the button goes away, while it is still in the page and may have the focus
  const listenButton = useCallback(
    (button: HTMLButtonElement) => () => {
      if (document.activeElement === button) next.current?.focus();
    },
    [],
  );
  const problem = error?.code.startsWith("AUDIO_") ? error : sttProblem;

  return (
    <section>
      <StepTitle focus>{strings.wizardStep2}</StepTitle>
      <div className="form sound-step">
        <p className="hint">{strings.wizardStep2Hint}</p>
        <LevelMeter db={audio.db} />
        <div className="row">
          {/* one main button: first to listen, then to go on. The one that goes away is the last:
            nothing slides under the pointer */}
          <button type="button" ref={next} className={hearing ? "primary" : undefined} onClick={onNext}>
            {last ? strings.wizardDone : strings.wizardNext}
          </button>
          {!hearing && (
            <button type="button" ref={listenButton} className="primary" onClick={listen}>
              {strings.listen}
            </button>
          )}
        </div>
        <div role="status" className="result error">
          {problem ? errorText[problem.code]({ provider, ...problem.details }) : ""}
        </div>
      </div>
    </section>
  );
}
