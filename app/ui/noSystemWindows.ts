/** Call once in the entry point of every window.
 *
 * Our windows are left out of a screen share, but the menus and drag pictures that the
 * browser opens are windows of their own, and those are not. For the same reason:
 * no `title` attributes (tooltips) and no autofill lists in text fields. */
export function blockSystemWindows(): void {
  for (const type of ["contextmenu", "dragstart"]) {
    document.addEventListener(type, (e) => e.preventDefault());
  }
}
