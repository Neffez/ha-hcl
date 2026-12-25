/* The curve model of ../curve.py in JavaScript, so the editor can redraw while
   dragging. tests/test_frontend.py compares both.

   Times are local hours of the day. A point is {anchor, offset, earliest,
   latest, value}: anchor is "clock", "wake", "bed", "sunrise", "noon" or
   "sunset"; offset, earliest and latest are minutes; value is 0 to 100. */

export const ANCHORS = ["clock", "wake", "sunrise", "noon", "sunset", "bed"];

const DAY = 864e5;
const GAP = 5 / 60; // hours that must stay between two points; Home Assistant wants one minute
const clamp = (x, low, high) => Math.min(high, Math.max(low, x));
const mix = (a, b, f) => a + (b - a) * f;
const wrap = (t) => ((t % 24) + 24) % 24;

let sunTable = null;
let latitude = 0;

/* table: {sunrise, noon, sunset}, each with the local hour for every day of a year */
export function configure(table, lat) {
  sunTable = table;
  latitude = lat;
}

export const shiftDate = (date, days) =>
  new Date(Date.parse(date) + days * DAY).toISOString().slice(0, 10);

/* The table's year stands for every year; the difference is seconds. */
function dayIndex(date) {
  const ms = Date.parse(date);
  const start = Date.UTC(new Date(ms).getUTCFullYear(), 0, 1);
  return Math.min(sunTable.noon.length - 1, Math.round((ms - start) / DAY));
}

export function sun(date) {
  const i = dayIndex(date);
  return { sunrise: sunTable.sunrise[i], noon: sunTable.noon[i], sunset: sunTable.sunset[i] };
}

/* Height of the sun in degrees, good enough to colour the sky. */
export function sunHeight(date, t) {
  const rad = Math.PI / 180;
  const declination = -23.44 * Math.cos((2 * Math.PI * (dayIndex(date) + 10)) / 365) * rad;
  const hour = (t - sun(date).noon) * 15 * rad;
  const lat = latitude * rad;
  return (
    Math.asin(
      Math.sin(lat) * Math.sin(declination) +
        Math.cos(lat) * Math.cos(declination) * Math.cos(hour),
    ) / rad
  );
}

export function anchorTime(anchor, date, rhythm) {
  if (anchor === "clock") return 0;
  if (anchor === "wake") return rhythm.wake / 60;
  if (anchor === "bed") return rhythm.bed / 60 + (rhythm.bed < 720 ? 24 : 0);
  return sun(date)[anchor];
}

const nearest = (clock, t) => clock + 24 * Math.round((t - clock) / 24);

export function timeOf(point, date, rhythm) {
  const anchor = anchorTime(point.anchor, date, rhythm);
  if (anchor === null) return NaN;
  let t = anchor + point.offset / 60;
  if (point.earliest != null) t = Math.max(t, nearest(point.earliest / 60, t));
  if (point.latest != null) t = Math.min(t, nearest(point.latest / 60, t));
  return t;
}

function slope(p, q, r) {
  const h0 = q[0] - p[0];
  const h1 = r[0] - q[0];
  const s0 = (q[1] - p[1]) / h0;
  const s1 = (r[1] - q[1]) / h1;
  if (!(s0 * s1 > 0)) return 0;
  const w0 = 2 * h1 + h0;
  const w1 = h1 + 2 * h0;
  return (w0 + w1) / (w0 / s0 + w1 / s1);
}

/* Returns a function from hour (0 to 28) to 0..100 for this day. */
export function evaluate(curve, date, rhythm) {
  if (curve.points.length === 1) return () => curve.points[0].value;
  const pts = [];
  for (let shift = -2; shift <= 3; shift++) {
    const day = shiftDate(date, shift);
    for (const p of curve.points) pts.push([timeOf(p, day, rhythm) + 24 * shift, p.value]);
  }
  pts.sort((a, b) => a[0] - b[0]);
  return (t) => {
    let i = 1;
    while (i < pts.length - 3 && pts[i + 1][0] <= t) i++;
    const [a, b] = [pts[i], pts[i + 1]];
    const span = b[0] - a[0];
    if (!(span > 0)) return b[1];
    const f = clamp((t - a[0]) / span, 0, 1);
    if (curve.linear) return mix(a[1], b[1], f);
    const m0 = slope(pts[i - 1], a, b);
    const m1 = slope(a, b, pts[i + 2]);
    const f2 = f * f;
    const f3 = f2 * f;
    return (
      (2 * f3 - 3 * f2 + 1) * a[1] +
      (f3 - 2 * f2 + f) * span * m0 +
      (3 * f2 - 2 * f3) * b[1] +
      (f3 - f2) * span * m1
    );
  };
}

