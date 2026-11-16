import { ramp, TAU } from "../../core/index.js";
import { GOLD } from "./_pal.js";

export const meta = {
  name: "Holy orb",
  desc: "An angel's bullet: a hard round orb of cold gold with a white heart and a dark rim (it must read on white marble) and one glint running round it. No rays, no sparkle.",
  tags: ["apostate", "projectile", "holy", "orb", "enemy", "loop", "top-down"],
  size: [20, 20],
  origin: [10, 10],
  duration: 0.6,
  loop: true,
  fps: 30,
  bg: "dark",
  options: { palette: GOLD, seed: 1 },
};

export function draw(p, t, o) {
  const C = ramp(o.palette), ph = t / meta.duration;
  p.circle(-0.5, -0.5, 5.4, C[0]);          // rim
  p.circle(-0.5, -0.5, 4.4, C[2]);          // body
  p.circle(-1, -1, 3.2, C[3]);              // lit side, top-left
  p.circle(-1, -1, 2.1, C[4]);
  p.rect(-2, -2, 2, 2, C[5]);               // heart
  // a glint travelling round the rim
  const a = ph * TAU;
  p.px(Math.round(Math.cos(a) * 4.2 - 0.5), Math.round(Math.sin(a) * 4.2 - 0.5), C[5]);
  p.px(Math.round(Math.cos(a - 0.5) * 4.2 - 0.5), Math.round(Math.sin(a - 0.5) * 4.2 - 0.5), C[4]);
}
