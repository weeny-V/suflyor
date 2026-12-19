import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { Confirm } from "./Confirm";

afterEach(cleanup);

test("the focus goes to the harmless answer; Escape gives it and the focus returns", () => {
  const onConfirm = vi.fn();
  const onCancel = vi.fn();
  const before = document.body.appendChild(document.createElement("button"));
  before.focus();
  render(<Confirm question="Удалить?" yes="Удалить" no="Отмена" onConfirm={onConfirm} onCancel={onCancel} />);
  expect(screen.getByRole("alertdialog", { name: "Удалить?" })).toBeTruthy();
  expect(document.activeElement).toBe(screen.getByRole("button", { name: "Отмена" }));
  fireEvent.keyDown(document.activeElement!, { key: "Escape" });
  expect(onCancel).toHaveBeenCalledTimes(1);
  expect(document.activeElement).toBe(before);
  expect(onConfirm).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Удалить" }));
  expect(onConfirm).toHaveBeenCalledTimes(1);
});

test("only a question about deleting has a red answer", () => {
  const props = { question: "?", yes: "Да", no: "Нет", onConfirm: () => {}, onCancel: () => {} };
  const { rerender } = render(<Confirm {...props} />);
  expect(screen.getByRole("button", { name: "Да" }).classList.contains("danger")).toBe(false);
  rerender(<Confirm {...props} danger />);
  expect(screen.getByRole("button", { name: "Да" }).classList.contains("danger")).toBe(true);
});
