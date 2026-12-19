import { useEffect, useRef, type ReactNode } from "react";

/** The title of a wizard step. The button that led here is gone, and the focus with it: with
 * `focus` the title takes it, so that the keyboard goes on from the beginning of the step. */
export function StepTitle({ focus = false, children }: { focus?: boolean; children: ReactNode }) {
  const title = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    if (focus) title.current?.focus();
  }, [focus]);
  return (
    <h2 ref={title} tabIndex={-1}>
      {children}
    </h2>
  );
}
