# Changelog

All notable changes to this project are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), versions follow
[Semantic Versioning](https://semver.org/). Before 1.0.0 a minor version may
change the configuration.

## [Unreleased]

## [0.4.0] - 2026-12-30

### Added

- **Import adds instead of replacing.** Pasting a configuration into the editor
  now adds the lights that are missing; lights and curves that are there already
  stay as they are. Replacing everything is still possible.

## [0.3.0] - 2026-12-26

First release.

### Added

- **Curves** for brightness and colour temperature. Points depend on a clock
  time, getting up, going to bed, sunrise, sunset or the highest sun, and can be
  kept within clock times. Several lights can share a curve, each in its own
  range.
- **Editor** in the sidebar: drag points, look at any day of the year, add
  lights, try values on the real light, and save without a restart. In English
  and German.
- **Three ways to get values to a light**: when it is switched on (Hue, WiZ and
  most others), beforehand while it is off (gateways that keep the values), or
  only the colour beforehand (MDT DALI Control gateways).
- **Changes by hand stay until the light is switched off.** They are recognised
  by value, so wall switches and dimmers on KNX count too. A light that stops at
  its own minimum brightness is not taken for a change by hand.
- **Extra channels**: numbers that follow a curve as well, such as the up/down
  ratio of a pendant light.
- **Overrides** (`hcl.set_override`), for example more light while cooking, and
  a night mode.
- **Entities**: a switch per zone, sensors with the current target values, and
  the times for getting up and going to bed, which automations can set.
- `tools/al_to_hcl.py` translates an Adaptive Lighting configuration.

[Unreleased]: https://github.com/Neffez/ha-hcl/compare/v0.4.0...HEAD
[0.4.0]: https://github.com/Neffez/ha-hcl/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/Neffez/ha-hcl/releases/tag/v0.3.0
