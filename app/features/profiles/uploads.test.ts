import { act, waitFor } from "@testing-library/react";
import { beforeEach, expect, test, vi } from "vitest";
import type { Command } from "../../lib/ws/protocol";
import { useEngine } from "../engine/store";
import { apply, file, mockSend, profile, profilesState, resetStores, settleStores } from "./testing";
import { addFiles, MAX_FILE_BYTES, useUploads } from "./uploads";

beforeEach(async () => {
  await settleStores();
  resetStores([profile("p")]);
});

const rows = () => useUploads.getState().items.map((u) => [u.name, u.state]);
const text = (name: string, content = "привет") => new File([content], name);
const sent = (send: ReturnType<typeof mockSend>) =>
  send.mock.calls.map(([c]) => c as Extract<Command, { type: "profiles.add_file" }>);

test("a file goes out in base64 and leaves the queue when the engine has it", async () => {
  const send = mockSend();
  addFiles(send, "p", [text("cv.txt")], []);
  expect(rows()).toEqual([["cv.txt", "sending"]]);
  await waitFor(() => expect(send).toHaveBeenCalledTimes(1));
  const data = btoa(String.fromCharCode(...new TextEncoder().encode("привет")));
  expect(sent(send)).toEqual([{ type: "profiles.add_file", id: "p", name: "cv.txt", data }]);
  await profilesState([profile("p", { files: [file("cv.txt")] })]);
  expect(rows()).toEqual([]);
});

test("one file at a time is read and sent", async () => {
  const send = mockSend();
  const read = vi.spyOn(FileReader.prototype, "readAsDataURL");
  addFiles(send, "p", [text("1.txt"), text("2.txt"), text("3.txt")], []);
  await waitFor(() => expect(send).toHaveBeenCalledTimes(1));
  expect(read).toHaveBeenCalledTimes(1);
  expect(rows()).toEqual([
    ["1.txt", "sending"],
    ["2.txt", "waiting"],
    ["3.txt", "waiting"],
  ]);
  await profilesState([profile("p", { files: [file("1.txt")] })]);
  await waitFor(() => expect(send).toHaveBeenCalledTimes(2));
  // the second one fails: the third still goes
  await apply({ type: "error", code: "FILE_BROKEN", details: { file: "2.txt" }, debug: "" });
  await waitFor(() => expect(send).toHaveBeenCalledTimes(3));
  await profilesState([profile("p", { files: [file("1.txt"), file("3.txt")] })]);
  expect(sent(send).map((c) => c.name)).toEqual(["1.txt", "2.txt", "3.txt"]);
  expect(useUploads.getState().items).toMatchObject([
    { name: "2.txt", state: "failed", problem: { code: "FILE_BROKEN" } },
  ]);
  read.mockRestore();
});

test("file over 20 MB is refused before sending", async () => {
  const send = mockSend();
  const read = vi.spyOn(FileReader.prototype, "readAsDataURL");
  const big = text("big.pdf");
  Object.defineProperty(big, "size", { value: MAX_FILE_BYTES + 1 });
  addFiles(send, "p", [big, text("empty.txt", "")], ["Документы"]);
  expect(useUploads.getState().items).toMatchObject([
    { name: "Документы", state: "failed", problem: "folder" },
    { name: "big.pdf", state: "failed", problem: { code: "FILE_TOO_BIG" } },
    { name: "empty.txt", state: "failed", problem: { code: "FILE_EMPTY" } },
  ]);
  await act(async () => {});
  expect(read).not.toHaveBeenCalled();
  expect(send).not.toHaveBeenCalled();
  read.mockRestore();
});

test("a file of exactly 20 MB is sent", async () => {
  const send = mockSend();
  const full = text("full.pdf");
  Object.defineProperty(full, "size", { value: MAX_FILE_BYTES });
  addFiles(send, "p", [full], []);
  await waitFor(() => expect(send).toHaveBeenCalledTimes(1));
});

