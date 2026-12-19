import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import type { Command, Profile } from "../../lib/ws/protocol";
import { useEngine } from "../engine/store";
import { ProfilesSection } from "./ProfilesSection";
import { apply, file, mockSend, profile, profilesState, resetStores, settleStores } from "./testing";

beforeEach(settleStores);
beforeEach(() => void Object.assign(Element.prototype, { scrollIntoView: vi.fn() })); // jsdom has none
afterEach(cleanup);

const button = (name: string | RegExp) => screen.getByRole("button", { name }) as HTMLButtonElement;
const field = (name: string) => screen.getByRole("textbox", { name }) as HTMLInputElement;
/** With the focus, as a real click. */
const click = (b: HTMLElement) => {
  b.focus();
  fireEvent.click(b);
};
const type = (name: string, value: string) => fireEvent.change(field(name), { target: { value } });
const setup = (send = mockSend()) => {
  render(<ProfilesSection send={send} toTop={vi.fn()} />);
  return send;
};
const last = (send: ReturnType<typeof mockSend>) => send.mock.calls.at(-1)?.[0];
const dropArea = () => screen.getByText(/Перетащи файлы сюда/);
const item = (f: File, isDirectory = false) => ({
  kind: "file",
  getAsFile: () => f,
  webkitGetAsEntry: () => ({ isDirectory, name: f.name }),
});
const dropItems = (...items: ReturnType<typeof item>[]) =>
  act(async () => void fireEvent.drop(dropArea(), { dataTransfer: { items, types: ["Files"] } }));
const drop = (...files: File[]) => dropItems(...files.map((f) => item(f)));

describe("the list", () => {
  const two = [profile("a", { name: "Экзамен" }), profile("b", { name: "Собеседование" })];

  test("the selected one is marked, «Без профиля» when there is none", async () => {
    resetStores(two, "b");
    setup();
    const pressed = () =>
      screen
        .getAllByRole("button", { pressed: true })
        .map((b) => b.closest("li")?.textContent)
        .join();
    expect(pressed()).toContain("Собеседование");
    await profilesState(two, null);
    expect(pressed()).toContain("Без профиля — ответы из общих знаний");
  });

  test("choosing «Без профиля» sends null", () => {
    resetStores(two, "b");
    const send = setup();
    fireEvent.click(button(/Выбрать: Без профиля/));
    expect(send.mock.calls).toEqual([[{ type: "profiles.select", id: null }]]);
  });

  test("«Новый профиль» stands above the list", () => {
    resetStores(two);
    setup();
    const order = button("Новый профиль").compareDocumentPosition(screen.getByRole("list"));
    expect(order & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  test("selecting shows that it is under way; pressing the selected one sends nothing", async () => {
    resetStores(two);
    const send = setup();
    const select = button("Выбрать: Экзамен");
    select.focus();
    fireEvent.click(select);
    expect(last(send)).toEqual({ type: "profiles.select", id: "a" });
    expect(select.textContent).toBe("Выбираю…");
    fireEvent.click(select);
    await profilesState(two, "a");
    expect(select.textContent).toBe("Выбрано");
    expect(document.activeElement).toBe(select);
    fireEvent.click(select);
    expect(send).toHaveBeenCalledTimes(1);
  });

  test("a command that failed ends the waiting", async () => {
    resetStores(two);
    setup();
    fireEvent.click(button("Выбрать: Экзамен"));
    await apply({ type: "error", code: "PROFILE_NOT_FOUND", debug: "" });
    expect(button("Выбрать: Экзамен").textContent).toBe("Выбрать");
    expect(useEngine.getState().actionError).toMatchObject({ code: "PROFILE_NOT_FOUND" });
  });

  test("delete asks first", async () => {
    resetStores(two);
    const send = setup();
    const remove = button("Удалить: Экзамен");
    click(remove);
    const question = screen.getByRole("alertdialog", { name: "Удалить профиль «Экзамен» и его файлы?" });
    expect(send).not.toHaveBeenCalled();
    fireEvent.click(within(question).getByRole("button", { name: "Отмена" }));
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(document.activeElement).toBe(button("Удалить: Экзамен"));
    expect(send).not.toHaveBeenCalled();

    fireEvent.click(button("Удалить: Экзамен"));
    fireEvent.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: "Удалить" }));
    expect(send.mock.calls).toEqual([[{ type: "profiles.delete", id: "a" }]]);
    expect(button("Удалить: Экзамен").textContent).toBe("Удаляю…");
    await profilesState([two[1]]);
    expect(screen.queryByText("Экзамен")).toBeNull();
    expect(document.activeElement).toBe(button("Новый профиль")); // the row is gone
  });

  test("duplicating", async () => {
    resetStores(two);
    const send = setup();
    fireEvent.click(button("Дублировать: Экзамен"));
    expect(last(send)).toEqual({ type: "profiles.duplicate", id: "a" });
    expect(button("Дублировать: Экзамен").textContent).toBe("Дублирую…");
    await profilesState([...two, profile("c", { name: "Экзамен — копия" })]);
    expect(screen.getByText("Экзамен — копия")).toBeTruthy();
    expect(button("Дублировать: Экзамен").textContent).toBe("Дублировать");
  });
});

