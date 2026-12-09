// Generates src/edition.ts from H4's schema (TDD section 4). With --check it
// writes nothing and exits 1 if the committed file has drifted; `npm run
// typecheck` runs it that way, so CI fails on drift.
import { readFileSync, writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { compile } from "json-schema-to-typescript";

const schemaPath = fileURLToPath(new URL("../../pipeline/schemas/edition.schema.json", import.meta.url));
const outPath = fileURLToPath(new URL("../src/edition.ts", import.meta.url));

const banner =
  "// Generated from pipeline/schemas/edition.schema.json by scripts/gen-edition-types.mjs.\n" +
  "// Do not edit by hand: run `npm run gen:types`. `npm run typecheck` fails if this drifts.";

const schema = JSON.parse(readFileSync(schemaPath, "utf8"));
const ts = await compile(schema, "Edition", {
  bannerComment: banner,
  additionalProperties: false,
  format: true,
  maxItems: -1,
  style: { singleQuote: false, semi: true, printWidth: 100 },
});

if (process.argv.includes("--check")) {
  const current = readFileSync(outPath, "utf8");
  if (current !== ts) {
    console.error("src/edition.ts is out of date with the schema; run `npm run gen:types`.");
    process.exit(1);
  }
} else {
  writeFileSync(outPath, ts);
}
