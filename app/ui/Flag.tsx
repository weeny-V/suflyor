import type { SttLanguage } from "../lib/ws/protocol";
import { languageNames } from "./strings";

/** Drawn by hand: Windows has no flag emoji and shows 🇷🇺 as the letters «RU». */
const DRAWINGS = {
  ru: (
    <>
      <path fill="#fff" d="M0 0h18v4H0z" />
      <path fill="#1c57a5" d="M0 4h18v4H0z" />
      <path fill="#d52b1e" d="M0 8h18v4H0z" />
    </>
  ),
  uk: (
    <>
      <path fill="#0057b7" d="M0 0h18v6H0z" />
      <path fill="#ffd700" d="M0 6h18v6H0z" />
    </>
  ),
  en: (
    <>
      <path fill="#012169" d="M0 0h18v12H0z" />
      <path stroke="#fff" strokeWidth="2.6" d="m0 0 18 12M18 0 0 12" />
      <path stroke="#c8102e" strokeWidth="1" d="m0 0 18 12M18 0 0 12" />
      <path stroke="#fff" strokeWidth="4.4" d="M9 0v12M0 6h18" />
      <path stroke="#c8102e" strokeWidth="2.4" d="M9 0v12M0 6h18" />
    </>
  ),
} satisfies Record<SttLanguage, unknown>;

export function Flag({ lang }: { lang: SttLanguage }) {
  return (
    <svg className="flag" role="img" aria-label={languageNames[lang]} viewBox="0 0 18 12" width="18" height="12">
      {DRAWINGS[lang]}
    </svg>
  );
}
