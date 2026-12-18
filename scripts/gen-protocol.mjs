// Generates app/lib/ws/protocol.ts and engine/suflyor_engine/server/protocol_models.py
// from protocol/messages.schema.json. Never edit the generated files by hand.
import { spawnSync } from "node:child_process";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { compile } from "json-schema-to-typescript";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const schemaPath = resolve(root, "protocol/messages.schema.json");
const tsOut = resolve(root, "app/lib/ws/protocol.ts");
const pyOut = resolve(root, "engine/suflyor_engine/server/protocol_models.py");

const schema = JSON.parse(readFileSync(schemaPath, "utf8"));

// The schema only has $defs; give json-schema-to-typescript a root that
// references the two entry points so that every def is emitted as a named type.
const tsRoot = {
  ...schema,
  title: "ProtocolRoot",
  type: "object",
  properties: {
    command: { $ref: "#/$defs/Command" },
    event: { $ref: "#/$defs/Event" },
  },
  additionalProperties: false,
};
const ts = await compile(tsRoot, "ProtocolRoot", {
  declareExternallyReferenced: true,
  additionalProperties: false,
  bannerComment: "/* GENERATED from protocol/messages.schema.json by scripts/gen-protocol.mjs. Do not edit. */",
  cwd: dirname(schemaPath),
});
mkdirSync(dirname(tsOut), { recursive: true });
writeFileSync(tsOut, ts.replace(/\r\n/g, "\n"));

const py = spawnSync(
  "uv",
  [
    "run",
    "--project",
    "engine",
    "datamodel-codegen",
    "--input",
    schemaPath,
    "--input-file-type",
    "jsonschema",
    "--output-model-type",
    "pydantic_v2.BaseModel",
    "--use-annotated",
    "--formatters",
    "builtin",
    "--disable-timestamp",
    "--enum-field-as-literal",
    "all",
    "--output",
    pyOut,
  ],
  { cwd: root, stdio: "inherit", shell: process.platform === "win32" },
);
if (py.status !== 0) process.exit(py.status ?? 1);
