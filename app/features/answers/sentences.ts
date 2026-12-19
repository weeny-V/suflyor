import { hasOpenMark } from "../../ui/BoldText";

/** The end of a sentence, the spaces, and what a new one starts with: an uppercase letter, a
 * digit, an opening quote or bracket, or code, whatever is in it. The stars and the backticks are
 * the markers of bold text and code. */
const BREAK = /([.!?…]+)[»”"')\]*`]*(\s+)(?=\*{0,3}(?:[\p{Lu}\p{N}«“„"'([]|`\S))/gu;
/** What stands before a single dot that does not end a sentence. */
const NOT_AN_END = [
  /(?:^|[^\p{L}\p{N}])\p{L}$/u, // an initial, a part of «т. е.» or "e.g."
  /^\s*\p{N}+$/u, // the number of a list item
  /(?:^|[^\p{L}\p{N}])(?:г|ул|им|стр|рис|проф|др|св|напр|см|прибл|гл|разд)$/iu,
  /(?:^|[^\p{L}\p{N}])(?:вул|ім|див|розд|vs|etc|approx|fig)$/iu,
  /(?:^|[^\p{L}\p{N}])(?:Mr|Mrs|Ms|Dr|St)$/u, // "100 ms." is not a title
];
/** These are words of their own too («всё ок», "5 sec", "No."): only before a number. */
const NOT_AN_END_BEFORE_NUMBER = /(?:^|[^\p{L}\p{N}])(?:[Оо]к|[Ss]ec|No)$/u;
const NUMBER = /^\*{0,3}`?\p{N}/u;

function isAbbreviation(before: string, after: string): boolean {
  if (NOT_AN_END.some((re) => re.test(before))) return true;
  return NOT_AN_END_BEFORE_NUMBER.test(before) && NUMBER.test(after);
}

/** One line of an answer as sentences. A doubtful dot does not split: a sentence that is too long
 * is easier to read aloud than one broken in two. Only the text before a break and the first
 * characters after it count, so text that arrives later changes only the last sentence. */
export function splitSentences(line: string): string[] {
  const sentences: string[] = [];
  let start = 0;
  for (const match of line.matchAll(BREAK)) {
    const [whole, mark, spaces] = match;
    const before = line.slice(start, match.index);
    const end = match.index + whole.length - spaces.length;
    if (mark === "." && isAbbreviation(before, line.slice(match.index + whole.length))) continue;
    if (hasOpenMark(line.slice(start, end))) continue;
    sentences.push(line.slice(start, end));
    start = match.index + whole.length;
  }
  return [...sentences, line.slice(start)];
}
