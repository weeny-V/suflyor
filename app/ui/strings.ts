import type { ErrorCode, KeyProvider, SkipReason, SttLanguage, SttProvider } from "../lib/ws/protocol";

type ErrorDetails = { device?: string; seconds?: number; provider?: KeyProvider; file?: string };

const PROVIDER_CONSOLE: Record<KeyProvider, string> = {
  soniox: "console.soniox.com",
  gladia: "app.gladia.io",
  anthropic: "platform.claude.com",
};
function providerConsole(p?: KeyProvider): string {
  return p ? PROVIDER_CONSOLE[p] : PROVIDER_CONSOLE.gladia;
}
// Order is the order of the provider picker: the default (Gladia) first.
// Order is the canonical order of the call languages (it is also the order they are sent in).
export const languageNames: Record<SttLanguage, string> = { ru: "Русский", uk: "Украинский", en: "Английский" };
export const languageOrder: SttLanguage[] = ["ru", "uk", "en"];
export const providerNames: Record<SttProvider, string> = { gladia: "Gladia", soniox: "Soniox" };

export const errorText: Record<ErrorCode, (d?: ErrorDetails) => string> = {
  AUDIO_NO_DEVICE: () => "Не нашёл устройство вывода звука. Проверь, что колонки или наушники подключены.",
  AUDIO_SILENCE: (d) => `Не слышу звук ${d?.seconds ?? 0} с. Проверь, что звук созвона идёт на «${d?.device ?? ""}».`,
  BAD_MESSAGE: () => "Внутренняя ошибка связи с движком. Подробности — в логе.",
  RECORD_FAILED: () => "Не удалось сохранить запись. Подробности — в логе.",
  STT_NO_KEY: () => "Нужен ключ распознавания — Ctrl+Shift+Alt+O",
  STT_BAD_KEY: (d) =>
    `Ключ распознавания не подошёл. Проверь его в консоли ${providerConsole(d?.provider)} и введи заново (Ctrl+Shift+Alt+O).`,
  STT_NO_BALANCE: (d) =>
    `На счёте распознавания кончились деньги. Пополни его в консоли ${providerConsole(d?.provider)}.`,
  STT_RATE_LIMIT: () => "Сервис распознавания временно ограничил запросы, переподключусь сам.",
  STT_NETWORK: () => "Нет связи с распознаванием, переподключаюсь.",
  STT_FAILED: () =>
    "Распознавание не работает из-за внутренней ошибки. Выключи и снова включи «Слушать»; подробности — в логе.",
  LLM_NO_KEY: () => "Чтобы получать ответы, добавь ключ Claude — Ctrl+Shift+Alt+O",
  LLM_BAD_KEY: () =>
    "Ключ Claude не подошёл. Проверь его в консоли platform.claude.com и введи заново (Ctrl+Shift+Alt+O).",
  LLM_NO_BALANCE: () =>
    "На счёте Claude кончились деньги или достигнут месячный лимит. Проверь раздел Billing в консоли platform.claude.com.",
  LLM_RATE_LIMIT: () => "Слишком много запросов к Claude. Подожди минуту и нажми Ctrl+Shift+A.",
  LLM_NETWORK: () => "Нет связи с Claude. Проверь интернет и нажми Ctrl+Shift+A.",
  LLM_OVERLOADED: () => "Claude сейчас перегружен. Нажми Ctrl+Shift+A, чтобы попробовать ещё раз.",
  LLM_REFUSED: () => "Claude отказался отвечать на этот вопрос.",
  LLM_BAD_MODEL: () => "Выбранная модель недоступна. Выбери другую в главном окне (Ctrl+Shift+Alt+O).",
  LLM_REJECTED: () =>
    "Claude не принял запрос. Чаще всего это лимит трат — проверь Billing в консоли platform.claude.com. Если там всё в порядке, уменьши файлы профиля.",
  LLM_FAILED: () => "Ответ не получился из-за внутренней ошибки. Нажми Ctrl+Shift+A; подробности — в логе.",
  NOTHING_TO_ANSWER: () => "Пока не на что отвечать: ещё нет ни одной фразы собеседника.",
  PROFILE_NOT_FOUND: () => "Этот профиль уже удалён.",
  PROFILE_SAVE_FAILED: () => "Не удалось сохранить профиль. Проверь место на диске; подробности — в логе.",
  PROFILE_TOO_BIG: () => "Файл не добавлен: профиль стал бы слишком большим. Раздели его на несколько профилей.",
  FILE_TOO_BIG: () => "Файл больше 20 МБ. Сожми его или добавь только нужные страницы.",
  FILE_UNSUPPORTED: () => "Такой файл не поддерживается. Подойдут PDF, DOCX, TXT, MD, PNG и JPG.",
  FILE_PASSWORD: () => "Файл закрыт паролем. Сохрани копию без пароля и добавь её.",
  FILE_BROKEN: () => "Не удалось прочитать файл. Открой его и сохрани заново.",
  FILE_EMPTY: () => "В файле нет текста.",
  SETTINGS_SAVE_FAILED: () => "Не удалось сохранить настройки. Проверь место на диске; подробности — в логе.",
  KEY_SAVE_FAILED: () => "Не удалось сохранить или удалить ключ в Windows. Попробуй ещё раз; подробности — в логе.",
};

