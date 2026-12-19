import { create } from "zustand";
import type { Profile } from "../../lib/ws/protocol";
import { request, type Send } from "../engine/request";
import { useEngine } from "../engine/store";
import { sameFields, toDraft, toFields, type Draft } from "./draft";

/** What the user has typed into the editor of one profile. */
export type Editing = {
  /** Null until the profile has been created. */
  id: string | null;
  /** Only what the user has changed: the rest follows the engine, and news never touches it. */
  edits: Partial<Draft>;
  /** On its way to the engine. It counts as saved until the engine refuses it. */
  sent: Draft | null;
  /** Creations without a good answer: the profile may appear all the same. `before`: the
   * profiles known when it was sent. */
  unsure: { draft: Draft; before: string[] }[];
};

/** Outside the components: a save goes on when the user leaves the editor, and if it fails
 * the text must still be there. The keys are made by `editingKey`. */
export const useEditing = create<{ items: Record<string, Editing> }>()(() => ({ items: {} }));

const nothing = (id: string | null): Editing => ({ id, edits: {}, sent: null, unsure: [] });
const all = () => useEditing.getState().items;
const put = (key: string, editing: Editing) => useEditing.setState({ items: { ...all(), [key]: editing } });
const remove = (key: string) =>
  useEditing.setState({ items: Object.fromEntries(Object.entries(all()).filter(([k]) => k !== key)) });

let lastNew = 0;

/** The key for an editor of this profile. Text that could not be saved is found again, also
 * that of a profile not created yet (null). */
export function editingKey(profileId: string | null): string {
  const found = Object.entries(all()).find(([, e]) => e.id === profileId && (profileId !== null || !e.sent));
  return found?.[0] ?? profileId ?? `new ${++lastNew}`;
}

export function useEditingOf(key: string, profileId: string | null): Editing {
  return useEditing((s) => s.items[key]) ?? nothing(profileId);
}

/** The fields without the edits. `profile`: its last known state. */
export function originalOf({ id, sent }: Editing, profile: Profile | null): Draft {
  return sent ?? toDraft(id === null ? null : profile);
}

export function isUnsaved(editing: Editing, profile: Profile | null): boolean {
  const original = originalOf(editing, profile);
  return !sameFields({ ...original, ...editing.edits }, original);
}

/** Some profile has text that would be lost with the app. */
export function useUnsaved(): boolean {
  const editings = useEditing((s) => s.items);
  return useEngine((s) =>
    Object.values(editings).some((e) => isUnsaved(e, s.profiles.items.find((p) => p.id === e.id) ?? null)),
  );
}

export function edit(key: string, profileId: string | null, change: Partial<Draft>): void {
  const now = all()[key] ?? nothing(profileId);
  put(key, { ...now, edits: { ...now.edits, ...change } });
}

/** The user leaves the editor and gives up what is not saved. */
export function leaveEditing(key: string): void {
  const now = all()[key];
  if (now?.sent) put(key, { ...now, edits: now.sent });
  else remove(key);
}

/** The profile has been deleted by the user. */
export function forgetEditing(profileId: string): void {
  for (const [key, e] of Object.entries(all())) if (e.id === profileId) remove(key);
}

/** The edits that are not in the draft which the engine has saved. */
function editsSince(saved: Draft, edits: Partial<Draft>): Partial<Draft> {
  return Object.fromEntries(Object.entries(edits).filter(([k, v]) => v !== saved[k as keyof Draft]));
}

/** A creation without an answer has made its profile after all: from now on the text belongs
 * to that one, and «Новый профиль» is free for another. */
function settle(key: string): void {
  const now = all()[key];
  if (!now || now.sent) return;
  const taken = Object.values(all()).map((e) => e.id);
  const unknown = useEngine.getState().profiles.items.filter((p) => !taken.includes(p.id));
  for (const { draft, before } of [...now.unsure].reverse()) {
    const made = unknown.find((p) => !before.includes(p.id) && sameFields(toDraft(p), draft));
    if (made) {
      put(key, { ...nothing(made.id), edits: editsSince(draft, now.edits) });
      return;
    }
  }
}

// At once, not at the next save: the user may start another profile before that.
useEngine.subscribe((now, before) => {
  if (now.profiles !== before.profiles) Object.keys(all()).forEach(settle);
});

/** Saves the draft, also if the editor is closed meanwhile. `profileId` is null for a new
 * profile. Gives the id of the profile, or null if it was not saved. */
export async function saveDraft(
  send: Send,
  key: string,
  profileId: string | null,
  draft: Draft,
): Promise<string | null> {
  const profiles = useEngine.getState().profiles.items;
  const was = all()[key] ?? nothing(profileId);
  // a new profile has no other copy of its fields than the edits
  put(key, { ...was, id: profileId, sent: draft, edits: profileId === null ? draft : was.edits });
  const outcome = await request(send, { type: "profiles.save", id: profileId, ...toFields(draft) });

  const now = all()[key];
  if (!outcome.ok) {
    const attempt = { draft, before: profiles.map((p) => p.id) };
    if (now) put(key, { ...now, sent: null, unsure: profileId === null ? [...now.unsure, attempt] : [] });
    settle(key);
    return null;
  }
  const id = profileId ?? outcome.profileId ?? null;
  if (now) put(key, { ...nothing(id), edits: editsSince(draft, now.edits) }); // what was typed since stays
  return id;
}
