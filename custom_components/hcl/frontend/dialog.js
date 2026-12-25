/* The dialog that adds, changes or removes a zone ("light" in the texts). */

const DEFAULT_KELVIN = [2700, 6500];

const point = (anchor, offset, value, earliest, latest) => ({
  anchor,
  offset,
  value,
  ...(earliest !== undefined ? { earliest } : {}),
  ...(latest !== undefined ? { latest } : {}),
});

/* Curves to start with: bright by day, down to bedtime; warm with the low sun. */
const START = {
  brightness: () => [
    point("wake", 0, 0),
    point("wake", 120, 100),
    point("sunset", 0, 100, 1020, 1200),
    point("bed", 0, 0),
  ],
  kelvin: () => [
    point("wake", -30, 0),
    point("wake", 90, 55),
    point("noon", 0, 100),
    point("sunset", -120, 55, 930, 1200),
    point("sunset", 0, 0, 1050, 1320),
  ],
  extra: () => [point("clock", 720, 50)],
};

export class ZoneDialog {
  constructor(dialog, t) {
    this.dialog = dialog;
    this.t = t;
  }

  /* Returns {zone} (new curves as objects instead of ids), {remove: true} or null. */
  open(hass, config, id) {
    this.hass = hass;
    this.config = config;
    const existing = id ? structuredClone(config.zones[id]) : null;
    this.zone = existing ?? { name: "", group: "", lights: [], channels: {}, rest: {} };
    this.id = id;
    this.named = Boolean(id);
    this.kelvinTouched = Boolean(id);
    this.#build();
    this.dialog.returnValue = "";
    this.dialog.showModal();
    this.dialog.scrollTop = 0;
    return new Promise((done) => {
      this.result = null;
      this.dialog.addEventListener("close", () => done(this.result), { once: true });
    });
  }

  $(id) {
    return this.dialog.querySelector(`#${id}`);
  }

