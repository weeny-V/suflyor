import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import type { Command, Event, SttProvider } from "../../lib/ws/protocol";
import { initialView, useEngine } from "../../features/engine/store";
import { useUploads } from "../../features/profiles/uploads";
import { resetStores } from "../../features/profiles/testing";
import { MainWindow } from "./MainWindow";

const quitApp = vi.hoisted(() => vi.fn(() => Promise.resolve()));
vi.mock("../../lib/tauri/engine", () => ({ quitApp, onMainWindowClosed: () => () => {} }));

beforeEach(() => {
  quitApp.mockClear();
  resetStores();
  useEngine.setState({ ...initialView });
  Object.assign(Element.prototype, { scrollIntoView: vi.fn() }); // jsdom has none
});
afterEach(cleanup);

const apply = (e: Event) => act(() => useEngine.getState().apply(e));
const keys = (soniox: boolean, gladia: boolean, anthropic = true) =>
  apply({ type: "keys.state", soniox, gladia, anthropic, verdicts: [] });
const settings = (stt_provider: SttProvider) =>
  apply({
    type: "settings.state",
    stt_provider,
    stt_languages: ["ru", "uk", "en"],
    answer_model: "claude-sonnet-5-5",
    detector_model: "claude-haiku-5-5",
    screen_model: "claude-sonnet-5-5",
    overlay_size: "medium",
  });
const setup = (send = vi.fn((_cmd: Command) => true)) => {
  render(<MainWindow send={send} />);
  return send;
};
const button = (name: string) => screen.getByRole("button", { name });
const tab = (name: string) => screen.getByRole("tab", { name });

describe("wizard or tabs", () => {
  test("shows neither before the engine snapshots arrive", () => {
    setup();
    expect(screen.getByText("Подключаюсь к движку…")).toBeTruthy();
    keys(false, false);
    expect(screen.getByText("Подключаюсь к движку…")).toBeTruthy(); // settings.state still missing
    expect(screen.queryByRole("tablist")).toBeNull();
    expect(screen.queryByText(/Первый запуск/)).toBeNull();
  });

  test("without a key for the chosen provider: the wizard", () => {
    setup();
    keys(false, true);
    settings("soniox");
    expect(screen.getByText(/Первый запуск/)).toBeTruthy();
    expect(screen.queryByRole("tablist")).toBeNull();
  });

  test("with a key: the tabs", () => {
    setup();
    keys(true, false);
    settings("soniox");
    expect(screen.getAllByRole("tab").map((t) => t.textContent)).toEqual(["Профили", "Настройки", "Клавиши"]);
    expect(tab("Профили").getAttribute("aria-selected")).toBe("true");
    expect(screen.queryByText(/Первый запуск/)).toBeNull();
  });

  test("without a Claude key the settings come first: «Настроить» in the overlay leads here", () => {
    setup();
    keys(true, false, false);
    settings("soniox");
    expect(tab("Настройки").getAttribute("aria-selected")).toBe("true");
  });

  test("the wizard goes away when the key turns out to be there", () => {
    setup();
    keys(false, false);
    settings("soniox");
    expect(screen.getByText(/Первый запуск/)).toBeTruthy();
    keys(true, false);
    expect(screen.queryByText(/Первый запуск/)).toBeNull();
  });

  test("a key submitted in the wizard does not pull it away", () => {
    setup();
    keys(false, false);
    settings("soniox");
    fireEvent.change(screen.getByLabelText("Ключ API"), { target: { value: "k" } });
    fireEvent.click(button("Проверить"));
    keys(true, false);
    apply({ type: "keys.checked", provider: "soniox", ok: true });
    expect(screen.getByText("Включи любое видео")).toBeTruthy();
    fireEvent.click(button("Дальше"));
    fireEvent.click(button("Пропустить")); // the first profile
    expect(screen.getByRole("tablist")).toBeTruthy();
  });

  test("a provider without a key, or a deleted key, in the settings is not a first run", () => {
    setup();
    keys(false, true);
    settings("gladia");
    settings("soniox");
    keys(false, false);
    expect(screen.queryByText(/Первый запуск/)).toBeNull();
    fireEvent.click(tab("Настройки"));
    expect(screen.getByRole("radio", { name: "Soniox" })).toBeTruthy();
  });

  test("the wizard shows its steps and where the user is", () => {
    setup();
    keys(false, false);
    settings("gladia");
    const steps = () => within(screen.getByRole("list", { name: "Шаги" })).getAllByRole("listitem");
    const current = () => steps().map((s) => s.getAttribute("aria-current"));
    expect(steps().map((s) => s.textContent)).toEqual([
      "Распознавание речи",
      "Проверка звука",
      "Ключ Claude",
      "Первый профиль",
    ]);
    expect(current()).toEqual(["step", null, null, null]);
    fireEvent.change(screen.getByLabelText("Ключ API"), { target: { value: "k" } });
    fireEvent.click(button("Проверить"));
    apply({ type: "keys.checked", provider: "gladia", ok: true });
    expect(current()).toEqual([null, "step", null, null]);
  });

  test("after the wizard with a Claude key: the profiles", () => {
    setup();
    keys(false, false);
    settings("gladia");
    fireEvent.change(screen.getByLabelText("Ключ API"), { target: { value: "k" } });
    fireEvent.click(button("Проверить"));
    keys(false, true, true);
    apply({ type: "keys.checked", provider: "gladia", ok: true });
    fireEvent.click(button("Дальше"));
    const page = document.querySelector(".page")!;
    page.scrollTop = 300;
    fireEvent.click(button("Пропустить")); // the first profile
    expect(tab("Профили").getAttribute("aria-selected")).toBe("true");
    expect(page.scrollTop).toBe(0);
  });
});

