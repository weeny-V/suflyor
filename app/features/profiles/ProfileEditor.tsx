import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { useShallow } from "zustand/react/shallow";
import type { Profile, ProfileMode } from "../../lib/ws/protocol";
import { Confirm } from "../../ui/Confirm";
import { Dropdown } from "../../ui/Dropdown";
import { RadioGroup } from "../../ui/RadioGroup";
import { modelHint, profileModeNames, strings } from "../../ui/strings";
import { WaitButton } from "../../ui/WaitButton";
import { request, type Send } from "../engine/request";
import { useEngine } from "../engine/store";
import { modelOptions } from "../settings/modelOptions";
import { findProblems, MAX_NAME, sameFields, toDraft, toFields, type Draft, type Problems } from "./draft";
import { FileDrop } from "./FileDrop";
import "./profiles.css";

type Props = {
  send: Send;
  /** Null: a new profile, created by the first «Сохранить». */
  profileId: string | null;
  title?: ReactNode;
  /** The last step of the wizard: the profile is selected as soon as it is created. */
  wizard?: boolean;
  onLeave: (profileId: string | null) => void;
  onDirty?: (dirty: boolean) => void;
};

const find = (items: Profile[], id: string | null) => items.find((p) => p.id === id) ?? null;

export function ProfileEditor({ send, profileId, title, wizard = false, onLeave, onDirty }: Props) {
  const [id, setId] = useState(profileId);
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
  // only what the user has changed: the rest follows the engine, and news never touches it
  const [edits, setEdits] = useState<Partial<Draft>>({});
  const [tried, setTried] = useState(false);
  const [savedOnce, setSavedOnce] = useState(false);
  const [created, setCreated] = useState(false);
  const [saving, setSaving] = useState(false);
  const [asking, setAsking] = useState(false);

  const gone = id !== null && !profile;
  const original = toDraft(known);
  const draft = { ...original, ...edits };
  const dirty = !sameFields(draft, original);
  const problems: Problems = tried ? findProblems(draft) : {};

  const fieldId = useId();
  const nameField = useRef<HTMLInputElement>(null);
  const noteField = useRef<HTMLTextAreaElement>(null);
  const namesField = useRef<HTMLInputElement>(null);
  const createdNote = useRef<HTMLDivElement>(null);

  useEffect(() => {
    onDirty?.(dirty);
    return () => onDirty?.(false);
  }, [dirty, onDirty]);

  const edit = (change: Partial<Draft>) => setEdits((e) => ({ ...e, ...change }));

  const select = async (chosen: string) => {
    const outcome = await request(send, { type: "profiles.select", id: chosen });
    if (outcome.ok && !wizard) createdNote.current?.focus(); // its button is gone
  };

  const save = async () => {
    setTried(true);
    const found = findProblems(draft);
    const wrong = found.name ? nameField : found.note ? noteField : found.names ? namesField : null;
    if (wrong) {
      wrong.current?.focus();
      return;
    }
    const isNew = id === null || gone;
    setSaving(true);
    const outcome = await request(send, { type: "profiles.save", id: isNew ? null : id, ...toFields(draft) });
    setSaving(false);
    if (!outcome.ok) return;
    // what has been typed since stays
    setEdits((now) => Object.fromEntries(Object.entries(now).filter(([k, v]) => v !== edits[k as keyof Draft])));
    setSavedOnce(true);
    if (isNew && outcome.profileId !== undefined) {
      setId(outcome.profileId);
      setCreated(true);
      if (wizard) void select(outcome.profileId);
    }
  };

  const leaveButton = (
    <div className="leave">
      <button type="button" onClick={() => (dirty ? setAsking(true) : onLeave(id))}>
        {!wizard ? strings.profileBack : id === null ? strings.wizardSkip : strings.wizardDone}
      </button>
      {asking && (
        <Confirm
          question={strings.unsavedAsk}
          yes={strings.unsavedLeave}
          no={strings.unsavedStay}
          onConfirm={() => onLeave(id)}
          onCancel={() => setAsking(false)}
        />
      )}
    </div>
  );

  const validity = (f: keyof Problems) =>
    problems[f] === undefined ? {} : { "aria-invalid": true, "aria-describedby": `${fieldId}-${f}` };
  const problemOf = (f: keyof Problems) =>
    problems[f] !== undefined && (
      <p className="error" id={`${fieldId}-${f}`}>
        {problems[f]}
      </p>
    );

  return (
    <div className="section editor">
      {!wizard && leaveButton}
      {title ?? <h2>{id === null ? strings.profileNew : strings.profileEditTitle}</h2>}
      {wizard && <p className="hint">{strings.wizardProfileHint}</p>}
      {gone && (
        <p className="warning" role="status">
          {strings.profileGone}
        </p>
      )}

      <label className="field">
        {strings.profileName}
        <input
          ref={nameField}
          type="text"
          autoFocus={!wizard}
          autoComplete="off"
          spellCheck={false}
          maxLength={MAX_NAME}
          placeholder={strings.profileNamePlaceholder}
          value={draft.name}
          onChange={(e) => edit({ name: e.target.value })}
          {...validity("name")}
        />
      </label>
      {problemOf("name")}

      <label className="field">
        {strings.profileNote}
        <textarea
          ref={noteField}
          rows={3}
          autoComplete="off"
          spellCheck={false}
          placeholder={strings.profileNotePlaceholder}
          value={draft.note}
          onChange={(e) => edit({ note: e.target.value })}
          {...validity("note")}
        />
      </label>
      {problemOf("note")}

      <p className="label">{strings.profileMode}</p>
      <RadioGroup
        label={strings.profileMode}
        options={Object.entries(profileModeNames) as [ProfileMode, string][]}
        value={draft.mode}
        onChange={(mode) => edit({ mode })}
      />
      {draft.mode === "only_me" && (
        <>
          <label className="field">
            {strings.profileNames}
            <input
              ref={namesField}
              type="text"
              autoComplete="off"
              spellCheck={false}
              value={draft.names}
              onChange={(e) => edit({ names: e.target.value })}
              {...validity("names")}
            />
          </label>
          {problemOf("names")}
          <p className="hint">{strings.profileNamesHint}</p>
        </>
      )}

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
        onChange={(model) => edit({ answerModel: model === "" ? null : model })}
      />

      <div className="row">
        <WaitButton waiting={saving} onClick={() => void save()}>
          {saving ? strings.profileSaving : strings.profileSave}
        </WaitButton>
        <span role="status">{savedOnce && !dirty && !saving && !gone ? strings.profileSaved : ""}</span>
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
