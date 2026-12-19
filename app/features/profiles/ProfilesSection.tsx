import { useLayoutEffect, useRef, useState } from "react";
import { useShallow } from "zustand/react/shallow";
import type { Profile } from "../../lib/ws/protocol";
import { Confirm } from "../../ui/Confirm";
import { Icon } from "../../ui/Icon";
import { profileModeNames, strings } from "../../ui/strings";
import { WaitButton } from "../../ui/WaitButton";
import { request, type Send } from "../engine/request";
import { useEngine } from "../engine/store";
import { forgetEditing } from "./editing";
import { ProfileEditor } from "./ProfileEditor";
import "./profiles.css";

/** The editor (null: of a new profile), or the list and whose editor was left for it. */
type Place = { editing: string | null } | { editing?: undefined; cameFrom?: string | null };

/** `toTop` scrolls the page, which belongs to the window. */
export function ProfilesSection({ send, toTop }: { send: Send; toTop: () => void }) {
  const [place, setPlace] = useState<Place>({});
  const { editing } = place;
  // comes after the focus on the name field, which scrolls too
  useLayoutEffect(() => {
    if (editing !== undefined) toTop();
  }, [editing, toTop]);

  if (editing !== undefined) {
    return <ProfileEditor send={send} profileId={editing} onLeave={(id) => setPlace({ cameFrom: id })} />;
  }
  const onEdit = (id: string | null) => setPlace({ editing: id });
  return <ProfileList send={send} toTop={toTop} cameFrom={place.cameFrom} onEdit={onEdit} />;
}

function summary(p: Profile): string {
  const parts = [strings.filesCount(p.files.length)];
  if (p.files.length > 0) parts.push(strings.tokens(p.tokens));
  if (p.mode === "only_me") parts.push(profileModeNames.only_me);
  return parts.join(" · ");
}

type ListProps = { send: Send; toTop: () => void; cameFrom?: string | null; onEdit: (id: string | null) => void };

function ProfileList({ send, toTop, cameFrom, onEdit }: ListProps) {
  const { profiles, pending } = useEngine(useShallow((s) => ({ profiles: s.profiles, pending: s.pending })));
  const { items, activeId } = profiles;
  const [asking, setAsking] = useState<string | null>(null);
  const newButton = useRef<HTMLButtonElement>(null);
  // the focus returns to the profile that was edited, if it is still there
  const returnTo = cameFrom && !items.some((p) => p.id === cameFrom) ? null : cameFrom;

  const returnRow = useRef<HTMLLIElement>(null);
  useLayoutEffect(() => {
    if (returnTo === null) toTop();
    else returnRow.current?.scrollIntoView({ block: "nearest" });
    // oxlint-disable-next-line react/exhaustive-deps -- deliberate: only when the list opens
  }, []);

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
    const text = chosen ? strings.profileSelected : strings.profileSelect;
    return (
      <WaitButton
        className="select"
        waiting={selecting !== undefined}
        aria-pressed={chosen}
        aria-label={`${strings.profileSelect}: ${name}`}
        onClick={chosen ? undefined : () => void request(send, { type: "profiles.select", id })}
      >
        {chosen && <Icon name="check" />}
        {selecting?.id === id ? strings.profileSelecting : text}
      </WaitButton>
    );
  };

  return (
    <section className="profiles">
      <div className="head">
        <h2>{strings.tabProfiles}</h2>
        <button
          type="button"
          className="primary"
          ref={newButton}
          autoFocus={returnTo === null}
          onClick={() => onEdit(null)}
        >
          {strings.profileNew}
        </button>
      </div>
      <p className="hint">{strings.profilesHint}</p>
      <ul>
        <li className={activeId === null ? "chosen" : undefined}>
          <div className="about">
            <strong>{strings.profileNone}</strong>
          </div>
          {selectButton(null, strings.profileNone)}
        </li>
        {items.map((p) => (
          <li
            key={p.id}
            ref={returnTo === p.id ? returnRow : undefined}
            className={activeId === p.id ? "chosen" : undefined}
          >
            <div className="about">
              <strong>{p.name}</strong>
              <span className="hint">{summary(p)}</span>
            </div>
            {selectButton(p.id, p.name)}
            <div className="actions">
              <button
                type="button"
                className="quiet"
                autoFocus={returnTo === p.id}
                aria-label={`${strings.profileEdit}: ${p.name}`}
                onClick={() => onEdit(p.id)}
              >
                {strings.profileEdit}
              </button>
              <WaitButton
                className="quiet"
                waiting={busy("profiles.duplicate", p.id)}
                aria-label={`${strings.profileDuplicate}: ${p.name}`}
                onClick={() => void request(send, { type: "profiles.duplicate", id: p.id })}
              >
                {busy("profiles.duplicate", p.id) ? strings.profileDuplicating : strings.profileDuplicate}
              </WaitButton>
              <WaitButton
                className="quiet"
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
