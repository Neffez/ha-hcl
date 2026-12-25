/* Screen colours for light and sky. */

const clamp = (x, low, high) => Math.min(high, Math.max(low, x));

/* Approximate screen colour of a colour temperature (after Tanner Helland). */
export function lightRgb(kelvin) {
  const t = clamp(kelvin, 1000, 12000) / 100;
  const byte = (x) => clamp(x, 0, 255);
  if (t > 66) return [255, 249, 253];
  return [
    255,
    byte(99.47 * Math.log(t) - 161.12),
    t <= 19 ? 0 : byte(138.52 * Math.log(t - 10) - 305.04),
  ];
}

const css = (rgb) => `rgb(${rgb.map(Math.round).join()})`;
export const lightColor = (kelvin) => css(lightRgb(kelvin ?? 2700));

/* A light at position 0..1 between dark and bright, on the panel's dark ground. */
export function glowColor(position, kelvin) {
  const f = 0.22 + 0.78 * clamp(position, 0, 1);
  return css(lightRgb(kelvin ?? 2700).map((c, i) => [37, 27, 43][i] * (1 - f) + c * f));
}

const SKY = [
  [-12, [22, 18, 48]],
  [-6, [58, 48, 110]],
  [-1, [214, 112, 98]],
  [4, [246, 190, 130]],
  [12, [150, 196, 226]],
  [40, [92, 168, 226]],
];

export function skyColor(height) {
  const h = clamp(height, -12, 40);
  const i = SKY.findIndex(([, ], n) => n === SKY.length - 2 || h <= SKY[n + 1][0]);
  const [[a, from], [b, to]] = [SKY[i], SKY[i + 1]];
  const f = (h - a) / (b - a);
  return css(from.map((c, k) => c + (to[k] - c) * f));
}