describe("the editor", () => {
  const create = async (send = setup()) => {
    fireEvent.click(button("Новый профиль"));
    type("Название", "Экзамен");
    fireEvent.click(button("Сохранить"));
    return send;
  };

  test("creates a profile then allows files", async () => {
    const send = setup();
    fireEvent.click(button("Новый профиль"));
    expect(document.activeElement).toBe(field("Название"));
    expect(screen.getByText(/Сначала сохрани профиль/)).toBeTruthy();
    expect(button("Добавить файлы").disabled).toBe(true);
    type("Название", "  Экзамен ");
    type("Заметка для ответов", "Отвечай кратко");
    fireEvent.click(button("Сохранить"));
    expect(last(send)).toEqual({
      type: "profiles.save",
      id: null,
      name: "Экзамен",
      note: "Отвечай кратко",
      mode: "all",
      names: [],
      answer_model: null,
    });
    expect(button("Сохраняю…")).toBeTruthy();
    await profilesState([profile("new", { name: "Экзамен", note: "Отвечай кратко" })]);
    expect(button("Сохранить")).toBeTruthy();
    expect(button("Добавить файлы").disabled).toBe(false);
    expect(screen.queryByText(/Сначала сохрани профиль/)).toBeNull();
    await drop(new File(["x"], "a.txt"));
    await waitFor(() => expect(last(send)).toMatchObject({ type: "profiles.add_file", id: "new" }));
  });

  test("a new profile is not selected by itself: it says so and offers to", async () => {
    const send = await create();
    const created = [profile("new", { name: "Экзамен" })];
    await profilesState(created);
    expect(screen.getByText(/ещё не выбран/)).toBeTruthy();
    fireEvent.click(button("Выбрать этот профиль"));
    expect(last(send)).toEqual({ type: "profiles.select", id: "new" });
    await profilesState(created, "new");
    expect(screen.queryByText(/ещё не выбран/)).toBeNull();
    expect(document.activeElement?.textContent).toContain("Профиль выбран");
  });

  test("the name is needed", () => {
    const send = setup();
    fireEvent.click(button("Новый профиль"));
    type("Название", "   ");
    fireEvent.click(button("Сохранить"));
    expect(send).not.toHaveBeenCalled();
    expect(screen.getByText("Впиши название")).toBeTruthy();
    expect(document.activeElement).toBe(field("Название"));
  });

  test("only-me requires a name", () => {
    const send = setup();
    fireEvent.click(button("Новый профиль"));
    type("Название", "Экзамен");
    expect(screen.queryByRole("textbox", { name: "Как к тебе обращаются" })).toBeNull();
    fireEvent.click(screen.getByRole("radio", { name: "Только мне" }));
    expect(screen.getByText(/Для созвона один на один выбери «На все вопросы»/)).toBeTruthy();
    type("Как к тебе обращаются", " , ");
    fireEvent.click(button("Сохранить"));
    expect(send).not.toHaveBeenCalled();
    expect(screen.getByText("Впиши, как к тебе обращаются")).toBeTruthy();
    expect(document.activeElement).toBe(field("Как к тебе обращаются"));
    type("Как к тебе обращаются", "Влад, Владислав,, Vlad ,Влад");
    expect(screen.queryByText("Впиши, как к тебе обращаются")).toBeNull();
    fireEvent.click(button("Сохранить"));
    expect(last(send)).toMatchObject({ mode: "only_me", names: ["Влад", "Владислав", "Vlad"] });
  });

  test("too many names or too long a note is said, not cut off silently", () => {
    const send = setup();
    fireEvent.click(button("Новый профиль"));
    type("Название", "Экзамен");
    type("Заметка для ответов", "я".repeat(4001));
    fireEvent.click(screen.getByRole("radio", { name: "Только мне" }));
    type("Как к тебе обращаются", Array.from({ length: 11 }, (_, i) => `имя${i}`).join());
    fireEvent.click(button("Сохранить"));
    expect(screen.getByText(/4001/)).toBeTruthy();
    expect(screen.getByText(/не больше 10/)).toBeTruthy();
    type("Как к тебе обращаются", "я".repeat(41));
    expect(screen.getByText(/не больше 10/)).toBeTruthy();
    // with «На все вопросы» the names are not used, so they do not stand in the way
    fireEvent.click(screen.getByRole("radio", { name: "На все вопросы" }));
    type("Заметка для ответов", "я".repeat(4000));
    fireEvent.click(button("Сохранить"));
    expect(last(send)).toMatchObject({ mode: "all", names: [] });
  });

  test("its own model, or the one from the settings", async () => {
    const own = profile("a", { name: "Экзамен", answer_model: "claude-gone" });
    resetStores([own]);
    const send = setup();
    useEngine.setState({ models: [{ id: "o", name: "Opus 5.5", line: "opus", can_detect: true }] });
    fireEvent.click(button("Изменить: Экзамен"));
    const model = screen.getByRole("combobox", { name: /Модель ответов/ });
    expect(model.textContent).toContain("claude-gone");
    fireEvent.click(model);
    const options = screen.getAllByRole("option").map((o) => o.firstChild?.textContent);
    expect(options).toEqual(["Как в настройках", "Opus 5.5", "claude-gone"]);
    fireEvent.click(screen.getByRole("option", { name: /Как в настройках/ }));
    fireEvent.click(button("Сохранить"));
    expect(last(send)).toMatchObject({ id: "a", answer_model: null });
  });

  test("news from the engine does not touch what is being typed", async () => {
    resetStores([profile("a", { name: "Экзамен", note: "старая" })]);
    const send = setup();
    fireEvent.click(button("Изменить: Экзамен"));
    type("Название", "Экзамен по физике");
    await profilesState([profile("a", { name: "Экзамен", note: "новая", files: [file("a.txt")] })]);
    expect(field("Название").value).toBe("Экзамен по физике");
    expect(field("Заметка для ответов").value).toBe("новая"); // nobody was typing here
    fireEvent.click(button("Сохранить"));
    type("Заметка для ответов", "дописал, пока сохранялось");
    expect(last(send)).toMatchObject({ name: "Экзамен по физике", note: "новая" });
    await profilesState([profile("a", { name: "Экзамен по физике", note: "новая" })]);
    expect(field("Заметка для ответов").value).toBe("дописал, пока сохранялось");
    expect(screen.queryByText("Сохранено")).toBeNull();
    fireEvent.click(button("Сохранить"));
    await profilesState([profile("a", { name: "Экзамен по физике", note: "дописал, пока сохранялось" })]);
    expect(screen.getByText("Сохранено")).toBeTruthy();
  });

  test("a failed save keeps everything typed", async () => {
    await create();
    await apply({ type: "error", code: "PROFILE_SAVE_FAILED", debug: "" });
    expect(field("Название").value).toBe("Экзамен");
    expect(button("Сохранить")).toBeTruthy();
    expect(button("Добавить файлы").disabled).toBe(true);
  });

  test("leaving with unsaved changes asks", async () => {
    resetStores([profile("a", { name: "Экзамен" })]);
    setup();
    fireEvent.click(button("Изменить: Экзамен"));
    type("Название", "Другое");
    click(button(/К списку профилей/));
    expect(screen.getByRole("alertdialog")).toBeTruthy();
    fireEvent.click(button("Остаться"));
    expect(field("Название").value).toBe("Другое");
    expect(document.activeElement).toBe(button(/К списку профилей/));
    fireEvent.click(button(/К списку профилей/));
    fireEvent.click(button("Выйти без сохранения"));
    expect(screen.getByText("Экзамен")).toBeTruthy();
    expect(document.activeElement).toBe(button("Изменить: Экзамен"));
  });

  test("leaving without changes does not ask", () => {
    resetStores([profile("a", { name: "Экзамен" })]);
    setup();
    fireEvent.click(button("Изменить: Экзамен"));
    type("Название", "Другое");
    type("Название", "Экзамен"); // and back
    fireEvent.click(button(/К списку профилей/));
    expect(button("Изменить: Экзамен")).toBeTruthy();
  });

  test("a profile deleted elsewhere can be saved again as a new one", async () => {
    resetStores([profile("a", { name: "Экзамен", note: "важное", files: [file("a.txt")] })]);
    const send = setup();
    fireEvent.click(button("Изменить: Экзамен"));
    await profilesState([]);
    expect(screen.getByText(/уже удалён/)).toBeTruthy();
    expect(field("Заметка для ответов").value).toBe("важное");
    expect(button("Добавить файлы").disabled).toBe(true);
    fireEvent.click(button("Сохранить"));
    expect(last(send)).toMatchObject({ id: null, name: "Экзамен", note: "важное" });
    await profilesState([profile("b", { name: "Экзамен", note: "важное" })]);
    expect(screen.queryByText(/уже удалён/)).toBeNull();
    expect(button("Добавить файлы").disabled).toBe(false);
  });
});

