import { fireEvent } from "@testing-library/react";
import { expect, test } from "vitest";
import { blockSystemWindows } from "./noSystemWindows";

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
