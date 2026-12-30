/* The HCL page in Home Assistant's sidebar: edits curves and zones, shows them
   on real lights and saves them. Home Assistant sets the ``hass`` and
   ``narrow`` properties. */

import { Chart, SPAN } from "./chart.js";
import { glowColor } from "./colors.js";
import { ZoneDialog } from "./dialog.js";
import * as model from "./model.js";
import { translator } from "./strings.js";
import { STYLE } from "./style.js";

const clamp = (x, low, high) => Math.min(high, Math.max(low, x));
const wrapOffset = (minutes) => ((((minutes + 720) % 1440) + 1440) % 1440) - 720;
const wrapClock = (minutes) => ((minutes % 1440) + 1440) % 1440;
export const escapeHtml = (text) =>
  String(text).replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);

/* Unsaved work survives a visit to another page of Home Assistant. */
let session = null;

const newSession = (answer) => ({
  config: model.readConfig(answer.config),
  saved: model.readConfig(answer.config),
  revision: answer.revision,
  error: answer.error,
  path: answer.path,
  date: answer.today,
  today: answer.today,
  time: 19,
  zone: Object.keys(answer.config.zones)[0] ?? null,
  point: { channel: "brightness", index: 0 },
  undo: [],
  redo: [],
});

const PAGE = (t) => `
<style>${STYLE}</style>
<header>
  <button id="menu" class="icon" aria-label="${t("menu")}" hidden>☰</button><h1>${t("title")}</h1>
  <span id="state" class="small soft" role="status"></span>
  <button id="undo" class="icon" aria-label="${t("undo")}" title="${t("undo")}">↶</button><button id="redo" class="icon" aria-label="${t("redo")}" title="${t("redo")}">↷</button>
  <button id="discard">${t("discard")}</button><button id="save" class="main">${t("save")}</button>
</header>
<div class="band" id="notice" hidden><div class="in row"><p id="noticeText" class="alert" role="alert"></p><button id="reload">${t("reload")}</button></div></div>
<div id="page" hidden>
<section class="band"><div class="in">
  <div id="house">
    <fieldset><legend>${t("day")}</legend><div class="row" id="seasons"></div></fieldset>
    <div><label for="date">${t("date")}</label><input type="date" id="date"></div>
    <div><label for="wake">${t("wake")}</label><input type="time" id="wake"></div>
    <div><label for="bed">${t("bed")}</label><input type="time" id="bed"></div>
  </div>
  <p id="sunline" class="soft small" style="margin-top:8px"></p><p id="houseNote" class="alert" role="status"></p>
</div></section>
<div class="band" id="importBox" style="padding-block:0 12px"><p id="importResult" class="in" role="status" style="font-weight:500"></p></div>
<section class="band" id="empty"><div class="in"><h2>${t("emptyTitle")}</h2><p class="soft">${t("emptyText")}</p><div class="row" style="margin-top:12px"><button class="main" data-do="addZone">${t("addZone")}</button><button data-do="import">${t("import")}</button></div></div></section>
<div id="work">
<section class="band night"><div class="in">
  <div class="bar"><div><label for="zone">${t("zone")}</label><select id="zone"></select></div>
    <div class="row"><button id="preview" aria-pressed="false"></button><button data-do="editZone">${t("editZone")}</button><button data-do="addZone">${t("addZone")}</button></div></div>
  <p id="previewText" class="small alert" role="status"></p>
  <div id="edit"><div><div id="charts"></div>
      <div class="key soft small"><span><b></b>${t("legendNew")}</span><span id="oldKey"><b class="old"></b>${t("legendSaved")}</span></div></div>
    <div><div class="side">
        <h3 id="ptitle"></h3>
        <div><label for="pvalue">${t("value")}</label><input type="number" id="pvalue"></div>
        <div><label for="panchor">${t("anchor")}</label><select id="panchor">${model.ANCHORS.map((a) => `<option value="${a}">${t(`anchors.${a}`)}</option>`).join("")}</select></div>
        <div class="pair" id="poffset"><div><label for="pspan">${t("distance")}</label><input type="text" inputmode="numeric" autocomplete="off" id="pspan"></div><div><label for="psign">${t("direction")}</label><select id="psign"><option value="1">${t("after")}</option><option value="-1">${t("before")}</option></select></div></div>
        <div id="pclockbox"><label for="pclock">${t("clockTime")}</label><input type="time" id="pclock"></div>
        <div class="pair" id="plimits"><div><label for="pearliest">${t("notBefore")}</label><input type="time" id="pearliest"></div><div><label for="platest">${t("notAfter")}</label><input type="time" id="platest"></div></div>
        <p id="pinfo" class="soft small"></p><p id="note" class="small alert" role="status"></p>
        <div class="row"><button id="padd"></button><button id="premove">${t("removePoint")}</button></div>
        <label class="check"><input type="checkbox" id="linear"> ${t("linear")}</label>
      </div>
      <div class="limits"><h3>${t("limits")}</h3><div id="limits" style="display:grid;gap:12px"></div><p id="limitNote" class="small alert" role="status"></p></div>
    </div></div>
  <p class="soft small" style="margin-top:16px">${t("help")}</p>
</div></section>
<section class="band night two"><div class="in" id="overview">
  <h2 id="clock"></h2><div id="lamps"></div>
  <div class="grid"><div></div><div class="ticks">${[0, 3, 6, 9, 12, 15, 18, 21, 24, 27].map((h) => `<span style="left:${(h / SPAN) * 100}%">${model.pad(h % 24)}</span>`).join("")}</div><div></div></div>
  <div class="grid"><label for="time">${t("time")}</label><input type="range" id="time" min="0" max="${SPAN - 0.05}" step="0.05"><div></div></div>
</div></section>
<section class="band"><div class="in row"><button data-do="import">${t("import")}</button></div></section>
</div></div>
<dialog id="zoneDialog"></dialog>
<dialog id="importDialog"><form method="dialog"><h2>${t("importTitle")}</h2><p class="soft">${t("importHelp")}</p><textarea id="importText" aria-label="YAML" spellcheck="false"></textarea><div id="importMode"><label class="check"><input type="radio" name="mode" id="importAdd" checked> <span>${t("importAdd")}<br><span class="soft small">${t("importAddHelp")}</span></span></label><label class="check"><input type="radio" name="mode" id="importReplace"> <span>${t("importReplace")}<br><span class="soft small">${t("importReplaceHelp")}</span></span></label></div><p id="importNote" class="small alert" role="status"></p><div class="end"><button value="cancel" formnovalidate>${t("cancel")}</button><button id="importGo" class="main" type="button">${t("apply")}</button></div></form></dialog>
<dialog id="askDialog"><form method="dialog"><p id="askText"></p><div class="end"><button value="cancel">${t("cancel")}</button><button value="ok" class="main">OK</button></div></form></dialog>`;

