import type {
  ErrorCode,
  KeyProvider,
  OverlaySize,
  ProfileMode,
  SkipReason,
  SttLanguage,
  SttProvider,
} from "../lib/ws/protocol";

type ErrorDetails = {
  device?: string;
  seconds?: number;
  provider?: KeyProvider;
  file?: string;
  /** The error is shown on the card of a task on the screen: it is about a task, not a question,
   * and is retried with another key. */
  onScreen?: boolean;
};

/** How to try again after a failure that may pass: the last phrase is answered again with
 * Ctrl+Shift+A, a task on the screen has to be taken again. */
const retry = (d: ErrorDetails | undefined, voice: string, screen: string): string => (d?.onScreen ? screen : voice);

const PROVIDER_CONSOLE: Record<KeyProvider, string> = {
  soniox: "console.soniox.com",
  gladia: "app.gladia.io",
  anthropic: "platform.claude.com",
};
function providerConsole(p?: KeyProvider): string {
  return p ? PROVIDER_CONSOLE[p] : PROVIDER_CONSOLE.gladia;
}
/** What to do with a key that the service has refused. */
const enterAnotherKey = (p?: KeyProvider) => `Проверь его в консоли ${providerConsole(p)} и введи заново`;
/** Next to words that say already that it was refused. */
export const refusedKeyHint = (provider: KeyProvider) => `${enterAnotherKey(provider)}.`;

export const languageNames: Record<SttLanguage, string> = { ru: "Русский", uk: "Украинский", en: "Английский" };
// Order is the canonical order of the call languages (it is also the order they are sent in).
export const languageOrder: SttLanguage[] = ["ru", "uk", "en"];
// Order is the order of the provider picker: the default (Gladia) first.
export const providerNames: Record<SttProvider, string> = { gladia: "Gladia", soniox: "Soniox" };

