import { beforeEach, describe, expect, test, vi } from "vitest";
import type { Command, ErrorCode, ErrorDetails, Event, Profile, ProfilesSaveCommand } from "../../lib/ws/protocol";
import { LIMIT_MS, request } from "./request";
import { initialView, useEngine } from "./store";

beforeEach(() => useEngine.setState({ ...initialView, conn: "open" }));

const view = () => useEngine.getState();
const apply = (e: Event) => view().apply(e);
const sends = () => vi.fn((_cmd: Command) => true);
const failure = (code: ErrorCode, details?: ErrorDetails): Event =>
  details ? { type: "error", code, details, debug: "d" } : { type: "error", code, debug: "d" };

const profile = (id: string, more: Partial<Profile> = {}): Profile => ({
  id,
  name: id,
  note: "",
  mode: "all",
  names: [],
  answer_model: null,
  files: [],
  tokens: 0,
  ...more,
});
const profiles = (items: Profile[], active_id: string | null = null): Event => ({
  type: "profiles.state",
  items,
  active_id,
});
const settings = (languages: ("ru" | "uk" | "en")[]): Event => ({
  type: "settings.state",
  stt_provider: "gladia",
  stt_languages: languages as ["ru"],
  answer_model: "a",
  detector_model: "d",
  screen_model: "s",
  overlay_size: "medium",
});
const file = (id: string, name: string) => ({ id, name, tokens: 1, images: 0, problem: null });
const save: Omit<ProfilesSaveCommand, "id"> = {
  type: "profiles.save",
  name: "Новый",
  note: "",
  mode: "all",
  names: [],
  answer_model: null,
};

