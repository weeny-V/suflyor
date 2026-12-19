import { Fragment } from "react";
import { strings } from "../../ui/strings";
import "./hotkeys.css";

export function Hotkeys() {
  return (
    <section className="hotkeys">
      <h2>{strings.hotkeysTitle}</h2>
      <table>
        <tbody>
          {strings.hotkeys.map(([keys, action]) => (
            <tr key={keys}>
              <td>
                {keys.split("+").map((key, i) => (
                  <Fragment key={key}>
                    {i > 0 && <span className="visually-hidden">+</span>}
                    <kbd>{key}</kbd>
                  </Fragment>
                ))}
              </td>
              <td>{action}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="hint">{strings.hotkeysOnlyRunning}</p>
      <p className="hint">{strings.relaunchHint}</p>
    </section>
  );
}
