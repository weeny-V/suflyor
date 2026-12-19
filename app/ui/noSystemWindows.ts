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

/** Call once in a window that takes files: one dropped past the drop area would otherwise
 * open in place of the page. The drop area cancels the events before they get here. */
export function blockStrayDrops(): void {
  for (const type of ["dragover", "drop"] as const) {
    document.addEventListener(type, (e) => {
      if (e.defaultPrevented || !e.dataTransfer?.types.includes("Files")) return;
      e.preventDefault();
      e.dataTransfer.dropEffect = "none";
    });
  }
}