class HclPanel extends HTMLElement {
  #hass;
  #charts = new Map();
  #lines = {};
  #oldLines = {};
  #drag = null;
  #series = { tag: "", at: 0 };
  #preview = { on: false, last: 0, timer: null, beat: null };

  constructor() {
    super();
    this.attachShadow({ mode: "open" });
  }

  $(id) {
    return this.shadowRoot.getElementById(id);
  }

  get hass() {
    return this.#hass;
  }

  set hass(hass) {
    const first = !this.#hass;
    this.#hass = hass;
    this.toggleAttribute("dark", Boolean(hass.themes?.darkMode));
    if (first) this.#start();
  }

  set narrow(narrow) {
    this._narrow = narrow;
    this.#showMenu();
  }

  #showMenu() {
    const menu = this.$("menu");
    if (menu) menu.hidden = !this._narrow && this.#hass?.dockedSidebar !== "always_hidden";
  }

  connectedCallback() {
    this.#resize ??= new ResizeObserver(() => session && this.#drawCharts());
    this.#resize.observe(this);
    addEventListener("beforeunload", this.#leave);
    addEventListener("pagehide", this.#stopPreview);
  }

  disconnectedCallback() {
    this.#resize.disconnect();
    removeEventListener("beforeunload", this.#leave);
    removeEventListener("pagehide", this.#stopPreview);
    this.#stopPreview();
  }

  #resize = null;
  #leave = (event) => {
    if (session && this.#dirty()) event.preventDefault();
  };

  #start() {
    this.t = translator(this.#hass.language);
    this.shadowRoot.innerHTML = PAGE(this.t);
    this.#showMenu();
    this.#bind();
    this.zoneDialog = new ZoneDialog(this.$("zoneDialog"), this.t);
    this.#load(false);
  }

  async #load(fresh) {
    this.$("state").textContent = this.t("loading");
    let answer;
    try {
      answer = await this.#hass.callWS({ type: "hcl/config/get" });
    } catch (error) {
      this.#notice(this.t("loadFailed", { error: error.message }));
      this.$("state").textContent = "";
      return;
    }
    model.configure(answer.sun, answer.latitude);
    /* keep unsaved work unless the file changed under it */
    if (fresh || !session || !this.#dirty()) {
      const keep = session && { date: session.date, time: session.time, zone: session.zone };
      session = newSession(answer);
      if (keep) {
        Object.assign(session, { date: keep.date, time: keep.time });
        if (session.config.zones[keep.zone]) session.zone = keep.zone;
      }
    }
    if (answer.error) this.#notice(this.t("fileError", { path: answer.path, error: answer.error }));
    else if (answer.revision !== session.revision) this.#notice(this.t("conflict"));
    else this.#notice("");
    this.$("page").hidden = false;
    this.#fixSelection();
    this.#draw();
  }

  /* --- state ----------------------------------------------------------------- */

  get #config() {
    return session.config;
  }

  get #zone() {
    return this.#config.zones[session.zone];
  }

  #curve(channel) {
    return this.#config.curves[this.#zone.channels[channel].curve];
  }

  #dirty() {
    return JSON.stringify(session.config) !== JSON.stringify(session.saved);
  }

  /* Call before every change; a series (typing, arrow keys) is undone at once. */
  #remember(tag = "") {
    const now = Date.now();
    if (tag && tag === this.#series.tag && now - this.#series.at < 1200) {
      this.#series.at = now;
      return;
    }
    this.#series = { tag, at: now };
    session.undo.push(JSON.stringify(session.config));
    if (session.undo.length > 200) session.undo.shift();
    session.redo = [];
  }

  #forget() {
    session.undo.pop();
    this.#series.tag = "";
  }

  #step(from, to) {
    if (!from.length) return;
    to.push(JSON.stringify(session.config));
    session.config = JSON.parse(from.pop());
    this.#series.tag = "";
    this.#say("");
    this.#fixSelection();
    this.#draw();
  }

  #fixSelection() {
    if (!this.#config.zones[session.zone]) session.zone = Object.keys(this.#config.zones)[0] ?? null;
    if (!session.zone) return;
    const channels = Object.keys(this.#zone.channels);
    if (!channels.includes(session.point.channel))
      session.point = { channel: channels[0], index: 0 };
    const count = this.#curve(session.point.channel).points.length;
    session.point.index = clamp(session.point.index, 0, count - 1);
  }

  /* Curves nobody uses after a change go away; undo brings them back. */
  #dropUnused(ids) {
    const used = new Set(
      Object.values(this.#config.zones).flatMap((z) => Object.values(z.channels).map((c) => c.curve)),
    );
    for (const id of ids) if (!used.has(id)) delete this.#config.curves[id];
  }

  /* --- drawing ----------------------------------------------------------------- */

  #name(channel) {
    return channel in { brightness: 1, kelvin: 1 } ? this.t(channel) : channel.replaceAll("_", " ");
  }

  #format(channel, value) {
    if (channel === "brightness") return `${Math.round(value)} %`;
    if (channel === "kelvin") return `${Math.round(value / 10) * 10} K`;
    return String(Math.round(value * 10) / 10);
  }

  #value(zone, channel, t, lines = this.#lines) {
    const { curve, range } = zone.channels[channel];
    return range[0] + ((range[1] - range[0]) * lines[curve](t)) / 100;
  }

  #compute() {
    const lines = ({ curves, rhythm }) =>
      Object.fromEntries(
        Object.entries(curves).map(([id, c]) => [id, model.evaluate(c, session.date, rhythm)]),
      );
    this.#lines = lines(session.config);
    this.#oldLines = lines(session.saved);
  }

  #draw() {
    const t = this.t;
    const zones = Object.entries(this.#config.zones);
    const active = this.shadowRoot.activeElement;
    const set = (id, value) => {
      if (this.$(id) !== active) this.$(id).value = value;
    };
    this.$("empty").hidden = zones.length > 0;
    this.$("work").hidden = !zones.length;
    set("date", session.date);
    set("wake", model.clockText(this.#config.rhythm.wake));
    set("bed", model.clockText(this.#config.rhythm.bed));
    for (const b of this.$("seasons").children)
      b.setAttribute("aria-pressed", b.dataset.date === session.date);
    const { sunrise, sunset } = model.sun(session.date);
    const hour = (h) => (h === null ? "–" : model.clockText(h * 60));
    this.$("sunline").textContent = t("sunLine", {
      date: new Date(`${session.date}T12:00`).toLocaleDateString(this.#hass.language),
      sunrise: hour(sunrise),
      sunset: hour(sunset),
    });
    const dirty = this.#dirty();
    const blocked = Boolean(session.error);
    this.$("state").textContent = dirty ? t("unsaved") : "";
    this.$("save").disabled = !dirty || blocked;
    this.$("discard").disabled = !dirty;
    this.$("undo").disabled = !session.undo.length;
    this.$("redo").disabled = !session.redo.length;
    this.#compute();
    if (zones.length) {
      this.#drawZones(zones);
      this.#drawChannels();
      this.#drawCharts();
      this.#drawPoint();
      this.#drawTime();
    }
    this.#showOnLight();
  }

  #drawZones(zones) {
    this.$("zone").replaceChildren(
      ...zones.map(([id, z]) => new Option(z.name, id, false, id === session.zone)),
    );
    const groups = new Map();
    for (const [id, z] of zones) groups.set(z.group, [...(groups.get(z.group) ?? []), [id, z]]);
    const strip = (z) => {
      const main = z.channels.brightness ? "brightness" : Object.keys(z.channels)[0];
      const colors = [];
      for (let h = 0; h <= SPAN; h += 0.25)
        colors.push(
          glowColor(
            this.#lines[z.channels[main].curve](h) / 100,
            z.channels.kelvin && this.#value(z, "kelvin", h),
          ),
        );
      return `linear-gradient(90deg,${colors.join()})`;
    };
    this.$("lamps").innerHTML = [...groups]
      .map(
        ([group, list]) =>
          `<div class="group">${escapeHtml(group)}</div>${list
            .map(
              ([id, z]) =>
                `<button class="lamp" data-zone="${id}" aria-pressed="${id === session.zone}"><span class="name">${escapeHtml(z.name)}</span><span class="strip" style="background:${strip(z)}"></span><output></output></button>`,
            )
            .join("")}`,
      )
      .join("");
  }

  /* One block per channel; rebuilt only when the zone's channels change. */
  #drawChannels() {
    const channels = Object.keys(this.#zone.channels);
    const box = this.$("charts");
    if ([...this.#charts.keys()].join() !== channels.join()) {
      this.#charts.clear();
      box.innerHTML = channels
        .map(
          (c, i) =>
            `<div data-channel="${c}"><div class="head"><h3>${escapeHtml(this.#name(c))}</h3><div class="row"><label for="curve-${i}">${this.t("curve")}</label><select id="curve-${i}" class="curve"></select><button class="link rename">${this.t("rename")}</button></div></div><p class="share soft small"></p><p class="val"></p><svg class="${c === "brightness" ? "brightness" : "other"}" role="group" aria-label="${escapeHtml(this.#name(c))}"></svg></div>`,
        )
        .join("");
      this.$("limits").innerHTML = channels
        .map((c, i) => {
          const [low, high] = { brightness: ["dark", "bright"], kelvin: ["warm", "cool"] }[c] ?? ["low", "high"];
          const title = c in { brightness: 1, kelvin: 1 } ? "" : `<p class="small">${escapeHtml(this.#name(c))}</p>`;
          return `<div>${title}<div class="pair" data-channel="${c}"><div><label for="low-${i}">${this.t(low)}</label><input type="number" id="low-${i}"></div><div><label for="high-${i}">${this.t(high)}</label><input type="number" id="high-${i}"></div></div></div>`;
        })
        .join("");
      for (const block of box.children) {
        const chart = new Chart(block.querySelector("svg"), block.dataset.channel);
        this.#charts.set(block.dataset.channel, chart);
        this.#bindChart(chart);
      }
    }
    const active = this.shadowRoot.activeElement;
    for (const block of box.children) {
      const channel = block.dataset.channel;
      const id = this.#zone.channels[channel].curve;
      const others = Object.entries(this.#config.zones)
        .filter(([z, zone]) =>
          Object.entries(zone.channels).some(
            ([c, conf]) => conf.curve === id && !(z === session.zone && c === channel),
          ),
        )
        .map(([, zone]) => zone.name);
      const select = block.querySelector("select");
      select.replaceChildren(
        ...Object.entries(this.#config.curves).map(([c, curve]) => new Option(curve.name, c, false, c === id)),
        ...(others.length ? [new Option(this.t("ownCurve"), "")] : []),
      );
      block.querySelector(".share").textContent = !others.length
        ? this.t("onlyHere")
        : others.length > 6
          ? this.t("forMany", { count: others.length + 1 })
          : this.t("alsoFor", { names: others.join(", ") });
    }
    for (const pair of this.$("limits").querySelectorAll(".pair"))
      pair.querySelectorAll("input").forEach((input, i) => {
        if (input !== active) input.value = this.#zone.channels[pair.dataset.channel].range[i];
      });
  }

  #drawCharts() {
    if (!session.zone || !this.#charts.size) return;
    const zone = this.#zone;
    const before = session.saved.zones[session.zone];
    let anyOld = false;
    for (const [channel, chart] of this.#charts) {
      const old =
        before?.channels[channel] && ((t) => this.#value(before, channel, t, this.#oldLines));
      const changed =
        old && T_SAMPLES.some((t) => Math.abs(old(t) - this.#value(zone, channel, t)) > 1e-6);
      anyOld ||= Boolean(changed);
      chart.draw({
        date: session.date,
        range: zone.channels[channel].range,
        curve: this.#curve(channel),
        rhythm: this.#config.rhythm,
        value: (t) => this.#value(zone, channel, t),
        old: changed ? old : null,
        kelvin: (t) => (zone.channels.kelvin ? this.#value(zone, "kelvin", t) : null),
        selected: session.point.channel === channel ? session.point.index : -1,
        anchorName: (a) => this.t(`anchors.${a}`),
        describe: (p) => this.#describe(p),
        format: (v) => this.#format(channel, v),
      });
      chart.old = changed ? old : null;
      chart.drawCursor(session.time);
    }
    this.$("oldKey").hidden = !anyOld;
  }

  #describe(point) {
    const time = model.clockText(model.timeOf(point, session.date, this.#config.rhythm) * 60);
    if (point.anchor === "clock") return this.t("atTime", { time });
    if (!point.offset) return this.t("atAnchor", { anchor: this.t(`anchors.${point.anchor}`), time });
    const anchor = this.t(`anchorsNamed.${point.anchor}`);
    const direction = this.t(point.offset < 0 ? "offBefore" : "offAfter");
    return this.t("offAnchor", { span: model.spanText(point.offset), direction, anchor, time });
  }

  #drawPoint() {
    const { channel, index } = session.point;
    const curve = this.#curve(channel);
    const point = curve.points[index];
    const [low, high] = this.#zone.channels[channel].range;
    const active = this.shadowRoot.activeElement;
    const set = (id, value) => {
      if (this.$(id) !== active) this.$(id).value = value;
    };
    const value = low + ((high - low) * point.value) / 100;
    this.$("ptitle").textContent = this.t("point", {
      channel: this.#name(channel),
      n: index + 1,
      count: curve.points.length,
    });
    Object.assign(this.$("pvalue"), { min: low, max: high, step: this.#unit(channel) });
    set("pvalue", channel === "kelvin" ? Math.round(value / 10) * 10 : Math.round(value * 10) / 10);
    set("panchor", point.anchor);
    const fixed = point.anchor === "clock";
    this.$("poffset").hidden = fixed;
    this.$("pclockbox").hidden = !fixed;
    this.$("plimits").hidden = !["sunrise", "sunset", "noon"].includes(point.anchor);
    if (fixed) set("pclock", model.clockText(point.offset));
    else {
      set("pspan", model.spanText(point.offset));
      if (point.offset) set("psign", point.offset < 0 ? "-1" : "1");
    }
    for (const limit of ["earliest", "latest"])
      set(`p${limit}`, point[limit] != null ? model.clockText(point[limit]) : "");
    this.$("pinfo").textContent = this.#describe(point);
    this.$("premove").disabled = curve.points.length < 2;
    this.$("linear").checked = curve.linear;
  }

  #drawTime() {
    const time = model.clockText(session.time * 60);
    this.$("overview").style.setProperty("--x", (session.time / SPAN) * 100);
    this.$("clock").textContent = this.t("house", { time });
    this.$("time").value = session.time;
    this.$("time").setAttribute("aria-valuetext", time);
    this.$("padd").textContent = this.t("addPoint", { time });
    for (const button of this.$("lamps").querySelectorAll(".lamp")) {
      const zone = this.#config.zones[button.dataset.zone];
      button.querySelector("output").textContent = ["brightness", "kelvin"]
        .filter((c) => zone.channels[c])
        .map((c) => this.#format(c, this.#value(zone, c, session.time)))
        .join(" · ");
    }
    for (const [channel, chart] of this.#charts) {
      const value = this.#format(channel, this.#value(this.#zone, channel, session.time));
      const old = chart.old && this.#format(channel, chart.old(session.time));
      chart.svg.previousElementSibling.textContent = this.t(old ? "nowSaved" : "now", { time, value, old });
      chart.drawCursor(session.time);
    }
    this.#drawPreview();
  }

  #say(text) {
    this.$("note").textContent = text;
  }

  #notice(text) {
    this.$("notice").hidden = !text;
    this.$("noticeText").textContent = text;
  }

  /* --- changing points ------------------------------------------------------------ */

  #unit(channel) {
    const [low, high] = this.#zone.channels[channel].range;
    return { brightness: 1, kelvin: 50 }[channel] ?? ((high - low || 1) > 20 ? 1 : (high - low || 1) / 100);
  }

  /* A value in the light's unit as position on the curve, rounded to a step. */
  #position(channel, value) {
    const [low, high] = this.#zone.channels[channel].range;
    if (high === low) return 100;
    const unit = this.#unit(channel);
    return ((clamp(Math.round(value / unit) * unit, low, high) - low) / (high - low)) * 100;
  }

  /* Changes a point if the order of the points then holds all year. */
  #change(channel, index, patch) {
    const curve = this.#curve(channel);
    const { rhythm } = this.#config;
    const before = curve.points[index];
    const wanted = model.sequence(curve, session.date, rhythm);
    const point = { ...before, ...patch };
    for (const limit of ["earliest", "latest"]) if (point[limit] == null) delete point[limit];
    if (point.anchor === "clock") point.offset = wrapClock(point.offset);
    curve.points[index] = point;
    if (model.conflict(curve, rhythm, wanted)) {
      curve.points[index] = before;
      this.#say(this.t("tooClose"));
      return false;
    }
    this.#say("");
    return true;
  }

  /* Moves a point in time; its limits move along, so dragging always shows. */
  #move(channel, index, minutes, from = this.#curve(channel).points[index]) {
    const patch = { value: from.value, offset: from.offset + minutes };
    for (const limit of ["earliest", "latest"])
      if (from[limit] != null) patch[limit] = wrapClock(from[limit] + minutes);
    return this.#change(channel, index, patch);
  }

  #removePoint() {
    const { channel, index } = session.point;
    const curve = this.#curve(channel);
    if (curve.points.length < 2) return;
    this.#remember();
    curve.points.splice(index, 1);
    this.#say("");
    this.#fixSelection();
    this.#draw();
    this.#charts.get(channel).focus(session.point.index);
  }

  #addPoint() {
    const { channel } = session.point;
    const curve = this.#curve(channel);
    const { rhythm } = this.#config;
    const { date } = session;
    const t = session.time % 24;
    const of = (p) => (((model.timeOf(p, date, rhythm) % 24) + 24) % 24);
    const gap = (p) => Math.min(Math.abs(of(p) - t), 24 - Math.abs(of(p) - t));
    /* the new point depends on the same thing as the one next to it */
    const near = curve.points.reduce((a, b) => (gap(b) < gap(a) ? b : a));
    const value = clamp(this.#lines[this.#zone.channels[channel].curve](session.time), 0, 100);
    let point = { anchor: "clock", offset: Math.round(t * 12) * 5, value };
    if (near.anchor !== "clock") {
      const shift = wrapOffset(Math.round((t - of(near)) * 12) * 5);
      point = { ...near, value, offset: near.offset + shift };
      for (const limit of ["earliest", "latest"])
        if (point[limit] != null) point[limit] = wrapClock(point[limit] + shift);
    }
    const before = [...curve.points];
    this.#remember();
    curve.points = [...before, point].sort((a, b) => of(a) - of(b));
    if (model.conflict(curve, rhythm)) {
      curve.points = before;
      this.#forget();
      this.#say(this.t("occupied"));
      return;
    }
    session.point.index = curve.points.indexOf(point);
    this.#say("");
    this.#draw();
  }

  #bindChart(chart) {
    const { svg, channel } = chart;
    const locate = (event) => {
      const box = svg.getBoundingClientRect();
      return chart.locate(event.clientX - box.left, event.clientY - box.top);
    };
    const select = (index, copy) => {
      session.point = { channel, index };
      this.#say("");
      this.#drawCharts();
      this.#drawPoint();
      chart.focus(index, copy);
    };
    svg.addEventListener("pointerdown", (event) => {
      const g = event.target.closest(".pt");
      if (!g || event.button) return;
      event.preventDefault();
      const index = +g.dataset.i;
      const [t, v] = locate(event);
      const from = { ...this.#curve(channel).points[index] };
      const [low, high] = this.#zone.channels[channel].range;
      this.#drag = { index, t, v, from, value: low + ((high - low) * from.value) / 100, moved: false };
      svg.setPointerCapture(event.pointerId);
      select(index, g.dataset.copy);
    });
    svg.addEventListener("pointermove", (event) => {
      const drag = this.#drag;
      if (!drag || session.point.channel !== channel) return;
      const [t, v] = locate(event);
      const minutes = Math.round((t - drag.t) * 12) * 5;
      const up = v - drag.v;
      if (!drag.moved) {
        if (!minutes && Math.abs(up) < chart.step) return;
        drag.moved = true;
        this.#remember();
      }
      const value =
        Math.abs(up) < chart.step / 2 ? drag.from.value : this.#position(channel, drag.value + up);
      /* at an obstacle the point stays as close to the pointer as it can */
      let shift = minutes;
      while (!this.#move(channel, drag.index, shift, { ...drag.from, value }) && shift)
        shift -= Math.sign(shift) * 5;
      if (shift !== minutes) this.#say(this.t("tooClose"));
      this.#draw();
    });
    /* iOS: drag instead of scrolling */
    svg.addEventListener("touchstart", (event) => this.#drag && event.preventDefault(), { passive: false });
    for (const end of ["pointerup", "pointercancel", "lostpointercapture"])
      svg.addEventListener(end, () => {
        this.#drag = null;
      });
    svg.addEventListener("click", (event) => {
      if (event.target.closest(".pt")) return;
      session.time = clamp(locate(event)[0], 0, SPAN - 0.05);
      this.#drawTime();
      this.#showOnLight();
    });
    svg.addEventListener("focusin", (event) => {
      const g = event.target.closest(".pt");
      const { point } = session;
      if (!g || this.#drag || (point.channel === channel && point.index === +g.dataset.i)) return;
      select(+g.dataset.i, g.dataset.copy);
    });
    svg.addEventListener("keydown", (event) => {
      if (!event.target.closest(".pt")) return;
      const { index } = session.point;
      const big = event.shiftKey ? 6 : 1;
      const sideways = { ArrowLeft: -5, ArrowRight: 5 }[event.key];
      const up = { ArrowUp: 1, ArrowDown: -1 }[event.key];
      if (sideways) {
        this.#remember("keys");
        this.#move(channel, index, sideways * big);
      } else if (up) {
        this.#remember("keys");
        const [low, high] = this.#zone.channels[channel].range;
        const value = low + ((high - low) * this.#curve(channel).points[index].value) / 100;
        this.#change(channel, index, {
          value: this.#position(channel, value + up * big * this.#unit(channel)),
        });
      } else if (event.key === "Delete" || event.key === "Backspace") {
        event.preventDefault();
        this.#removePoint();
        return;
      } else return;
      event.preventDefault();
      this.#draw();
    });
  }

  /* --- controls --------------------------------------------------------------------- */

  #bind() {
    const on = (id, type, action) => this.$(id).addEventListener(type, action);
    const year = new Date().getFullYear();
    on("menu", "click", () =>
      this.dispatchEvent(new CustomEvent("hass-toggle-menu", { bubbles: true, composed: true })),
    );
    on("undo", "click", () => this.#step(session.undo, session.redo));
    on("redo", "click", () => this.#step(session.redo, session.undo));
    on("save", "click", () => this.#save());
    on("reload", "click", () => this.#load(true));
    on("discard", "click", async () => {
      if (!(await this.#ask(this.t("discardAsk")))) return;
      this.#remember();
      session.config = structuredClone(session.saved);
      this.#fixSelection();
      this.#draw();
    });
    this.shadowRoot.addEventListener("keydown", (event) => {
      if (!(event.ctrlKey || event.metaKey) || event.key.toLowerCase() !== "z") return;
      if (event.target.closest("input,select,textarea,dialog")) return;
      event.preventDefault();
      if (event.shiftKey) this.#step(session.redo, session.undo);
      else this.#step(session.undo, session.redo);
    });

    this.$("seasons").innerHTML = "<button></button>".repeat(4);
    this.$("seasons").addEventListener("click", (event) => {
      if (event.target.dataset.date) this.#setDate(event.target.dataset.date);
    });
    /* south of the equator the seasons are the other way round */
    const south = this.#hass.config?.latitude < 0;
    [
      ["today", null],
      ["winter", south ? "06-21" : "12-21"],
      ["spring", south ? "09-22" : "03-20"],
      ["summer", south ? "12-21" : "06-21"],
    ].forEach(([name, day], i) => {
      const button = this.$("seasons").children[i];
      button.textContent = this.t(name);
      const now = new Date();
      button.dataset.date = day
        ? `${year}-${day}`
        : `${year}-${model.pad(now.getMonth() + 1)}-${model.pad(now.getDate())}`;
    });
    on("date", "change", (event) => event.target.value && this.#setDate(event.target.value));
    for (const id of ["wake", "bed"]) on(id, "change", (event) => this.#setRhythm(id, event.target));
    on("zone", "change", (event) => this.#choose(event.target.value));
    on("lamps", "click", (event) => {
      const button = event.target.closest(".lamp");
      if (!button) return;
      const box = button.querySelector(".strip").getBoundingClientRect();
      if (event.detail && event.clientX >= box.left && event.clientX <= box.right)
        session.time = clamp(((event.clientX - box.left) / box.width) * SPAN, 0, SPAN - 0.05);
      this.#choose(button.dataset.zone);
      const calm = matchMedia("(prefers-reduced-motion:reduce)").matches;
      this.$("work").scrollIntoView({ behavior: calm ? "auto" : "smooth", block: "start" });
    });
    on("time", "input", (event) => {
      session.time = +event.target.value;
      this.#drawTime();
      this.#showOnLight();
    });
    on("padd", "click", () => this.#addPoint());
    on("premove", "click", () => this.#removePoint());
    on("linear", "change", (event) => {
      this.#remember();
      this.#curve(session.point.channel).linear = event.target.checked;
      this.#draw();
    });
    this.#bindPoint();
    on("charts", "change", (event) => {
      const block = event.target.closest("[data-channel]");
      if (event.target.matches(".curve")) this.#useCurve(block.dataset.channel, event.target.value);
    });
    on("charts", "click", (event) => {
      if (event.target.matches(".rename")) this.#rename(event.target.closest("[data-channel]"));
    });
    on("limits", "input", (event) => this.#setLimits(event.target));
    this.$("work").addEventListener("focusout", () => session.zone && this.#drawPoint());
    for (const button of this.shadowRoot.querySelectorAll("[data-do]"))
      button.addEventListener("click", () => {
        if (button.dataset.do === "import") this.#import();
        else this.#editZone(button.dataset.do === "addZone" ? null : session.zone);
      });
    on("importGo", "click", () => this.#importText());
    on("preview", "click", () => (this.#preview.on ? this.#stopPreview() : this.#startPreview()));
  }

  #bindPoint() {
    const edit = (id, type, patchOf) =>
      this.$(id).addEventListener(type, (event) => {
        const { channel, index } = session.point;
        const patch = patchOf(event.target, channel, this.#curve(channel).points[index]);
        if (!patch) return;
        this.#remember(id);
        const size = session.undo.length;
        if (!this.#change(channel, index, patch) && session.undo.at(-1) === JSON.stringify(session.config) && size)
          this.#forget();
        this.#draw();
      });
    edit("pvalue", "input", (input, channel) => {
      const [low, high] = this.#zone.channels[channel].range;
      const value = +input.value;
      if (input.value === "" || !(value >= low && value <= high)) {
        this.#say(this.t("outOfRange", { low, high }));
        return null;
      }
      return { value: high === low ? 100 : ((value - low) / (high - low)) * 100 };
    });
    edit("panchor", "change", (input, channel, point) => {
      const { rhythm } = this.#config;
      const at = model.anchorTime(input.value, session.date, rhythm);
      if (at === null) return null;
      const now = model.timeOf(point, session.date, rhythm);
      const offset = Math.round((now - at) * 12) * 5;
      return {
        anchor: input.value,
        offset: input.value === "clock" ? offset : wrapOffset(offset),
        earliest: null,
        latest: null,
      };
    });
    const span = () => {
      const m = /^\s*(\d{1,2}):([0-5]\d)\s*$/.exec(this.$("pspan").value);
      const minutes = m ? +m[1] * 60 + +m[2] : Infinity;
      if (minutes > 720) {
        this.#say(this.t("badSpan"));
        return null;
      }
      return { offset: minutes * +this.$("psign").value };
    };
    edit("pspan", "change", span);
    edit("psign", "change", span);
    edit("pclock", "change", (input) => {
      const minutes = model.clockMinutes(input.value);
      return minutes === null ? null : { offset: minutes };
    });
    for (const limit of ["earliest", "latest"])
      edit(`p${limit}`, "change", (input) => ({ [limit]: model.clockMinutes(input.value) }));
  }

  #setDate(date) {
    session.date = date;
    this.#draw();
  }

  #setRhythm(id, input) {
    const minutes = model.clockMinutes(input.value);
    const { rhythm, curves } = this.#config;
    if (minutes !== null && minutes !== rhythm[id]) {
      const wanted = Object.fromEntries(
        Object.entries(curves).map(([c, curve]) => [c, model.sequence(curve, session.date, rhythm)]),
      );
      const before = rhythm[id];
      this.#remember();
      rhythm[id] = minutes;
      const bad = Object.keys(curves).find((c) => model.conflict(curves[c], rhythm, wanted[c]));
      this.$("houseNote").textContent = bad ? this.t("rhythmConflict", { curve: curves[bad].name }) : "";
      if (bad) {
        rhythm[id] = before;
        this.#forget();
      }
    }
    input.value = model.clockText(rhythm[id]);
    this.#draw();
  }

  #choose(zone) {
    session.zone = zone;
    session.point.index = 0;
    this.$("limitNote").textContent = "";
    this.#say("");
    this.#fixSelection();
    this.#draw();
  }

  #useCurve(channel, id) {
    const conf = this.#zone.channels[channel];
    const { curves } = this.#config;
    const before = conf.curve;
    this.#remember();
    if (id) conf.curve = id;
    else {
      const name = channel === "brightness" ? this.#zone.name : `${this.#zone.name} (${this.#name(channel)})`;
      conf.curve = this.newId(name, curves);
      curves[conf.curve] = { ...structuredClone(curves[before]), name };
    }
    this.#dropUnused([before]);
    session.point = { channel, index: 0 };
    this.#say("");
    this.#fixSelection();
    this.#draw();
  }

  async #rename(block) {
    const curve = this.#curve(block.dataset.channel);
    const name = (await this.#ask(this.t("renameCurve"), curve.name))?.trim();
    if (!name || name === curve.name) return;
    this.#remember();
    curve.name = name.slice(0, 60);
    this.#draw();
  }

  #setLimits(input) {
    const pair = input.closest(".pair");
    const { channel } = pair.dataset;
    const [low, high] = { brightness: [0, 100], kelvin: [1000, 12000] }[channel] ?? [-1e6, 1e6];
    const texts = [...pair.querySelectorAll("input")].map((i) => i.value);
    const range = texts.map(Number);
    const bad = texts.includes("") || range.some((v) => !(v >= low && v <= high)) || range[0] > range[1];
    this.$("limitNote").textContent = bad ? this.t("badLimits", { low, high }) : "";
    if (bad) return;
    this.#remember(input.id);
    this.#zone.channels[channel].range = range;
    this.#draw();
  }

  /* A name as key in hcl.yaml that is not taken yet. */
  newId(name, taken) {
    const plain = name
      .toLowerCase()
      .replace(/ß/g, "ss")
      .normalize("NFKD")
      .replace(/[\u0300-\u036f]/g, "")
      .replace(/[^a-z0-9]+/g, "_")
      .replace(/^_+|_+$/g, "");
    const base = !plain || plain === "night_mode" ? "light" : plain;
    let id = base;
    for (let n = 2; id in taken; n++) id = `${base}_${n}`;
    return id;
  }

  async #editZone(id) {
    const result = await this.zoneDialog.open(this.#hass, this.#config, id);
    if (!result) return;
    const { zones, curves } = this.#config;
    const before = id ? Object.values(zones[id].channels).map((c) => c.curve) : [];
    this.#remember();
    if (result.remove) delete zones[id];
    else {
      const key = id ?? this.newId(result.zone.name, zones);
      for (const conf of Object.values(result.zone.channels))
        if (typeof conf.curve !== "string") {
          const curve = conf.curve;
          conf.curve = this.newId(curve.name, curves);
          curves[conf.curve] = curve;
        }
      zones[key] = result.zone;
      session.zone = key;
    }
    this.#dropUnused(before);
    this.#fixSelection();
    this.#draw();
  }

  /* Without ``value`` a question, with it a text field. Returns null if cancelled. */
  #ask(text, value) {
    const dialog = this.$("askDialog");
    const label = this.$("askText");
    label.textContent = text;
    if (value !== undefined) {
      const input = Object.assign(document.createElement("input"), { type: "text", value, maxLength: 60 });
      input.setAttribute("aria-label", text);
      label.append(input);
    }
    dialog.returnValue = "cancel";
    dialog.showModal();
    return new Promise((done) => {
      dialog.addEventListener(
        "close",
        () => done(dialog.returnValue !== "ok" ? null : (label.querySelector("input")?.value ?? true)),
        { once: true },
      );
    });
  }

  /* --- file --------------------------------------------------------------------------- */

  async #save() {
    this.$("save").disabled = true;
    const sent = structuredClone(session.config);
    try {
      const answer = await this.#hass.callWS({
        type: "hcl/config/save",
        config: model.writeConfig(sent),
        revision: session.revision,
        keep_rhythm: JSON.stringify(sent.rhythm) === JSON.stringify(session.saved.rhythm),
      });
      /* saving ends a preview */
      this.#endPreview();
      session.revision = answer.revision;
      /* an automation may have changed the times meanwhile */
      const { rhythm } = model.readConfig(answer.config);
      if (JSON.stringify(session.config.rhythm) === JSON.stringify(sent.rhythm))
        session.config.rhythm = structuredClone(rhythm);
      session.saved = { ...sent, rhythm };
      this.#notice("");
      this.#draw();
      this.$("state").textContent = this.#dirty() ? this.t("unsaved") : this.t("saved");
      this.$("importResult").textContent = "";
    } catch (error) {
      this.#notice(
        error.code === "conflict" ? this.t("conflict") : this.t("saveFailed", { error: error.message }),
      );
      this.$("save").disabled = false;
    }
  }

  #import() {
    this.$("importText").value = "";
    this.$("importNote").textContent = "";
    this.$("importAdd").checked = true;
    this.$("importMode").hidden = !Object.keys(this.#config.zones).length;
    this.$("importDialog").showModal();
  }

  async #importText() {
    const adding = !this.$("importMode").hidden && this.$("importAdd").checked;
    let done = this.t("importDone");
    try {
      const { config, added, skipped } = await this.#hass.callWS({
        type: "hcl/config/parse",
        text: this.$("importText").value,
        ...(adding ? { add_to: model.writeConfig(session.config) } : {}),
      });
      if (adding && !added.length) {
        this.$("importNote").textContent = skipped.length
          ? this.t("importNothing", { names: skipped.join(", ") })
          : this.t("importEmpty");
        return;
      }
      if (adding) {
        done = this.t("importAdded", { names: added.join(", ") });
        if (skipped.length) done += ` ${this.t("importSkipped", { names: skipped.join(", ") })}`;
      }
      this.#remember();
      session.config = model.readConfig(config);
    } catch (error) {
      this.$("importNote").textContent = this.t("importFailed", { error: error.message });
      return;
    }
    this.$("importDialog").close();
    this.#fixSelection();
    this.#draw();
    if (!this.#dirty()) return;
    this.$("importResult").textContent = done;
    this.$("importBox").scrollIntoView({ block: "center" });
  }

  /* --- preview on the real light ----------------------------------------------------------- */

  #startPreview() {
    this.#preview.on = true;
    /* Home Assistant ends the preview by itself if the page stops asking for it. */
    this.#preview.beat = setInterval(() => this.#sendPreview(), 10_000);
    this.#drawPreview();
    this.#sendPreview();
  }

  #endPreview() {
    clearInterval(this.#preview.beat);
    clearTimeout(this.#preview.timer);
    Object.assign(this.#preview, { on: false, timer: null, beat: null });
    if (this.$("preview")) this.#drawPreview();
  }

  #stopPreview = () => {
    if (!this.#preview.on) return;
    this.#endPreview();
    this.#hass.callWS({ type: "hcl/preview/stop" }).catch(() => {});
  };

  #drawPreview(problem = "") {
    if (!session?.zone) return;
    const { on } = this.#preview;
    this.$("preview").textContent = this.t(on ? "previewStop" : "preview");
    this.$("preview").setAttribute("aria-pressed", on);
    this.$("previewText").textContent =
      problem ||
      (on ? this.t("previewOn", { zone: this.#zone.name, time: model.clockText(session.time * 60) }) : "");
  }

  /* While dragging, at most three times a second. */
  #showOnLight() {
    if (!this.#preview.on || this.#preview.timer) return;
    if (!session.zone) {
      this.#stopPreview();
      return;
    }
    const wait = Math.max(0, this.#preview.last + 350 - Date.now());
    this.#preview.timer = setTimeout(() => this.#sendPreview(), wait);
  }

  async #sendPreview() {
    this.#preview.timer = null;
    this.#preview.last = Date.now();
    if (!this.#preview.on || !session.zone) return;
    const zone = this.#zone;
    const values = {};
    for (const channel of ["brightness", "kelvin"])
      if (zone.channels[channel]) values[channel] = this.#value(zone, channel, session.time);
    try {
      await this.#hass.callWS({ type: "hcl/preview", lights: zone.lights, values });
    } catch (error) {
      this.#endPreview();
      this.#drawPreview(this.t("previewFailed", { error: error.message }));
    }
  }
}

const T_SAMPLES = Array.from({ length: 97 }, (_, i) => i / 4);

customElements.define("hcl-panel", HclPanel);
