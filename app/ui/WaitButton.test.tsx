import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { WaitButton } from "./WaitButton";

afterEach(cleanup);

test("while it waits it keeps the focus and does nothing", () => {
  const onClick = vi.fn();
  const { rerender } = render(<WaitButton onClick={onClick}>Выбрать</WaitButton>);
  const button = screen.getByRole("button", { name: "Выбрать" }) as HTMLButtonElement;
  button.focus();
  fireEvent.click(button);
  rerender(
    <WaitButton waiting onClick={onClick}>
      Выбираю…
    </WaitButton>,
  );
  fireEvent.click(button);
  expect(onClick).toHaveBeenCalledTimes(1);
  expect(button.getAttribute("aria-disabled")).toBe("true");
  expect(button.disabled).toBe(false); // a disabled button loses the focus
  expect(document.activeElement).toBe(button);
});
