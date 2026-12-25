/* Prints every language's keys and placeholders for test_frontend.py. */
import { readFileSync } from "node:fs";
import { LANGUAGES } from "../custom_components/hcl/frontend/strings.js";

const flat = (strings, prefix = "") =>
  Object.entries(strings).flatMap(([key, text]) =>
    typeof text === "string"
      ? [`${prefix}${key} ${(text.match(/\{\w+\}/g) ?? []).sort().join(" ")}`.trim()]
      : flat(text, `${prefix}${key}.`),
  );
const folder = new URL("../custom_components/hcl/frontend/", import.meta.url);
const code = ["panel.js", "dialog.js"].map((f) => readFileSync(new URL(f, folder), "utf8")).join("\n");
const used = [...code.matchAll(/\bt\("([\w.]+)"/g)].map((m) => m[1]);
console.log(
  JSON.stringify({
    used: [...new Set(used)],
    languages: Object.fromEntries(Object.entries(LANGUAGES).map(([l, s]) => [l, flat(s)])),
  }),
);
