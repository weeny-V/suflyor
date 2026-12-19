import { useRef, useState } from "react";
import { useShallow } from "zustand/react/shallow";
import type { Profile } from "../../lib/ws/protocol";
import { Confirm } from "../../ui/Confirm";
import { profileModeNames, strings } from "../../ui/strings";
import { WaitButton } from "../../ui/WaitButton";
import { request, type Send } from "../engine/request";
import { useEngine } from "../engine/store";
import { forgetEditing } from "./editing";
import { ProfileEditor } from "./ProfileEditor";
import "./profiles.css";

/** The editor (null: of a new profile), or the list and whose editor was left for it. */
type Place = { editing: string | null } | { editing?: undefined; cameFrom?: string | null };

export function ProfilesSection({ send }: { send: Send }) {
  const [place, setPlace] = useState<Place>({});
  if (place.editing !== undefined) {
    return <ProfileEditor send={send} profileId={place.editing} onLeave={(id) => setPlace({ cameFrom: id })} />;
  }
  return <ProfileList send={send} cameFrom={place.cameFrom} onEdit={(id) => setPlace({ editing: id })} />;
}

function summary(p: Profile): string {
  const parts = [strings.filesCount(p.files.length)];
  if (p.files.length > 0) parts.push(strings.tokens(p.tokens));
  if (p.mode === "only_me") parts.push(profileModeNames.only_me);
  return parts.join(" · ");
}

type ListProps = { send: Send; cameFrom?: string | null; onEdit: (id: string | null) => void };

function ProfileList({ send, cameFrom, onEdit }: ListProps) {
  const { profiles, pending } = useEngine(useShallow((s) => ({ profiles: s.profiles, pending: s.pending })));
  const { items, activeId } = profiles;
  const [asking, setAsking] = useState<string | null>(null);
  const newButton = useRef<HTMLButtonElement>(null);
  // the focus returns to the profile that was edited, if it is still there
  const returnTo = cameFrom && !items.some((p) => p.id === cameFrom) ? null : cameFrom;

  const selecting = pending.map(({ cmd }) => cmd).find((cmd) => cmd.type === "profiles.select");
  const busy = (type: "profiles.duplicate" | "profiles.delete", id: string) =>
    pending.some(({ cmd }) => cmd.type === type && cmd.id === id);

  const remove = async (id: string) => {
    setAsking(null);
    newButton.current?.focus(); // the row is about to go
    const outcome = await request(send, { type: "profiles.delete", id });
    if (outcome.ok) forgetEditing(id);
  };

  const selectButton = (id: string | null, name: string) => {
    const chosen = activeId === id;
    return (
      <WaitButton
        waiting={selecting !== undefined}
        aria-pressed={chosen}
        aria-label={`${strings.profileSelect}: ${name}`}
        onClick={chosen ? undefined : () => void request(send, { type: "profiles.select", id })}
      >
        {selecting?.id === id ? strings.profileSelecting : chosen ? strings.profileSelected : strings.profileSelect}
      </WaitButton>
    );
  };

  return (
    <section className="section profiles">
      <p className="hint">{strings.profilesHint}</p>
      <button type="button" ref={newButton} autoFocus={returnTo === null} onClick={() => onEdit(null)}>
        {strings.profileNew}
      </button>
      <ul>
        <li className={activeId === null ? "chosen" : undefined}>
          <div className="about">{strings.profileNone}</div>
          <div className="row">{selectButton(null, strings.profileNone)}</div>
        </li>
        {items.map((p) => (
          <li key={p.id} className={activeId === p.id ? "chosen" : undefined}>
            <div className="about">
              <strong>{p.name}</strong>
              <span className="hint">{summary(p)}</span>
            </div>
            <div className="row">
              {selectButton(p.id, p.name)}
              <button
                type="button"
                autoFocus={returnTo === p.id}
                aria-label={`${strings.profileEdit}: ${p.name}`}
                onClick={() => onEdit(p.id)}
              >
                {strings.profileEdit}
              </button>
              <WaitButton
                waiting={busy("profiles.duplicate", p.id)}
                aria-label={`${strings.profileDuplicate}: ${p.name}`}
                onClick={() => void request(send, { type: "profiles.duplicate", id: p.id })}
              >
                {busy("profiles.duplicate", p.id) ? strings.profileDuplicating : strings.profileDuplicate}
              </WaitButton>
              <WaitButton
                waiting={busy("profiles.delete", p.id)}
                aria-label={`${strings.profileDelete}: ${p.name}`}
                onClick={() => setAsking(p.id)}
              >
                {busy("profiles.delete", p.id) ? strings.profileDeleting : strings.profileDelete}
              </WaitButton>
            </div>
            {asking === p.id && (
              <Confirm
                question={strings.profileDeleteAsk(p.name)}
                yes={strings.profileDelete}
                no={strings.cancel}
                danger
                onConfirm={() => void remove(p.id)}
                onCancel={() => setAsking(null)}
              />
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}
