import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { useShallow } from "zustand/react/shallow";
import type { Profile, ProfileMode } from "../../lib/ws/protocol";
import { Confirm } from "../../ui/Confirm";
import { Dropdown } from "../../ui/Dropdown";
import { Field } from "../../ui/Field";
import { Icon } from "../../ui/Icon";
import { RadioGroup } from "../../ui/RadioGroup";
import { modelHint, profileModeNames, strings } from "../../ui/strings";
import { WaitButton } from "../../ui/WaitButton";
import { request, type Send } from "../engine/request";
import { useEngine } from "../engine/store";
import { modelOptions } from "../settings/modelOptions";
import { findProblems, MAX_NAME, type Draft, type Problems } from "./draft";
import { edit, editingKey, isUnsaved, leaveEditing, originalOf, saveDraft, useEditingOf } from "./editing";
import { FileDrop } from "./FileDrop";
import { isUploading, useUploads } from "./uploads";
import "./profiles.css";

type Props = {
  send: Send;
  /** Null: a new profile, created by the first «Сохранить». */
  profileId: string | null;
  title?: ReactNode;
  /** The last step of the wizard: the profile is selected as soon as it is created. */
  wizard?: boolean;
  onLeave: (profileId: string | null) => void;
};

const find = (items: Profile[], id: string | null) => items.find((p) => p.id === id) ?? null;

