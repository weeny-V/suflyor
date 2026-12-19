import { create } from "zustand";
import type { uploadProblemText } from "../../ui/strings";
import type { ActionError } from "../engine/pending";
import { request, type Send } from "../engine/request";
import { useEngine } from "../engine/store";

/** The limit of the engine. In base64 such a file still fits into one message (30 MiB);
 * a larger message would cut the connection. */
export const MAX_FILE_BYTES = 20 * 1024 * 1024;

export type UploadProblem = ActionError | keyof typeof uploadProblemText;
/** A file on its way to a profile, or one that has not got there. An added one is in the profile. */
export type Upload = {
  id: number;
  profileId: string;
  name: string;
  /** With the name they tell whether the same file is dropped again. */
  size?: number;
  modified?: number;
  state: "waiting" | "sending" | "failed";
  problem?: UploadProblem;
};

/** Outside the components: files go on when the user leaves the editor. */
export const useUploads = create<{ items: Upload[] }>()(() => ({ items: [] }));

/** `file` is a handle: the content is read when its turn comes. */
type Job = { id: number; profileId: string; name: string; file: File; send: Send };
const queue: Job[] = [];
let running = false;
let lastId = 0;

const change = (f: (items: Upload[]) => Upload[]) => useUploads.setState((s) => ({ items: f(s.items) }));
const update = (id: number, patch: Partial<Upload>) =>
  change((items) => items.map((u) => (u.id === id ? { ...u, ...patch } : u)));

/** Some file is not in its profile yet. */
export const isUploading = (items: Upload[]) => items.some((u) => u.state !== "failed");

export function forgetUpload(id: number): void {
  change((items) => items.filter((u) => u.id !== id));
}

/** Files and folders that the user has dropped or picked. */
export function addFiles(send: Send, profileId: string, files: File[], folders: string[]): void {
  const profile = useEngine.getState().profiles.items.find((p) => p.id === profileId);
  const inProfile = new Set(profile?.files.map((f) => f.name));
  // half of a surrogate pair is allowed in a file name, but not in a message
  for (const folder of folders) enqueue({ profileId, name: folder.toWellFormed() }, "folder");
  for (const file of files) {
    const name = file.name.toWellFormed();
    let problem: UploadProblem | undefined;
    if (inProfile.has(name)) problem = "alreadyThere";
    else if (file.size > MAX_FILE_BYTES) problem = { code: "FILE_TOO_BIG" };
    else if (file.size === 0) problem = { code: "FILE_EMPTY" };
    const id = enqueue({ profileId, name, size: file.size, modified: file.lastModified }, problem);
    if (id !== null) queue.push({ id, profileId, name, file, send });
  }
  void run();
}

/** Adds a row. Gives its id if the file is to be sent: not if something is wrong with it, or
 * if this very file is on its way already. */
function enqueue(file: Omit<Upload, "id" | "state" | "problem">, problem?: UploadProblem): number | null {
  const same = (u: Upload) => u.profileId === file.profileId && u.name === file.name;
  const going = useUploads.getState().items.find((u) => same(u) && u.state !== "failed");
  if (going && going.size === file.size && going.modified === file.modified) return null;
  const wrong = going ? "onItsWay" : problem;
  const id = ++lastId;
  const row: Upload = wrong ? { ...file, id, state: "failed", problem: wrong } : { ...file, id, state: "waiting" };
  change((items) => [...items.filter((u) => !same(u) || u === going), row]);
  return wrong ? null : id;
}

/** One file after another, so that only one is in memory. */
async function run(): Promise<void> {
  if (running) return;
  running = true;
  try {
    for (let job = queue.shift(); job; job = queue.shift()) await upload(job);
  } finally {
    running = false;
  }
}

async function upload({ id, profileId, name, file, send }: Job): Promise<void> {
  // the profile may be deleted at any time
  const wanted = () => {
    const exists = useEngine.getState().profiles.items.some((p) => p.id === profileId);
    if (!exists) forgetUpload(id);
    return exists && useUploads.getState().items.some((u) => u.id === id);
  };
  if (!wanted()) return;
  update(id, { state: "sending" });
  let data: string;
  try {
    data = await readBase64(file);
  } catch {
    update(id, { state: "failed", problem: { code: "FILE_BROKEN" } });
    return;
  }
  if (!wanted()) return;
  const outcome = await request(send, { type: "profiles.add_file", id: profileId, name, data });
  if (outcome.ok) forgetUpload(id);
  else if (wanted()) update(id, { state: "failed", problem: outcome.error });
}

/** The browser reads and encodes outside the thread of the window. */
function readBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const url = reader.result as string; // data:<type>;base64,<content>
      resolve(url.slice(url.indexOf(",") + 1));
    };
    reader.onerror = () => reject(reader.error ?? new Error("cannot read the file"));
    reader.readAsDataURL(file);
  });
}
