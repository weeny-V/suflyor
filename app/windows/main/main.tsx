import { createRoot } from "react-dom/client";
import { quitApp } from "../../lib/tauri/engine";
import { strings } from "../../ui/strings";

createRoot(document.getElementById("root")!).render(
  <main style={{ fontFamily: "'Segoe UI', system-ui, sans-serif", padding: 24 }}>
    <h1>{strings.mainTitle}</h1>
    <p>{strings.mainPlaceholder}</p>
    <h2>{strings.hotkeysTitle}</h2>
    <table>
      <tbody>
        {strings.hotkeys.map(([keys, action]) => (
          <tr key={keys}>
            <td style={{ paddingRight: 16 }}>
              <kbd>{keys}</kbd>
            </td>
            <td>{action}</td>
          </tr>
        ))}
      </tbody>
    </table>
    <p>{strings.relaunchHint}</p>
    <button type="button" onClick={() => void quitApp()}>
      {strings.quit}
    </button>
  </main>,
);
