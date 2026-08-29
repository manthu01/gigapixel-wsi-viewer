import { createRoot } from "react-dom/client";
import { App } from "./App";
import "./index.css";

// No <StrictMode>: the viewer drives an imperative canvas render loop, tile
// loaders with AbortControllers, and ImageBitmap lifetimes by hand. StrictMode's
// deliberate double-invoke of effects fights that machinery (two loops, bitmaps
// closed mid-flight) without surfacing a real bug to fix.
createRoot(document.getElementById("root")!).render(<App />);
