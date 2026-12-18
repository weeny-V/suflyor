import { createRoot } from "react-dom/client";
import { strings } from "../../ui/strings";

createRoot(document.getElementById("root")!).render(
  <main style={{ fontFamily: "'Segoe UI', system-ui, sans-serif", padding: 24 }}>
    <h1>{strings.mainTitle}</h1>
    <p>{strings.mainPlaceholder}</p>
  </main>,
);
