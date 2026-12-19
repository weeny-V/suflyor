import type { ReactNode } from "react";
import { strings } from "../../ui/strings";

type Props = {
  /** The sections or the steps of the wizard; nothing while connecting. */
  children?: ReactNode;
  keys?: ReactNode;
  quit: ReactNode;
};

/** What stays in sight whatever the page shows: where the user is, the keys, quitting. */
export function Rail({ children, keys, quit }: Props) {
  return (
    <aside className="rail">
      <h1>{strings.mainTitle}</h1>
      {children}
      <div className="rail-end">
        {keys}
        {quit}
      </div>
    </aside>
  );
}
