import { fireEvent } from "@testing-library/react";
import { expect, test } from "vitest";
import { blockStrayDrops, blockSystemWindows } from "./noSystemWindows";

test.each(["contextMenu", "dragStart"] as const)(
  "%s is cancelled anywhere in the page, text fields included",
  (name) => {
    blockSystemWindows();
    const field = document.body.appendChild(document.createElement("input"));
    expect(fireEvent[name](field)).toBe(false); // false: the default action was prevented
    expect(fireEvent[name](document.body)).toBe(false);
    expect(fireEvent.mouseDown(field)).toBe(true); // dragging the window starts with it
  },
);

test("a middle click does not start autoscroll, which has its own cursor", () => {
  blockSystemWindows();
  expect(fireEvent.mouseDown(document.body, { button: 1 })).toBe(false);
  expect(fireEvent.mouseDown(document.body, { button: 0 })).toBe(true);
});

test("a file dropped past the drop area does not open in place of the page", () => {
  blockStrayDrops();
  const files = { types: ["Files"], dropEffect: "copy" };
  expect(fireEvent.dragOver(document.body, { dataTransfer: files })).toBe(false);
  expect(files.dropEffect).toBe("none"); // the pointer shows that it cannot be dropped here
  expect(fireEvent.drop(document.body, { dataTransfer: files })).toBe(false);
});

test("a link dropped outside a text field does not replace the page; into a field it goes as text", () => {
  blockStrayDrops();
  const link = () => ({ types: ["text/uri-list", "text/plain"], dropEffect: "link" });
  const add = (tag: string, type?: string) => {
    const e = document.body.appendChild(document.createElement(tag));
    if (type) e.setAttribute("type", type);
    return e;
  };
  for (const target of [document.body, add("button"), add("input", "radio"), add("input", "checkbox")]) {
    expect(fireEvent.dragOver(target, { dataTransfer: link() })).toBe(false);
    expect(fireEvent.drop(target, { dataTransfer: link() })).toBe(false);
  }
  for (const target of [add("input", "text"), add("input", "password"), add("textarea")]) {
    expect(fireEvent.drop(target, { dataTransfer: link() })).toBe(true);
    expect(fireEvent.drop(target, { dataTransfer: { types: ["Files"], dropEffect: "copy" } })).toBe(false);
  }
});

test("the drop area itself is left alone", () => {
  blockStrayDrops();
  const area = document.body.appendChild(document.createElement("div"));
  area.addEventListener("dragover", (e) => e.preventDefault());
  const files = { types: ["Files"], dropEffect: "copy" };
  fireEvent.dragOver(area, { dataTransfer: files });
  expect(files.dropEffect).toBe("copy");
});
