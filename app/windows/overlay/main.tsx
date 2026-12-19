import "../../ui/tokens.css";
import "../../ui/fonts.css";
import { createRoot } from "react-dom/client";
import { startEngine } from "../../features/engine/start";
import { OverlayStatus } from "../../features/overlay-status/OverlayStatus";
import { blockSystemWindows } from "../../ui/noSystemWindows";

blockSystemWindows();
const { client } = startEngine();

createRoot(document.getElementById("root")!).render(<OverlayStatus send={(cmd) => client.send(cmd)} />);