/** The result of «check the key» in the main window: nothing reconnects there, and the
 * hotkey to open this very window would be no help. */
export function keyCheckText(code: ErrorCode | undefined, provider: SttProvider): string {
  switch (code) {
    case "STT_NO_KEY":
      return "Ключ не сохранён. Введи его и проверь ещё раз.";
    case "STT_BAD_KEY":
      return `Ключ не подошёл. Проверь его в консоли ${providerConsole(provider)} и введи заново.`;
    case "STT_RATE_LIMIT":
      return "Сервис распознавания временно ограничил запросы. Подожди минуту и проверь ещё раз.";
    case "STT_NETWORK":
      return "Нет связи с сервисом распознавания. Проверь интернет и проверь ключ ещё раз.";
    case "STT_NO_BALANCE":
      return errorText.STT_NO_BALANCE({ provider });
    default:
      return "Не удалось проверить ключ из-за внутренней ошибки. Попробуй ещё раз; подробности — в логе.";
  }
}

export const strings = {
  configure: "Настроить",
  sttTitle: "Распознавание речи",
  sttProviderLabel: "Сервис распознавания",
  sttLanguagesLabel: "На каких языках говорит собеседник",
  sttLanguagesHint:
    "Перед созвоном только на украинском сними «Русский» — так распознавание не спутает украинский с русским.",
  sttKeyLabel: "Ключ API",
  sttKeyConsole: (provider: SttProvider) => `Ключ берётся в консоли ${providerConsole(provider)}`,
  sttKeySave: "Сохранить ключ",
  sttKeySaved: "Ключ сохранён",
  sttKeyMissing: "Ключа нет",
  sttKeyCheck: "Проверить ключ",
  sttKeyWorks: "Ключ работает",
  sttKeyDelete: "Удалить ключ",
  wizardTitle: "Первый запуск: подключи распознавание речи",
  wizardCheck: "Проверить",
  wizardStep2: "Включи любое видео",
  wizardStep2Hint: "Полоска ниже должна двигаться, пока звук идёт. Так ты увидишь, что Суфлёр слышит созвон.",
  wizardDone: "Готово",
  sttReconnecting: (seconds: number) => `Нет связи с распознаванием, повтор через ${seconds} с…`,
  sttRetrySuffix: (seconds: number) => ` Повтор через ${seconds} с…`,
  answersLabel: "Ответы",
  answerWriting: "Пишу ответ…",
  answerSlow: "Claude отвечает медленно…",
  sourceFiles: (names: string[]) => `📄 из: ${names.join(", ")}`,
  sourceGeneral: "🌐 из общих знаний",
  sourceTemplate: "✏️ В файлах этого нет — подставь своё",
  skipNote: {
    not_question: () => "Не похоже на вопрос. Ответить всё равно — Ctrl+Shift+A",
    other_person: (addressee) =>
      addressee
        ? `Вопрос адресован другому: ${addressee} (режим „Только мне“). Ответить всё равно — Ctrl+Shift+A`
        : "Вопрос адресован не тебе (режим „Только мне“). Ответить всё равно — Ctrl+Shift+A",
    check_failed: () => "Не удалось понять, вопрос ли это. Ответить — Ctrl+Shift+A",
  } satisfies Record<SkipReason, (addressee: string | null) => string>,
  engineRestarting: "Движок перезапускается…",
  connecting: "Подключаюсь к движку…",
  noDevice: "Устройство не определено",
  listen: "Слушать",
  stop: "Стоп",
  record: "● Запись",
  recordStop: (seconds: number) => {
    const total = Math.max(0, Math.floor(seconds));
    const m = Math.floor(total / 60);
    const s = String(total % 60).padStart(2, "0");
    return `■ Стоп ${m}:${s}`;
  },
  recordLabel: "Метка записи",
  recordLabelPlaceholder: "метка, напр. ru-en",
  saved: (fileName: string) => `Сохранено: ${fileName}`,
  recordingInterrupted: "Движок перезапустился — запись прервана, начни заново.",
  listeningInterrupted: "Движок перезапустился — прослушивание остановлено.",
  mainTitle: "Суфлёр",
  overlayTitle: "Суфлёр — оверлей",
  hotkeysTitle: "Горячие клавиши",
  // keep in step with src-tauri/src/hotkeys.rs
  hotkeys: [
    ["Ctrl+Shift+Space", "показать или скрыть подсказки"],
    ["Ctrl+Shift+L", "включить или выключить «Слушать»"],
    ["Ctrl+Shift+A", "ответить на последнюю фразу"],
    ["Ctrl+Shift+Alt+S", "показать или скрыть значок в трее"],
    ["Ctrl+Shift+Alt+O", "открыть это окно"],
  ],
  relaunchHint:
    "Значок в трее скрыт, а клавиши забылись? Запусти Суфлёр ещё раз из меню «Пуск»: значок и это окно вернутся.",
  quit: "Выйти из Суфлёра",
} as const;
