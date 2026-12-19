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

test.each([
  ["Беру кэш, напр. Redis. Он быстрый.", ["Беру кэш, напр. Redis.", "Он быстрый."]],
  ["Занимает ок. 100 мс. Это мало.", ["Занимает ок. 100 мс.", "Это мало."]],
  ["Занимает ок. `100` мс. Это мало.", ["Занимает ок. `100` мс.", "Это мало."]],
  ["См. Гл. 3, разд. 2. Там прибл. 5 страниц.", ["См. Гл. 3, разд. 2.", "Там прибл. 5 страниц."]],
  ["Живу на вул. Хрещатик. Це центр.", ["Живу на вул. Хрещатик.", "Це центр."]],
  ["Це ім. Шевченка. Див. Розд. 4.", ["Це ім. Шевченка.", "Див. Розд. 4."]],
  ["It takes approx. 100 ms. See Fig. 2 and Sec. 3.", ["It takes approx. 100 ms.", "See Fig. 2 and Sec. 3."]],
  ["It is No. 5. Not more.", ["It is No. 5.", "Not more."]],
])("an abbreviation does not end a sentence: %s", (line, parts) => expect(splitSentences(line)).toEqual(parts));

test.each([
  ["It takes 100 ms. Then it ends.", ["It takes 100 ms.", "Then it ends."]],
  ["Wait 5 sec. Then retry.", ["Wait 5 sec.", "Then retry."]],
  ["Is it safe? No. Use a lock.", ["Is it safe?", "No.", "Use a lock."]],
  ["I said no. 5 threads are enough.", ["I said no.", "5 threads are enough."]],
  ["Всё ок. Идём дальше.", ["Всё ок.", "Идём дальше."]],
])("a word that only looks like an abbreviation ends it: %s", (line, parts) =>
  expect(splitSentences(line)).toEqual(parts),
);

test.each([
  ["Это 2**10 = 1024. Потом ещё. И всё.", ["Это 2**10 = 1024.", "Потом ещё.", "И всё."]],
  ["**O(2**n). Это** много. Да.", ["**O(2**n). Это** много.", "Да."]],
  ["Бери **SELECT ***. Потом ещё.", ["Бери **SELECT ***.", "Потом ещё."]],
  ["Пиши `a.b. C = **kw` так. Потом ещё.", ["Пиши `a.b. C = **kw` так.", "Потом ещё."]],
  ["Це об`єкт. Потім ще.", ["Це об`єкт.", "Потім ще."]],
  ["Это **важно. Очень", ["Это **важно. Очень"]],
])("a power is not an open mark, a bold part and code are not cut: %s", (line, parts) =>
  expect(splitSentences(line)).toEqual(parts),
);

test.each([
  ["Пишешь `x > 0 ? 1 : 0`, и всё. Дальше.", ["Пишешь `x > 0 ? 1 : 0`, и всё.", "Дальше."]],
  ['Пиши `print("Готово. Дальше")`. Потом запусти.', ['Пиши `print("Готово. Дальше")`.', "Потом запусти."]],
  ["Это `**kwargs`. Он собирает аргументы.", ["Это `**kwargs`.", "Он собирает аргументы."]],
  ["Считаем `2 ** 10`. Это 1024.", ["Считаем `2 ** 10`.", "Это 1024."]],
  ["Есть два метода. `append` добавляет.", ["Есть два метода.", "`append` добавляет."]],
  ["Есть два. **`append`** добавляет.", ["Есть два.", "**`append`** добавляет."]],
  ["Вызови `f()!` Потом жди.", ["Вызови `f()!`", "Потом жди."]],
  ["Бери список, напр. `items`. Це об`єкт. Він один.", ["Бери список, напр. `items`.", "Це об`єкт.", "Він один."]],
])("code is one piece and may start or end a sentence: %s", (line, parts) =>
  expect(splitSentences(line)).toEqual(parts),
);

test("text that arrives later never changes the sentences before the last one", () => {
  const full =
    "Процесс — это программа. У неё своя память. **Потоки** легче, т. е. дешевле. Вот так. " +
    "Занимает ок. 100 мс. Это мало. Wait 5 sec. Then retry. " +
    "Итого 2**10 = 1024. Пиши `a. B = **kw` так. **Важно. Очень** важно. Да. `append` добавляет.";
  let before: string[] = [];
  for (let n = 1; n <= full.length; n++) {
    const now = splitSentences(full.slice(0, n));
    expect(now.slice(0, before.length - 1)).toEqual(before.slice(0, -1));
    before = now;
  }
  expect(before).toHaveLength(13);
});