describe("a command and the event that answers it", () => {
  test("it waits from the sending to the answer", async () => {
    const send = sends();
    const reply = request(send, { type: "settings.set", overlay_size: "small" });
    expect(send).toHaveBeenCalledWith({ type: "settings.set", overlay_size: "small" });
    expect(view().pending).toHaveLength(1);
    apply(settings(["ru"]));
    expect(view().pending).toEqual([]);
    expect(await reply).toEqual({ ok: true });
  });

  test("an error ends it, and the main window has it to show", async () => {
    const reply = request(sends(), { type: "settings.set", overlay_size: "small" });
    apply(failure("SETTINGS_SAVE_FAILED"));
    expect(await reply).toEqual({ ok: false, error: { code: "SETTINGS_SAVE_FAILED" } });
    expect(view().actionError).toEqual({ code: "SETTINGS_SAVE_FAILED" });
    expect(view().error).toBeNull(); // that one is for the overlay
  });

  test("a command that was not sent ends at once", async () => {
    const reply = request(() => false, { type: "models.refresh" });
    expect(view().pending).toEqual([]);
    expect(view().actionError).toBe("noConnection");
    expect(await reply).toEqual({ ok: false, error: "noConnection" });
  });

  test("a lost connection ends everything", async () => {
    const replies = [
      request(sends(), { type: "models.refresh" }),
      request(sends(), { type: "profiles.delete", id: "p" }),
    ];
    view().setConn("closed");
    expect(view().pending).toEqual([]);
    expect(view().actionError).toBe("noConnection");
    for (const r of await Promise.all(replies)) expect(r).toEqual({ ok: false, error: "noConnection" });
  });

  test("a connection that comes back leaves the last error alone", () => {
    void request(() => false, { type: "models.refresh" });
    view().setConn("connecting");
    view().setConn("open");
    expect(view().actionError).toBe("noConnection");
  });

  test("the next command takes the old error away, a file does not", () => {
    void request(() => false, { type: "models.refresh" });
    void request(sends(), { type: "profiles.add_file", id: "p", name: "a.txt", data: "QQ==" });
    expect(view().actionError).toBe("noConnection");
    void request(sends(), { type: "models.refresh" });
    expect(view().actionError).toBeNull();
  });

  test("neither the key nor the content of a file stays in memory", () => {
    const send = sends();
    void request(send, { type: "keys.set", provider: "anthropic", key: "secret-123" });
    void request(send, { type: "profiles.add_file", id: "p", name: "a.txt", data: "Y29udGVudA==" });
    expect(send.mock.calls.map(([c]) => c)).toMatchObject([{ key: "secret-123" }, { data: "Y29udGVudA==" }]);
    expect(JSON.stringify(view().pending)).not.toMatch(/secret-123|Y29udGVudA/);
  });

  test("keys: saved, refused, checked", async () => {
    const saved = request(sends(), { type: "keys.set", provider: "anthropic", key: "k" });
    const checked = request(sends(), { type: "keys.check", provider: "anthropic" });
    const state = { type: "keys.state", soniox: false, gladia: false, anthropic: true } as const;
    apply({ ...state, verdicts: [{ provider: "gladia", ok: true, at: 1 }] }); // news about another key
    expect(view().pending).toHaveLength(2);
    apply({ ...state, verdicts: [], changed: "anthropic" });
    expect(await saved).toEqual({ ok: true });
    apply({ type: "keys.checked", provider: "gladia", ok: true }); // the answer to somebody else
    expect(view().pending).toHaveLength(1);
    apply({ type: "keys.checked", provider: "anthropic", ok: false, code: "LLM_BAD_KEY" });
    expect(await checked).toEqual({ ok: true }); // answered: what the answer is, `keyCheck` tells
    expect(view().actionError).toBeNull();

    const refused = request(sends(), { type: "keys.set", provider: "gladia", key: "k" });
    apply(failure("KEY_SAVE_FAILED", { provider: "gladia" }));
    expect(await refused).toMatchObject({ ok: false, error: { code: "KEY_SAVE_FAILED" } });
  });

  test("models.refresh ends with the list or with an error about Claude", async () => {
    const good = request(sends(), { type: "models.refresh" });
    apply({ type: "models.state", items: [] });
    expect(await good).toEqual({ ok: true });
    const bad = request(sends(), { type: "models.refresh" });
    apply(failure("LLM_NETWORK", { provider: "anthropic" }));
    expect(await bad).toMatchObject({ ok: false });
    expect(view().actionError).toMatchObject({ code: "LLM_NETWORK" });
  });

  test("a new profile: its id comes with the answer", async () => {
    apply(profiles([profile("p1")]));
    const reply = request(sends(), { ...save, id: null });
    apply(profiles([profile("p1")], "p1")); // the selected profile has been read after the start
    expect(view().pending).toHaveLength(1);
    apply(profiles([profile("p1"), profile("p2", { name: "Новый" })], "p1"));
    expect(await reply).toEqual({ ok: true, profileId: "p2" });
  });

  test("a new profile ends only the oldest command that can have made it", async () => {
    apply(profiles([profile("p1")]));
    const copied = request(sends(), { type: "profiles.duplicate", id: "p1" });
    const saved = request(sends(), { ...save, id: null });
    const copy = profile("p2", { name: "p1 — копия" });
    apply(profiles([profile("p1"), copy]));
    expect(await copied).toEqual({ ok: true, profileId: "p2" });
    expect(view().pending.map((p) => p.cmd.type)).toEqual(["profiles.save"]);
    apply(profiles([profile("p1"), copy, profile("p3", { name: "Новый" })]));
    expect(await saved).toEqual({ ok: true, profileId: "p3" });
  });

  test("a save is not ended by a new profile with other fields", async () => {
    const saved = request(sends(), { ...save, id: null });
    const second = request(sends(), { ...save, id: null, name: "Второй" });
    apply(profiles([profile("x", { name: "Второй" })]));
    expect(await second).toEqual({ ok: true, profileId: "x" });
    expect(view().pending).toHaveLength(1);
    apply(profiles([profile("x", { name: "Второй" }), profile("y", { name: "Новый" })]));
    expect(await saved).toEqual({ ok: true, profileId: "y" });
  });

  test("a command without an answer does not wait for ever", async () => {
    vi.useFakeTimers();
    try {
      const reply = request(sends(), { type: "models.refresh" });
      const file = request(sends(), { type: "profiles.add_file", id: "p", name: "a.pdf", data: "" });
      const done = request(sends(), { type: "settings.set", overlay_size: "small" });
      apply(settings(["ru"]));
      vi.advanceTimersByTime(LIMIT_MS - 1);
      expect(view().pending).toHaveLength(2);
      vi.advanceTimersByTime(1);
      expect(view().pending).toEqual([]);
      expect(await reply).toEqual({ ok: false, error: "noAnswer" });
      expect(await file).toEqual({ ok: false, error: "noAnswer" });
      expect(await done).toEqual({ ok: true });
      expect(view().actionError).toBe("noAnswer");
    } finally {
      vi.useRealTimers();
    }
  });

  test("a send that throws is a command that was not sent", async () => {
    const reply = request(
      () => {
        throw new Error("InvalidStateError");
      },
      { type: "models.refresh" },
    );
    expect(await reply).toEqual({ ok: false, error: "noConnection" });
    expect(view().pending).toEqual([]);
  });

  test("commands on profiles are recognised by what they change", async () => {
    const files = [file("f1", "a.txt")];
    apply(profiles([profile("p1", { files }), profile("p2")]));
    const ended: string[] = [];
    const run = (name: string, cmd: Command) => void request(sends(), cmd).then(() => ended.push(name));
    const settle = async (e: Event) => {
      apply(e);
      await Promise.resolve();
      await Promise.resolve();
      return ended.splice(0);
    };
    run("rename", { ...save, id: "p1" });
    run("duplicate", { type: "profiles.duplicate", id: "p1" });
    run("select", { type: "profiles.select", id: "p1" });
    run("remove file", { type: "profiles.remove_file", id: "p1", file_id: "f1" });
    run("add file", { type: "profiles.add_file", id: "p1", name: "b.txt", data: "" });
    run("delete", { type: "profiles.delete", id: "p2" });
    const p2 = profile("p2");
    const copy = profile("p3");
    const renamed = { name: "Новый" };
    expect(await settle(profiles([profile("p1", { files }), p2]))).toEqual([]);
    expect(await settle(profiles([profile("p1", { ...renamed, files }), p2]))).toEqual(["rename"]);
    expect(await settle(profiles([profile("p1", { ...renamed, files }), p2, copy]))).toEqual(["duplicate"]);
    expect(await settle(profiles([profile("p1", { ...renamed, files }), p2, copy], "p1"))).toEqual(["select"]);
    expect(await settle(profiles([profile("p1", renamed), p2, copy], "p1"))).toEqual(["remove file"]);
    const added = profile("p1", { ...renamed, files: [file("f2", "b.txt")] });
    expect(await settle(profiles([added, p2, copy], "p1"))).toEqual(["add file"]);
    expect(await settle(profiles([added, copy], "p1"))).toEqual(["delete"]);
  });

  test("an error with a file belongs to the file, not to the window", async () => {
    const sent = request(sends(), { type: "profiles.add_file", id: "p", name: "a.pdf", data: "" });
    const other = request(sends(), { type: "profiles.delete", id: "q" });
    apply(failure("FILE_PASSWORD", { file: "a.pdf" }));
    expect(await sent).toMatchObject({ ok: false, error: { code: "FILE_PASSWORD" } });
    expect(view().actionError).toBeNull();
    expect(view().pending).toHaveLength(1);
    apply(failure("PROFILE_NOT_FOUND"));
    expect(await other).toMatchObject({ ok: false, error: { code: "PROFILE_NOT_FOUND" } });
    expect(view().actionError).toMatchObject({ code: "PROFILE_NOT_FOUND" });
  });

  test("a selection that could not be saved ends too", async () => {
    const reply = request(sends(), { type: "profiles.select", id: null });
    apply(failure("SETTINGS_SAVE_FAILED"));
    expect(await reply).toMatchObject({ ok: false });
  });

  const addFile = { type: "profiles.add_file", id: "p", name: "a.pdf", data: "" } as const;

  test("a rejected message ends the change of settings: the engine answers those in order", async () => {
    const saved = request(sends(), { ...save, id: null });
    void request(sends(), addFile);
    void request(sends(), { type: "keys.check", provider: "gladia" });
    const set = request(sends(), { type: "settings.set", answer_model: "gone" });
    apply(failure("BAD_MESSAGE"));
    expect(await set).toMatchObject({ ok: false, error: { code: "BAD_MESSAGE" } });
    expect(view().pending.map((p) => p.cmd.type)).toEqual(["profiles.save", "profiles.add_file", "keys.check"]);
    expect(view().actionError).toMatchObject({ code: "BAD_MESSAGE" });
    expect(view().error).toBeNull();
    apply(profiles([profile("x", { name: "Новый" })]));
    expect(await saved).toEqual({ ok: true, profileId: "x" });
  });

  test("otherwise it ends what has something of the user's in it, which may be too long", async () => {
    const saved = request(sends(), { ...save, id: null });
    const added = request(sends(), addFile);
    void request(sends(), { type: "models.refresh" });
    apply(failure("BAD_MESSAGE"));
    for (const r of [await saved, await added]) expect(r).toMatchObject({ ok: false, error: { code: "BAD_MESSAGE" } });
    expect(view().pending.map((p) => p.cmd.type)).toEqual(["models.refresh"]);
  });

  test("a rejected file ends the file only", async () => {
    void request(sends(), { type: "settings.set", overlay_size: "small" });
    const added = request(sends(), addFile);
    apply(failure("BAD_MESSAGE", { file: "a.pdf" }));
    expect(await added).toMatchObject({ ok: false });
    expect(view().pending.map((p) => p.cmd.type)).toEqual(["settings.set"]);
    expect(view().actionError).toBeNull();
  });

  test("a rejected message that none of them can have caused is an error of the overlay", () => {
    void request(sends(), { type: "models.refresh" });
    apply(failure("BAD_MESSAGE"));
    expect(view().pending).toHaveLength(1);
    expect(view().error?.code).toBe("BAD_MESSAGE");
    expect(view().actionError).toBeNull();
  });

  test("without a command under way a rejected message stays an error of the overlay", () => {
    apply(failure("BAD_MESSAGE"));
    expect(view().error?.code).toBe("BAD_MESSAGE");
    expect(view().actionError).toBeNull();
  });
});
