/* Evaluates curves with frontend/model.js for test_frontend.py. */
import { readFileSync } from "node:fs";
import * as model from "../custom_components/hcl/frontend/model.js";

const { sun, latitude, config, days, hours } = JSON.parse(readFileSync(0, "utf8"));
model.configure(sun, latitude);
const parsed = model.readConfig(config);
const values = {};
const conflicts = {};
for (const [id, curve] of Object.entries(parsed.curves)) {
  conflicts[id] = model.conflict(curve, parsed.rhythm);
  values[id] = days.map((day) => {
    const f = model.evaluate(curve, day, parsed.rhythm);
    return hours.map(f);
  });
}
console.log(JSON.stringify({ values, conflicts, written: model.writeConfig(parsed) }));
