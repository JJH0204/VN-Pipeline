// The flash lobes are drawn with flashShape/flash from ../projectiles/_lib.js, adapted from Sprite Fusion's open-source
// muzzle-flash (https://www.spritefusion.com/pixel-art-vfx/muzzle-flash), MIT License, Copyright (c) 2026 Hugo Duprez.
import { ramp, rng, burst, fly, flyV, WHITE } from "../../core/index.js";
import { flashShape, flash } from "../projectiles/_lib.js";
import { EMBER, SMOKE } from "./_pal.js";

export const meta = {
  name: "Revolver muzzle flash",
  desc: "Top-down revolver shot facing right from the muzzle (origin): a two-frame white-cored flash, a few sparks, a small puff of gun smoke.",
  tags: ["apostate", "muzzle", "gun", "flash", "directional", "one-shot", "top-down"],
  size: [56, 36],
  origin: [12, 18],
  duration: 0.2,
  loop: false,
  fps: 30,
  bg: "dark",
  options: { palette: EMBER, seed: 4 },
};

const F1 = 1 / 30;

export function draw(p, t, o) {
  const C = ramp(o.palette);
  if (t < 2 * F1) {
    const f = t < F1 ? 1 : 2;
    const L = flashShape(rng(o.seed, 7), f, { size: 1, spike: [15, 20], diag: [7, 10], cross: [4.5, 7], back: [2, 3.5] });
    flash(p, 0, 0, 0, L, f === 1 ? [WHITE, C[4], C[3], C[2]] : [C[4], C[3], C[2], C[1]], f + o.seed);
  }
  if (t >= 2 * F1) {                              // gun smoke left at the muzzle: two small solid puffs drifting forward and up
    const S = ramp(SMOKE), k = (t - 2 * F1) / (meta.duration - 2 * F1), q = 2.6 * (1 - k * k);
    if (q > 0.7) { p.circle(4 + 5 * k, -1 - 2 * k, q, S[2]); p.circle(3.5 + 5 * k, -1.5 - 2 * k, q - 0.8, S[3]); p.circle(9 + 4 * k, 1 - k, q * 0.6, S[2]); }
  }
  burst(9, o.seed, (r) => {
    const a = r.range(-0.45, 0.45), sp = r.range(160, 320), life = r.range(0.08, 0.18);
    if (t > life) return;
    const [x, y] = fly(2, 0, Math.cos(a) * sp, Math.sin(a) * sp, t, 0, 9), [vx, vy] = flyV(Math.cos(a) * sp, Math.sin(a) * sp, t, 0, 9);
    const k = t / life, n = Math.hypot(vx, vy) || 1;
    p.px(x, y, k < 0.4 ? C[3] : k < 0.75 ? C[2] : C[1]);
    if (k < 0.6) p.px(x - (vx / n) * 1.2, y - (vy / n) * 1.2, C[1]);
  });
}