export const errorText: Record<ErrorCode, (d?: ErrorDetails) => string> = {
  AUDIO_NO_DEVICE: () => "Не нашёл устройство вывода звука. Проверь, что колонки или наушники подключены.",
  AUDIO_SILENCE: (d) => `Не слышу звук ${d?.seconds ?? 0} с. Проверь, что звук созвона идёт на «${d?.device ?? ""}».`,
  BAD_MESSAGE: () => "Внутренняя ошибка связи с движком. Подробности — в логе.",
  RECORD_FAILED: () => "Не удалось сохранить запись. Подробности — в логе.",
  STT_NO_KEY: () => "Нужен ключ распознавания — Ctrl+Shift+Alt+O",
  STT_BAD_KEY: (d) => `Ключ распознавания не подошёл. ${enterAnotherKey(d?.provider)} (Ctrl+Shift+Alt+O).`,
  STT_NO_BALANCE: (d) =>
    `На счёте распознавания кончились деньги. Пополни его в консоли ${providerConsole(d?.provider)}.`,
  STT_RATE_LIMIT: () => "Сервис распознавания временно ограничил запросы, переподключусь сам.",
  STT_NETWORK: () => "Нет связи с распознаванием, переподключаюсь.",
  STT_FAILED: () =>
    "Распознавание не работает из-за внутренней ошибки. Выключи и снова включи «Слушать»; подробности — в логе.",
  LLM_NO_KEY: () => "Чтобы получать ответы, добавь ключ Claude — Ctrl+Shift+Alt+O",
  LLM_BAD_KEY: () => `Ключ Claude не подошёл. ${enterAnotherKey("anthropic")} (Ctrl+Shift+Alt+O).`,
  LLM_NO_BALANCE: () =>
    "На счёте Claude кончились деньги или достигнут месячный лимит. Проверь раздел Billing в консоли platform.claude.com.",
  LLM_RATE_LIMIT: (d) =>
    `Слишком много запросов к Claude. Подожди минуту и ${retry(d, "нажми Ctrl+Shift+A", "сними задачу ещё раз (Ctrl+Shift+S)")}.`,
  LLM_NETWORK: (d) =>
    `Нет связи с Claude. Проверь интернет и ${retry(d, "нажми Ctrl+Shift+A", "сними задачу ещё раз (Ctrl+Shift+S)")}.`,
  LLM_OVERLOADED: (d) =>
    `Claude сейчас перегружен. ${retry(d, "Нажми Ctrl+Shift+A, чтобы попробовать ещё раз", "Сними задачу ещё раз (Ctrl+Shift+S)")}.`,
  LLM_REFUSED: (d) =>
    d?.onScreen ? "Claude отказался решать эту задачу." : "Claude отказался отвечать на этот вопрос.",
  LLM_BAD_MODEL: () => "Выбранная модель недоступна. Выбери другую в главном окне (Ctrl+Shift+Alt+O).",
  LLM_REJECTED: () =>
    "Claude не принял запрос. Чаще всего это лимит трат — проверь Billing в консоли platform.claude.com. Если там всё в порядке, уменьши файлы профиля.",
  LLM_FAILED: (d) =>
    `Ответ не получился из-за внутренней ошибки. ${retry(d, "Нажми Ctrl+Shift+A", "Сними задачу ещё раз (Ctrl+Shift+S)")}; подробности — в логе.`,
  NOTHING_TO_ANSWER: () => "Пока не на что отвечать: ещё нет ни одной фразы собеседника.",
  PROFILE_NOT_FOUND: () => "Этот профиль уже удалён.",
  PROFILE_SAVE_FAILED: () => "Не удалось сохранить профиль. Проверь место на диске; подробности — в логе.",
  PROFILE_TOO_BIG: () => "Файл не добавлен: профиль стал бы слишком большим. Раздели его на несколько профилей.",
  FILE_TOO_BIG: () => "Файл больше 20 МБ. Сожми его или добавь только нужные страницы.",
  FILE_UNSUPPORTED: () => "Такой файл не поддерживается. Подойдут PDF, DOCX, TXT, MD, PNG и JPG.",
  FILE_PASSWORD: () => "Файл закрыт паролем. Сохрани копию без пароля и добавь её.",
  FILE_BROKEN: () => "Не удалось прочитать файл. Открой его и сохрани заново.",
  FILE_EMPTY: () => "В файле нет текста.",
  SCREEN_FAILED: () => "Не удалось снять экран. Попробуй ещё раз; если окно защищено от съёмки, Суфлёр его не увидит.",
  SETTINGS_SAVE_FAILED: () => "Не удалось сохранить настройки. Проверь место на диске; подробности — в логе.",
  KEY_SAVE_FAILED: () => "Не удалось сохранить или удалить ключ в Windows. Попробуй ещё раз; подробности — в логе.",
};

/** The result of «check the key» in the main window: nothing reconnects there, and the
 * hotkey to open this very window would be no help. */
export function keyCheckText(code: ErrorCode | undefined, provider: KeyProvider): string {
  switch (code) {
    case "STT_NO_KEY":
    case "LLM_NO_KEY":
      return "Ключ не сохранён. Введи его и проверь ещё раз.";
    case "STT_BAD_KEY":
    case "LLM_BAD_KEY":
      return `Ключ не подошёл. ${refusedKeyHint(provider)}`;
    case "STT_RATE_LIMIT":
      return "Сервис распознавания временно ограничил запросы. Подожди минуту и проверь ещё раз.";
    case "STT_NETWORK":
      return "Нет связи с сервисом распознавания. Проверь интернет и проверь ключ ещё раз.";
    case "STT_NO_BALANCE":
      return errorText.STT_NO_BALANCE({ provider });
    case "LLM_NO_BALANCE":
      return errorText.LLM_NO_BALANCE();
    case "LLM_RATE_LIMIT":
      return "Слишком много запросов к Claude. Подожди минуту и попробуй ещё раз.";
    case "LLM_NETWORK":
      return "Нет связи с Claude. Проверь интернет и попробуй ещё раз.";
    case "LLM_OVERLOADED":
      return "Claude сейчас перегружен. Подожди минуту и попробуй ещё раз.";
    case "LLM_REJECTED":
      return "Claude не принял запрос. Чаще всего это лимит трат — проверь Billing в консоли platform.claude.com.";
    case "LLM_FAILED":
      return "Claude не ответил из-за внутренней ошибки. Попробуй ещё раз; подробности — в логе.";
    default:
      return "Не удалось проверить ключ из-за внутренней ошибки. Попробуй ещё раз; подробности — в логе.";
  }
}

