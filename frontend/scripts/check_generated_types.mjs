/**
 * Verifies that `frontend/src/api/api_schema.generated.ts` is strictly in sync
 * with `frontend/openapi/ordura_api_v2.4.0.json` without modifying workspace files.
 */
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const scriptDir = path.dirname(fileURLToPath(import.meta.url));
const frontendRoot = path.resolve(scriptDir, "..");
const specPath = path.join(frontendRoot, "openapi", "ordura_api_v2.4.0.json");
const generatedPath = path.join(frontendRoot, "src", "api", "api_schema.generated.ts");
const cliPath = path.join(
  frontendRoot,
  "node_modules",
  "openapi-typescript",
  "bin",
  "cli.js",
);

if (!fs.existsSync(specPath)) {
  console.error(`Missing OpenAPI snapshot: ${specPath}`);
  process.exit(1);
}
if (!fs.existsSync(generatedPath)) {
  console.error(`Missing generated TypeScript schema: ${generatedPath}`);
  process.exit(1);
}
if (!fs.existsSync(cliPath)) {
  console.error(`Missing openapi-typescript CLI at ${cliPath}. Run \`npm ci\` first.`);
  process.exit(1);
}

const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "ordura-openapi-check-"));
const tmpOut = path.join(tmpDir, "api_schema.generated.ts");

try {
  execFileSync(process.execPath, [cliPath, specPath, "-o", tmpOut], {
    cwd: frontendRoot,
    stdio: "pipe",
  });

  const expected = fs.readFileSync(tmpOut, "utf8").replace(/\r\n/g, "\n");
  const actual = fs.readFileSync(generatedPath, "utf8").replace(/\r\n/g, "\n");

  if (actual !== expected) {
    console.error(
      "OPENAPI TYPESCRIPT DRIFT DETECTED: src/api/api_schema.generated.ts does not match " +
        "openapi/ordura_api_v2.4.0.json.\n" +
        "Run `npm run generate:types` inside frontend/ and commit the updated file.",
    );
    process.exit(1);
  }

  console.log(
    "OK: src/api/api_schema.generated.ts matches openapi/ordura_api_v2.4.0.json.",
  );
} finally {
  fs.rmSync(tmpDir, { recursive: true, force: true });
}
