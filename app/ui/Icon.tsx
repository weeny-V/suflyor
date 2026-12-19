import "./ui.css";

export type IconName = "file" | "globe" | "pen" | "chevron" | "check" | "back";

const paths: Record<IconName, string> = {
  file: "M4 1.8h5l3 3v9.4H4zM9 1.8v3h3",
  globe: "M8 2a6 6 0 1 0 0 12A6 6 0 0 0 8 2M2 8h12M8 2c4 4 4 8 0 12M8 2c-4 4-4 8 0 12",
  pen: "m3 13 .7-3L11 2.8 13.2 5 6 12.3z",
  chevron: "m4 6 4 4 4-4",
  check: "m3 8.5 3.2 3.2L13 5",
  back: "M10 3.5 5.5 8l4.5 4.5",
};

/** A picture next to words: the words say it, so it is hidden from screen readers. */
export function Icon({ name }: { name: IconName }) {
  return (
    <svg className="icon" aria-hidden="true" viewBox="0 0 16 16">
      <path d={paths[name]} />
    </svg>
  );
}