/** What is known about the key of a provider; `at`: when it was checked, Unix time in seconds. */
export type KeyState = { state: "none" | "unchecked" } | { state: "works" | "refused"; at: number };

function checkedWhen(at: number, today: Date): string {
  const when = new Date(at * 1000);
  if (when.toDateString() === today.toDateString()) {
    return `сегодня в ${when.toLocaleTimeString("ru", { hour: "2-digit", minute: "2-digit" })}`;
  }
  const day = when.toLocaleDateString("ru", { day: "numeric", month: "long" });
  return when.getFullYear() === today.getFullYear() ? day : `${day} ${when.getFullYear()}`;
}

/** In the key form. */
export function keyStateText(key: KeyState, today: Date): string {
  switch (key.state) {
    case "none":
      return "Ключа нет";
    case "unchecked":
      return "Ключ сохранён, но ещё не проверен";
    case "works":
      return `Ключ работает, проверен ${checkedWhen(key.at, today)}`;
    case "refused":
      return `Ключ не подошёл, проверен ${checkedWhen(key.at, today)}`;
  }
}

/** The same beside the sections, under the name of the provider. */
export const keyStateShort: Record<KeyState["state"], string> = {
  none: "ключа нет",
  unchecked: "ключ ещё не проверен",
  works: "ключ работает",
  refused: "ключ не подошёл",
};

const NO_CONNECTION = "Нет связи с движком, попробуй ещё раз";
const NO_ANSWER = "Движок не ответил. Попробуй ещё раз; подробности — в логе.";

/** Why a command of the main window failed. */
export function actionErrorText(
  error: { code: ErrorCode; details?: ErrorDetails } | "noConnection" | "noAnswer",
): string {
  if (error === "noConnection") return NO_CONNECTION;
  if (error === "noAnswer") return NO_ANSWER;
  // the texts for the overlay speak of an answer and of the hotkey to open this window
  if (error.code.startsWith("LLM_")) return keyCheckText(error.code, "anthropic");
  return errorText[error.code](error.details);
}

/** Why a file was not added, when it is not the engine that says so. */
export const uploadProblemText = {
  folder: "Это папка. Открой её и перетащи сами файлы.",
  alreadyThere: "Файл с таким именем уже добавлен. Чтобы заменить его, сначала убери старый.",
  onItsWay: "Другой файл с таким именем уже добавляется. Если нужны оба, переименуй этот.",
} as const;

/** What a line of models is good for, next to the model. */
export function modelHint(line: string | null): string {
  switch (line) {
    case "haiku":
      return "быстрее и дешевле всего";
    case "sonnet":
      return "быстро и умно — по умолчанию";
    case "opus":
      return "умнее, но медленнее и вдвое дороже";
    case "fable":
    case "mythos":
      return "самая умная, медленная и дорогая";
    default:
      return "цена — на claude.com/pricing";
  }
}

/** The same for the model that tells questions from talk: another one is the default there. */
export function detectorHint(line: string | null): string {
  if (line === "haiku") return "быстрее и дешевле всего — по умолчанию";
  if (line === "sonnet") return "быстро и умно";
  return modelHint(line);
}

