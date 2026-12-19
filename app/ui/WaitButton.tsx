import type { ComponentProps } from "react";

type Props = ComponentProps<"button"> & { waiting?: boolean };

/** While `waiting` it does nothing but stays focusable: a disabled button would drop the
 * focus, and who works with the keyboard would start from the top of the window again. */
export function WaitButton({ waiting = false, onClick, ...rest }: Props) {
  return (
    <button type="button" aria-disabled={waiting || undefined} onClick={waiting ? undefined : onClick} {...rest} />
  );
}
