import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "@/app/app";
import { DEFAULT_DIRECTION } from "@/lib/rtl_utils";
import "@/styles/globals.css";

document.documentElement.lang = "ar";
document.documentElement.dir = DEFAULT_DIRECTION;

const rootElement = document.getElementById("root");
if (!rootElement) {
  throw new Error('Root mount element "#root" was not found in index.html.');
}

createRoot(rootElement).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
