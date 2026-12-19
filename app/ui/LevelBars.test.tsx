import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, test } from "vitest";
import { LevelBars } from "./LevelBars";
import { LevelMeter } from "./LevelMeter";

afterEach(cleanup);

test("lights as many of the five bars as the sound is loud", () => {
  const lit = (db: number) => {
    const { container, unmount } = render(<LevelBars db={db} />);
    const n = container.querySelectorAll("i.on").length;
    unmount();
    return n;
  };
  expect([lit(-120), lit(-60), lit(-36), lit(0)]).toEqual([0, 0, 2, 5]);
});

test("says the level like the wide meter does", () => {
  render(<LevelBars db={-30.4} />);
  expect(screen.getByRole("meter", { name: "Громкость звука" }).getAttribute("aria-valuenow")).toBe("-30");
});

test("the wide meter says what it measures", () => {
  render(<LevelMeter db={-30.4} />);
  expect(screen.getByRole("meter", { name: "Громкость звука" }).getAttribute("aria-valuenow")).toBe("-30");
});
