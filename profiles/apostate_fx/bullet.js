import { ramp, cycle } from "../../core/index.js";
import { EMBER } from "./_pal.js";

export const meta = {
  name: "Revolver bullet",
  desc: "The pastor's slug flying right, the origin at its nose: a white-hot head, an ember body and a short tail that flickers and sheds a fleck.",
  tags: ["apostate", "projectile", "bullet", "directional", "loop", "top-down"],
  size: [32, 12],
  origin: [26, 6],
  duration: 0.2,
  loop: true,
  fps: 30,
  bg: "dark",
  options: { palette: EMBER, seed: 2 },
};

export function draw(p, t, o) {
  const C = ramp(o.palette), f = Math.floor((t / meta.duration) * 6) % 6, tail = [9, 11, 10, 12, 9, 11][f];
  // tail: tapering ember streak, dark at the far end
  for (let i = 0; i < tail; i++) p.px(-4 - i, 0, i < 2 ? C[3] : i < tail * 0.6 ? C[2] : i < tail - 1 ? C[1] : C[0]);
  for (let i = 0; i < tail - 5; i++) p.px(-4 - i, f % 2 ? -1 : 1, i < 3 ? C[2] : C[1]);
  // head: 5 x 3 slug, white core, dark rim so it reads on ivory floors
  p.rect(-4, -1, 5, 3, C[3]);
  p.rect(-3, -1, 3, 3, C[4]);
  p.rect(-2, 0, 2, 1, C[5]);
  p.px(0, -1, C[2]); p.px(0, 1, C[2]);
  p.line(-4, -2, -1, -2, C[1]); p.line(-4, 2, -1, 2, C[1]);
  cycle(t, meta.duration, 3, o.seed, 0.12, (age, life, r) => {
    p.px(-8 - age * 90 - r.range(0, 4), r.pick([-2, 2, -3, 3]), age < life * 0.5 ? C[3] : C[1]);
  });
}
