import { cleanup, render } from "@testing-library/react";
import { afterEach, describe, expect, test } from "vitest";
import { BoldText } from "./BoldText";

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

  test("everything else is plain text", () => {
    const { text, container } = show("<b>a</b> <img src=x onerror=alert(1)> `code` # _x_ 2 * 3 &amp;");
    expect(text).toBe("<b>a</b> <img src=x onerror=alert(1)> `code` # _x_ 2 * 3 &amp;");
    expect(container.querySelector("b, img, code")).toBeNull();
  });
});
