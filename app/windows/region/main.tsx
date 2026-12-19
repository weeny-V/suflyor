import "../../ui/tokens.css";
import "../../ui/fonts.css";
import { createRoot } from "react-dom/client";
import { RegionSelect } from "../../features/region-select/RegionSelect";
import { blockSystemWindows } from "../../ui/noSystemWindows";

blockSystemWindows();

createRoot(document.getElementById("root")!).render(<RegionSelect />);
