/** The end of a sentence, the spaces, and what a new one starts with: an uppercase letter, a
 * digit, an opening quote or bracket. The stars are the markers of bold text. */
const BREAK = /([.!?…]+)[»”"')\]*]*(\s+)(?=\*{0,3}[\p{Lu}\p{N}«“„"'([])/gu;
/** Before a single dot: an initial or a part of «т. е.», "e.g."; a short word; the number of a list item. */
const SINGLE_LETTER = /(?:^|[^\p{L}\p{N}])\p{L}$/u;
const ABBREVIATION = /(?:^|[^\p{L}\p{N}])(?:г|ул|им|стр|рис|проф|др|св|mr|mrs|ms|dr|st|vs|etc)$/iu;
const LIST_NUMBER = /^\s*\p{N}+$/u;

/** A marker that is not closed yet; the markers are two or three stars, like in BoldText. */
function insideBold(text: string): boolean {
  const markers = (text.match(/\*{2,}/g) ?? []).filter((stars) => stars.length <= 3);
  return markers.length % 2 === 1;
}

/** One line of an answer as sentences. A doubtful dot does not split: a sentence that is too long
 * is easier to read aloud than one broken in two. Only the text before a break and the first
 * character after it count, so text that arrives later changes only the last sentence. */
export function splitSentences(line: string): string[] {
  const sentences: string[] = [];
  let start = 0;
  for (const match of line.matchAll(BREAK)) {
    const [whole, mark, spaces] = match;
    const before = line.slice(start, match.index);
    const end = match.index + whole.length - spaces.length;
    if (mark === "." && [SINGLE_LETTER, ABBREVIATION, LIST_NUMBER].some((re) => re.test(before))) continue;
    if (insideBold(line.slice(start, end))) continue;
    sentences.push(line.slice(start, end));
    start = match.index + whole.length;
  }
  return [...sentences, line.slice(start)];
}
