import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { Dropdown } from "./Dropdown";

afterEach(cleanup);

const options = [
  { value: "a", label: "Альфа", hint: "первая" },
  { value: "b", label: "Бета", hint: "вторая" },
  { value: "c", label: "Гамма" },
];
const setup = (value = "b") => {
  const onChange = vi.fn();
  render(<Dropdown label="Модель" options={options} value={value} onChange={onChange} />);
  const box = screen.getByRole("combobox", { name: /Модель/ });
  box.focus();
  return { onChange, box, press: (key: string) => fireEvent.keyDown(box, { key }) };
};
/** The option that Enter would choose. */
const active = (box: HTMLElement) =>
  document.getElementById(box.getAttribute("aria-activedescendant") ?? "")?.textContent;

test("shows the chosen option and its hint, the list is closed", () => {
  const { box } = setup();
  expect(screen.getByRole("combobox", { name: "Модель Бета" })).toBe(box);
  expect(screen.getByText("вторая")).toBeTruthy();
  expect(box.getAttribute("aria-expanded")).toBe("false");
  expect(screen.queryByRole("listbox")).toBeNull();
});

test("the mouse: open, choose, closed again", () => {
  const { onChange, box } = setup();
  fireEvent.click(box);
  expect(screen.getAllByRole("option")).toHaveLength(3);
  expect(screen.getByRole("option", { selected: true }).textContent).toContain("Бета");
  fireEvent.click(screen.getByRole("option", { name: /Гамма/ }));
  expect(onChange.mock.calls).toEqual([["c"]]);
  expect(screen.queryByRole("listbox")).toBeNull();
});

test("the keyboard: nothing is chosen until Enter", () => {
  const { onChange, box, press } = setup();
  press("ArrowDown");
  expect(active(box)).toContain("Бета");
  press("ArrowDown");
  press("ArrowDown"); // already the last one
  expect(active(box)).toContain("Гамма");
  press("Home");
  expect(active(box)).toContain("Альфа");
  expect(onChange).not.toHaveBeenCalled();
  press("Enter");
  expect(onChange.mock.calls).toEqual([["a"]]);
  expect(screen.queryByRole("listbox")).toBeNull();
  expect(document.activeElement).toBe(box);
});

test("Escape and leaving the field close the list without a choice", () => {
  const { onChange, box, press } = setup();
  press("Enter");
  press("End");
  press("Escape");
  expect(screen.queryByRole("listbox")).toBeNull();
  press(" ");
  expect(screen.getByRole("listbox")).toBeTruthy();
  fireEvent.blur(box);
  expect(screen.queryByRole("listbox")).toBeNull();
  expect(onChange).not.toHaveBeenCalled();
});

test("choosing what is already chosen changes nothing", () => {
  const { onChange, press } = setup();
  press("Enter");
  press("Enter");
  expect(onChange).not.toHaveBeenCalled();
});

test("a browser whose scrollIntoView returns a promise does not break the list", () => {
  const scrollIntoView = vi.fn(() => Promise.resolve());
  Object.assign(Element.prototype, { scrollIntoView });
  const { press } = setup();
  press("Enter");
  press("ArrowDown"); // the second effect calls what the first one has returned
  expect(scrollIntoView).toHaveBeenCalledTimes(2);
  press("Escape");
  expect(screen.queryByRole("listbox")).toBeNull();
  delete (Element.prototype as Partial<Element>).scrollIntoView;
});