describe("a save on its way", () => {
  const A = profile("a", { name: "A", note: "старая" });
  const back = () => fireEvent.click(button(/К списку профилей/));
  const saves = (send: ReturnType<typeof mockSend>) =>
    send.mock.calls.map(([c]) => c).filter((c) => c.type === "profiles.save");
  const create = (name: string) => {
    fireEvent.click(button("Новый профиль"));
    type("Название", name);
    fireEvent.click(button("Сохранить"));
  };
  const reconnect = async (items: Profile[]) => {
    await act(async () => useEngine.getState().setConn("closed"));
    await act(async () => useEngine.getState().setConn("open"));
    await profilesState(items);
  };

  test("a copy that comes first is not taken for the new profile", async () => {
    resetStores([A]);
    const send = setup();
    fireEvent.click(button("Дублировать: A"));
    create("Новый");
    const copy = profile("copy", { name: "A — копия", note: "старая" });
    await profilesState([A, copy]);
    expect(field("Название").value).toBe("Новый");
    expect(button("Сохраняю…")).toBeTruthy();
    await profilesState([A, copy, profile("new", { name: "Новый" })]);
    type("Заметка для ответов", "моя");
    fireEvent.click(button("Сохранить"));
    expect(last(send)).toMatchObject({ id: "new", name: "Новый", note: "моя" });
  });

  test("two new profiles in a row stay two", async () => {
    const send = setup();
    create("Один");
    back(); // it is being saved: nothing to ask
    create("Два");
    const one = profile("1", { name: "Один" });
    await profilesState([one]);
    expect(field("Название").value).toBe("Два");
    await profilesState([one, profile("2", { name: "Два" })]);
    type("Название", "Два!");
    fireEvent.click(button("Сохранить"));
    expect(last(send)).toMatchObject({ id: "2", name: "Два!" });
  });

  test("leaving does not ask, and the editor opened again shows what was sent", async () => {
    resetStores([A]);
    const send = setup();
    fireEvent.click(button("Изменить: A"));
    type("Заметка для ответов", "важная");
    fireEvent.click(button("Сохранить"));
    back();
    expect(screen.queryByRole("alertdialog")).toBeNull();
    fireEvent.click(button("Изменить: A"));
    expect(field("Заметка для ответов").value).toBe("важная");
    type("Название", "A2");
    await profilesState([{ ...A, note: "важная" }]);
    fireEvent.click(button("Сохранить"));
    expect(last(send)).toMatchObject({ id: "a", name: "A2", note: "важная" });
  });

  test("what was typed after it was sent is not saved: leaving asks", () => {
    resetStores([A]);
    setup();
    fireEvent.click(button("Изменить: A"));
    type("Заметка для ответов", "важная");
    fireEvent.click(button("Сохранить"));
    type("Заметка для ответов", "важная и длинная");
    back();
    fireEvent.click(button("Выйти без сохранения"));
    fireEvent.click(button("Изменить: A"));
    expect(field("Заметка для ответов").value).toBe("важная");
  });

  test("a save that fails leaves the text unsaved, also in the editor opened again", async () => {
    resetStores([A]);
    setup();
    fireEvent.click(button("Изменить: A"));
    type("Заметка для ответов", "важная");
    fireEvent.click(button("Сохранить"));
    back();
    fireEvent.click(button("Изменить: A"));
    await apply({ type: "error", code: "PROFILE_SAVE_FAILED", debug: "" });
    expect(field("Заметка для ответов").value).toBe("важная");
    back();
    expect(screen.getByRole("alertdialog")).toBeTruthy();
  });

  test("a save that fails after the user has left loses nothing", async () => {
    resetStores([A]);
    setup();
    fireEvent.click(button("Изменить: A"));
    type("Заметка для ответов", "важная");
    fireEvent.click(button("Сохранить"));
    back();
    create("Новый");
    back();
    await apply({ type: "error", code: "PROFILE_SAVE_FAILED", debug: "" });
    await apply({ type: "error", code: "PROFILE_SAVE_FAILED", debug: "" });
    fireEvent.click(button("Изменить: A"));
    expect(field("Заметка для ответов").value).toBe("важная");
    back();
    fireEvent.click(button("Выйти без сохранения"));
    fireEvent.click(button("Новый профиль"));
    expect(field("Название").value).toBe("Новый");
    back();
    fireEvent.click(button("Выйти без сохранения"));
    fireEvent.click(button("Новый профиль")); // given up: empty again
    expect(field("Название").value).toBe("");
  });

  test("a profile created during a lost connection is not overwritten by the next new one", async () => {
    const send = setup();
    create("X");
    back();
    await reconnect([profile("x", { name: "X" })]);
    fireEvent.click(button("Новый профиль"));
    expect(field("Название").value).toBe("");
    type("Название", "Y");
    fireEvent.click(button("Сохранить"));
    expect(last(send)).toMatchObject({ id: null, name: "Y" });
  });

  test("a profile created during a lost connection is found at once, in the editor still open", async () => {
    const send = setup();
    create("X");
    await reconnect([profile("x", { name: "X" })]);
    expect(screen.getByRole("heading", { name: "Профиль" })).toBeTruthy();
    expect(screen.getByText(/ещё не выбран/)).toBeTruthy();
    expect(button("Добавить файлы").disabled).toBe(false);
    back(); // nothing is unsaved
    expect(button("Изменить: X")).toBeTruthy();
    expect(send).toHaveBeenCalledTimes(1);
  });

  test("what was typed offline after it was sent stays, and «Сохранить» pressed offline changes nothing", async () => {
    const send = setup();
    create("X");
    await act(async () => useEngine.getState().setConn("closed"));
    type("Заметка для ответов", "дописал");
    send.mockReturnValueOnce(false);
    fireEvent.click(button("Сохранить"));
    await act(async () => useEngine.getState().setConn("open"));
    await profilesState([profile("x", { name: "X" })]);
    expect(field("Заметка для ответов").value).toBe("дописал");
    back();
    expect(screen.getByRole("alertdialog")).toBeTruthy(); // the note is not saved
    fireEvent.click(button("Остаться"));
    fireEvent.click(button("Сохранить"));
    expect(last(send)).toMatchObject({ id: "x", name: "X", note: "дописал" });
  });

  test("a profile that another editor has made is not taken", async () => {
    resetStores([A]);
    const send = setup();
    create("X");
    await reconnect([A, profile("z", { name: "Другой" })]);
    expect(screen.getByRole("heading", { name: "Новый профиль" })).toBeTruthy();
    fireEvent.click(button("Сохранить"));
    expect(last(send)).toMatchObject({ id: null, name: "X" });
  });

  test("created, but the connection was lost: the second «Сохранить» makes no duplicate", async () => {
    resetStores([A]);
    const send = setup();
    create("Новый");
    await reconnect([A, profile("new", { name: "Новый" })]);
    type("Заметка для ответов", "дописал");
    fireEvent.click(button("Сохранить"));
    expect(last(send)).toMatchObject({ id: "new", name: "Новый", note: "дописал" });
    await profilesState([A, profile("new", { name: "Новый", note: "дописал" })]);
    expect(screen.getByText(/ещё не выбран/)).toBeTruthy();
    expect(button("Добавить файлы").disabled).toBe(false);
  });

  test("not created before the connection was lost: the second «Сохранить» creates it", async () => {
    const twin = profile("twin", { name: "Новый" }); // was there before
    resetStores([twin]);
    const send = setup();
    create("Новый");
    await reconnect([twin]);
    fireEvent.click(button("Сохранить"));
    expect(saves(send)).toMatchObject([{ id: null }, { id: null }]);
  });
});

