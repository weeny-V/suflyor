import { act } from "@testing-library/react";
import { vi } from "vitest";
import type { Command, Event, Profile, ProfileFile } from "../../lib/ws/protocol";
import { initialView, useEngine } from "../engine/store";
import { useEditing } from "./editing";
import { useUploads } from "./uploads";

export const file = (name: string, more: Partial<ProfileFile> = {}): ProfileFile => ({
  id: `id of ${name}`,
  name,
  tokens: 3000,
  images: 0,
  problem: null,
  ...more,
});

export const profile = (id: string, more: Partial<Profile> = {}): Profile => ({
  id,
  name: `Профиль ${id}`,
  note: "",
  mode: "all",
  names: [],
  answer_model: null,
  files: [],
  tokens: 0,
  ...more,
});

export function resetStores(items: Profile[] = [], activeId: string | null = null): void {
  useEngine.setState({ ...initialView, conn: "open", profiles: { items, activeId } });
  useUploads.setState({ items: [] });
  useEditing.setState({ items: {} });
}

/** Ends what the test before has left under way: the queue of files lives as long as the page. */
export async function settleStores(): Promise<void> {
  useUploads.setState({ items: [] });
  useEngine.getState().setConn("closed");
  await new Promise((r) => setTimeout(r));
  resetStores();
}

export const apply = (e: Event) => act(async () => useEngine.getState().apply(e));
export const profilesState = (items: Profile[], active_id: string | null = null) =>
  apply({ type: "profiles.state", items, active_id });
export const mockSend = () => vi.fn((_cmd: Command) => true);