/* Order of the points around the clock, starting with point 0. */
export function sequence(curve, date, rhythm) {
  const times = curve.points
    .map((p, i) => [wrap(timeOf(p, date, rhythm)), i])
    .sort((a, b) => a[0] - b[0]);
  const start = times.findIndex((x) => x[1] === 0);
  return [...times.slice(start), ...times.slice(0, start)].map((x) => x[1]).join();
}

/* Every third day; the points need more room than the sun moves in between. */
function yearDays() {
  const year = new Date().getUTCFullYear();
  return Array.from({ length: 122 }, (_, i) =>
    new Date(Date.UTC(year, 0, 1) + i * 3 * DAY).toISOString().slice(0, 10),
  );
}
let days = null;

/* Points must not meet or swap places on any day of the year. Returns null, or
   the first day they do. ``wanted`` is the order they must have (see sequence). */
export function conflict(curve, rhythm, wanted = null) {
  days ??= yearDays();
  let order = wanted;
  for (const day of days) {
    const times = curve.points.map((p) => wrap(timeOf(p, day, rhythm))).sort((a, b) => a - b);
    if (times.some(Number.isNaN)) return day;
    if (times.length < 2) continue;
    for (let i = 0; i < times.length; i++) {
      const next = i + 1 < times.length ? times[i + 1] : times[0] + 24;
      if (next - times[i] < GAP - 1e-6) return day;
    }
    const found = sequence(curve, day, rhythm);
    if (order === null) order = found;
    else if (order !== found) return day;
  }
  return null;
}

/* --- between hcl.yaml and the editor ------------------------------------------ */

export const pad = (n) => String(n).padStart(2, "0");
export const clockText = (minutes) => {
  const m = ((Math.round(minutes) % 1440) + 1440) % 1440;
  return `${pad(Math.floor(m / 60))}:${pad(m % 60)}`;
};
export function clockMinutes(text) {
  const m = /^\s*(\d{1,2}):([0-5]\d)/.exec(text ?? "");
  return m && +m[1] < 24 ? +m[1] * 60 + +m[2] : null;
}
export const spanText = (minutes) =>
  `${Math.floor(Math.abs(minutes) / 60)}:${pad(Math.abs(minutes) % 60)}`;

export function readPoint({ at, earliest, latest, value }) {
  const m = /^(sunrise|sunset|noon|wake|bed)\s*(?:([+-])\s*(\d{1,2}):(\d{2}))?$/.exec(at.trim());
  const point = m
    ? { anchor: m[1], offset: m[2] ? (m[2] === "-" ? -1 : 1) * (+m[3] * 60 + +m[4]) : 0, value }
    : { anchor: "clock", offset: clockMinutes(at), value };
  if (earliest) point.earliest = clockMinutes(earliest);
  if (latest) point.latest = clockMinutes(latest);
  return point;
}

export function writePoint(p) {
  const at =
    p.anchor === "clock"
      ? clockText(p.offset)
      : p.anchor + (p.offset ? (p.offset < 0 ? "-" : "+") + spanText(p.offset) : "");
  return {
    at,
    ...(p.earliest != null ? { earliest: clockText(p.earliest) } : {}),
    ...(p.latest != null ? { latest: clockText(p.latest) } : {}),
    value: Math.round(p.value * 100) / 100,
  };
}

export function readConfig(config) {
  const curves = {};
  for (const [id, c] of Object.entries(config.curves)) {
    curves[id] = {
      name: c.name ?? id,
      linear: c.interpolation === "linear",
      points: c.points.map(readPoint),
    };
  }
  const zones = {};
  for (const [id, z] of Object.entries(config.zones)) {
    const { name, group, lights, brightness, kelvin, extra, ...rest } = z;
    const channels = { ...(brightness && { brightness }), ...(kelvin && { kelvin }), ...extra };
    zones[id] = { name: name ?? id, group: group ?? "", lights, channels, rest };
  }
  const { wake, bed } = config.rhythm;
  return structuredClone({
    rhythm: { wake: clockMinutes(wake), bed: clockMinutes(bed) },
    curves,
    zones,
  });
}

export function writeConfig({ rhythm, curves, zones }) {
  const out = {
    rhythm: { wake: clockText(rhythm.wake), bed: clockText(rhythm.bed) },
    curves: {},
    zones: {},
  };
  for (const [id, c] of Object.entries(curves)) {
    out.curves[id] = {
      name: c.name,
      ...(c.linear ? { interpolation: "linear" } : {}),
      points: c.points.map(writePoint),
    };
  }
  for (const [id, z] of Object.entries(zones)) {
    const { brightness, kelvin, ...extra } = z.channels;
    out.zones[id] = {
      name: z.name,
      ...(z.group ? { group: z.group } : {}),
      lights: z.lights,
      ...(brightness && { brightness }),
      ...(kelvin && { kelvin }),
      ...(Object.keys(extra).length ? { extra } : {}),
      ...z.rest,
    };
  }
  return structuredClone(out);
}
