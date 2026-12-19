import "../../ui/tokens.css";
import "../../ui/fonts.css";
import { createRoot } from "react-dom/client";
import { startEngine } from "../../features/engine/start";
import type { Send } from "../../features/engine/request";
import { blockStrayDrops, blockSystemWindows } from "../../ui/noSystemWindows";
import { MainWindow } from "./MainWindow";

// the controls of the main window live under .app; Task 3 moves the class to the root
document.body.classList.add("app");
blockSystemWindows();
blockStrayDrops();
const { client } = startEngine();
const send: Send = (cmd) => client.send(cmd); // one for good: effects depend on it

createRoot(document.getElementById("root")!).render(<MainWindow send={send} />);
