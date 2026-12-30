<img src="custom_components/hcl/brand/icon.png" alt="" width="96" align="right">

# Human Centric Lighting (HCL) for Home Assistant

[![Validate](https://github.com/Neffez/ha-hcl/actions/workflows/validate.yml/badge.svg)](https://github.com/Neffez/ha-hcl/actions/workflows/validate.yml)
[![Release](https://img.shields.io/github/v/release/Neffez/ha-hcl)](https://github.com/Neffez/ha-hcl/releases)
[![HACS](https://img.shields.io/badge/HACS-custom-41BDF5.svg)](https://hacs.xyz)
[![License](https://img.shields.io/github/license/Neffez/ha-hcl)](LICENSE)

Lights that follow the course of the day in brightness and colour temperature,
built for KNX/DALI lights first. You shape the curves by dragging points on a
page inside Home Assistant, and can try them on the real light while you do.

![The editor: brightness and colour of the kitchen over a day](assets/editor.png)

> **Early version.** Tested with simulated lights and in a real Home Assistant;
> the first room of a real house has just started. Changes are listed in the
> [changelog](CHANGELOG.md).

## Why another one?

[Adaptive Lighting](https://github.com/basnijholt/adaptive-lighting) can do far
more, but it fits KNX/DALI gateways poorly:

- **Pre-set while off.** A KNX/DALI gateway that keeps the values it gets while
  a light is off switches on with them. HCL keeps them current, so a wall switch
  turns the light on with the right values, even while Home Assistant is down.
  If the gateway keeps only the colour, HCL adds the brightness at once.
- **Manual control until off.** Any change that HCL did not send pauses the
  light until it is switched off. Detection compares values, not contexts:
  KNX feedback telegrams never carry Home Assistant's context.
- **No polling.** KNX reports state changes on its own.
- **Curves you can see.** A day is a handful of points instead of ramp
  parameters.

Lights without such a buffer (Hue, WiZ) get their values with the
`light.turn_on` call that switches them on.

## Installation

Needs Home Assistant 2026.5 or newer.

1. [Open the repository in HACS](https://my.home-assistant.io/redirect/hacs_repository/?owner=Neffez&repository=ha-hcl&category=integration)
   (or add `https://github.com/Neffez/ha-hcl` under *Custom repositories*, type
   *Integration*), download it and restart Home Assistant.
2. [Add the integration](https://my.home-assistant.io/redirect/config_flow_start/?domain=hcl):
   *Settings → Devices & services → Add integration → Human Centric Lighting*.
3. Open **HCL** in the sidebar (administrators only) and add your lights.

If Adaptive Lighting or another integration controls the same lights, switch it
off for them first.

## The editor

- **Add light** creates an entry for one light, or for several that always get
  the same values. New entries can follow the curves of an existing one.
- **Curves** run from 0 to 100. Each light says what that means for it: *dark*
  and *bright* in %, *warm* and *cool* in K. Several lights can share a curve
  although one is bright enough at 1 % and another needs 10 %.
- **Points** depend on a clock time, getting up, going to bed, sunrise, sunset
  or the highest sun, with an optional distance. *Not before* and *not after*
  keep them within clock times. Points must keep their order on every day of
  the year; the editor stops them where they would not.
- **Show on the light** puts the values of the chosen time on the real light
  and puts everything back afterwards.
- **Import** takes a configuration as text and adds the lights that are missing.
  What is there already stays as it is, unless you choose to replace everything.
- **Save** writes `hcl.yaml` and applies it at once, without a restart. Lights
  someone changed by hand stay as they are.

## How lights get their values

- **When switched on** (`intercept`, default; Hue, WiZ, most lights): HCL adds
  the values to every `light.turn_on` or `light.toggle` that switches such a
  light on without saying how. A light switched on outside Home Assistant (its
  own app, a Hue dimmer) is corrected right away.
- **Beforehand** (`buffer`; KNX/DALI gateways that keep values sent while off):
  while the lights are off, HCL writes the next values to them and sends
  nothing at switch-on.

  Only use this where the device really stores values while off and does not
  switch on with them. If a light comes on with the values it had before it was
  switched off instead of the ones written meanwhile, HCL corrects it after a
  second and says so once in the log. That stops for good once the light has
  come on right.
- **Only the colour beforehand** (`buffer` with `prewrite: [kelvin]`): for
  devices that keep the colour temperature but not the brightness while off.
  HCL sends the brightness the moment the light reports that it is on.

  This is the one for groups of an **MDT DALI Control gateway** (SCN-DA641P.04S).
  Set *Einschaltwert* to a fixed low value, about the light's *dark* value: the
  light then never flashes up too bright in the evening, and still switches on
  while Home Assistant is down. Keep *Einschalten via Dimmen* at *Nein* or
  *Einschalten mit Dimmobjekt*, and the colour temperature's *Verhalten beim
  Einschalten* at *Behalte letzten Objektwert*. (*Einschaltwert: letzter Wert* is
  the brightness before the last switch-off; what was sent since is ignored.)

While a light is on, HCL moves it along the curve. If anyone changes it (wall
dimmer, app, automation), HCL leaves it alone **until it is switched off**.
Changes are recognised by value: 8 seconds after a change HCL compares what the
light reports with what it sent. A light that merely stops at its own limit
(a gateway with a minimum of 5 % that was sent 1 %) does not count as changed. If
such a light is switched on at its limit, HCL recognises that from the second
time on; better set its *dark* value to what it can reach.

## The file `hcl.yaml`

The editor writes this file in Home Assistant's config folder. You can keep it
in version control and edit it by hand; call `hcl.reload` afterwards. Comments
are lost on the next save.

```yaml
rhythm: {wake: '06:30', bed: '23:00'}
curves:
  kitchen:
    name: Kitchen
    points:
      - {at: wake, value: 0}
      - {at: 'wake+1:30', value: 100}
      - {at: 'sunset-0:30', earliest: '17:00', latest: '21:00', value: 100}
      - {at: bed, value: 0}
  colour:
    name: Colour
    interpolation: linear          # default: smooth
    points:
      - {at: 'wake+1:00', value: 50}
      - {at: noon, value: 100}
      - {at: sunset, value: 0}
zones:
  kitchen:
    name: Kitchen
    group: Ground floor            # heading in the overview
    lights: [light.kitchen, light.kitchen_island]
    brightness: {curve: kitchen, range: [10, 80]}
    kelvin: {curve: colour, range: [2700, 6000]}
    output: buffer
  dining_table:
    lights: [light.dining_left, light.dining_right]
    brightness: {curve: kitchen, range: [10, 100]}
    extra:                         # numbers that follow a curve too
      down_ratio:
        curve: colour
        range: [0, 100]
        entities: [number.dining_left_ratio, number.dining_right_ratio]
    extra_when_off: true           # also while all lights are off
    night:                         # see below; not in the editor yet
      brightness: 3
```

`smooth` is a monotone cubic curve: it eases in and out at turning points and
never overshoots. A limit such as `latest: '01:00'` means the occurrence nearest
to the point, so on a late evening point it is 01:00 of the following night.

## Night mode

`night` says what changes for a zone while `switch.hcl_night_mode` is on, with
the same fields as an override: fixed values (`brightness`, `kelvin`) or other
ranges (`brightness_range`, `kelvin_range`) that keep the curve's shape.

## Entities and actions

For each zone:

- `switch.hcl_<zone>`: HCL controls the zone. Its attributes show every
  light's mode (`off`, `adaptive`, `manual`, `unavailable`), the manually
  changed lights, the override and whether night mode applies.
- `sensor.hcl_<zone>_brightness`, `sensor.hcl_<zone>_kelvin` and one sensor
  per extra channel: what the zone's lights should be like now.

Actions, targeting zone switches:

- `hcl.set_override`: change a zone until cleared, or for `duration`. With
  `reset_manual: true` manually changed lights follow too. An override applies
  on top of night mode.
- `hcl.clear_override`: follow the curve again.
- `hcl.reset_manual`: let manually changed lights follow the curve again.

```yaml
# more light on the kitchen island while cooking
- action: hcl.set_override
  target:
    entity_id: switch.hcl_kitchen_island
  data:
    brightness_range: [10, 60]
```

Zone switches, overrides and night mode survive a restart.

`time.hcl_wake_time` and `time.hcl_bed_time` are the times that points on
*getting up* and *going to bed* depend on. Change them on a dashboard or with an
automation; the curves follow at once. A time that would make points of a curve
swap places is refused. `hcl.yaml` keeps the times set in the editor; changing
them there replaces the entities' values.

```yaml
# sleep in at the weekend
- triggers:
    - trigger: time
      at: "21:00:00"
  conditions:
    - condition: time
      weekday: [fri, sun]
  actions:
    - action: time.set_value
      target:
        entity_id: time.hcl_wake_time
      data:
        time: "{{ '08:30:00' if now().weekday() == 4 else '06:30:00' }}"
```

## Migrating from Adaptive Lighting

`tools/al_to_hcl.py` turns an Adaptive Lighting YAML config into curves and
zones and compares both over a year:

```bash
python tools/al_to_hcl.py adaptive_lighting.yaml --lat 51.0 --lon 10.0 \
  --tz Europe/Berlin \
  --al-source path/to/adaptive-lighting/custom_components/adaptive_lighting \
  --out hcl.yaml --report report.md
```

Entries with the same timing share a curve. Paste the result into *Import* in
the editor, look at the curves and save.

## Development

```bash
pip install -r requirements-test.txt
pytest -q
ruff check . && ruff format --check .
```

`custom_components/hcl/curve.py` has no Home Assistant imports.
`custom_components/hcl/frontend/model.js` is the same model for the editor; with
Node.js installed, the tests check that both agree. The editor is plain
JavaScript without a build step.

To release a version, set it in `manifest.json` and `pyproject.toml`, name the
changelog's *Unreleased* section after it, push to `main` and run the *Release*
workflow there (or push a tag such as `v0.3.0`). It publishes the version with
the changelog's text.

## License

[MIT](LICENSE)