describe("around them", () => {
  const open = (send?: ReturnType<typeof setup>) => {
    const used = setup(send);
    keys(true, true);
    settings("gladia");
    return used;
  };

  test("failed send shows a message", () => {
    open(vi.fn(() => false));
    fireEvent.click(tab("Настройки"));
    fireEvent.click(screen.getByRole("checkbox", { name: "Русский" }));
    expect(screen.getByRole("alert").textContent).toBe("Нет связи с движком, попробуй ещё раз");
    fireEvent.click(tab("Клавиши")); // it was about the other tab
    expect(screen.getByRole("alert").textContent).toBe("");
  });

  test("what is known about both keys is in sight in every section, and leads to the settings", () => {
    open();
    const now = Math.floor(Date.now() / 1000);
    const state = { type: "keys.state", soniox: false, gladia: true, anthropic: false } as const;
    apply({ ...state, verdicts: [{ provider: "gladia", ok: true, at: now }] });
    for (const name of ["Профили", "Настройки", "Клавиши"]) {
      fireEvent.click(tab(name));
      expect(button("Распознавание (Gladia): ключ работает")).toBeTruthy();
      expect(button("Ответы (Claude): ключа нет")).toBeTruthy();
    }
    fireEvent.click(button("Ответы (Claude): ключа нет"));
    expect(tab("Настройки").getAttribute("aria-selected")).toBe("true");
    apply({ ...state, anthropic: true, verdicts: [{ provider: "gladia", ok: false, at: now }] });
    expect(button("Распознавание (Gladia): ключ не подошёл")).toBeTruthy();
    expect(button("Ответы (Claude): ключ ещё не проверен")).toBeTruthy();
    settings("soniox"); // the other provider has its own key
    expect(button("Распознавание (Soniox): ключа нет")).toBeTruthy();
  });

  test("the wizard says nothing about the keys beside its steps", () => {
    setup();
    keys(false, false);
    settings("gladia");
    expect(screen.queryByRole("button", { name: /^Распознавание/ })).toBeNull();
  });

  test("the arrows up and down go through the sections", () => {
    open();
    fireEvent.keyDown(tab("Профили"), { key: "ArrowDown" });
    expect(tab("Настройки").getAttribute("aria-selected")).toBe("true");
    expect(document.activeElement).toBe(tab("Настройки"));
    fireEvent.keyDown(tab("Настройки"), { key: "ArrowUp" });
    expect(tab("Профили").getAttribute("aria-selected")).toBe("true");
  });

  test("Tab goes through the sections, the keys and quitting, then through the page", () => {
    open();
    const stops = screen.getAllByRole("button");
    const names = ["Распознавание (Gladia): ключ ещё не проверен", "Ответы (Claude): ключ ещё не проверен"];
    expect(stops.slice(0, 4)).toEqual([...names, "Выйти из Суфлёра", "Новый профиль"].map(button));
    // the order in the page is the order of Tab only while nobody changes it
    expect([tab("Профили"), ...stops].filter((stop) => stop.tabIndex !== 0)).toEqual([]);
    const order = tab("Профили").compareDocumentPosition(stops[0]);
    expect(order & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  test("every section has its title, and opens at its top", () => {
    open();
    const titles = { Профили: "Профили", Настройки: "Настройки", Клавиши: "Горячие клавиши" };
    for (const [name, title] of Object.entries(titles)) {
      fireEvent.click(tab(name));
      expect(screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent)).toEqual([title]);
      const page = screen.getByRole("tabpanel").parentElement!;
      expect(page.scrollTop).toBe(0);
      page.scrollTop = 300;
    }
  });

  describe("the editor of a profile", () => {
    const saved = { name: "", note: "", mode: "all" as const, names: [], answer_model: null, files: [], tokens: 0 };
    const items = ["Экзамен", "Созвон"].map((name) => ({ ...saved, id: name, name }));
    const list = () => apply({ type: "profiles.state", items, active_id: null });
    const page = () => document.querySelector(".page")!;
    const scrolled = (press: () => void) => {
      page().scrollTop = 300;
      press();
      return page().scrollTop;
    };

    test("opens at its top, also from a list that was scrolled down", () => {
      open();
      list();
      expect(scrolled(() => fireEvent.click(button("Изменить: Созвон")))).toBe(0);
      fireEvent.click(button("К списку профилей"));
      expect(scrolled(() => fireEvent.click(button("Новый профиль")))).toBe(0);
    });

    test("stays where it is while the user works in it", async () => {
      open();
      list();
      fireEvent.click(button("Новый профиль"));
      page().scrollTop = 300;
      fireEvent.change(screen.getByLabelText("Название"), { target: { value: "Новый" } });
      fireEvent.click(button("Сохранить"));
      await act(async () =>
        useEngine.getState().apply({
          type: "profiles.state",
          items: [...items, { ...saved, id: "new", name: "Новый" }],
          active_id: null,
        }),
      );
      expect(screen.getByText(/ещё не выбран/)).toBeTruthy();
      act(() => useEngine.getState().setConn("closed"));
      act(() => useEngine.getState().setConn("open"));
      apply({ type: "engine.ready", version: "0" });
      list();
      expect(page().scrollTop).toBe(300);
    });

    test("leads back to the row it was about, or to the top of the list", () => {
      open();
      list();
      fireEvent.click(button("Изменить: Созвон"));
      const { scrollIntoView } = Element.prototype;
      expect(scrollIntoView).not.toHaveBeenCalled();
      fireEvent.click(button("К списку профилей"));
      const row = screen.getByText("Созвон").closest("li");
      expect(vi.mocked(scrollIntoView).mock.contexts).toEqual([row]);
      expect(scrollIntoView).toHaveBeenCalledWith({ block: "nearest" });
      fireEvent.click(button("Новый профиль")); // and left without a profile
      expect(scrolled(() => fireEvent.click(button("К списку профилей")))).toBe(0);
    });
  });

  test("the hotkeys have a tab", () => {
    open();
    fireEvent.click(tab("Клавиши"));
    expect(screen.getByText(/только пока Суфлёр запущен/)).toBeTruthy();
    expect(screen.getByRole("row", { name: "Ctrl+Shift+S снять область с задачей" })).toBeTruthy();
    expect(screen.getByRole("row", { name: "Ctrl+Shift+F снять весь экран" })).toBeTruthy();
    expect(screen.getByText(/значок и это окно вернутся/)).toBeTruthy();
  });

  test("a combination of keys is read as one", () => {
    open();
    fireEvent.click(tab("Клавиши"));
    expect(screen.getByRole("cell", { name: "Ctrl+Shift+A" })).toBeTruthy();
  });

  test("the app can be quit from anywhere", () => {
    setup();
    fireEvent.click(button("Выйти из Суфлёра")); // not even connected
    keys(true, true);
    settings("gladia");
    for (const name of ["Профили", "Настройки", "Клавиши"]) {
      fireEvent.click(tab(name));
      expect(button("Выйти из Суфлёра")).toBeTruthy();
    }
    expect(quitApp).toHaveBeenCalledTimes(1);
  });

  test("quitting asks first if a profile is not saved", () => {
    open();
    fireEvent.click(button("Новый профиль"));
    fireEvent.change(screen.getByLabelText("Название"), { target: { value: "Экзамен" } });
    fireEvent.click(tab("Клавиши"));
    button("Выйти из Суфлёра").focus();
    fireEvent.click(button("Выйти из Суфлёра"));
    expect(quitApp).not.toHaveBeenCalled();
    fireEvent.click(button("Остаться"));
    expect(document.activeElement).toBe(button("Выйти из Суфлёра"));
    fireEvent.click(button("Выйти из Суфлёра"));
    fireEvent.click(button("Выйти без сохранения"));
    expect(quitApp).toHaveBeenCalledTimes(1);
  });

  describe("quitting while something is being saved", () => {
    const error = (code: "PROFILE_SAVE_FAILED") =>
      act(async () => useEngine.getState().apply({ type: "error", code, debug: "" }));
    const saved = { id: "p", name: "Экзамен", note: "", mode: "all" as const, names: [], answer_model: null };
    const arrives = () =>
      act(async () =>
        useEngine.getState().apply({
          type: "profiles.state",
          items: [{ ...saved, files: [], tokens: 0 }],
          active_id: null,
        }),
      );
    const saveAndQuit = () => {
      open();
      fireEvent.click(button("Новый профиль"));
      fireEvent.change(screen.getByLabelText("Название"), { target: { value: "Экзамен" } });
      fireEvent.click(button("Сохранить"));
      fireEvent.click(button("Выйти из Суфлёра"));
    };

    test("waits for it, and says so", async () => {
      saveAndQuit();
      expect(quitApp).not.toHaveBeenCalled();
      expect(screen.queryByRole("alertdialog")).toBeNull();
      fireEvent.click(button("Сохраняю и выхожу…")); // once is enough
      await arrives();
      expect(quitApp).toHaveBeenCalledTimes(1);
    });

    test("a setting counts too, a check of a key does not", async () => {
      open();
      fireEvent.click(tab("Настройки"));
      fireEvent.click(screen.getByRole("radio", { name: "Маленькое" }));
      fireEvent.click(button("Выйти из Суфлёра"));
      expect(quitApp).not.toHaveBeenCalled();
      await act(async () => settings("gladia"));
      expect(quitApp).toHaveBeenCalledTimes(1);
      fireEvent.click(screen.getAllByRole("button", { name: "Проверить ключ" })[0]);
      fireEvent.click(button("Выйти из Суфлёра"));
      expect(quitApp).toHaveBeenCalledTimes(2);
    });

    test("asks if it fails", async () => {
      saveAndQuit();
      await error("PROFILE_SAVE_FAILED");
      expect(quitApp).not.toHaveBeenCalled();
      expect(screen.getByRole("alertdialog").textContent).toContain("Есть несохранённые изменения");
      fireEvent.click(button("Остаться"));
      fireEvent.click(button("К списку профилей"));
      fireEvent.click(button("Остаться"));
      expect(button("Выйти из Суфлёра")).toBeTruthy();
    });

    test("a save that has failed after the editor was left is asked about from the list", async () => {
      open();
      fireEvent.click(button("Новый профиль"));
      fireEvent.change(screen.getByLabelText("Название"), { target: { value: "Экзамен" } });
      fireEvent.click(button("Сохранить"));
      fireEvent.click(button("К списку профилей"));
      await error("PROFILE_SAVE_FAILED");
      fireEvent.click(button("Выйти из Суфлёра"));
      expect(screen.getByRole("alertdialog").textContent).toContain("Есть несохранённые изменения");
      expect(quitApp).not.toHaveBeenCalled();
    });

    test("asks if it takes long", async () => {
      vi.useFakeTimers();
      try {
        saveAndQuit();
        await act(async () => vi.advanceTimersByTime(2999));
        expect(screen.queryByRole("alertdialog")).toBeNull();
        await act(async () => vi.advanceTimersByTime(1));
        expect(screen.getByRole("alertdialog").textContent).toContain("Изменения ещё сохраняются");
        expect(quitApp).not.toHaveBeenCalled();
        await arrives(); // too late to quit by itself: the user has been asked
        expect(quitApp).not.toHaveBeenCalled();
        fireEvent.click(button("Выйти"));
        expect(quitApp).toHaveBeenCalledTimes(1);
      } finally {
        vi.useRealTimers();
      }
    });

    test("giving up one text does not give up the other, which is being saved", async () => {
      saveAndQuit();
      cleanup();
      setup();
      fireEvent.click(button("Новый профиль"));
      fireEvent.change(screen.getByLabelText("Название"), { target: { value: "Черновик" } });
      fireEvent.click(button("Выйти из Суфлёра"));
      fireEvent.click(button("Выйти без сохранения"));
      expect(quitApp).not.toHaveBeenCalled();
      await arrives();
      expect(quitApp).toHaveBeenCalled();
    });

    test("what is typed while it waits is asked about", async () => {
      saveAndQuit();
      fireEvent.change(screen.getByLabelText("Заметка для ответов"), { target: { value: "ещё" } });
      await arrives();
      expect(quitApp).not.toHaveBeenCalled();
      expect(screen.getByRole("alertdialog").textContent).toContain("Есть несохранённые изменения");
    });
  });

  test("quitting with unsaved text and files on their way names both", async () => {
    open();
    const row = { id: 1, profileId: "p", name: "a.pdf", state: "waiting" as const };
    act(() => useUploads.setState({ items: [row] }));
    fireEvent.click(button("Новый профиль"));
    fireEvent.change(screen.getByLabelText("Название"), { target: { value: "Экзамен" } });
    const both = "Есть несохранённые изменения, и файлы ещё добавляются. Если выйти, они пропадут.";
    fireEvent.click(button("Выйти из Суфлёра"));
    expect(screen.getByRole("alertdialog", { name: both })).toBeTruthy();
    fireEvent.click(button("Остаться"));
    // a save waits in the engine behind the files: it would be lost with them
    fireEvent.click(button("Сохранить"));
    fireEvent.click(button("Выйти из Суфлёра"));
    expect(screen.getByRole("alertdialog", { name: both })).toBeTruthy();
    expect(quitApp).not.toHaveBeenCalled();
    fireEvent.click(button("Выйти"));
    expect(quitApp).toHaveBeenCalledTimes(1);
  });

  test("quitting while files are on their way asks first", () => {
    open();
    const row = { id: 1, profileId: "p", name: "a.pdf", size: 1, modified: 1 };
    act(() => useUploads.setState({ items: [{ ...row, state: "failed", problem: "noConnection" }] }));
    fireEvent.click(button("Выйти из Суфлёра"));
    expect(quitApp).toHaveBeenCalledTimes(1);
    act(() => useUploads.setState({ items: [{ ...row, state: "waiting" }] }));
    fireEvent.click(button("Выйти из Суфлёра"));
    expect(quitApp).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("alertdialog").textContent).toContain("Файлы ещё добавляются");
    act(() => useUploads.setState({ items: [] })); // the question does not go blank under the pointer
    expect(screen.getByRole("alertdialog").textContent).toContain("Файлы ещё добавляются");
    fireEvent.click(button("Выйти"));
    expect(quitApp).toHaveBeenCalledTimes(2);
  });

  test("nothing here opens a window of its own", () => {
    open();
    const { body } = document;
    expect(body.querySelector("select, datalist, [title], [list], [required]")).toBeNull();
    for (const field of body.querySelectorAll("input:not([type=radio], [type=checkbox], [type=file]), textarea")) {
      expect(field.getAttribute("autocomplete")).toBe("off");
    }
  });
});
