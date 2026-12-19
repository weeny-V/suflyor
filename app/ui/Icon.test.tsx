import { render } from "@testing-library/react";
import { expect, test } from "vitest";
import { Icon } from "./Icon";

test("an icon is a picture next to words and is not read out", () => {
  const { container } = render(<Icon name="file" />);
  expect(container.querySelector("svg")?.getAttribute("aria-hidden")).toBe("true");
});
