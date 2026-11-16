// The hit star uses spikes/star from ../impacts/_lib.js, adapted from Sprite Fusion's open-source impact
// (https://www.spritefusion.com/pixel-art-vfx/impact), MIT License, Copyright (c) 2026 Hugo Duprez.
import { ramp, Rng, burst, fly, flyV, ease, clamp, TAU, WHITE } from "../../core/index.js";
import { spikes, star } from "../impacts/_lib.js";
import { BLOOD } from "./_pal.js";

export const meta = {
  name: "Execution burst",
  desc: "A point-blank kill (origin), shot going right: a one-frame star, then a tight dark blood spray along the shot and drops that land and dry. No ring.",
  tags: ["apostate", "impact", "execution", "blood", "red", "one-shot", "top-down"],
  size: [128, 96],
  origin: [48, 48],
  duration: 0.6,
  loop: false,
  fps: 30,
  bg: "dark",
  options: { palette: BLOOD, seed: 9 },
};

const F1 = 1 / 30;

export function draw(p, t, o) {
  const C = ramp(o.palette);
  // spots where drops landed: dark, irregular, shrinking away at the end
  burst(16, o.seed + 3, (r, i) => {
    const fwd = i < 12, a = fwd ? r.range(-0.32, 0.32) : r.range(2.2, 4.1), d = fwd ? r.range(22, 66) : r.range(8, 18), land = 0.08 + d / 420;
    if (t < land) return;
    const s = r.range(1.4, 3) * (1 - ease.inCubic(clamp((t - 0.4) / 0.2)));
    if (s < 0.4) return;
    const x = Math.cos(a) * d, y = Math.sin(a) * d;
    p.ellipse(x, y, s * 1.4, s * 0.8, C[0]);
    if (s > 1.3) p.ellipse(x - 0.5, y - 0.3, s * 0.7, s * 0.4, t - land < 0.1 ? C[2] : C[1]);
  });
  // spray: heavy streaks in a narrow cone along the shot, a few short ones thrown back
  burst(22, o.seed, (r, i) => {
    const fwd = i < 17, a = fwd ? r.range(-0.3, 0.3) : r.range(2.3, 4.0), v = fwd ? r.range(280, 640) : r.range(90, 200), life = r.range(0.16, 0.34);
    if (t > life) return;
    const vx0 = Math.cos(a) * v, vy0 = Math.sin(a) * v, [x, y] = fly(0, 0, vx0, vy0, t, 0, 9), [vx, vy] = flyV(vx0, vy0, t, 0, 9);
    const k = t / life, n = Math.hypot(vx, vy) || 1, len = clamp(n / 34, 1, fwd ? 9 : 3), ux = vx / n, uy = vy / n;
    for (let j = 0; j < len; j++) {
      p.px(x - ux * j, y - uy * j, j < len * 0.4 && k < 0.45 ? C[2] : j < len * 0.7 ? C[1] : C[0]);
      if (fwd && j < len * 0.4 && k < 0.5) p.px(x - ux * j - uy, y - uy * j + ux, C[1]);
    }
  });
  // one hot frame at the muzzle, then it is gone
  const sp = spikes(new Rng(o.seed + 11), 7, 0, { len: [5, 8], w: [1.4, 2], fwd: 1.4, back: 0.2 });
  if (t < F1) star(p, 0, 0, sp, 1, 1, [C[1], C[2], WHITE, WHITE], 1, 2.4);
  else if (t < 2 * F1) star(p, 0, 0, sp, 1.2, 0.5, [C[0], C[1], C[1], C[2]], 1, 1.6);
}