describe("the files", () => {
  const open = (p: Partial<Profile> = {}) => {
    resetStores([profile("a", { name: "Экзамен", ...p })]);
    const send = setup();
    fireEvent.click(button("Изменить: Экзамен"));
    return send;
  };
  const names = (send: ReturnType<typeof mockSend>) =>
    send.mock.calls.map(([c]) => (c as Extract<Command, { type: "profiles.add_file" }>).name);

  test("dropping three files sends three commands", async () => {
    const send = open();
    await drop(new File(["1"], "1.txt"), new File(["2"], "2.txt"), new File(["3"], "3.txt"));
    const added: string[] = [];
    for (const name of ["1.txt", "2.txt", "3.txt"]) {
      await waitFor(() => expect(names(send)).toEqual([...added, name]));
      added.push(name);
      await profilesState([profile("a", { files: added.map((n) => file(n)) })]);
    }
    expect(screen.queryByText("в очереди")).toBeNull();
  });

  test("the button takes several files, and the same one again", async () => {
    const send = open();
    const input = document.querySelector("input[type=file]") as HTMLInputElement;
    expect(input.multiple).toBe(true);
    expect(input.hidden).toBe(true); // its own button has a tooltip, and that is a system window
    const clicked = vi.spyOn(input, "click");
    fireEvent.click(button("Добавить файлы"));
    expect(clicked).toHaveBeenCalledTimes(1);
    await act(async () => void fireEvent.change(input, { target: { files: [new File(["1"], "1.txt")] } }));
    await waitFor(() => expect(names(send)).toEqual(["1.txt"]));
    expect(input.value).toBe("");
  });

  test("a folder is explained, the files next to it go", async () => {
    const send = open();
    await dropItems(item(new File([], "Документы"), true), item(new File(["1"], "1.txt")));
    expect(screen.getByText(/Это папка/)).toBeTruthy();
    await waitFor(() => expect(names(send)).toEqual(["1.txt"]));
  });

  test("file error is shown next to its name", async () => {
    const send = open({ files: [file("old.pdf", { problem: "FILE_BROKEN" })] });
    const row = (name: string) => screen.getByText(name).closest("li") as HTMLElement;
    expect(row("old.pdf").textContent).toContain("Не удалось прочитать файл");
    await drop(new File(["1"], "secret.pdf"), new File(["2"], "2.txt"));
    await waitFor(() => expect(send).toHaveBeenCalledTimes(1));
    await apply({ type: "error", code: "FILE_PASSWORD", details: { file: "secret.pdf" }, debug: "" });
    expect(row("secret.pdf").textContent).toContain("Файл закрыт паролем");
    await waitFor(() => expect(names(send)).toEqual(["secret.pdf", "2.txt"]));
    expect(useEngine.getState().actionError).toBeNull();
    fireEvent.click(within(row("secret.pdf")).getByRole("button"));
    expect(screen.queryByText("secret.pdf")).toBeNull();
  });

  test("a file that got there although the connection was lost is not called failed", async () => {
    const send = open();
    await drop(new File(["1"], "cv.pdf"));
    await waitFor(() => expect(send).toHaveBeenCalledTimes(1));
    await act(async () => useEngine.getState().setConn("closed"));
    expect(screen.getByText(/Нет связи с движком/)).toBeTruthy();
    await act(async () => useEngine.getState().setConn("open"));
    await profilesState([profile("a", { files: [file("cv.pdf")] })]);
    expect(screen.getAllByText("cv.pdf")).toHaveLength(1);
    expect(screen.queryByText(/Нет связи с движком/)).toBeNull();
    // the row of a file refused because of its name stays: it is about another file
    await drop(new File(["2"], "cv.pdf"));
    expect(screen.getByText(/уже добавлен/)).toBeTruthy();
  });

  test("leaving while files are on their way asks, and they go on", async () => {
    const send = open();
    await drop(new File(["1"], "1.txt"), new File(["2"], "2.txt"));
    await waitFor(() => expect(names(send)).toEqual(["1.txt"]));
    fireEvent.click(button(/К списку профилей/));
    expect(screen.getByRole("alertdialog").textContent).toContain("Файлы ещё добавляются");
    fireEvent.click(button("Уйти"));
    await profilesState([profile("a", { name: "Экзамен", files: [file("1.txt")] })]);
    await waitFor(() => expect(names(send)).toEqual(["1.txt", "2.txt"]));
    await apply({ type: "error", code: "FILE_EMPTY", details: { file: "2.txt" }, debug: "" });
    fireEvent.click(button("Изменить: Экзамен"));
    expect(screen.getByText("2.txt")).toBeTruthy();
    fireEvent.click(button(/К списку профилей/)); // nothing is on its way any more
    expect(button("Изменить: Экзамен")).toBeTruthy();
  });

  test("removing one", async () => {
    const send = open({ files: [file("a.txt"), file("b.txt")] });
    fireEvent.click(button("Убрать: a.txt"));
    expect(last(send)).toEqual({ type: "profiles.remove_file", id: "a", file_id: "id of a.txt" });
    expect(button("Убрать: a.txt").textContent).toBe("Убираю…");
    await profilesState([profile("a", { files: [file("b.txt")] })]);
    expect(screen.queryByText("a.txt")).toBeNull();
    expect(document.activeElement).toBe(button("Добавить файлы"));
  });

  test("the size in words people understand", () => {
    open({ files: [file("a.txt")], tokens: 12_400 });
    expect(screen.getByText(/≈ 12 тыс\. токенов/)).toBeTruthy();
    expect(screen.queryByText(/Профиль большой/)).toBeNull();
  });

  test("big profile warning", async () => {
    open({ files: [file("a.txt")], tokens: 150_000 });
    expect(screen.queryByText(/Профиль большой/)).toBeNull();
    await profilesState([profile("a", { files: [file("a.txt")], tokens: 150_001 })]);
    expect(screen.getByText("Профиль большой: ответы будут медленнее и дороже")).toBeTruthy();
  });

  test("many pictures warning: those of all usable files together", async () => {
    const warning = "Сканы и фото сильно замедляют ответы. Лучше PDF или DOCX с текстом.";
    const broken = file("broken.pdf", { images: 40, problem: "FILE_BROKEN" });
    open({ files: [file("scan.pdf", { images: 4 }), file("photo.jpg", { images: 1 }), broken] });
    expect(screen.queryByText(warning)).toBeNull();
    const files = [file("scan.pdf", { images: 4 }), file("more.pdf", { images: 2 })];
    await profilesState([profile("a", { files })]);
    expect(screen.getByText(warning)).toBeTruthy();
    expect(screen.queryByText(/Профиль большой/)).toBeNull();
    await profilesState([profile("a", { files, tokens: 150_001 })]);
    expect(screen.getByText(warning)).toBeTruthy();
    expect(screen.getByText(/Профиль большой/)).toBeTruthy();
  });

  test("the two warnings about files are there", () => {
    open();
    expect(screen.getByText("Окно выбора файла видно в демонстрации экрана — добавляй файлы до созвона")).toBeTruthy();
    expect(
      screen.getByText("Файлы хранятся на этом компьютере и отправляются в Claude вместе с вопросами"),
    ).toBeTruthy();
  });
});
