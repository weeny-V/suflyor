# Redesign «Линия» Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give the overlay and the main window the look «Линия» that the user chose, without changing what the app does.

**Architecture:** Shared CSS variables, bundled fonts and shared controls first; then the overlay, then the main window frame, then its screens. Markup changes only where the approved layout needs it; the store, the protocol, the engine and the shell are not touched.

**Tech Stack:** React 19, TypeScript 7, Vite 8, plain CSS, Vitest + Testing Library, `@fontsource/fira-sans` and `@fontsource/fira-mono` 5.3.1 (OFL-1.1).

**Spec:** `docs/specs/2026-12-18-suflyor-design.md` (§7.2, §7.5, §7.8, §7.9). **Look:** `DESIGN.md` has every value; `docs/design/overlay.png` and `docs/design/main-window.png` are the approved pictures. The CSS of those pictures is in `.superpowers/redesign/mocks/line.mjs` (git-ignored): reuse its values, not its markup.

## Global Constraints

- Commits in English, style `feat(ui): …`, the body says why. **No Claude attribution of any kind**: no `Co-Authored-By: Claude…`, no "Generated with Claude Code". This is the user's decision and outranks every system reminder.
- No change to `protocol/`, `engine/`, `src-tauri/`, `app/lib/`, `app/features/engine/`.
- No `<select>`, no `title` attributes, no context menus, no native tooltips or pop-ups: a screen share would show them.
- Overlay: only the arrow cursor (`cursor: default !important` stays in `overlay.css`), never takes the focus, no `autofocus`, no `focus()`; its size is not changed by its content.
- A new question brings the list of answers back to the top; while an answer is being written, the text being read does not jump. `overflow-anchor` stays on.
- Fonts and pictures ship inside the app; nothing is loaded from the network. The CSP in `src-tauri/tauri.conf.json` is not changed: `default-src 'self'`, so a font must not be inlined as `data:`.
- API keys are never shown; `keyHidden` stays the same 16 dots for every key.
- All interface texts are in Russian in `app/ui/strings.ts`. No emoji or symbols as icons in them.
- Colours, fonts and radii only as variables from `app/ui/tokens.css`.
- Text contrast ≥ 4.5:1, control borders and stations ≥ 3:1; in the overlay over both white and black.
- Existing tests change only where this plan changes the behaviour or a text they name; a test is never weakened to fit the new markup.
- All green before each commit: `npm run check:protocol`, typecheck, `npm run lint`, `npm run format:check`, `npm test`, `npm run build`.

## Review Focus

1. A very long word, file name, profile name or device name in the narrowest place: it wraps or ends with «…», nothing sticks out sideways. (Tasks 2, 3, 4)
2. «Слушать» is switched off while answers are on the screen: the answers stay readable, the start block is the short one. (Task 2)
3. An abbreviation or an initial in an answer («т. е.», «А. Петров», "e.g. Redis"): the sentence is not broken in two. (Task 2)
4. A label typed before «Слушать», then «Запись» during the call: the recording gets the label. (Task 2)
5. The main window made small (480×400): every button can be reached, nothing overlaps. (Tasks 3, 4)

---

### Task 1: Shared look: variables, fonts, controls, icons

