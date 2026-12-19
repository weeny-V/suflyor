import { cleanup, render } from "@testing-library/react";
import { afterEach, describe, expect, test } from "vitest";
import { BoldText, hasOpenMark } from "./BoldText";

afterEach(cleanup);

function show(text: string, unfinished = false) {
  const { container } = render(<BoldText text={text} unfinished={unfinished} />);
  return {
    text: container.textContent,
    bold: [...container.querySelectorAll("strong")].map((b) => b.textContent),
    container,
  };
}

describe("BoldText", () => {
  test("bold parts", () => {
    expect(show("Процесс — **своя память**, поток — **общая**.")).toMatchObject({
      text: "Процесс — своя память, поток — общая.",
      bold: ["своя память", "общая"],
    });
  });

  test("bold markers are never shown, unclosed ones included", () => {
    expect(show("слово **ключ")).toMatchObject({ text: "слово ключ", bold: ["ключ"] });
    expect(show("конец **")).toMatchObject({ text: "конец ", bold: [] });
    expect(show("****")).toMatchObject({ text: "", bold: [] });
  });

  test("three stars in a row are a marker too; a star that belongs to the text stays", () => {
    expect(show("это ***важно*** знать")).toMatchObject({ text: "это важно знать", bold: ["важно"] });
    expect(show("***важ", true)).toMatchObject({ text: "важ", bold: ["важ"] });
    expect(show("не бери **SELECT ***, бери столбцы")).toMatchObject({
      text: "не бери SELECT *, бери столбцы",
      bold: ["SELECT *"],
    });
    expect(show("**а****б** в")).toMatchObject({ text: "аб в", bold: ["аб"] });
  });

  test("half a marker at the end of unfinished text waits for the other half", () => {
    expect(show("слово *", true).text).toBe("слово ");
    expect(show("**ключ*", true)).toMatchObject({ text: "ключ", bold: ["ключ"] });
    expect(show("SELECT *").text).toBe("SELECT *");
  });

  test.each([
    "k = 2**10 = 1024",
    "x**2 + y**2",
    "a ** b",
    "(a + b)**2 = c**(n + 1)",
    "10**-3",
    "f'**2 + g\"**2",
    "степень (**), а не ^",
    "пишем **, а не ^",
    "2**",
  ])("stars of a power are text: %s", (text) => {
    expect(show(text)).toMatchObject({ text, bold: [] });
  });

  test.each([
    ["**O(2**n)** time", "O(2**n) time", ["O(2**n)"]],
    ["**2**10 = 1024** вариантов", "2**10 = 1024 вариантов", ["2**10 = 1024"]],
    ["**x**2 + y**2** и всё", "x**2 + y**2 и всё", ["x**2 + y**2"]],
    ["**10**-3** и **2**-n**", "10**-3 и 2**-n", ["10**-3", "2**-n"]],
    ["**f**(n+1)**, **x**.5**", "f**(n+1), x**.5", ["f**(n+1)", "x**.5"]],
    ["**a ** b** c", "a ** b c", ["a ** b"]],
  ])("a power inside a bold part: %s", (text, shown, bold) => {
    expect(show(text)).toMatchObject({ text: shown, bold });
  });

  test("bold next to brackets, quotes, dashes and punctuation", () => {
    expect(show('(**а**) «**б**» "**в**" —**г**— **д**, **е**: **ж**.')).toMatchObject({
      text: '(а) «б» "в" —г— д, е: ж.',
      bold: ["а", "б", "в", "г", "д", "е", "ж"],
    });
    expect(show("**TCP**-соединение, **TCP**/**UDP**, **«да»**")).toMatchObject({
      text: "TCP-соединение, TCP/UDP, «да»",
      bold: ["TCP", "TCP", "UDP", "«да»"],
    });
  });

  test.each([
    ["**поток**и работают", "потоки работают", ["поток"]],
    [
      "за **індекс**ом, **ключ**ї, **ключ**є, **ключ**ґ",
      "за індексом, ключї, ключє, ключґ",
      ["індекс", "ключ", "ключ", "ключ"],
    ],
    ["**об**'єкт, **об**’єкт, **об**ʼєкт", "об'єкт, об’єкт, обʼєкт", ["об", "об", "об"]],
    ["**об'**єкт, **об’**єкт, **обʼ**єкт", "об'єкт, об’єкт, обʼєкт", ["об'", "об’", "обʼ"]],
  ])("bold may end before the ending of a Cyrillic word: %s", (text, shown, bold) => {
    expect(show(text)).toMatchObject({ text: shown, bold });
  });

  test.each([
    ["**API**ом, **JOIN**ы", "APIом, JOINы", ["API", "JOIN"]],
    ["**UTF**-8 и **DNS**-a", "UTF-8 и DNS-a", ["UTF", "DNS"]],
    ["**map**() и **dict**[k]", "map() и dict[k]", ["map", "dict"]],
    ["**Вопрос:**Ответ, **Итого:**42", "Вопрос:Ответ, Итого:42", ["Вопрос:", "Итого:"]],
    ["**v**² = 2gh, **a**₁", "v² = 2gh, a₁", ["v", "a"]],
    ["**num**2 + len**k** да", "num**2 + len**k да", ["num**2 + len**k"]],
  ])("a whole word in bold is not the base of a power: %s", (text, shown, bold) => {
    expect(show(text)).toMatchObject({ text: shown, bold });
  });

  test("a single letter or a digit is: Latin letters and digits are a power", () => {
    for (const power of ["x**y", "x**2", "2**x", "х**2", "2**х", "x**х", "х**x", "f'**х"]) {
      expect(show(`**${power}** да`)).toMatchObject({ text: `${power} да`, bold: [power] });
    }
  });

  test("the ending of a word that comes later moves nothing and shows no stars", () => {
    const { container, rerender } = render(<BoldText text="**поток*" unfinished />);
    for (const text of ["**поток**", "**поток**и", "**поток**и **індекс**", "**поток**и **індекс**ом"]) {
      rerender(<BoldText text={text} unfinished />);
      expect(container.textContent).toBe(text.replaceAll("*", ""));
      expect(container.querySelector("strong")?.textContent).toBe("поток");
    }
  });

  test("text between backticks is shown as it is, without the backticks", () => {
    expect(show("Берём `2**10`, `**kwargs` и `a * b`")).toMatchObject({
      text: "Берём 2**10, **kwargs и a * b",
      bold: [],
    });
    expect(show("`**не жирно**`, **жирно**")).toMatchObject({ text: "**не жирно**, жирно", bold: ["жирно"] });
    expect(show("``a`b`` дальше")).toMatchObject({ text: "a`b дальше", bold: [] });
    // the part as a whole may be bold; the marks inside the backticks are still text
    expect(show("**`x ** y`** тут")).toMatchObject({ text: "x ** y тут", bold: ["x ** y"] });
    expect(show("`x`**2 и `y`")).toMatchObject({ text: "x**2 и y", bold: [] });
  });

  test("a backtick that is not closed yet is not shown; one inside a word is text", () => {
    for (const unfinished of [true, false]) {
      expect(show("Берём `", unfinished).text).toBe("Берём ");
      expect(show("Берём `**a** b", unfinished)).toMatchObject({ text: "Берём **a** b", bold: [] });
    }
    expect(show("об`єкт **важливий**")).toMatchObject({ text: "об`єкт важливий", bold: ["важливий"] });
    expect(show("символ ` и **ключ**")).toMatchObject({ text: "символ ` и ключ", bold: ["ключ"] });
  });

  test.each([
    "k = 2**10 = 1024",
    "**Процесс** — `x**2`, **O(2**n)** и `**kwargs` (**да**)",
    "***важно*** и **SELECT ***, дальше",
    "**TCP**-соединение",
    "**UTF**-8, **API**ом, **map**(), **v**² и **Вопрос:**Ответ",
    "**поток**и, **індекс**ом, **об**ʼєкт і **обʼ**єкт",
  ])("what is already read does not change while the text grows: %s", (text) => {
    const whole = show(text);
    for (let n = 1; n <= text.length; n++) {
      const part = show(text.slice(0, n), true);
      expect(whole.text?.startsWith(part.text ?? "?"), `${part.text}`).toBe(true);
      expect(whole.bold.join("|").startsWith(part.bold.join("|")), `bold: ${part.bold}`).toBe(true);
    }
  });

  test.each([
    ["2**10 = 1024.", false],
    ["**важно.", true],
    ["**важно.**", false],
    ["**O(2**n)", true],
    ["**O(2**n)**", false],
    ["код `a.", true],
    ["код `a. **b`", false],
    ["об`єкт", false],
    ["слово **", true],
    ["", false],
  ])("a part that is still open at the end: %s", (text, open) => expect(hasOpenMark(text)).toBe(open));

  test("everything else is plain text", () => {
    const { text, container } = show("<b>a</b> <img src=x onerror=alert(1)> # _x_ 2 * 3 &amp;");
    expect(text).toBe("<b>a</b> <img src=x onerror=alert(1)> # _x_ 2 * 3 &amp;");
    expect(container.querySelector("b, img, code")).toBeNull();
  });
});