  #friendly(entity) {
    return this.hass.states[entity]?.attributes.friendly_name ?? entity;
  }

  #area(entity) {
    const entry = this.hass.entities?.[entity];
    const area = entry?.area_id ?? this.hass.devices?.[entry?.device_id]?.area_id;
    return this.hass.areas?.[area];
  }

  #used() {
    const used = new Set();
    for (const [id, zone] of Object.entries(this.config.zones)) {
      if (id === this.id) continue;
      for (const light of zone.lights) used.add(light);
      for (const conf of Object.values(zone.channels)) for (const e of conf.entities ?? []) used.add(e);
    }
    for (const light of this.zone.lights) used.add(light);
    for (const conf of Object.values(this.zone.channels)) for (const e of conf.entities ?? []) used.add(e);
    return used;
  }

  /* All free entities of some domains, grouped by area. */
  #options(domains, first) {
    const used = this.#used();
    const groups = new Map();
    for (const entity of Object.keys(this.hass.states)) {
      if (!domains.includes(entity.split(".")[0]) || used.has(entity)) continue;
      const area = this.#area(entity)?.name ?? "–";
      groups.set(area, [...(groups.get(area) ?? []), entity]);
    }
    const compare = (a, b) => a.localeCompare(b, this.hass.language);
    const nodes = [new Option(groups.size ? first : this.t("noLights"), "")];
    for (const [area, entities] of [...groups].sort((a, b) => compare(a[0], b[0]))) {
      const group = document.createElement("optgroup");
      group.label = area;
      group.append(
        ...entities
          .sort((a, b) => compare(this.#friendly(a), this.#friendly(b)))
          .map((e) => new Option(`${this.#friendly(e)} (${e})`, e)),
      );
      nodes.push(group);
    }
    return nodes;
  }

  #build() {
    const { t, zone } = this;
    this.dialog.innerHTML = `<form method="dialog"><h2></h2>
      <div><h3>${t("lights")}</h3><p class="soft small">${t("lightsHelp")}</p><ul id="dLights"></ul><select id="dAdd" aria-label="${t("addLight")}"></select></div>
      <div class="pair"><div><label for="dName">${t("name")}</label><input type="text" id="dName" maxlength="60"></div><div><label for="dGroup">${t("group")}</label><input type="text" id="dGroup" maxlength="60" list="dGroups"><datalist id="dGroups"></datalist></div></div>
      <div id="dLikeBox"><label for="dLike">${t("sameAs")}</label><select id="dLike"></select></div>
      <label class="check"><input type="checkbox" id="dKelvin"> ${t("useKelvin")}</label>
      <div><label for="dOutput">${t("output")}</label><select id="dOutput">${["intercept", "buffer", "kelvin"].map((o) => `<option value="${o}">${t(`outputs.${o}`)}</option>`).join("")}</select><p class="soft small" style="margin-top:6px">${t("outputHelp")}</p></div>
      <div><h3>${t("extras")}</h3><p class="soft small">${t("extrasHelp")}</p><ul id="dExtras"></ul><select id="dAddExtra" aria-label="${t("addExtra")}"></select></div>
      <p id="dNote" class="small alert" role="status"></p>
      <div class="end"><button type="button" id="dRemove" class="away">${t("deleteZone")}</button><button type="button" id="dCancel">${t("cancel")}</button><button class="main">${t("apply")}</button></div></form>`;
    this.dialog.querySelector("h2").textContent = this.id ? t("dialogEdit", { name: zone.name }) : t("dialogNew");
    this.$("dRemove").hidden = !this.id;
    this.$("dName").value = zone.name;
    this.$("dGroup").value = zone.group;
    const groups = [...new Set(Object.values(this.config.zones).map((z) => z.group))].filter(Boolean);
    this.$("dGroups").replaceChildren(...groups.map((g) => new Option(g, g)));
    const others = Object.entries(this.config.zones);
    this.$("dLikeBox").hidden = Boolean(this.id) || !others.length;
    this.$("dLike").replaceChildren(...others.map(([z, { name }]) => new Option(name, z)), new Option(t("newCurves"), ""));
    this.$("dKelvin").checked = Boolean(zone.channels.kelvin);
    const { output, prewrite } = zone.rest;
    this.outputBefore =
      output !== "buffer" ? "intercept" : prewrite?.join() === "kelvin" ? "kelvin" : "buffer";
    this.$("dOutput").value = this.outputBefore;

    this.$("dAdd").addEventListener("change", (event) => this.#addLight(event.target.value));
    this.$("dAddExtra").addEventListener("change", (event) => this.#addExtra(event.target.value));
    this.$("dName").addEventListener("input", () => (this.named = true));
    this.$("dKelvin").addEventListener("input", () => (this.kelvinTouched = true));
    this.dialog.querySelector("form").addEventListener("submit", (event) => {
      event.preventDefault();
      this.#apply();
    });
    this.$("dCancel").addEventListener("click", () => this.dialog.close());
    this.$("dRemove").addEventListener("click", () => {
      this.result = { remove: true };
      this.dialog.close();
    });
    this.#lists();
  }

  #lists() {
    const { zone, t } = this;
    const item = (text, remove) => {
      const li = document.createElement("li");
      const span = document.createElement("span");
      span.textContent = text;
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = t("remove");
      button.setAttribute("aria-label", `${t("remove")}: ${text}`);
      button.addEventListener("click", () => {
        remove();
        this.#lists();
      });
      li.append(span, button);
      return li;
    };
    this.$("dLights").replaceChildren(
      ...zone.lights.map((light) =>
        item(`${this.#friendly(light)} (${light})`, () => {
          zone.lights = zone.lights.filter((l) => l !== light);
        }),
      ),
    );
    this.$("dExtras").replaceChildren(
      ...Object.entries(zone.channels)
        .filter(([, conf]) => conf.entities)
        .flatMap(([channel, conf]) =>
          conf.entities.map((entity) =>
            item(`${this.#friendly(entity)} (${entity})`, () => {
              conf.entities = conf.entities.filter((e) => e !== entity);
              if (!conf.entities.length) delete zone.channels[channel];
            }),
          ),
        ),
    );
    this.$("dAdd").replaceChildren(...this.#options(["light"], t("addLight")));
    this.$("dAddExtra").replaceChildren(...this.#options(["number", "input_number"], t("addExtra")));
  }

  #addLight(light) {
    if (!light) return;
    const attributes = this.hass.states[light]?.attributes ?? {};
    this.zone.lights.push(light);
    if (this.zone.lights.length === 1) {
      if (!this.named) this.$("dName").value = this.#friendly(light).slice(0, 60);
      const area = this.#area(light);
      if (!this.$("dGroup").value && area)
        this.$("dGroup").value = this.hass.floors?.[area.floor_id]?.name ?? area.name;
    }
    if (!this.kelvinTouched && attributes.supported_color_modes?.some((m) => m === "color_temp"))
      this.$("dKelvin").checked = true;
    this.#lists();
  }

  /* Numbers with the same limits, such as two halves of one lamp, share a channel. */
  #addExtra(entity) {
    if (!entity) return;
    const { min = 0, max = 100 } = this.hass.states[entity]?.attributes ?? {};
    const { channels } = this.zone;
    const same = Object.values(channels).find((c) => c.entities && c.range[0] === min && c.range[1] === max);
    if (same) same.entities.push(entity);
    else {
      let channel = entity.split(".")[1];
      while (channel in channels || channel === "brightness" || channel === "kelvin") channel += "_2";
      const curve = { name: this.#friendly(entity).slice(0, 60), linear: false, points: START.extra() };
      channels[channel] = { curve, range: [min, max], entities: [entity] };
    }
    this.#lists();
  }

  /* The colour temperatures all chosen lights can show. */
  #kelvinRange() {
    const limits = this.zone.lights
      .map((light) => this.hass.states[light]?.attributes ?? {})
      .filter((a) => a.min_color_temp_kelvin && a.max_color_temp_kelvin);
    if (!limits.length) return [...DEFAULT_KELVIN];
    const low = Math.max(...limits.map((a) => a.min_color_temp_kelvin));
    const high = Math.min(...limits.map((a) => a.max_color_temp_kelvin));
    return low < high ? [low, high] : [limits[0].min_color_temp_kelvin, limits[0].max_color_temp_kelvin];
  }

  #curveFor(channel, name) {
    const like = this.config.zones[this.$("dLike").value] ?? (this.id && this.config.zones[this.id]);
    const found = like?.channels[channel]?.curve;
    if (found) return found;
    if (this.$("dLike").value || this.id) {
      /* the other zone lacks this channel: use what most zones follow */
      const any = Object.values(this.config.zones).find((z) => z.channels[channel]);
      if (any) return any.channels[channel].curve;
    }
    const label = channel === "brightness" ? name : `${name} (${this.t(channel)})`;
    return { name: label.slice(0, 60), linear: false, points: START[channel]() };
  }

  #apply() {
    const { zone } = this;
    zone.name = this.$("dName").value.trim();
    zone.group = this.$("dGroup").value.trim();
    const problem = !zone.lights.length ? "needLight" : !zone.name ? "needName" : null;
    if (problem) {
      this.$("dNote").textContent = this.t(problem);
      return;
    }
    const { brightness, kelvin, ...extra } = zone.channels;
    zone.channels = {};
    if (brightness || !this.id)
      zone.channels.brightness = brightness ?? { curve: this.#curveFor("brightness", zone.name), range: [1, 100] };
    if (this.$("dKelvin").checked)
      zone.channels.kelvin = kelvin ?? { curve: this.#curveFor("kelvin", zone.name), range: this.#kelvinRange() };
    /* something has to be controlled */
    if (!Object.keys(zone.channels).length)
      zone.channels.brightness = { curve: this.#curveFor("brightness", zone.name), range: [1, 100] };
    Object.assign(zone.channels, extra);
    const output = this.$("dOutput").value;
    if (output !== this.outputBefore) {
      delete zone.rest.output;
      delete zone.rest.prewrite;
      if (output !== "intercept") zone.rest.output = "buffer";
      if (output === "kelvin") zone.rest.prewrite = ["kelvin"];
    }
    this.result = { zone };
    this.dialog.close();
  }
}