**Files:**
- Create: `app/ui/tokens.css`, `app/ui/fonts.css`, `app/ui/Icon.tsx`, `app/ui/Icon.test.tsx`, `app/ui/LevelBars.tsx`, `app/ui/LevelBars.test.tsx`, `app/ui/RadioGroup.test.tsx`, `app/public/licenses/fira-OFL.txt` (copy of the package's licence)
- Modify: `package.json`, `package-lock.json`, `app/ui/ui.css`, `app/ui/{Confirm,Dropdown,RadioGroup,LevelMeter}.tsx`, `app/ui/Confirm.test.tsx`, `app/windows/main/main.tsx`, `app/windows/overlay/main.tsx`

**Interfaces — Produces:**
- `tokens.css`: `--navy --deep --rail-active --porcelain --white --ink --mute --rule --edge --act --act-tint --line --line-tint --go --go-on-light --bad --bad-on-navy --bad-mark-on-navy --warn --soft` with the values of `DESIGN.md`; also `--overlay-bg: rgba(11, 32, 84, 0.96)`, `--key-word: #ffcf6b`, `--points: #dfe7ff`, `--partial: #a3b4ea`, `--source: #b4c4f7`, `--skip: #ffd98a`, `--edge-on-navy: #7f95dd`, `--placeholder-on-navy: #a9baf0`, `--level-off: #4460b4`, `--disabled-bg: #e3e8f6`, `--disabled-ink: #5d6890`, `--recording: #ff9c94`, `--font: "Fira Sans", "Segoe UI", sans-serif`, `--mono: "Fira Mono", Consolas, monospace`, `--r-control: 5px`, `--r-box: 8px`, `--r-overlay: 10px`. It also themes `::selection` (act / white) and sets `box-sizing: border-box` for everything.
- `type IconName = "file" | "globe" | "pen" | "chevron" | "check" | "back"`; `Icon({ name }: { name: IconName })` → `<svg class="icon" aria-hidden="true" viewBox="0 0 16 16">`, paths from `I` in `line.mjs`.
- `LevelBars({ db }: { db: number })`: `role="meter"` with the same aria values as `LevelMeter`, five `<i>` bars, `class="on"` on the first `Math.round(levelFraction(db) * 5)`.
- `Confirm` gets `danger?: boolean` (default false): the «yes» button has the class `danger`.
- Classes for buttons in the main window: a plain `button` is the secondary one; `primary`, `quiet`, `danger` as in `DESIGN.md`. They live under `.app` (Task 3 puts that class on the root of the main window; until then `main.tsx` puts it on `<body>`). The overlay does not get these rules.
- `RadioGroup`: same props and roles; looks like segments. The `input` is visually hidden, not `display: none`: arrows and the focus ring (`:has(:focus-visible)`) keep working.

- [ ] **Step 1: Failing tests**

```tsx
// LevelBars.test.tsx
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
  expect(screen.getByRole("meter").getAttribute("aria-valuenow")).toBe("-30");
});
// Icon.test.tsx
test("an icon is a picture next to words and is not read out", () => {
  const { container } = render(<Icon name="file" />);
  expect(container.querySelector("svg")?.getAttribute("aria-hidden")).toBe("true");
});
// RadioGroup.test.tsx
test("segments are still radio buttons with their names", () => {
  const onChange = vi.fn();
  render(<RadioGroup label="Размер" options={[["a", "Один"], ["b", "Два"]]} value="a" onChange={onChange} />);
  expect((screen.getByRole("radio", { name: "Один" }) as HTMLInputElement).checked).toBe(true);
  fireEvent.click(screen.getByRole("radio", { name: "Два" }));
  expect(onChange).toHaveBeenCalledWith("b");
});
// Confirm.test.tsx
test("only a question about deleting has a red answer", () => {
  const props = { question: "?", yes: "Да", no: "Нет", onConfirm: () => {}, onCancel: () => {} };
  const { rerender } = render(<Confirm {...props} />);
  expect(screen.getByRole("button", { name: "Да" }).classList.contains("danger")).toBe(false);
  rerender(<Confirm {...props} danger />);
  expect(screen.getByRole("button", { name: "Да" }).classList.contains("danger")).toBe(true);
});
```

- [ ] **Step 2:** `npx vitest run app/ui` — the new tests fail.
- [ ] **Step 3: Fonts.** `npm install @fontsource/fira-sans@5.3.1 @fontsource/fira-mono@5.3.1` (as `dependencies`). `fonts.css` declares its own `@font-face` rules pointing at the packages' `.woff2` files: subsets `latin`, `cyrillic` and `cyrillic-ext` for Fira Sans 400, 500, 600 and Fira Mono 400, each with the `unicode-range` of the package's full CSS, `font-display: block`. Not the package's own CSS: it would put every alphabet and old `.woff` files into the installer. No italics.
- [ ] **Step 4: Variables, controls, icons** as listed in Interfaces. Dropdown's «▾» becomes `<Icon name="chevron" />`. Both `main.tsx` import `tokens.css` and `fonts.css` first.
- [ ] **Step 5:** all checks green. `npm run build`, then: `app/dist/assets` has only the `.woff2` files named above, no CSS contains `data:font` or `http`, `app/dist/licenses/fira-OFL.txt` exists.
- [ ] **Step 6: Commit** `feat(ui): shared colours, bundled fonts and controls of the new look` (the body says why the two packages were added and how many KB they bring).

### Task 2: The overlay

**Files:**
- Create: `app/features/overlay-status/Strip.tsx`, `app/features/overlay-status/StartBlock.tsx`, `app/features/answers/sentences.ts`, `app/features/answers/sentences.test.ts`, `app/features/answers/SpokenText.tsx`
- Modify: `app/features/overlay-status/{OverlayStatus.tsx,overlay.css,OverlayStatus.test.tsx}`, `app/features/answers/{AnswerCard.tsx,AnswerList.test.tsx,answers.css}`, `app/features/transcript/transcript.css`, `app/ui/strings.ts`

**Interfaces:**
- Consumes: `Icon`, `LevelBars`, `tokens.css` from Task 1.
- Produces (stage 4 will use them for tasks on the screen): `splitSentences(line: string): string[]`; `SpokenText({ text, unfinished }: { text: string; unfinished: boolean })` → `<div class="spoken">` with one `<p>` per sentence; the classes `.card`, `.card.open`, `.card.writing`, `.question`, `.answer`.

**Decisions:**
- `Strip` (40 px, `data-tauri-drag-region` on the strip **and** on each of its parts that is not a button: Tauri looks only at the element under the pointer): `LevelBars`, the state word, then, only while listening, «Запись» and «Стоп». State word: `strings.stateNoLink` «Нет связи» when the engine is not connected or recognition is reconnecting, else `strings.stateListening` «Слушаю» or `strings.stateIdle` «Не слушаю».
- `StartBlock`, only while **not** listening: the device (one line with «…»), «Слушать», «Запись» and the label field. With answers on the screen it has the class `compact`: «Слушать», «Запись» and the label in one row, so that the answers keep their place.
- The label text stays in the state of `OverlayStatus`: it is used also when the recording starts during listening.
- Texts: `record: "Запись"`, `recordStop` → `Стоп 1:05`; the ring and the square are drawn with CSS. `sourceFiles` → `из: …`, `sourceGeneral` → `из общих знаний`, `sourceTemplate` → `В файлах этого нет — подставь своё`; icons `file`, `globe`, `pen`.
- `.heard` (transcript and skip note) is shown while listening or when it has something in it. Height: 8 px + four lines of 19 px, always. Station: `off` while not listening or while recognition is off, stopped or reconnecting; else `missed` when there is a skip note; else green.
- `role="status"` stays one element, always in the page. It is a station right under `.heard` (red, with «Настроить») when the problem needs setup, listening is on and there are no answers; otherwise it is the strip at the bottom, with «Настроить» in it when needed. Empty: takes no room.
- The question of a card is always one line with «…», also when open.
- Sizes by media queries on the width: default is the small window, `min-width: 400px` medium, `min-width: 500px` large.
- `splitSentences`: splits after `.`, `!`, `?`, `…` (with closing quotes or brackets) when whitespace and then an uppercase letter, a digit, an opening quote or bracket follows. Not after a single letter («А. Петров», «т. Е.»), not after `г. ул. им. стр. рис. проф. др. св. Mr. Mrs. Ms. Dr. St. vs. etc.`, not inside an open `**` pair. Nothing is lost except the whitespace between sentences; an empty line gives `[""]`.

- [ ] **Step 1: Failing tests**

```ts
// sentences.test.ts
test.each([
  ["Один упал. Остальные работают.", ["Один упал.", "Остальные работают."]],
  ["Правда? Да! «Так» и есть…", ["Правда?", "Да!", "«Так» и есть…"]],
  ["Він сказав «так». Потім пішов.", ["Він сказав «так».", "Потім пішов."]],
  ["Это кэш, т. е. память. Быстрая.", ["Это кэш, т. е. память.", "Быстрая."]],
  ["Книга А. Петрова про Python 3.12 и др. Языки.", ["Книга А. Петрова про Python 3.12 и др. Языки."]],
  ["Use a cache, e.g. Redis. It is fast.", ["Use a cache, e.g. Redis.", "It is fast."]],
  ["Это **важно. Очень** важно. Да.", ["Это **важно. Очень** важно.", "Да."]],
  ["Пишется сло", ["Пишется сло"]],
  ["", [""]],
])("%s", (line, parts) => expect(splitSentences(line)).toEqual(parts));
test("text that arrives later never changes the sentences before the last one", () => {
  const full = "Процесс — это программа. У неё своя память. Потоки легче, т. е. дешевле. Вот так.";
  let before: string[] = [];
  for (let n = 1; n <= full.length; n++) {
    const now = splitSentences(full.slice(0, n));
    expect(now.slice(0, before.length - 1)).toEqual(before.slice(0, -1));
    before = now;
  }
});
```

```tsx
// OverlayStatus.test.tsx, new
test("the device and the label are there before listening and not during it", () => {
  useEngine.setState({ ...open, audio: { running: false, device: "Колонки", db: -120 } });
  render(<OverlayStatus send={vi.fn(() => true)} />);
  expect(screen.getByText("Не слушаю")).toBeTruthy();
  expect(screen.getByText("Колонки")).toBeTruthy();
  apply({ type: "answers.state", state: "ready", code: null });
  expect(screen.getByText("Слушаю")).toBeTruthy();
  expect(screen.queryByText("Колонки")).toBeNull();
  expect(screen.queryByLabelText("Метка записи")).toBeNull();
});
test("a label typed before listening goes with a recording started during it", () => {
  useEngine.setState({ ...open });
  const send = vi.fn(() => true);
  render(<OverlayStatus send={send} />);
  fireEvent.change(screen.getByLabelText("Метка записи"), { target: { value: "ru-en" } });
  apply({ type: "answers.state", state: "ready", code: null });
  fireEvent.click(screen.getByRole("button", { name: "Запись" }));
  expect(send).toHaveBeenLastCalledWith({ type: "record.start", label: "ru-en" });
});
test("no link is said in the strip", () => {
  useEngine.setState({ ...open, answersState: { state: "ready", code: null } });
  render(<OverlayStatus send={vi.fn(() => true)} />);
  apply({ type: "stt.state", source: "them", state: "reconnecting", provider: "gladia", retry_in: 4 });
  expect(screen.getByText("Нет связи")).toBeTruthy();
});
test("there is one status line, also when a key is missing", () => {
  useEngine.setState({ ...open });
  render(<OverlayStatus send={vi.fn(() => true)} />);
  apply({ type: "answers.state", state: "blocked", code: "LLM_NO_KEY" });
  expect(screen.getAllByRole("status")).toHaveLength(1);
  expect(screen.getByRole("button", { name: "Настроить" })).toBeTruthy();
});
// AnswerList.test.tsx, new
test("every sentence of the full answer is a line of its own", () => {
  render(<AnswerList />);
  apply(started(1), delta(1, "body", "Один упал. Остальные работают."), done(1));
  expect(screen.getByText("Один упал.").tagName).toBe("P");
  expect(screen.getByText("Остальные работают.").tagName).toBe("P");
});
```

The existing tests follow the new texts («Запись», «Стоп 1:05», the sources without emoji) and places: what checks the device or the label does so before listening; the level test counts lit bars instead of the width.

- [ ] **Step 2:** the new tests fail. **Step 3:** implement. **Step 4:** all checks green.
- [ ] **Step 5:** look at all three sizes over white and over black with the picture tool (see the dispatch) against `docs/design/overlay.png`: no key, listening, writing, long answer, several cards, skipped question, failed answer, no link, long device name, recording, stopped with answers on the screen. Fix what differs.
- [ ] **Step 6: Commit** `feat(overlay): the line, with the answer as the largest text`.

### Task 3: The frame of the main window, profiles list, hotkeys

**Files:**
- Create: `app/features/quit/useQuit.tsx`, `app/features/hotkeys/{Hotkeys.tsx,hotkeys.css}`, `app/features/settings/WizardSteps.tsx`, `app/windows/main/Rail.tsx`
- Modify: `app/windows/main/{MainWindow.tsx,main.css,main.tsx,MainWindow.test.tsx}`, `app/ui/{Tabs.tsx,Tabs.test.tsx,ui.css,strings.ts}`, `app/features/settings/{KeysLine.tsx,FirstRun.tsx,FirstRun.test.tsx,settings.css}`, `app/features/profiles/{ProfilesSection.tsx,ProfilesSection.test.tsx,profiles.css}`

**Interfaces:**
- Consumes: buttons, `Confirm danger`, `Icon`, variables from Task 1.
- Produces: `TabList({ label, tabs, chosen, onChoose, idPrefix })` and `TabPanels({ tabs, chosen, idPrefix })` instead of `Tabs` (`type Tab = { id: string; title: string; content: ReactNode }`); `useQuit(): { button: ReactNode; question: ReactNode }` with today's logic of `Quit` unchanged; `type WizardStep = "stt" | "sound" | "claude" | "profile"`; `FirstRun` gets `step: WizardStep` and `onStep: (step: WizardStep) => void` from its parent; `WizardSteps({ step }: { step: WizardStep })`.

**Decisions:**
- `<div class="app"><aside class="rail">…</aside><main>…</main></div>`; only the page inside `main` scrolls; the error line (`role="alert"`) stays at its top, the question before quitting is a strip under the scrolling part, so it covers nothing. The rail scrolls by itself when the window is low.
- Rail: `<h1>` «Суфлёр»; the tabs (`aria-orientation="vertical"`, ArrowUp/ArrowDown as well as ArrowLeft/ArrowRight, Home, End) or, in the wizard, `<ol aria-label="Шаги">` with `aria-current="step"`; the keys; «Выйти из Суфлёра». While connecting: the name and «Выйти из Суфлёра».
- Steps: «Распознавание речи», «Проверка звука», «Ключ Claude», «Первый профиль»; the ones before the current one are `done`.
- `KeysLine` keeps its accessible names («Ответы (Claude): ключа нет»): name and state on two lines, the colon visually hidden.
- `quitHint` and its test are removed (the user agreed, 2026-12-19).
- Every page has its title as `<h2>`: «Профили», «Настройки», «Горячие клавиши»; the sections of the settings become `<h3>`.
- Profiles: title with «Новый профиль» (primary) beside it, the hint, the list; a row: station, name and summary, quiet «Изменить», «Дублировать», «Удалить» under them, «Выбрать» on the right; the chosen one has the tint and «Выбрано» with the `check` icon (`profileSelected: "Выбрано"`). The question about deleting uses `danger`.
- Hotkeys: a table, every key its own `<kbd>`, a visually hidden «+» between them: the cell reads «Ctrl+Shift+A».
- `wizardClaudeHint` says «в разделе «Настройки»» instead of «на вкладке».

- [ ] **Step 1: Failing tests** (`Tabs.test.tsx`, `MainWindow.test.tsx`)

```tsx
test("the arrows up and down go through the sections", () => {
  open();
  fireEvent.keyDown(tab("Профили"), { key: "ArrowDown" });
  expect(tab("Настройки").getAttribute("aria-selected")).toBe("true");
  expect(document.activeElement).toBe(tab("Настройки"));
  fireEvent.keyDown(tab("Настройки"), { key: "ArrowUp" });
  expect(tab("Профили").getAttribute("aria-selected")).toBe("true");
});
test("the wizard shows its steps and where the user is", () => {
  setup();
  keys(false, false);
  settings("gladia");
  const steps = within(screen.getByRole("list", { name: "Шаги" })).getAllByRole("listitem");
  expect(steps.map((s) => s.textContent)).toEqual([
    "Распознавание речи", "Проверка звука", "Ключ Claude", "Первый профиль",
  ]);
  expect(steps.map((s) => s.getAttribute("aria-current"))).toEqual(["step", null, null, null]);
});
test("a combination of keys is read as one", () => {
  open();
  fireEvent.click(tab("Клавиши"));
  expect(screen.getByRole("cell", { name: "Ctrl+Shift+A" })).toBeTruthy();
});
```

- [ ] **Step 2:** they fail. **Step 3:** implement; every existing test of quitting passes unchanged. **Step 4:** all checks green.
- [ ] **Step 5:** look at 900×640, 480×400 and 1400×900 with the picture tool: profiles (also empty, long names, the question, selecting), hotkeys, quitting asks, the error line, the wizard, connecting. Fix what differs from `docs/design/main-window.png`.
- [ ] **Step 6: Commit** `feat(main): sections, keys and quitting in a rail on the left`.

### Task 4: Settings, profile editor, files, wizard screens

**Files:**
- Modify: `app/features/settings/{SttSettings,ClaudeSettings,KeyField,FirstRun,SoundStep}.tsx`, `app/features/settings/settings.css` and their tests, `app/features/profiles/{ProfileEditor,FileDrop}.tsx`, `app/features/profiles/profiles.css`, `app/ui/{Dropdown.tsx,ui.css,strings.ts}`, `app/windows/main/MainWindow.test.tsx`

**Interfaces:** Consumes everything above. Produces `SettingRow({ label, hint, htmlFor, children })` in `app/features/settings/SettingRow.tsx` (grid: label 150 px, control the rest), for the settings of later stages.

**Decisions:**
- Settings: three white sections; «Сервис распознавания», the languages, «Ключ API», the models and «Размер» are rows. The console hint stands under the label «Ключ API». `getByLabelText("Ключ API")` still finds the input.
- The key: state with its dot, the result line, the field, the hints, then «Сохранить ключ» (primary), «Проверить ключ», «Удалить ключ» (quiet).
- Editor: `profileBack: "К списку профилей"` with the `back` icon, quiet; fields under each other, not wider than 520 px; «Сохранить» primary; the note «Профиль сохранён, но ещё не выбран» is a box with `--line-tint`. Files: a white section; a row: `file` icon and name, size or reason, «Убрать» quiet; the place to drop turns `--act-tint` while a file is over it.
- Wizard: the main button of every step is primary, the others secondary; the level is the wide `LevelMeter`, 12 px high.
- Invalid field: 2 px `--bad` border without moving the text (padding one px less).

- [ ] **Step 1: Failing test** (`ClaudeSettings.test.tsx`)

```tsx
test("what the size is about is written next to the choice", () => {
  render(<ClaudeSettings send={vi.fn(() => true)} />);
  expect(screen.getByText("Размер")).toBeTruthy();
  expect(screen.getByRole("radiogroup", { name: "Размер" })).toBeTruthy();
});
```

Existing tests change only for «К списку профилей».

- [ ] **Step 2:** it fails. **Step 3:** implement. **Step 4:** all checks green.
- [ ] **Step 5:** look at 900×640, 480×400 and whole pages with the picture tool: settings with each state of a key, checking, an open list of models, the editor (new, files with errors, files on their way, over the drop place, wrong fields, created, deleted elsewhere, leaving asks), the four steps of the wizard.
- [ ] **Step 6: Commit** `feat(main): settings, editor and wizard in the new look`.

### Task 5: Checks of the whole, documents, installer (controller)

- [ ] Readability review with `design:accessibility-review` on the real pictures; `impeccable detect --json --changed`.
- [ ] Merge `origin/main`; compare with `m4-screen` again.
- [ ] Final review of the branch, one wave of fixes.
- [ ] `docs/checklists/redesign.md`: what the user checks by eye; the row of `docs/checklists/stage-4.md` about the line above the tabs names the rail.
- [ ] `DESIGN.md` matches the code.
- [ ] Before and after pictures in all sizes; installer built and handed over.
