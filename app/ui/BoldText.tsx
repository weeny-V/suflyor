import { memo, type ReactNode } from "react";

function parse(text: string): ReactNode[] {
  const out: ReactNode[] = [];
  let bold = "";
  let opened = 0; // how many stars opened the bold part; 0 outside of one
  const close = () => {
    if (bold) out.push(<strong key={out.length}>{bold}</strong>);
    bold = "";
    opened = 0;
  };
  for (const piece of text.split(/(\*{2,})/)) {
    const stars = /^\*{2,}$/.test(piece) ? piece.length : 0;
    if (stars === 0) {
      if (opened) bold += piece;
      else if (piece) out.push(piece);
    } else if (stars > 3) {
      continue; // the end of one part and the start of the next
    } else if (opened) {
      if (stars > opened) bold += "*"; // "**SELECT ***": this star is text
      close();
    } else {
      opened = stars;
    }
  }
  close();
  return out;
}

/** Text with **bold** parts. Nothing else is markup: the rest, HTML included, is shown as it is.
 *
 * The markers (two stars, or three) are never shown. A part that is not closed yet is bold to
 * the end, so a word does not change its width when the closing marker arrives. `unfinished`:
 * more text will follow, so a lone star at the very end may be half of a marker and waits for
 * the next piece. */
export const BoldText = memo(function BoldText({ text, unfinished = false }: { text: string; unfinished?: boolean }) {
  return parse(unfinished ? text.replace(/(^|[^*])\*$/, "$1") : text);
});
