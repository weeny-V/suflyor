import { fireEvent, render, screen } from "@testing-library/react";
import { expect, test, vi } from "vitest";
import { RadioGroup } from "./RadioGroup";

test("segments are still radio buttons with their names", () => {
  const onChange = vi.fn();
  render(
    <RadioGroup
      label="Размер"
      options={[
        ["a", "Один"],
        ["b", "Два"],
      ]}
      value="a"
      onChange={onChange}
    />,
  );
  expect((screen.getByRole("radio", { name: "Один" }) as HTMLInputElement).checked).toBe(true);
  fireEvent.click(screen.getByRole("radio", { name: "Два" }));
  expect(onChange).toHaveBeenCalledWith("b");
});
