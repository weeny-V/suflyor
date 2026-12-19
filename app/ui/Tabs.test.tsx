import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, test } from "vitest";
import { useState } from "react";
import { TabList, TabPanels } from "./Tabs";

afterEach(cleanup);

const tabs = [
  { id: "a", title: "Первая", content: <input aria-label="поле" /> },
  { id: "b", title: "Вторая", content: <p>два</p> },
  { id: "c", title: "Третья", content: <p>три</p> },
];
function Page({ initial }: { initial: string }) {
  const [chosen, setChosen] = useState(initial);
  return (
    <>
      <TabList label="Разделы" tabs={tabs} chosen={chosen} onChoose={setChosen} idPrefix="p" />
      <TabPanels tabs={tabs} chosen={chosen} idPrefix="p" />
    </>
  );
}
const tab = (name: string) => screen.getByRole("tab", { name });
const selected = () => screen.getByRole("tab", { selected: true }).textContent;

test("one tab is shown, its panel carries its name", () => {
  render(<Page initial="b" />);
  expect(screen.getByRole("tablist", { name: "Разделы" }).getAttribute("aria-orientation")).toBe("vertical");
  expect(selected()).toBe("Вторая");
  expect(screen.getByRole("tabpanel", { name: "Вторая" }).textContent).toBe("два");
  expect(screen.getAllByRole("tabpanel")).toHaveLength(1);
});

test("arrows, Home and End move along the tabs, only the chosen one is in the Tab order", () => {
  render(<Page initial="a" />);
  const press = (key: string) => fireEvent.keyDown(document.activeElement!, { key });
  tab("Первая").focus();
  press("ArrowRight");
  expect(selected()).toBe("Вторая");
  expect(document.activeElement).toBe(tab("Вторая"));
  press("End");
  expect(selected()).toBe("Третья");
  press("ArrowRight");
  expect(selected()).toBe("Первая");
  press("ArrowLeft");
  expect(selected()).toBe("Третья");
  press("Home");
  expect(selected()).toBe("Первая");
  press("ArrowUp");
  expect(selected()).toBe("Третья");
  press("ArrowDown");
  expect(selected()).toBe("Первая");
  expect(document.activeElement).toBe(tab("Первая"));
  expect(screen.getAllByRole("tab").map((t) => t.tabIndex)).toEqual([0, -1, -1]);
});

test("what was typed in a tab is still there after a look at another one", () => {
  render(<Page initial="a" />);
  fireEvent.change(screen.getByLabelText("поле"), { target: { value: "черновик" } });
  fireEvent.click(tab("Вторая"));
  expect(screen.queryByRole("textbox")).toBeNull();
  fireEvent.click(tab("Первая"));
  expect((screen.getByRole("textbox") as HTMLInputElement).value).toBe("черновик");
});
