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
  /** A creation without a good answer: the profile may be there all the same. */
  unsure: { draft: Draft; before: string[] } | null;
};

/** Outside the components: a save goes on when the user leaves the editor, and if it fails
 * the text must still be there. The keys are made by `editingKey`. */
export const useEditing = create<{ items: Record<string, Editing> }>()(() => ({ items: {} }));

const nothing = (id: string | null): Editing => ({ id, edits: {}, sent: null, unsure: null });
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

/** The profile that a creation without an answer has made after all. */
function madeAfterAll({ unsure }: Editing, profiles: Profile[]): string | null {
  if (!unsure) return null;
  const made = profiles.find((p) => !unsure.before.includes(p.id) && sameFields(toDraft(p), unsure.draft));
  return made?.id ?? null;
}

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
  const target = profileId ?? madeAfterAll(was, profiles);
  // a new profile has no other copy of its fields than the edits
  put(key, { ...was, id: profileId, sent: draft, edits: profileId === null ? draft : was.edits });
  const outcome = await request(send, { type: "profiles.save", id: target, ...toFields(draft) });

  const now = all()[key];
  if (!outcome.ok) {
    const unsure = target === null ? { draft, before: profiles.map((p) => p.id) } : was.unsure;
    if (now) put(key, { ...now, sent: null, unsure });
    return null;
  }
  const id = target ?? outcome.profileId ?? null;
  if (now) {
    // what has been typed since stays
    const later = Object.entries(now.edits).filter(([k, v]) => v !== draft[k as keyof Draft]);
    put(key, { id, edits: Object.fromEntries(later), sent: null, unsure: null });
  }
  return id;
}
