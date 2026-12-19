import { useEffect, useRef, useState, type DragEvent } from "react";
import { useShallow } from "zustand/react/shallow";
import type { Profile } from "../../lib/ws/protocol";
import { Icon } from "../../ui/Icon";
import { actionErrorText, errorText, strings, uploadProblemText } from "../../ui/strings";
import { WaitButton } from "../../ui/WaitButton";
import { request, type Send } from "../engine/request";
import { useEngine } from "../engine/store";
import { addFiles, forgetUpload, useUploads, type UploadProblem } from "./uploads";

const BIG_PROFILE_TOKENS = 150_000;
const MANY_IMAGES = 5; // all of them go with every question
const ACCEPT = ".pdf,.docx,.txt,.md,.png,.jpg,.jpeg";

function problemText(problem: UploadProblem): string {
  if (problem === "folder" || problem === "alreadyThere" || problem === "onItsWay") return uploadProblemText[problem];
  return actionErrorText(problem);
}

/** Must be called in the event handler itself: afterwards the browser empties the list. */
function readDrop(data: DataTransfer): { files: File[]; folders: string[] } {
  const files: File[] = [];
  const folders: string[] = [];
  for (const item of data.items) {
    if (item.kind !== "file") continue;
    const entry = item.webkitGetAsEntry();
    const file = item.getAsFile();
    if (entry?.isDirectory) folders.push(entry.name);
    else if (file) files.push(file);
  }
  return { files, folders };
}

const FileName = ({ name }: { name: string }) => (
  <span className="file-name">
    <Icon name="file" />
    <span>{name}</span>
  </span>
);

/** The files of a profile and the place to drop more. `profile` is null until it is saved. */
export function FileDrop({ send, profile }: { send: Send; profile: Profile | null }) {
  const [over, setOver] = useState(false);
  const picker = useRef<HTMLInputElement>(null);
  const addButton = useRef<HTMLButtonElement>(null);
  const uploads = useUploads(useShallow((s) => s.items.filter((u) => u.profileId === profile?.id)));
  const pending = useEngine((s) => s.pending);
  const removing = (id: string) => pending.some(({ cmd }) => cmd.type === "profiles.remove_file" && cmd.file_id === id);

  // only the answer was lost: the file has got there
  const arrived = uploads.filter(
    (u) => (u.problem === "noConnection" || u.problem === "noAnswer") && profile?.files.some((f) => f.name === u.name),
  );
  useEffect(() => arrived.forEach((u) => forgetUpload(u.id)));

  // a file with a problem is not sent
  const images = profile?.files.reduce((sum, f) => sum + (f.problem ? 0 : f.images), 0) ?? 0;

  const add = (files: File[], folders: string[] = []) => {
    if (profile) addFiles(send, profile.id, files, folders);
  };
  const onDragOver = (e: DragEvent) => {
    if (!profile || !e.dataTransfer.types.includes("Files")) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = "copy";
    setOver(true);
  };
  const onDrop = (e: DragEvent) => {
    setOver(false);
    if (!profile || !e.dataTransfer.types.includes("Files")) return;
    e.preventDefault();
    const { files, folders } = readDrop(e.dataTransfer);
    add(files, folders);
  };
  const remove = async (fileId: string) => {
    if (!profile) return;
    const outcome = await request(send, { type: "profiles.remove_file", id: profile.id, file_id: fileId });
    if (outcome.ok) addButton.current?.focus(); // the button that had the focus is gone
  };

  return (
    <section className="section files">
      <h3>{strings.filesTitle}</h3>
      {profile && profile.files.length + uploads.length > 0 && (
        <ul aria-live="polite">
          {profile.files.map((f) => (
            <li key={f.id}>
              <FileName name={f.name} />
              {f.problem ? (
                <span className="error">{errorText[f.problem]()}</span>
              ) : (
                <span className="hint">{strings.tokens(f.tokens)}</span>
              )}
              <WaitButton
                className="quiet"
                waiting={removing(f.id)}
                aria-label={`${strings.fileRemove}: ${f.name}`}
                onClick={() => void remove(f.id)}
              >
                {removing(f.id) ? strings.fileRemoving : strings.fileRemove}
              </WaitButton>
            </li>
          ))}
          {uploads.map((u) => (
            <li key={u.id}>
              <FileName name={u.name} />
              {u.problem ? (
                <span className="error">{problemText(u.problem)}</span>
              ) : (
                <span className="hint">{u.state === "waiting" ? strings.fileWaiting : strings.fileSending}</span>
              )}
              {u.state === "failed" && (
                <button
                  type="button"
                  className="quiet"
                  aria-label={`${strings.fileRemove}: ${u.name}`}
                  onClick={() => {
                    forgetUpload(u.id);
                    addButton.current?.focus();
                  }}
                >
                  {strings.fileRemove}
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
      {profile && profile.files.length > 0 && <p>{strings.profileSize(strings.tokens(profile.tokens))}</p>}
      {profile && profile.tokens > BIG_PROFILE_TOKENS && <p className="warning">{strings.profileTooBig}</p>}
      {images > MANY_IMAGES && <p className="warning">{strings.profileManyImages}</p>}
      <div
        className={over ? "drop over" : "drop"}
        onDragOver={onDragOver}
        onDragLeave={(e) => {
          if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setOver(false);
        }}
        onDrop={onDrop}
      >
        <span>{profile ? strings.filesDrop : strings.filesNeedProfile}</span>
        <button type="button" ref={addButton} disabled={!profile} onClick={() => picker.current?.click()}>
          {strings.filesAdd}
        </button>
        {/* hidden: its own look has a tooltip, which is a window that a screen share shows */}
        <input
          ref={picker}
          type="file"
          hidden
          multiple
          accept={ACCEPT}
          onChange={(e) => {
            add([...(e.target.files ?? [])]);
            e.target.value = ""; // so that the same file can be picked again
          }}
        />
      </div>
      <p className="hint">{strings.filesKinds}</p>
      <p className="hint">{strings.filesDialogHint}</p>
      <p className="hint">{strings.filesPrivacy}</p>
    </section>
  );
}
