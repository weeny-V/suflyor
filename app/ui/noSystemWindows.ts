/** Call once in the entry point of every window.
 *
 * Our windows are left out of a screen share, but the menus and drag pictures that the
 * browser opens are windows of their own, and those are not. For the same reason:
 * no `title` attributes (tooltips), no native <select>, no autofill lists in text fields.
 * A middle click would start autoscroll, and the share does show its cursor. */
export function blockSystemWindows(): void {
  for (const type of ["contextmenu", "dragstart"]) {
    document.addEventListener(type, (e) => e.preventDefault());
  }
  document.addEventListener("mousedown", (e) => {
    if (e.button === 1) e.preventDefault();
  });
}

const TEXT_FIELDS = "textarea, input:not([type=radio], [type=checkbox], [type=file])";

/** Call once in a window that takes files: a file dropped past the drop area, or a link
 * dropped past a text field, would otherwise open in place of the page. The drop area
 * cancels the events before they get here. */
export function blockStrayDrops(): void {
  for (const type of ["dragover", "drop"] as const) {
    document.addEventListener(type, (e) => {
      if (e.defaultPrevented || !e.dataTransfer) return;
      const inField = e.target instanceof Element && e.target.closest(TEXT_FIELDS) !== null;
      if (inField && !e.dataTransfer.types.includes("Files")) return;
      e.preventDefault();
      e.dataTransfer.dropEffect = "none";
    });
  }
}
