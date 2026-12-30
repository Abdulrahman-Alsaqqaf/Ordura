import { readFileSync } from "node:fs";
import { expect, it } from "vitest";

const text = (path: string) => readFileSync(`${process.cwd()}/${path}`, "utf8");

/** Real width from the PNG header: a smaller picture than declared is what made the splash blurry. */
const png_width = (path: string) => readFileSync(`${process.cwd()}/public/${path}`).readUInt32BE(16);

it("gives phones a sharp splash icon in the brand colour", () => {
  const manifest = JSON.parse(text("public/app.webmanifest")) as {
    background_color: string;
    icons: { src: string; sizes: string }[];
  };

  for (const icon of manifest.icons) expect(`${png_width(icon.src)}x${png_width(icon.src)}`).toBe(icon.sizes);
  expect(manifest.icons.some((icon) => icon.sizes === "1024x1024")).toBe(true);
  expect(text("index.html")).toContain('rel="manifest" href="/app.webmanifest"');
  expect(text("index.html")).toContain(`background: ${manifest.background_color}`);
});
