import { expect, test } from "vitest";
import { splitSentences } from "./sentences";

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

test.each([
  ["**Важно.** Дальше. **Итог** такой.", ["**Важно.**", "Дальше.", "**Итог** такой."]],
  ['He said "yes." Then he left. (Really.) 5 of them.', ['He said "yes."', "Then he left.", "(Really.)", "5 of them."]],
  ["Ну… может быть. Dr. Smith, Mr. Brown и ул. Ленина.", ["Ну… может быть.", "Dr. Smith, Mr. Brown и ул. Ленина."]],
  ["1. Открой файл. 2. Сохрани.", ["1. Открой файл.", "2. Сохрани."]],
])("quotes, bold parts, abbreviations and numbers: %s", (line, parts) => expect(splitSentences(line)).toEqual(parts));

test("text that arrives later never changes the sentences before the last one", () => {
  const full = "Процесс — это программа. У неё своя память. **Потоки** легче, т. е. дешевле. Вот так.";
  let before: string[] = [];
  for (let n = 1; n <= full.length; n++) {
    const now = splitSentences(full.slice(0, n));
    expect(now.slice(0, before.length - 1)).toEqual(before.slice(0, -1));
    before = now;
  }
  expect(before).toHaveLength(4);
});
