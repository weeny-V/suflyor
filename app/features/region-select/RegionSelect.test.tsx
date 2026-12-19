import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

const shell = vi.hoisted(() => ({
  finishRegion: vi.fn(),
  cancelRegion: vi.fn(),
  start: (): void => {},
  stop: vi.fn(),
}));
vi.mock("../../lib/tauri/engine", () => ({
  finishRegion: shell.finishRegion,
  cancelRegion: shell.cancelRegion,
  onRegionStart: (cb: () => void) => {
    shell.start = cb;
    return shell.stop;
  },
}));

import { RegionSelect } from "./RegionSelect";

const HINT = "Выдели задачу мышкой. Esc — отмена";
const at = (clientX: number, clientY: number, button = 0) => ({
  clientX,
  clientY,
  button,
  pointerId: 1,
  isPrimary: true,
});

beforeEach(() => {
  shell.finishRegion.mockReset().mockResolvedValue(undefined);
  shell.cancelRegion.mockReset().mockResolvedValue(undefined);
  shell.stop.mockReset();
});
afterEach(cleanup);

function open() {
  render(<RegionSelect />);
  return screen.getByTestId("region");
}

/** The selection as the user sees it: [left, top, width, height]. */
function frame(): string[] | null {
  const el = screen.queryByTestId("region-frame");
  return el && [el.style.left, el.style.top, el.style.width, el.style.height];
}

test("tells what to do and how to leave", () => {
  open();
  expect(screen.getByText(HINT)).toBeTruthy();
  expect(frame()).toBeNull();
});

test.each([
  ["down and to the right", [30, 40], [130, 90]],
  ["up and to the left", [130, 90], [30, 40]],
])("a drag %s gives the same rectangle, once", (_, [x1, y1], [x2, y2]) => {
  const area = open();
  fireEvent.pointerDown(area, at(x1!, y1!));
  fireEvent.pointerMove(area, at(x2!, y2!));
  expect(frame()).toEqual(["30px", "40px", "100px", "50px"]);
  expect(shell.finishRegion).not.toHaveBeenCalled();
  fireEvent.pointerUp(area, at(x2!, y2!));
  fireEvent.pointerUp(area, at(x2!, y2!));
  expect(shell.finishRegion.mock.calls).toEqual([[{ x: 30, y: 40, width: 100, height: 50 }]]);
  expect(shell.cancelRegion).not.toHaveBeenCalled();
  expect(frame()).toBeNull();
});

test("the rectangle ends where the button was released, not at the last move", () => {
  const area = open();
  fireEvent.pointerDown(area, at(10, 10));
  fireEvent.pointerMove(area, at(50, 50));
  fireEvent.pointerUp(area, at(110, 60));
  expect(shell.finishRegion).toHaveBeenCalledWith({ x: 10, y: 10, width: 100, height: 50 });
});

// The window is gone as soon as the shell hears of it: were that on the press, the release
// would open a menu in the program below, and that menu is seen in the share.
test("the right button cancels when it is released", () => {
  const area = open();
  fireEvent.pointerDown(area, at(30, 40, 2));
  fireEvent.mouseDown(area, at(30, 40, 2));
  expect(shell.cancelRegion).not.toHaveBeenCalled();
  fireEvent.pointerUp(area, at(30, 40, 2));
  fireEvent.mouseUp(area, at(30, 40, 2));
  fireEvent.contextMenu(area, at(30, 40, 2));
  expect(shell.cancelRegion).toHaveBeenCalledTimes(1);
  expect(shell.finishRegion).not.toHaveBeenCalled();
  expect(frame()).toBeNull();
});

test("the right button cancels a drag too, and the left one then sends nothing", () => {
  const area = open();
  fireEvent.pointerDown(area, at(30, 40));
  fireEvent.pointerMove(area, at(130, 90));
  // with another button held the browser sends no second pointerdown, only mouse events
  fireEvent.mouseDown(area, at(130, 90, 2));
  fireEvent.mouseUp(area, at(130, 90, 2));
  fireEvent.pointerUp(area, at(130, 90));
  expect(shell.cancelRegion).toHaveBeenCalledTimes(1);
  expect(shell.finishRegion).not.toHaveBeenCalled();
  expect(frame()).toBeNull();
});

