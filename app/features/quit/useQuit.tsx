import { useEffect, useRef, useState, type ReactNode } from "react";
import { useShallow } from "zustand/react/shallow";
import { quitApp } from "../../lib/tauri/engine";
import { Confirm } from "../../ui/Confirm";
import { strings } from "../../ui/strings";
import { WaitButton } from "../../ui/WaitButton";
import { isSaving } from "../engine/pending";
import { useEngine } from "../engine/store";
import { useUnsaved } from "../profiles/editing";
import { isUploading, useUploads } from "../profiles/uploads";

const quitQuestions = {
  unsaved: { question: strings.unsavedAsk, yes: strings.unsavedLeave },
  uploading: { question: strings.uploadingQuitAsk, yes: strings.uploadingQuit },
  both: { question: strings.unsavedAndUploadingAsk, yes: strings.uploadingQuit },
  saving: { question: strings.savingQuitAsk, yes: strings.uploadingQuit },
};

/** How long quitting waits for what is being saved before it asks. */
const QUIT_WAIT_MS = 3000;

/** «Выйти из Суфлёра»; asks first if something typed or some file would be lost. The engine
 * has only a moment to finish when it is stopped, so a save on its way is waited for. The
 * button and the question stand in different parts of the window. */
export function useQuit(): { button: ReactNode; question: ReactNode } {
  const unsaved = useUnsaved();
  const uploading = useUploads((s) => isUploading(s.items));
  const { saving, failed } = useEngine(
    useShallow((s) => ({ saving: s.pending.some(isSaving), failed: s.actionError !== null })),
  );
  const [step, setStep] = useState<"waiting" | keyof typeof quitQuestions | null>(null);
  const [gaveUp, setGaveUp] = useState(false); // the user does not need the unsaved text
  const buttonRef = useRef<HTMLButtonElement>(null);

  const next = (textIsLost: boolean): typeof step => {
    // the engine takes a save only after the files that were sent before it
    if (uploading) return textIsLost || saving ? "both" : "uploading";
    if (textIsLost) return "unsaved";
    return saving ? "waiting" : null;
  };
  const start = () => {
    const first = next(unsaved);
    setGaveUp(false);
    setStep(first);
    if (first === null) void quitApp();
  };
  const confirm = () => {
    if (step === "unsaved" && saving) {
      setGaveUp(true);
      setStep("waiting");
      buttonRef.current?.focus();
    } else void quitApp();
  };

  const waiting = step === "waiting" && saving;
  const saved = step === "waiting" && !saving;
  const unsure = saved ? next(failed || (unsaved && !gaveUp)) : null;
  if (unsure) setStep(unsure);
  useEffect(() => {
    if (saved) void quitApp(); // with a question the step is another one by now
  }, [saved]);
  useEffect(() => {
    if (!waiting) return;
    const timer = setTimeout(() => setStep("saving"), QUIT_WAIT_MS);
    return () => clearTimeout(timer);
  }, [waiting]);

  return {
    button: (
      <WaitButton ref={buttonRef} className="quit" waiting={waiting} onClick={start}>
        {waiting ? strings.savingAndQuitting : strings.quit}
      </WaitButton>
    ),
    question: step !== null && step !== "waiting" && (
      <Confirm
        key={step}
        {...quitQuestions[step]}
        no={strings.unsavedStay}
        onConfirm={confirm}
        onCancel={() => setStep(null)}
      />
    ),
  };
}
