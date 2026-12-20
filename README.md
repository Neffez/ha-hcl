# Human Centric Lighting (HCL) for Home Assistant

A lightweight custom integration that follows the course of the day with colour
temperature and brightness, built for KNX/DALI lights first.

> **Status: work in progress.** The curve model and the Adaptive Lighting
> translator are done; the controller, entities and services follow.

## Why another one?

[Adaptive Lighting](https://github.com/basnijholt/adaptive-lighting) can do far
more, but it fits KNX/DALI gateways poorly:

- **Pre-set while off.** A KNX/DALI gateway with *switch-on behaviour = last
  value* accepts brightness and colour temperature while the light is off and
  switches on with them. HCL keeps that buffer current, so a wall switch turns
  the light on with the right values and nothing is sent at switch-on.
- **Manual control until off.** Any change that HCL did not send pauses the
  light until it is switched off. Detection compares values, not contexts:
  KNX feedback telegrams never carry Home Assistant's context.
- **No polling.** KNX reports state changes on its own.
- **Readable curves.** A day is a list of keyframes instead of ramp
  parameters.

Lights without such a buffer (Hue, WiZ) get their values with the
`light.turn_on` call that switches them on.

## Curves

A curve is a list of keyframes: *at this time, the light should be like this*.

```yaml
hcl:
  curves:
    living:
      keyframes:
        - {at: "06:30", kelvin: 2200, brightness: 10}
        - {at: "08:30", kelvin: 4000, brightness: 50}
        - {at: "sunset", earliest: "17:30", latest: "20:00", kelvin: 3500, brightness: 50}
        - {at: "21:00", kelvin: 2400, brightness: 35}
        - {at: "23:00", kelvin: 1800, brightness: 10}
```

- **`at`**: a clock time (`"07:30"`) or `sunrise`, `sunset`, `noon` (solar
  noon) with an optional offset (`"sunset+1:00"`, `"sunrise-0:30"`).
- **`earliest` / `latest`**: keep a sun-based keyframe within clock times. A
  limit means the occurrence nearest to the keyframe, so `latest: "01:00"` on
  a late evening keyframe is 01:00 of the following night.
- **Values**: `kelvin`, `brightness` (%) and any extra channel, such as
  `down_ratio` for a dual-head light. A keyframe may set only some channels;
  each channel blends between the keyframes that set it.
- **Blending**: `smooth` (default) is a monotone cubic curve: it eases in and
  out at turning points, never overshoots and does not pause at keyframes on a
  steady rise. `interpolation: linear` uses straight lines.
- **Validation**: each channel's keyframes must keep their order on every day
  of the year; sun-based keyframes move with the seasons, so this is checked
  for a whole year at start-up.

## Zones

A zone is a set of lights that follow one curve.

```yaml
hcl:
  zones:
    living_room:
      curve: living
      lights: [light.living_room_ceiling, light.living_room_floor]
      brightness_range: [1, 60]      # optional: map the curve's min..max here
      kelvin_range: [2200, 3800]     # optional
    dining_table:
      curve: dining
      lights: [light.dining_left, light.dining_right]
      extra:
        down_ratio: [number.dining_left_ratio, number.dining_right_ratio]
      extra_when_off: true           # write extra channels while all lights are off
```

How a zone's lights get their values is set with `output`:

- **`intercept`** (default; Hue, WiZ, most lights): HCL adds the zone's values
  to every `light.turn_on` or `light.toggle` that switches such a light on
  without saying how, so it comes on right. A light switched on outside Home
  Assistant (its own app, a Hue dimmer) is corrected right away.
- **`buffer`** (KNX/DALI gateways that keep values sent while off): while the
  lights are off, HCL writes the next brightness and colour temperature to
  them. Wall switches and presence detectors then switch them on with the right
  values, without Home Assistant; if it is down, they come on with the values
  written last. HCL sends nothing at switch-on.

  Only use `buffer` where the device really stores values while off and does
  not switch on with them. On an MDT DALI Control gateway set the group to
  *Einschalten via Dimmen: Einschalten mit Dimmobjekt* (a brightness value does
  not switch it on but is kept) and *Einschaltwert: letzter Wert*; the colour
  temperature's *Verhalten beim Einschalten* stays at *Behalte letzten
  Objektwert*. If a device keeps only the colour temperature, use
  `prewrite: [kelvin]`: HCL writes that while the lights are off and corrects
  the brightness right after they are switched on.

```yaml
    office:
      curve: office
      lights: [light.office]
      output: buffer
      prewrite: [brightness, kelvin]   # default for buffer
```

While a light is on, HCL moves it along the curve. If anyone changes it (wall
dimmer, app, automation, a `light.turn_on` with its own brightness or colour),
HCL leaves it alone **until it is switched off**. Changes are recognised by
value: 8 seconds after a change HCL compares what the light reports with what
it sent, so it works with KNX state telegrams, which carry no context.

Extra channels (`number` or `input_number` entities) follow their curve
channel while one of the zone's lights is on, and are written just before HCL
switches a zone light on.

## Night mode

A zone can say what changes at night, with the same fields as an override:

```yaml
hcl:
  zones:
    hallway:
      curve: living
      lights: [light.hallway]
      night:
        brightness: 3          # or brightness_range: [1, 5] to keep the curve's shape
        kelvin: 2200
```

`switch.hcl_night_mode` turns night mode on and off for all zones that define
`night`; the others are not affected.

## Entities and services

For each zone:

- `switch.hcl_<zone>`: HCL controls the zone. Its attributes show every
  light's mode (`off`, `adaptive`, `manual`, `unavailable`), the manually
  changed lights, the override and whether night mode applies.
- `sensor.hcl_<zone>_brightness`, `sensor.hcl_<zone>_kelvin` and one sensor
  per extra channel: what the zone's lights should be like now.

Services, targeting zone switches:

- `hcl.set_override`: change a zone until cleared, or for `duration`. Fixed
  values (`brightness`, `kelvin`, `extra: {channel: value}`) or other ranges
  (`brightness_range`, `kelvin_range`), which keep the curve's shape. With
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

## Migrating from Adaptive Lighting

`tools/al_to_hcl.py` turns an Adaptive Lighting YAML config into curves and
zones and compares both over a year:

```bash
python tools/al_to_hcl.py adaptive_lighting.yaml --lat 51.0 --lon 10.0 \
  --tz Europe/Berlin \
  --al-source path/to/adaptive-lighting/custom_components/adaptive_lighting \
  --out hcl.yaml --report report.md
```

Entries with the same timing share a curve; zones with other ranges remap the
curve with `brightness_range` and `kelvin_range`.

## Development

```bash
pip install pytest-homeassistant-custom-component pyyaml ruff
pytest -q
ruff check . && ruff format --check .
```

`custom_components/hcl/curve.py` has no Home Assistant imports and is fully
unit tested.
