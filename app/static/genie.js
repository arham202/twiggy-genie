// Genie lives in a pressure cooker. He is steam (steam.js) with a drawn face, and the whistle is his hat.
// He only reacts. The chat, the cart and the landing page tell him what happened: mood("happy"), whistle().

import { $, h } from "./common.js";
import { AREA, steam } from "./steam.js";
import { whistle as sound } from "./sound.js";

// Positions are in his own units, measured from the whistle: x, y is his head, lx, ly and rx, ry are his hands.
// open: his eyes. brow: eyebrows up. tilt: eyebrows cross (+) or worried (-).
const REST = { rise: 1, x: 0, y: .92, lx: -.33, ly: .44, rx: .33, ry: .44, open: 1, brow: 0, tilt: 0, smile: 0, blush: .25, heat: 0 };
const MOODS = {
  idle: {},
  cooking: { rise: 0, y: .6 },                                                                // back in the cooker
  hello: { lx: -.33, rx: .40, ry: .92, brow: 5, smile: 1, blush: .6 },
  listening: { x: .03, rx: .30, ry: .84, brow: 5 },                                           // a hand behind the ear
  happy: { y: .96, lx: -.42, ly: .96, rx: .42, ry: .96, open: .5, brow: 8, tilt: 6, smile: 1, blush: .8 },
  asking: { x: -.04, lx: -.40, ly: .70, rx: .33, ry: .40, open: 1.1, brow: 10, tilt: -4 },
  refusing: { y: .90, lx: .13, ly: .50, rx: -.13, ry: .47, open: .62, brow: -8, tilt: 17 },   // arms crossed
  sorry: { y: .87, lx: -.16, ly: .46, rx: .16, ry: .46, brow: 3, tilt: -15, open: .85 },
  shy: { y: .88, lx: -.115, ly: .92, rx: .115, ry: .92, open: 0, brow: 9, blush: .9 },         // hands over his eyes while you type a password
  asleep: { y: .84, lx: -.27, ly: .33, rx: .27, ry: .33, open: .1, brow: -2, tilt: -6 },
  hot: { y: .94, lx: -.40, ly: .78, rx: .40, ry: .78, open: 1.15, brow: 12, tilt: -10, heat: 1, blush: 1 },
};

const still = matchMedia("(prefers-reduced-motion: reduce)");
let draw, page, size, pot;                  // the shader, the colour of the shadows, pixels per unit, width of the cooker
let goal = REST, name = "idle", timer;
const now = { ...REST, rise: 0, ex: 0, ey: 0 }, speed = {};
let jet = 0, eyes = [0, 0], waving = false;

/** Change his mood. With a time in seconds he goes back to resting after it. */
export function mood(next, seconds) {
  clearTimeout(timer);
  name = next;
  goal = { ...REST, ...MOODS[next] };
  waving = next === "hello";
  $("kitchen")?.classList.toggle("cooking", next === "cooking");
  if (seconds) timer = setTimeout(() => mood("idle"), seconds * 1000);
  if (still.matches) paint(0);
}

/** Blow the whistle once. */
export function whistle() {
  sound();
  if (!still.matches) jet = 1;
}

/** Let him out of another cooker: the one in the kitchen, or the close-up where people try to trick him. */
export function comeOut(cooker) {
  if ($("whistle").parentElement === cooker) return;
  cooker.append($("whistle"));
  now.rise = 0;
  if (!still.matches) jet = .8;
  measure();
}

/** Every vegetable seller in India adds a handful of coriander for free. So does Genie, after each order. */
export function freeCoriander() {
  if (still.matches) return;
  const leaves = Array.from({ length: 22 }, () => {
    const random = (from, to) => from + Math.random() * (to - from), leaf = h("img", { class: "leaf", src: "/static/img/leaf.webp", alt: "" });
    leaf.style.cssText = `left:${random(2, 98)}vw; --size:${random(1.5, 3.25)}rem; --drift:${random(-9, 9)}rem; --turn:${random(-500, 500)}deg; animation-duration:${random(2.4, 4.2)}s; animation-delay:${random(0, .7)}s`;
    return leaf;
  });
  document.body.append(...leaves);
  setTimeout(() => leaves.forEach((leaf) => leaf.remove()), 5000);
}

// ---- drawing ----

/** Each number runs after its goal like a weight on a spring, so he overshoots a little and settles. */
function follow(key, target, seconds) {
  if (still.matches) return void (now[key] = target);
  const pull = key === "ex" || key === "ey" ? 260 : 150, brake = key === "ex" || key === "ey" ? 30 : 17;
  speed[key] = (speed[key] ?? 0) + ((target - now[key]) * pull - (speed[key] ?? 0) * brake) * seconds;
  now[key] += speed[key] * seconds;
}