export const overlaySizeNames: Record<OverlaySize, string> = {
  small: "Маленькое",
  medium: "Среднее",
  large: "Большое",
};
export const profileModeNames: Record<ProfileMode, string> = { all: "На все вопросы", only_me: "Только мне" };

export const strings = {
  configure: "Настроить",
  sttTitle: "Распознавание речи",
  sttProviderLabel: "Сервис распознавания",
  sttLanguagesLabel: "На каких языках говорит собеседник",
  sttLanguagesHint:
    "Перед созвоном только на украинском сними «Русский» — так распознавание не спутает украинский с русским. Потом верни галочку: без неё русская речь запишется словами другого языка.",
  sttKeyLabel: "Ключ API",
  sttKeyConsole: (provider: KeyProvider) => `Ключ берётся в консоли ${providerConsole(provider)}`,
  sttKeySave: "Сохранить ключ",
  sttKeyCheck: "Проверить ключ",
  sttKeyDelete: "Удалить ключ",
  keyHidden: "••••••••••••••••", // the same for every key: not even its length is shown
  keyHiddenHint: "Ключ сохранён и скрыт. Чтобы заменить его, вставь новый прямо в это поле.",
  keysLine: "Ключи",
  keysLineStt: (provider: SttProvider) => `Распознавание (${providerNames[provider]})`,
  keysLineAnswers: "Ответы (Claude)",
  keyPasteHint: "Вставь ключ клавишами Ctrl+V: правая кнопка мыши здесь не работает.",
  keySaving: "Сохраняю…",
  keyChecking: "Проверяю ключ…",
  claudeTitle: "Claude — ответы",
  answerModelLabel: "Модель ответов",
  detectorModelLabel: "Модель проверки «это вопрос?»",
  screenModelLabel: "Модель для задач с экрана",
  screenModelHint: "думает дольше, зато точнее; снимок стоит несколько центов",
  modelsRefresh: "Обновить список моделей",
  modelsRefreshing: "Обновляю список…",
  modelsNeedKey: "Список моделей обновится, когда появится ключ.",
  overlayWindowTitle: "Окно подсказок",
  overlaySizeLabel: "Размер",
  wizardStepsLabel: "Шаги",
  wizardSteps: {
    stt: "Распознавание речи",
    sound: "Проверка звука",
    claude: "Ключ Claude",
    profile: "Первый профиль",
  },
  wizardTitle: "Первый запуск: подключи распознавание речи",
  wizardCheck: "Проверить",
  wizardStep2: "Включи любое видео",
  wizardStep2Hint: "Полоска ниже должна двигаться, пока звук идёт. Так ты увидишь, что Суфлёр слышит созвон.",
  wizardDone: "Готово",
  wizardNext: "Дальше",
  wizardSkip: "Пропустить",
  wizardKeepKey: "Продолжить с сохранённым ключом",
  wizardClaude: "Добавь ключ Claude",
  wizardClaudeHint:
    "Ответы пишет Claude. Без ключа ты увидишь только расшифровку речи. Ключ можно добавить и позже, в разделе «Настройки».",
  wizardProfile: "Создай первый профиль",
  wizardProfileHint:
    "В профиле лежат твои файлы и заметка к разговору: ответы будут опираться на них. Без профиля ответы идут из общих знаний. Профиль можно создать и позже.",
  sttReconnecting: (seconds: number) => `Нет связи с распознаванием, повтор через ${seconds} с…`,
  sttRetrySuffix: (seconds: number) => ` Повтор через ${seconds} с…`,
  answersLabel: "Ответы",
  answerWriting: "Пишу ответ…",
  answerSlow: "Claude отвечает медленно…",
  screenCardTitle: "Задача с экрана",
  // until the first words: during the start, and during the solution if the start has failed
  screenWaiting: "Разбираюсь с задачей…",
  screenSolving: "Решаю задачу…",
  screenStart: "С чего начать",
  screenResult: "Ответ",
  screenSpoken: "Что сказать дальше",
  screenChecking: "Перепроверяю…",
  screenConfirmed: "Перепроверено",
  screenCheckFailed: "Перепроверить не вышло",
  screenFix: "Поправка",
  screenCardFixed: (line: string) => `поправка: ${line}`,
  sourceFiles: (names: string[]) => `из: ${names.join(", ")}`,
  sourceGeneral: "из общих знаний",
  sourceTemplate: "В файлах этого нет — подставь своё",
  skipNote: {
    not_question: () => "Не похоже на вопрос. Ответить всё равно — Ctrl+Shift+A",
    other_person: (addressee) =>
      addressee
        ? `Вопрос адресован другому: ${addressee} (режим „Только мне“). Ответить всё равно — Ctrl+Shift+A`
        : "Вопрос адресован не тебе (режим „Только мне“). Ответить всё равно — Ctrl+Shift+A",
    check_failed: () => "Не удалось понять, вопрос ли это. Ответить — Ctrl+Shift+A",
  } satisfies Record<SkipReason, (addressee: string | null) => string>,
  skipNoteOnlyMe: "Режим „Только мне“: имя не прозвучало или это не вопрос. Ответить всё равно — Ctrl+Shift+A",
  engineRestarting: "Движок перезапускается…",
  connecting: "Подключаюсь к движку…",
  stateNoLink: "Нет связи",
  stateListening: "Слушаю",
  stateIdle: "Не слушаю",
  noDevice: "Устройство не определено",
  levelLabel: "Громкость звука",
  listen: "Слушать",
  stop: "Стоп",
  record: "Запись",
  recordStop: (seconds: number) => {
    const total = Math.max(0, Math.floor(seconds));
    const m = Math.floor(total / 60);
    const s = String(total % 60).padStart(2, "0");
    return `Стоп ${m}:${s}`;
  },
  recordLabel: "Метка записи",
  recordLabelPlaceholder: "метка, напр. ru-en",
  saved: (fileName: string) => `Сохранено: ${fileName}`,
  recordingInterrupted: "Движок перезапустился — запись прервана, начни заново.",
  listeningInterrupted: "Движок перезапустился — прослушивание остановлено.",
  mainTitle: "Суфлёр",
  tabsLabel: "Разделы",
  tabProfiles: "Профили",
  tabSettings: "Настройки",
  tabHotkeys: "Клавиши",
  cancel: "Отмена",
  profilesHint: "Профиль — это файлы и заметка к разговору. Ответы опираются на выбранный профиль.",
  profileNone: "Без профиля — ответы из общих знаний",
  profileNew: "Новый профиль",
  profileSelect: "Выбрать",
  profileSelecting: "Выбираю…",
  profileSelected: "Выбрано",
  profileEdit: "Изменить",
  profileDuplicate: "Дублировать",
  profileDuplicating: "Дублирую…",
  profileDelete: "Удалить",
  profileDeleting: "Удаляю…",
  profileDeleteAsk: (name: string) => `Удалить профиль «${name}» и его файлы?`,
  profileBack: "К списку профилей",
  profileEditTitle: "Профиль",
  profileName: "Название",
  profileNamePlaceholder: "Собеседование — Компания X",
  profileNameMissing: "Впиши название",
  profileNote: "Заметка для ответов",
  profileNotePlaceholder: "Позиция Junior Python, отвечай от первого лица",
  profileNoteTooLong: (length: number) => `Заметка слишком длинная: ${length} знаков, а можно 4000. Сократи её.`,
  profileMode: "На какие вопросы отвечать",
  profileNames: "Как к тебе обращаются",
  profileNamesHint:
    "Через запятую, например: Влад, Владислав, Vlad. Ответ будет, только если прозвучит имя или вопрос зададут всем. Для созвона один на один выбери «На все вопросы».",
  profileNamesMissing: "Впиши, как к тебе обращаются",
  profileNamesTooMany: "Можно не больше 10 обращений, каждое — до 40 знаков",
  profileModel: "Модель ответов",
  profileModelDefault: "Как в настройках",
  profileSave: "Сохранить",
  profileSaving: "Сохраняю…",
  profileSaved: "Сохранено",
  profileCreated: "Профиль сохранён, но ещё не выбран: ответы пока не опираются на него.",
  profileSelectThis: "Выбрать этот профиль",
  profileNowSelected: "Профиль выбран: ответы будут опираться на него.",
  profileGone: "Этот профиль уже удалён. Нажми «Сохранить», чтобы создать его заново; файлы придётся добавить ещё раз.",
  unsavedAsk: "Есть несохранённые изменения. Выйти без сохранения?",
  unsavedLeave: "Выйти без сохранения",
  unsavedStay: "Остаться",
  uploadingLeaveAsk:
    "Файлы ещё добавляются. Они добавятся и без этого экрана, но если какой-то не подойдёт, причина будет видна только здесь. Уйти?",
  uploadingLeave: "Уйти",
  uploadingQuitAsk: "Файлы ещё добавляются. Если выйти сейчас, добавятся не все. Выйти?",
  uploadingQuit: "Выйти",
  unsavedAndUploadingAsk: "Есть несохранённые изменения, и файлы ещё добавляются. Если выйти, они пропадут.",
  savingQuitAsk: "Изменения ещё сохраняются. Если выйти сейчас, они могут пропасть. Выйти?",
  savingAndQuitting: "Сохраняю и выхожу…",
  filesTitle: "Файлы",
  filesNeedProfile: "Сначала сохрани профиль — потом сюда можно будет добавить файлы.",
  filesDrop: "Перетащи файлы сюда или",
  filesAdd: "Добавить файлы",
  filesKinds: "Подойдут PDF, DOCX, TXT, MD, PNG и JPG до 20 МБ.",
  filesDialogHint: "Окно выбора файла видно в демонстрации экрана — добавляй файлы до созвона",
  filesPrivacy: "Файлы хранятся на этом компьютере и отправляются в Claude вместе с вопросами",
  fileRemove: "Убрать",
  fileRemoving: "Убираю…",
  fileWaiting: "в очереди",
  fileSending: "добавляю…",
  filesCount: (n: number) => `файлов: ${n}`,
  tokens: (n: number) => (n < 1000 ? "меньше 1 тыс. токенов" : `≈ ${Math.round(n / 1000)} тыс. токенов`),
  profileSize: (tokens: string) => `Объём профиля: ${tokens}`,
  profileTooBig: "Профиль большой: ответы будут медленнее и дороже",
  profileManyImages: "Сканы и фото сильно замедляют ответы. Лучше PDF или DOCX с текстом.",
  overlayTitle: "Суфлёр — оверлей",
  regionHint: "Выдели задачу мышкой. Esc — отмена",
  hotkeysTitle: "Горячие клавиши",
  // keep in step with src-tauri/src/hotkeys.rs
  hotkeys: [
    ["Ctrl+Shift+Space", "показать или скрыть подсказки"],
    ["Ctrl+Shift+L", "включить или выключить «Слушать»"],
    ["Ctrl+Shift+A", "ответить на последнюю фразу"],
    ["Ctrl+Shift+S", "снять область с задачей"],
    ["Ctrl+Shift+F", "снять весь экран"],
    ["Ctrl+Shift+Alt+S", "показать или скрыть значок в трее"],
    ["Ctrl+Shift+Alt+O", "открыть это окно"],
  ],
  hotkeysOnlyRunning: "Клавиши работают, только пока Суфлёр запущен — даже если оба его окна скрыты.",
  relaunchHint:
    "Значок в трее скрыт, а клавиши забылись? Запусти Суфлёр ещё раз из меню «Пуск»: значок и это окно вернутся.",
  quit: "Выйти из Суфлёра",
} as const;
