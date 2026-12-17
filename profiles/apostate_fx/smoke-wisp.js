import { ramp, cycle, ease, TAU } from "../../core/index.js";
import { SMOKE } from "./_pal.js";

export const meta = {
  name: "Cigarette smoke",
  desc: "Cigarette smoke from the tip (origin, bottom): a thin thread, then one curling ribbon of small solid puffs that widens and thins away. No dither.",
  tags: ["apostate", "smoke", "cigarette", "loop", "top-down"],
  size: [24, 40],
  origin: [12, 38],
  duration: 1.6,
  loop: true,
  fps: 15,
  bg: "dark",
  options: { palette: SMOKE, seed: 4 },
};

export function draw(p, t, o) {
  const S = ramp(o.palette), ph = t / meta.duration;
  // puffs: born where the thread ends, rising and slowing, drifting on a slow curl; drawn in three passes
  // (underside, body, lit top-left) so overlapping puffs merge into one shaded column
  const puffs = [];
  cycle(t, meta.duration, 16, o.seed, 1.6, (age, life, r) => {
    const k = age / life, rise = 8 + 27 * Math.pow(k, 0.85);
    // every puff rides the same travelling curl, so they line up into one ribbon that widens with height
    const x = Math.sin((rise / 17 - ph) * TAU) * (0.4 + rise * 0.1) + r.range(-1, 1) * 2.2 * k;
    const rad = r.range(1.2, 1.8) * (k < 0.6 ? 0.55 + 1.3 * k : 1.33 * (1 - ease.inQuad((k - 0.6) / 0.4)));
    if (rad > 0.55) puffs.push([x, -rise, rad]);
  });
  for (const [x, y, q] of puffs) p.circle(x + 0.5, y + 0.6, q, S[2]);
  for (const [x, y, q] of puffs) if (q > 1) p.circle(x, y, q - 0.5, S[3]);
  for (const [x, y, q] of puffs) if (q > 2.1) p.circle(x - q * 0.3, y - q * 0.3, q * 0.4, S[4]);
  // thread: one pixel wide, swaying a little more with height
  for (let h = 0; h < 10; h++) {
    const x = Math.round(Math.sin((h / 7 - ph * 2) * TAU) * (h / 10) * 1.2);
    p.px(x, -h, h < 6 ? S[3] : S[2]);
  }
}