function paint(ms, seconds = 0) {
  const t = still.matches ? 7 : ms / 1000;
  for (const key in goal) follow(key, goal[key], seconds);
  follow("ex", eyes[0], seconds);
  follow("ey", eyes[1], seconds);
  jet = Math.max(0, jet - seconds * 1.5);

  const rise = Math.max(0, now.rise), x = now.x + Math.sin(t * .9) * .015, y = now.y + Math.sin(t * 1.6) * .012;
  const wave = waving ? Math.sin(t * 9) * .06 : 0;
  draw?.({ time: t, rise, jet, heat: now.heat, head: [x, y], left: [now.lx, now.ly], right: [now.rx + wave, now.ry + Math.abs(wave) * .4], page });

  // The face and the hat are ordinary page elements that ride on top of the steam.
  const face = $("face").style, blink = t % 4.3 < .13 ? .1 : 1;
  face.transform = `translate(${(x + now.ex * .022) * size}px, ${-(y - .01 - now.ey * .016) * rise * size}px) scale(${rise})`;
  face.opacity = rise > .5 ? 1 : 0;
  face.setProperty("--open", Math.max(0, now.open * blink));
  face.setProperty("--brow", `${-now.brow}px`);
  face.setProperty("--tilt", `${now.tilt}deg`);
  face.setProperty("--smile", now.smile);
  face.setProperty("--blush", now.blush);
  face.setProperty("--look", `${now.ex * 5}px, ${now.ey * 5}px`);

  // Down on the lid the hat is as big as the cooker needs it, on his head as big as he likes it.
  const shake = name === "cooking" && !still.matches ? 1 : 0, out = Math.min(rise, 1), foot = (y + .215) * rise * size - (1 - out) * pot * .0177;
  $("hat").style.transform = `translate(-50%, -100%) translate(${x * rise * size + Math.sin(t * 61) * shake * 1.5}px, ${-foot - jet * size * .06 - Math.abs(Math.sin(t * 47)) * shake * 3}px)`
    + ` rotate(${(x * 60 - 4) * rise + Math.sin(t * 53) * shake * 2.5 + Math.sin(t * 40) * jet * 5}deg) scale(${1 + (.32 * size / (pot * .075) - 1) * out})`;
}

let last = 0, running = false;
function loop(ms) {
  if (!running) return;
  paint(ms, Math.min((ms - last) / 1000, .033));
  last = ms;
  requestAnimationFrame(loop);
}

/** Look towards a point on the screen. */
function look(x, y) {
  const box = $("face").getBoundingClientRect(), dx = x - box.x - box.width / 2, dy = y - box.y - box.height / 2;
  const far = Math.hypot(dx, dy) || 1, near = Math.min(1, far / 300);
  eyes = [dx / far * near, dy / far * near];
}

function measure() {
  const canvas = $("steam"), sharp = Math.min(devicePixelRatio, 1.5);
  size = canvas.clientHeight / AREA.height;
  pot = $("pot").clientWidth;
  canvas.width = canvas.clientWidth * sharp;
  canvas.height = canvas.clientHeight * sharp;
  page = getComputedStyle(canvas).getPropertyValue("--ground").match(/[\da-f]{2}/gi).map((hex) => parseInt(hex, 16) / 255);
  if (size) paint(performance.now());
}

export function startGenie() {
  const canvas = $("steam");
  draw = steam(canvas);
  if (!draw) canvas.classList.add("picture");  // no WebGL: a still picture of him
  new ResizeObserver(measure).observe(canvas);
  // He rests when nobody can see him.
  new IntersectionObserver(([entry]) => {
    const start = entry.isIntersecting && !running && !still.matches;
    running = entry.isIntersecting && !still.matches;
    if (start) requestAnimationFrame((ms) => { last = ms; loop(ms); });
  }).observe(canvas);

  addEventListener("pointermove", (event) => look(event.clientX, event.clientY), { passive: true });
  document.addEventListener("focusin", ({ target }) => {
    if (!target.matches("input")) return;
    const box = target.getBoundingClientRect();
    look(box.x + Math.min(box.width, 200), box.y + box.height / 2);
    if (target.type === "password") mood("shy");
  });
  document.addEventListener("focusout", () => name === "shy" && mood("idle"));
  // With nothing to do he nods off. The first thing you do wakes him up.
  let nap;
  const awake = () => {
    clearTimeout(nap);
    if (name === "asleep") mood("hello", 2.5);
    nap = setTimeout(() => name === "idle" && mood("asleep"), 40000);
  };
  for (const sign of ["pointermove", "pointerdown", "keydown", "scroll"]) addEventListener(sign, awake, { passive: true });
  awake();
  $("face").onclick = () => { whistle(); mood(name === "happy" ? "hello" : "happy", 2.5); };  // he is ticklish
}