export function ProfileEditor({ send, profileId, title, wizard = false, onLeave }: Props) {
  const [key] = useState(() => editingKey(profileId));
  const editing = useEditingOf(key, profileId);
  const { id } = editing;
  const { profile, active, models, defaultModel, selecting } = useEngine(
    useShallow((s) => ({
      profile: find(s.profiles.items, id),
      active: id !== null && s.profiles.activeId === id,
      models: s.models,
      defaultModel: s.chosenModels?.answer ?? null,
      selecting: s.pending.some(({ cmd }) => cmd.type === "profiles.select"),
    })),
  );
  // the last state of the profile: it may be deleted while it is being edited
  const [known, setKnown] = useState(profile);
  if (profile && profile !== known) setKnown(profile);
  const [tried, setTried] = useState(false);
  const [savedOnce, setSavedOnce] = useState(false);
  const [openedAs] = useState(id);
  const [asking, setAsking] = useState<"unsaved" | "uploading" | null>(null);
  const uploading = useUploads((s) => isUploading(s.items.filter((u) => u.profileId === id)));

  // also by a save whose answer was lost with the connection
  const created = id !== null && id !== openedAs;
  const gone = id !== null && !profile;
  const saving = editing.sent !== null;
  const draft = { ...originalOf(editing, known), ...editing.edits };
  const dirty = isUnsaved(editing, known);
  const problems: Problems = tried ? findProblems(draft) : {};

  const fieldId = useId();
  const nameField = useRef<HTMLInputElement>(null);
  const noteField = useRef<HTMLTextAreaElement>(null);
  const namesField = useRef<HTMLInputElement>(null);
  const createdNote = useRef<HTMLDivElement>(null);

  const change = (fields: Partial<Draft>) => edit(key, id, fields);

  const select = async (chosen: string) => {
    const outcome = await request(send, { type: "profiles.select", id: chosen });
    if (outcome.ok && !wizard) createdNote.current?.focus(); // its button is gone
  };

  const selected = useRef<string | null>(null);
  const selectFirst = (chosen: string) => {
    if (selected.current === chosen) return;
    selected.current = chosen;
    void select(chosen);
  };
  useEffect(() => {
    if (wizard && created) selectFirst(id);
  });

  const save = async () => {
    setTried(true);
    const found = findProblems(draft);
    const wrong = found.name ? nameField : found.note ? noteField : found.names ? namesField : null;
    if (wrong) {
      wrong.current?.focus();
      return;
    }
    const isNew = id === null || gone;
    const saved = await saveDraft(send, key, isNew ? null : id, draft);
    if (saved === null) return;
    setSavedOnce(true);
    if (isNew && wizard) selectFirst(saved); // the wizard may be closed by now
  };

  const leave = () => {
    leaveEditing(key);
    onLeave(id);
  };
  const askOrLeave = () => {
    if (dirty) setAsking("unsaved");
    else if (uploading) setAsking("uploading");
    else leave();
  };

  const leaveButton = (
    <div className="leave">
      <button type="button" className={wizard ? undefined : "quiet"} onClick={askOrLeave}>
        {!wizard && <Icon name="back" />}
        {!wizard ? strings.profileBack : id === null ? strings.wizardSkip : strings.wizardDone}
      </button>
      {asking && (
        <Confirm
          question={asking === "unsaved" ? strings.unsavedAsk : strings.uploadingLeaveAsk}
          yes={asking === "unsaved" ? strings.unsavedLeave : strings.uploadingLeave}
          no={strings.unsavedStay}
          onConfirm={leave}
          onCancel={() => setAsking(null)}
        />
      )}
    </div>
  );

  const validity = (f: keyof Problems) =>
    problems[f] === undefined ? {} : { "aria-invalid": true, "aria-describedby": `${fieldId}-${f}-problem` };
  const problemOf = (f: keyof Problems) =>
    problems[f] !== undefined && (
      <p className="error" id={`${fieldId}-${f}-problem`}>
        {problems[f]}
      </p>
    );

  return (
    <div className="editor">
      {!wizard && leaveButton}
      {title ?? <h2>{id === null ? strings.profileNew : strings.profileEditTitle}</h2>}
      {wizard && <p className="hint">{strings.wizardProfileHint}</p>}
      {gone && (
        <p className="warning" role="status">
          {strings.profileGone}
        </p>
      )}

      <div className="form">
        <Field label={strings.profileName} htmlFor={`${fieldId}-name`}>
          <input
            id={`${fieldId}-name`}
            ref={nameField}
            type="text"
            autoFocus={!wizard}
            autoComplete="off"
            spellCheck={false}
            maxLength={MAX_NAME}
            placeholder={strings.profileNamePlaceholder}
            value={draft.name}
            onChange={(e) => change({ name: e.target.value })}
            {...validity("name")}
          />
          {problemOf("name")}
        </Field>
        <Field label={strings.profileNote} htmlFor={`${fieldId}-note`}>
          <textarea
            id={`${fieldId}-note`}
            ref={noteField}
            rows={3}
            autoComplete="off"
            spellCheck={false}
            placeholder={strings.profileNotePlaceholder}
            value={draft.note}
            onChange={(e) => change({ note: e.target.value })}
            {...validity("note")}
          />
          {problemOf("note")}
        </Field>
        <Field label={strings.profileMode}>
          <RadioGroup
            label={strings.profileMode}
            options={Object.entries(profileModeNames) as [ProfileMode, string][]}
            value={draft.mode}
            onChange={(mode) => change({ mode })}
          />
        </Field>
        {draft.mode === "only_me" && (
          <Field label={strings.profileNames} htmlFor={`${fieldId}-names`}>
            <input
              id={`${fieldId}-names`}
              ref={namesField}
              type="text"
              autoComplete="off"
              spellCheck={false}
              value={draft.names}
              onChange={(e) => change({ names: e.target.value })}
              {...validity("names")}
            />
            {problemOf("names")}
            <p className="hint">{strings.profileNamesHint}</p>
          </Field>
        )}
        <Field label={strings.profileModel}>
          <Dropdown
            label={strings.profileModel}
            options={[
              {
                value: "",
                label: strings.profileModelDefault,
                hint: models.find((m) => m.id === defaultModel)?.name ?? defaultModel ?? undefined,
              },
              ...modelOptions(models, draft.answerModel, modelHint),
            ]}
            value={draft.answerModel ?? ""}
            onChange={(model) => change({ answerModel: model === "" ? null : model })}
          />
        </Field>

        <div className="row">
          <WaitButton className="primary" waiting={saving} onClick={() => void save()}>
            {saving ? strings.profileSaving : strings.profileSave}
          </WaitButton>
          <span role="status">{savedOnce && !dirty && !saving && !gone ? strings.profileSaved : ""}</span>
        </div>
      </div>
      {created && !gone && !(wizard && selecting) && (
        <div className="created" ref={createdNote} tabIndex={-1} role="status">
          <span>{active ? strings.profileNowSelected : strings.profileCreated}</span>
          {!active && id !== null && (
            <WaitButton waiting={selecting} onClick={() => void select(id)}>
              {selecting ? strings.profileSelecting : strings.profileSelectThis}
            </WaitButton>
          )}
        </div>
      )}

      <FileDrop send={send} profile={profile} />
      {wizard && leaveButton}
    </div>
  );
}
