import { memo, type ReactNode } from "react";

// What stands around a run of stars decides what it is. A power (2**10, (a+b)**2, 10**-3)
// has something to raise before it and a number or a name after it, with no word starting
// or ending there.
/** A word may start after this: the start, a space, an opening bracket or quote, a dash, a slash.
 * A straight quote opens only where a word may start itself: f'**2 is a power. */
const BEFORE_WORD = /(?:^|[\s([{«„“‘—–\-/])["']?$/;
/** Not a word: "**, " and "(**)" talk about the stars themselves. */
const NOT_WORD = /^[\s)\]}»”’,;]/;
/** The word goes on, or it is an exponent: a letter, a number, a bracket, -1, -n, .5 */
const GOES_ON = /^(?:[\p{L}\p{Nd}_([{√]|[-+](?:\d|[a-z]\b(?!$))|[.,]\d)/iu;
/** But a Cyrillic word may go on after a bold part ("**поток**и", "**індекс**ом"): nobody
 * writes a power of two Cyrillic letters. An apostrophe may stand on either side. */
const CYRILLIC_END = /\p{Script=Cyrillic}['’ʼ]?$/u;
const CYRILLIC_ENDING = /^['’ʼ\p{Script=Cyrillic}]/u;
/** A word of two letters or more is the base of a power only before a Latin letter or a digit
 * (num**2); "**API**ом", "**UTF**-8" and "**map**()" are bold words. */
const WORD_END = /[\p{L}_]{2}$/u;
const WORD_EXPONENT = /^[\p{Script=Latin}\p{Nd}_]/u;
/** Nothing is raised to a power after this: "**Итого:**42" */
const PUNCTUATION_END = /[:;!?.,…»”]$/;
/** A backtick after this is an apostrophe or a prime: об`єкт, f(x)` */
const IN_WORD = /[\p{L}\p{N})\]]$/u;

/** `open`: a bold part or code goes on to the very end of the text. */
function parse(text: string, unfinished: boolean): { nodes: ReactNode[]; open: boolean } {
  const out: ReactNode[] = [];
  let plain = "";
  let bold = "";
  let opened = 0; // how many stars opened the bold part; 0 outside of one
  let ticks = 0; // how many backticks opened the code; 0 outside of it
  const put = (piece: string) => {
    if (opened) bold += piece;
    else plain += piece;
  };
  const flush = () => {
    if (plain) out.push(plain);
    if (bold) out.push(<strong key={out.length}>{bold}</strong>);
    plain = bold = "";
    opened = 0;
  };
  const closes = (size: number, before: string, after: string) => {
    if (!after) return true;
    // not "****", which joins two bold parts
    if (size <= 3) {
      if (CYRILLIC_END.test(before) && CYRILLIC_ENDING.test(after)) return true;
      if (WORD_END.test(before) && !WORD_EXPONENT.test(after)) return true;
      if (PUNCTUATION_END.test(before)) return true;
    }
    return !GOES_ON.test(after) && (size > opened || /\S$/.test(before));
  };
  let at = 0;
  for (const piece of text.split(/(\*+|`+)/)) {
    const before = text.slice(0, at);
    at += piece.length;
    const after = text.slice(at);
    const size = piece.length;
    if (piece.startsWith("`")) {
      if (ticks === size) ticks = 0;
      else if (!ticks && !IN_WORD.test(before) && !/^\s/.test(after)) ticks = size;
      else put(piece);
    } else if (ticks || !piece.startsWith("*")) {
      put(piece);
    } else if (size === 1) {
      if (after || !unfinished) put(piece); // else it may be half of a mark
    } else if (!opened) {
      if (!BEFORE_WORD.test(before) || NOT_WORD.test(after)) put(piece);
      else {
        flush();
        opened = size;
      }
    } else if (closes(size, before, after)) {
      if (size === opened + 1) put("*"); // "**SELECT ***": this star is text
      flush();
    } else if (size <= 3 || !/\S$/.test(before) || /^\s/.test(after)) {
      put(piece);
    } // else "****": the end of one part and the start of the next
  }
  const open = opened > 0 || ticks > 0;
  flush();
  return { nodes: out, open };
}

/** Whether a bold part or code is still open at the end of this text: a cut here would leave its
 * second half without the mark. */
export function hasOpenMark(text: string): boolean {
  return parse(text, false).open;
}

/** Text with **bold** parts and `code`. Nothing else is markup: the rest, HTML included, is
 * shown as it is.
 *
 * Two stars or more are a mark only at the edge of a word, or before the ending of a Cyrillic
 * one; elsewhere they are text, as in 2**10. Marks are not shown, and neither are the backticks
 * around code, where stars are always text. A part that is not closed yet is bold (or code) to
 * the end, so what is being read does not move when the closing mark arrives. `unfinished`: more
 * text will follow, so a lone star at the very end may be half of a mark and waits for the next
 * piece. */
export const BoldText = memo(function BoldText({ text, unfinished = false }: { text: string; unfinished?: boolean }) {
  return parse(text, unfinished).nodes;
});
