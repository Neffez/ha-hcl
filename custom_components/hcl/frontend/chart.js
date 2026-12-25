/* Draws one channel's curve with its draggable points into an <svg>. */

import * as model from "./model.js";
import { lightColor, skyColor } from "./colors.js";

export const SPAN = 28; // hours shown: the night after midnight stays in one piece
const MARGIN = { left: 42, right: 14, bottom: 24 };
const clamp = (x, low, high) => Math.min(high, Math.max(low, x));

/* Axis for a channel: [lowest, highest, distance of lines]. */
function axis(channel, range) {
  const [low, high] = range;
  if (channel === "brightness") return high > 50 ? [0, 100, 25] : high > 25 ? [0, 50, 10] : [0, 25, 5];
  if (channel === "kelvin")
    return [Math.floor((low - 500) / 1000) * 1000, Math.ceil(high / 1000) * 1000, 1000];
  const span = high - low || 1;
  return [low, low + span, span / 4];
}

export class Chart {
  constructor(svg, channel) {
    this.svg = svg;
    this.channel = channel;
    svg.innerHTML = '<g class="back"></g><g class="cursor" pointer-events="none"></g><g class="pts"></g>';
  }

  /* data: {date, range, curve, rhythm, value(t), old(t)|null, kelvin(t), selected,
     anchorName(anchor), describe(point), format(value)} */
  draw(data) {
    const { svg, channel } = this;
    const width = svg.clientWidth;
    const height = svg.clientHeight;
    if (!width) return;
    const { date, range, curve, rhythm } = data;
    const [min, max, unit] = axis(channel, range);
    const top = channel === "brightness" ? 34 : 14;
    const right = width - MARGIN.right;
    const bottom = height - MARGIN.bottom;
    const plot = right - MARGIN.left;
    const x = (t) => MARGIN.left + (t / SPAN) * plot;
    const y = (v) => top + ((max - v) / (max - min)) * (bottom - top);
    Object.assign(this, { x, top, bottom, step: (max - min) / 100 });
    this.locate = (px, py) => [
      ((px - MARGIN.left) / plot) * SPAN,
      max - ((py - top) / (bottom - top)) * (max - min),
    ];

    const stops = (color, count) =>
      Array.from({ length: count + 1 }, (_, i) => {
        const at = i / count;
        return `<stop offset="${at}" stop-color="${color(at * SPAN)}"/>`;
      }).join("");
    let s = `<defs><linearGradient id="line-${channel}" gradientUnits="userSpaceOnUse" x1="${MARGIN.left}" x2="${right}">${stops((t) => lightColor(data.kelvin(t)), 56)}</linearGradient>`;
    if (channel === "brightness")
      s += `<linearGradient id="sky">${stops((t) => skyColor(model.sunHeight(date, t)), 84)}</linearGradient></defs><rect x="${MARGIN.left}" y="0" width="${plot}" height="20" rx="3" fill="url(#sky)"/>`;
    else s += "</defs>";
    for (let v = min; v <= max + 1e-9; v += unit)
      s += `<line x1="${MARGIN.left}" x2="${right}" y1="${y(v)}" y2="${y(v)}" stroke="var(--line)" stroke-opacity=".7"/><text x="${MARGIN.left - 8}" y="${y(v) + 4}" text-anchor="end">${Math.round(v * 10) / 10}</text>`;
    for (let t = 0; t <= SPAN; t += width < 420 ? 6 : 3)
      s += `<text x="${x(t)}" y="${height - 4}" text-anchor="middle">${model.pad(t % 24)}</text>`;

    const path = (f) => {
      const parts = [];
      for (let i = 0; i <= SPAN * 12; i++) parts.push(`${x(i / 12).toFixed(1)},${y(f(i / 12)).toFixed(1)}`);
      return `M${parts.join("L")}`;
    };
    if (data.old)
      s += `<path d="${path(data.old)}" fill="none" stroke="var(--soft)" stroke-width="2" stroke-dasharray="5 5"/>`;
    s += `<path d="${path(data.value)}" fill="none" stroke="url(#line-${channel})" stroke-width="4" stroke-linejoin="round"/>`;

    const chosen = curve.points[data.selected];
    if (chosen && chosen.anchor !== "clock") {
      const at = model.anchorTime(chosen.anchor, date, rhythm);
      if (at !== null) {
        const px = x(at % 24);
        s += `<line x1="${px}" x2="${px}" y1="${top}" y2="${bottom}" stroke="var(--acc)" stroke-dasharray="2 4"/><text x="${clamp(px, MARGIN.left + 60, right - 60)}" y="${top + 12}" text-anchor="middle" style="fill:var(--ink);paint-order:stroke;stroke:var(--bg);stroke-width:5px">${data.anchorName(chosen.anchor)}</text>`;
      }
    }
    svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
    svg.querySelector(".back").innerHTML = s;
    this.#drawPoints(data, x, y);
  }

  #drawPoints(data, x, y) {
    const [low, high] = data.range;
    const html = data.curve.points
      .map((point, i) => {
        const value = low + ((high - low) * point.value) / 100;
        const times = [];
        const first = model.timeOf(point, data.date, data.rhythm);
        for (let t = ((first % 24) + 24) % 24; t <= SPAN; t += 24) times.push(t);
        const chosen = i === data.selected;
        const at = (t) => `cx="${x(t)}" cy="${y(value)}"`;
        return times
          .map(
            (t, copy) =>
              `<g class="pt" data-i="${i}" data-copy="${copy}" tabindex="${copy ? -1 : 0}" role="slider" aria-valuemin="${low}" aria-valuemax="${high}" aria-valuenow="${Math.round(value)}"><circle ${at(t)} r="20" fill="transparent"/><circle class="ring" ${at(t)} r="${chosen ? 9 : 7}" fill="${chosen ? "var(--acc)" : "#1d1522"}" stroke="#fff" stroke-width="2.5"/></g>`,
          )
          .join("");
      })
      .join("");
    /* Points keep their elements: replacing them while dragging would lose the
       finger (the browser starts to scroll) and the keyboard focus. */
    const group = this.svg.querySelector(".pts");
    const fresh = group.cloneNode(false);
    fresh.innerHTML = html;
    if (fresh.children.length === group.children.length) {
      const copy = (from, to) => {
        for (const { name, value } of from.attributes)
          if (to.getAttribute(name) !== value) to.setAttribute(name, value);
        [...from.children].forEach((child, i) => copy(child, to.children[i]));
      };
      [...fresh.children].forEach((child, i) => copy(child, group.children[i]));
    } else group.replaceChildren(...fresh.children);
    for (const g of group.children) {
      const point = data.curve.points[+g.dataset.i];
      g.setAttribute("aria-label", data.describe(point));
      g.setAttribute("aria-valuetext", data.format(low + ((high - low) * point.value) / 100));
    }
  }

  drawCursor(t) {
    if (!this.x) return;
    const px = this.x(t);
    this.svg.querySelector(".cursor").innerHTML =
      `<line x1="${px}" x2="${px}" y1="${this.top}" y2="${this.bottom}" stroke="#fff" stroke-opacity=".55"/>`;
  }

  focus(i, copy = 0) {
    this.svg.querySelector(`.pt[data-i="${i}"][data-copy="${copy}"]`)?.focus({ preventScroll: true });
  }
}
