// The hit star uses spikes/star from ../impacts/_lib.js, adapted from Sprite Fusion's open-source impact
// (https://www.spritefusion.com/pixel-art-vfx/impact), MIT License, Copyright (c) 2026 Hugo Duprez.
import { ramp, Rng, burst, fly, flyV, TAU, WHITE } from "../../core/index.js";
import { spikes, star } from "../impacts/_lib.js";
import { EMBER } from "./_pal.js";

export const meta = {
  name: "Hit spark",
  desc: "A bullet lands (the origin): a small white star for one frame, an ember one for the next, and sparks thrown all round that brake and wink out.",
  tags: ["apostate", "impact", "hit", "spark", "one-shot", "top-down"],
  size: [48, 48],
  origin: [24, 24],
  duration: 0.27,
  loop: false,
  fps: 30,
  bg: "dark",
  options: { palette: EMBER, seed: 5 },
};

const F1 = 1 / 30;

export function draw(p, t, o) {
  const C = ramp(o.palette), sp = spikes(new Rng(o.seed + 11), 7, 0, { len: [5, 8], w: [1.2, 1.7], fwd: 0, back: 0 });
  if (t < F1) star(p, 0, 0, sp, 1, 1, [C[2], C[4], C[4], WHITE], 1, 2);
  else if (t < 2 * F1) star(p, 0, 0, sp, 1.25, 0.5, [C[1], C[3], C[2], C[4]], 1, 1.6);
  burst(14, o.seed, (r) => {
    const a = r.range(0, TAU), v = r.range(120, 300), life = r.range(0.12, 0.26);
    if (t > life) return;
    const [x, y] = fly(0, 0, Math.cos(a) * v, Math.sin(a) * v, t, 0, 10), [vx, vy] = flyV(Math.cos(a) * v, Math.sin(a) * v, t, 0, 10);
    const k = t / life, n = Math.hypot(vx, vy) || 1;
    p.px(x, y, k < 0.35 ? C[3] : k < 0.7 ? C[2] : C[1]);
    if (k < 0.5) p.px(x - vx / n, y - vy / n, C[1]);
  });
}