// While any button is held the browser sends one pointerup only, for the last one released.
test("the right button cancels a drag also when the left one is released first", () => {
  const area = open();
  fireEvent.pointerDown(area, at(30, 40));
  fireEvent.mouseDown(area, at(30, 40));
  fireEvent.pointerMove(area, at(130, 90));
  fireEvent.pointerMove(area, at(130, 90, 2));
  fireEvent.mouseDown(area, at(130, 90, 2));
  expect(frame()).toBeNull();
  expect(shell.cancelRegion).not.toHaveBeenCalled();
  fireEvent.pointerMove(area, at(130, 90));
  fireEvent.mouseUp(area, at(130, 90));
  fireEvent.pointerUp(area, at(130, 90, 2));
  fireEvent.mouseUp(area, at(130, 90, 2));
  fireEvent.contextMenu(area, at(130, 90, 2));
  expect(shell.cancelRegion).toHaveBeenCalledTimes(1);
  expect(shell.finishRegion).not.toHaveBeenCalled();
});

test("only the release of the left button sends the rectangle", () => {
  const area = open();
  fireEvent.pointerDown(area, at(30, 40));
  fireEvent.pointerMove(area, at(130, 90));
  fireEvent.pointerUp(area, at(130, 90, 1));
  expect(shell.finishRegion).not.toHaveBeenCalled();
  expect(frame()).toBeNull();
});

test("the hint does not cover the task while it is being framed", () => {
  const area = open();
  fireEvent.pointerDown(area, at(30, 40));
  fireEvent.pointerMove(area, at(130, 90));
  expect(screen.queryByText(HINT)).toBeNull();
  fireEvent.pointerCancel(area, at(130, 90));
  expect(screen.getByText(HINT)).toBeTruthy();
});

test("a new selection starts without the frame of the last one", () => {
  const area = open();
  fireEvent.pointerDown(area, at(30, 40));
  fireEvent.pointerMove(area, at(130, 90));
  expect(frame()).not.toBeNull();
  act(() => shell.start());
  expect(frame()).toBeNull();
  // the release of that old drag means nothing any more
  fireEvent.pointerUp(area, at(130, 90));
  expect(shell.finishRegion).not.toHaveBeenCalled();
});

test("an interrupted drag clears the frame and sends nothing", () => {
  const area = open();
  fireEvent.pointerDown(area, at(30, 40));
  fireEvent.pointerMove(area, at(130, 90));
  fireEvent.pointerCancel(area, at(130, 90));
  expect(frame()).toBeNull();
  fireEvent.pointerUp(area, at(130, 90));
  expect(shell.finishRegion).not.toHaveBeenCalled();
  expect(shell.cancelRegion).not.toHaveBeenCalled();
});

test("a rectangle the shell did not take ends the selection instead of leaving it open", async () => {
  shell.finishRegion.mockRejectedValue(new Error("no"));
  const area = open();
  fireEvent.pointerDown(area, at(30, 40));
  fireEvent.pointerUp(area, at(130, 90));
  await vi.waitFor(() => expect(shell.cancelRegion).toHaveBeenCalledTimes(1));
});

test("stops listening when it goes away", () => {
  open();
  cleanup();
  expect(shell.stop).toHaveBeenCalledTimes(1);
});

test("the dimming, the frame and the hint take their colours from the tokens", () => {
  const css = readFileSync(resolve(import.meta.dirname, "region.css"), "utf8");
  expect(css).not.toMatch(/#[\da-f]{3,8}\b|rgba?\(|--dim:/i);
  const tokens = readFileSync(resolve(import.meta.dirname, "../../ui/tokens.css"), "utf8");
  const used = [...css.matchAll(/var\((--[\w-]+)\)/g)].map((m) => m[1]!);
  expect(used).toContain("--dim");
  for (const name of used) expect(tokens).toContain(`${name}:`);
});

// The cursor is seen in a screen share although the window is not.
test("the cursor is the arrow, whatever is under it", () => {
  const css = readFileSync(resolve(import.meta.dirname, "region.css"), "utf8");
  const cursors = [...css.matchAll(/cursor:\s*([^;]+);/g)].map((m) => m[1]);
  expect(cursors).toEqual(["default !important"]);
  expect(css).toMatch(/html,\s*body,\s*\.region,\s*\.region \*\s*\{\s*cursor: default !important;/);
});
