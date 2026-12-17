import { ramp, burst, fly, flyV, ease, clamp, rand, TAU, WHITE } from "../../core/index.js";
import { EMBER, SMOKE } from "./_pal.js";

export const meta = {
  name: "Cigarette butt explosion",
  desc: "The thrown butt blows (origin), top-down: one white frame, a thin shock ring to the blast radius (96 px), a short fireball burning down inside heavy dark smoke.",
  tags: ["apostate", "explosion", "ember", "cigarette", "one-shot", "top-down"],
  size: [216, 216],
  origin: [108, 108],
  duration: 1.0,
  loop: false,
  fps: 30,
  bg: "dark",
  options: { palette: EMBER, smoke: SMOKE, radius: 96, seed: 3 },
};

export function draw(p, t, o) {
  const C = ramp(o.palette), S = ramp(o.smoke), R = o.radius;
  // smoke: solid dark puffs lit from the top-left; they swell out of the fireball, hang, drift up and thin away
  const puffs = [];
  burst(16, o.seed + 50, (r) => {
    const a = r.range(0, TAU), d = r.range(0, R * 0.3), born = r.range(0.06, 0.24), life = r.range(0.55, 0.76);
    const k = (t - born) / life;
    if (k < 0 || k > 1) return;
    // big overlapping puffs so they read as one cloud, not loose balls
    const rad = r.range(7, 13) * (k < 0.2 ? 0.4 + 3 * k : 1 - ease.inQuad((k - 0.2) / 0.8));
    if (rad < 0.8) return;
    puffs.push([Math.cos(a) * d * (1 + 0.3 * k), Math.sin(a) * d * (1 + 0.3 * k) - 12 * k, rad]);
  });
  for (const [x, y, q] of puffs) p.circle(x + 0.6, y + 0.8, q, S[0]);
  for (const [x, y, q] of puffs) if (q > 1.6) p.circle(x - 0.4, y - 0.4, q - 1, S[1]);
  for (const [x, y, q] of puffs) if (q > 4.5) p.circle(x - q * 0.32, y - q * 0.32, q * 0.36, S[2]);
  // fireball: lobes with a dark rim; hot for three frames, then ember, then dark ember swallowed by the smoke
  const fk = t / 0.3;
  if (fk < 1) {
    const rr = R * 0.36 * ease.outCubic(clamp(fk * 3)) * (fk < 0.4 ? 1 : 1 - ease.inQuad((fk - 0.4) / 0.6));
    const lobes = [];
    burst(8, o.seed, (r, i) => {
      const a = (i / 8) * TAU + r.range(-0.3, 0.3), d = rr * r.range(0.4, 0.75);
      lobes.push([Math.cos(a) * d, Math.sin(a) * d, rr * r.range(0.28, 0.46)]);
    });
    lobes.push([0, 0, rr * 0.55]);
    const heat = fk < 0.3 ? 2 : fk < 0.6 ? 1 : 0;   // body color index: ember, dark ember, darkest
    for (const [x, y, q] of lobes) p.circle(x, y, q + 1.6, heat ? C[0] : S[0]);
    for (const [x, y, q] of lobes) p.circle(x, y, q, C[heat]);
    if (heat) for (const [x, y, q] of lobes) if (q > 3) p.circle(x - q * 0.25, y - q * 0.25, q * 0.5, C[heat + 1]);
    if (fk < 0.22) p.circle(-rr * 0.08, -rr * 0.08, rr * 0.3, C[4]);
  }
  // shock ring: marks the blast radius; snaps out, thins, breaks into dashes
  const u = t / 0.3;
  if (u < 1) {
    const r0 = R * ease.outQuart(u), w = u < 0.25 ? 3 : u < 0.5 ? 2 : 1, c = u < 0.2 ? C[3] : u < 0.6 ? C[2] : C[1];
    for (let j = 0, n = Math.ceil(r0 * TAU * 1.2); j < n; j++) {
      const g = (j / n) * TAU;
      if (u > 0.5 && rand(Math.floor(g * 14), o.seed) < (u - 0.5) * 2) continue;
      for (let k = 0; k < w; k++) p.px(Math.cos(g) * (r0 - k), Math.sin(g) * (r0 - k), k === 0 ? c : C[1]);
    }
  }
  // sparks: short streaks that brake and die fast
  burst(22, o.seed + 9, (r) => {
    const a = r.range(0, TAU), v = r.range(220, 600), life = r.range(0.18, 0.45);
    if (t > life) return;
    const [x, y] = fly(0, 0, Math.cos(a) * v, Math.sin(a) * v, t, 0, 6), [vx, vy] = flyV(Math.cos(a) * v, Math.sin(a) * v, t, 0, 6);
    const k = t / life, n = Math.hypot(vx, vy) || 1, len = clamp(n / 60, 1, 5);
    for (let j = 0; j < len; j++) p.px(x - (vx / n) * j, y - (vy / n) * j, j === 0 ? (k < 0.3 ? C[4] : k < 0.6 ? C[3] : C[2]) : j < len / 2 ? C[2] : C[1]);
  });
  if (t < 0.034) { p.circle(0, 0, 13, C[3]); p.circle(0, 0, 10, WHITE); }
}