test("the same file dropped again does not go twice", async () => {
  const send = mockSend();
  useEngine.setState({ profiles: { items: [profile("p", { files: [file("old.pdf")] })], activeId: null } });
  const cv = text("cv.txt");
  addFiles(send, "p", [cv, text("old.pdf")], []);
  addFiles(send, "p", [cv], []);
  expect(rows()).toEqual([
    ["cv.txt", "sending"],
    ["old.pdf", "failed"],
  ]);
  expect(useUploads.getState().items[1].problem).toBe("alreadyThere");
  await waitFor(() => expect(send).toHaveBeenCalledTimes(1)); // the queue is free for the next test
});

test("another file with the name of one on its way is refused with a message", async () => {
  const send = mockSend();
  const first = new File(["x"], "cv.pdf", { lastModified: 1 });
  addFiles(send, "p", [first], []);
  addFiles(send, "p", [new File(["other"], "cv.pdf", { lastModified: 1 })], []);
  addFiles(send, "p", [new File(["y"], "cv.pdf", { lastModified: 2 })], []);
  expect(useUploads.getState().items).toMatchObject([
    { name: "cv.pdf", state: "sending" },
    { name: "cv.pdf", state: "failed", problem: "onItsWay" }, // one message, not two
  ]);
  await waitFor(() => expect(send).toHaveBeenCalledTimes(1));
  await profilesState([profile("p", { files: [file("cv.pdf")] })]);
  expect(rows()).toEqual([["cv.pdf", "failed"]]);
  expect(send).toHaveBeenCalledTimes(1);
});

test("a send that throws fails the file and the queue goes on", async () => {
  const send = vi.fn((c: Command): boolean => {
    if (c.type === "profiles.add_file" && c.name === "1.txt") throw new Error("InvalidStateError");
    return true;
  });
  addFiles(send, "p", [text("1.txt"), text("2.txt")], []);
  await waitFor(() => expect(send).toHaveBeenCalledTimes(2));
  expect(rows()).toEqual([
    ["1.txt", "failed"],
    ["2.txt", "sending"],
  ]);
});

test("after a failure the same file can be dropped again, in place of the old message", async () => {
  const send = mockSend();
  addFiles(send, "p", [text("cv.txt", "")], []);
  addFiles(send, "p", [text("cv.txt")], []);
  expect(rows()).toEqual([["cv.txt", "sending"]]);
  await waitFor(() => expect(send).toHaveBeenCalledTimes(1));
});

test("a name with half of a character can be sent", async () => {
  const send = mockSend();
  addFiles(send, "p", [text("фото\ud83d.txt")], []);
  await waitFor(() => expect(send).toHaveBeenCalledTimes(1));
  expect(sent(send)[0].name).toBe("фото\ufffd.txt");
});

test("without a connection every file says so and none waits for ever", async () => {
  const send = vi.fn(() => false);
  addFiles(send, "p", [text("1.txt"), text("2.txt")], []);
  await waitFor(() =>
    expect(useUploads.getState().items).toMatchObject([
      { state: "failed", problem: "noConnection" },
      { state: "failed", problem: "noConnection" },
    ]),
  );
  expect(useEngine.getState().actionError).toBeNull();
});

test("a file that cannot be read does not stop the others", async () => {
  const send = mockSend();
  const read = vi.spyOn(FileReader.prototype, "readAsDataURL").mockImplementationOnce(function (this: FileReader) {
    this.dispatchEvent(new ProgressEvent("error"));
  });
  addFiles(send, "p", [text("gone.txt"), text("2.txt")], []);
  await waitFor(() => expect(send).toHaveBeenCalledTimes(1));
  expect(useUploads.getState().items[0]).toMatchObject({ name: "gone.txt", problem: { code: "FILE_BROKEN" } });
  read.mockRestore();
});

test("the files of a deleted profile are dropped", async () => {
  const send = mockSend();
  addFiles(send, "p", [text("1.txt"), text("2.txt")], []);
  await waitFor(() => expect(send).toHaveBeenCalledTimes(1));
  await profilesState([]);
  await apply({ type: "error", code: "PROFILE_NOT_FOUND", details: { file: "1.txt" }, debug: "" });
  await act(async () => {});
  expect(send).toHaveBeenCalledTimes(1);
  expect(rows()).toEqual([]);
});
