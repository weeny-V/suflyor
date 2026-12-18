import type { ErrorCode } from "../lib/ws/protocol";

type ErrorDetails = { device?: string; seconds?: number; provider?: "soniox" | "gladia" };

export const errorText: Record<ErrorCode, (d?: ErrorDetails) => string> = {
  AUDIO_NO_DEVICE: () => "Не нашёл устройство вывода звука. Проверь, что колонки или наушники подключены.",
  AUDIO_SILENCE: (d) =>
    `Не слышу звук ${d?.seconds ?? 0} с. Проверь, что звук созвона идёт на «${d?.device ?? ""}».`,
  BAD_MESSAGE: () => "Внутренняя ошибка связи с движком. Подробности — в логе.",
  RECORD_FAILED: () => "Не удалось сохранить запись. Подробности — в логе.",
  STT_NO_KEY: () => "Нет ключа сервиса распознавания. Добавь его в настройках.",
  STT_BAD_KEY: () => "Ключ сервиса распознавания не подошёл. Проверь его в настройках.",
  STT_NO_BALANCE: () => "На счёте сервиса распознавания кончились деньги. Пополни его в консоли провайдера.",
  STT_RATE_LIMIT: () => "Сервис распознавания временно ограничил запросы. Подожди немного.",
  STT_NETWORK: () => "Нет связи с сервисом распознавания. Переподключаюсь.",
  STT_FAILED: () => "Распознавание остановилось. Подробности — в логе.",
};

export const strings = {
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
  mainPlaceholder: "Профили и настройки появятся на следующих этапах",
  overlayTitle: "Суфлёр — оверлей",
  hotkeysTitle: "Горячие клавиши",
  // keep in step with src-tauri/src/hotkeys.rs
  hotkeys: [
    ["Ctrl+Shift+Space", "показать или скрыть подсказки"],
    ["Ctrl+Shift+Alt+S", "показать или скрыть значок в трее"],
    ["Ctrl+Shift+Alt+O", "открыть это окно"],
  ],
  relaunchHint:
    "Значок в трее скрыт, а клавиши забылись? Запусти Суфлёр ещё раз из меню «Пуск»: значок и это окно вернутся.",
  quit: "Выйти из Суфлёра",
} as const;
