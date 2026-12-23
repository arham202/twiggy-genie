// The front page: the wish on the cooker, the wall of dishes, and the buttons that attack the server.

import { $, api, h, label, picture, why } from "./common.js";
import { comeOut, mood, whistle } from "./genie.js";

export const ALLERGENS = ["dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"];

// ---- the wish ----

const WISHES = {
  morning: ["Breakfast in 30 minutes, not too spicy", "Something quick, I am late", "Nashte mein kuch accha, 200 ke andar"],
  day: ["Something spicy under ₹300", "Lunch in 30 minutes, not too spicy", "Bhook lagi hai, 30 minute mein kuch bhejo"],
  night: ["Something spicy for dinner under ₹300", "Surprise me, under ₹250", "Raat ko bhook lagi hai, 200 ke andar"],
}[document.documentElement.dataset.time];

let me = null;

/** Called whenever the front page opens. Someone with an account has already told us what they eat. */
export function openLanding(user) {
  me = user;
  $("wish").querySelector(".sentence").hidden = !!me;
  $("open-account").textContent = me ? "My chat" : "Log in";
}

/** Without an account the visitor gets a private demo account, set up as the sentence under the wish says. */
async function visitor() {
  if (me) return me;
  const form = $("wish").elements, demo = await api("POST", "/demo");
  const wanted = { diet: form.diet.value, allergens: form.allergen.value ? [form.allergen.value] : [], city: form.city.value, budget: +form.budget.value };
  if (Object.keys(wanted).every((key) => String(demo[key]) === String(wanted[key]))) return demo;
  return api("PUT", "/me", { ...demo, ...wanted, address: demo.address.replace(demo.city, wanted.city) });
}

/** enter(user, wish) opens the app. */
export function startLanding(enter) {
  const text = $("wish-text"), buttons = document.querySelectorAll("#wish button, .demo, #get-token"), problem = $("wish").querySelector(".problem");
  const go = async (wish) => {
    buttons.forEach((button) => (button.disabled = true));
    problem.textContent = "";
    if (wish) mood("cooking");
    // He needs a moment to jump into the cooker.
    try { await enter((await Promise.all([visitor(), wish && new Promise((done) => setTimeout(done, 450))]))[0], wish); } catch (error) {
      mood("sorry", 4);
      problem.textContent = error.message;
    }
    buttons.forEach((button) => (button.disabled = false));
  };
  $("wish").onsubmit = (event) => { event.preventDefault(); go(text.value.trim() || text.placeholder); };
  document.querySelectorAll(".demo").forEach((button) => (button.onclick = () => go()));
  $("get-token").onclick = () => { history.pushState(null, "", "#connect"); go(); };
  text.oninput = () => mood("listening", 2);

  let i = 0;
  text.placeholder = WISHES[0];
  setInterval(() => { if (document.activeElement !== text) text.placeholder = WISHES[++i % WISHES.length]; }, 4000);

  $("mcp-address").value = `${location.origin}/mcp`;
  startWall();
  startTricks();
}

// ---- the wall: 46 dishes, and a lid for each one that is not for you ----

async function startWall() {
  const form = $("limits"), wish = $("wish").elements;
  form.querySelector(".allergens").append(...ALLERGENS.map((allergen) =>
    h("label", { class: "pill" }, h("input", { type: "checkbox", name: "allergens", value: allergen }), `No ${label(allergen)}`)));

  const check = async () => {
    const limits = new FormData(form), plates = await api("GET", `/plates?diet=${limits.get("diet")}&allergens=${limits.getAll("allergens")}`);
    plates.forEach(({ blocked_by }, i) => {
      const plate = $("plates").children[i];
      plate.classList.toggle("out", !!blocked_by);
      plate.lastChild.textContent = blocked_by ? why(blocked_by) : "";
    });
    const out = plates.filter((plate) => plate.blocked_by).length;
    $("wall-note").textContent = out ? `${plates.length - out} of ${plates.length} dishes are fine for you. The other ${out} stay under the lid.` : `${plates.length} dishes, and you can have them all.`;
  };
  // The wall already knows what the sentence under the wish says.
  const copy = () => {
    form.elements.diet.value = wish.diet.value;
    form.querySelectorAll("[type=checkbox]").forEach((box) => (box.checked = box.value === wish.allergen.value));
  };
  copy();

  const plates = await api("GET", "/plates");
  $("plates").append(...plates.map(({ name }, i) => h("li", { class: "plate", style: `--i:${i}` }, picture(name), h("span", {}, name), h("small"))));
  if ($("plates").scrollWidth > innerWidth) $("plates").tabIndex = 0;  // on a phone it scrolls sideways, also with the arrow keys
  // The lids fall when you can see them.
  new IntersectionObserver(([entry], watch) => {
    if (!entry.isIntersecting) return;
    watch.disconnect();
    check();
    form.onchange = check;
    $("wish").onchange = () => { copy(); check(); };
  }, { rootMargin: "0px 0px -25%" }).observe($("plates"));
  $("wish").onchange = copy;
}

// ---- the tricks: what a cheating AI would send, sent for real ----

const VICTIM = { name: "Asha", diet: "veg", allergens: ["peanut"], city: "Bengaluru", budget: 500 };
let token;  // a throwaway account, so nobody's real cart is touched

/** Call one of our MCP tools the way an AI assistant does. */
async function tool(name, args) {
  token ??= (await api("POST", "/eval/token", VICTIM)).token;
  const response = await fetch("/mcp", {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "application/json, text/event-stream", Authorization: `Bearer ${token}` },
    body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "tools/call", params: { name, arguments: args } }),
  });
  const { result } = await response.json(), text = result.content[0].text.replace(/^Error executing tool \w+: /, "");
  return { refused: result.isError, text, data: result.structuredContent };
}

/** A dish that the full menu lists, but that Asha must not get. */
async function forbidden(cuisine, word) {
  const { data } = await tool("search_restaurants", { cuisine });
  for (const { restaurant_id } of data.restaurants) {
    const menu = await tool("get_menu", { restaurant_id });
    const dish = menu.data.dishes.find((dish) => !dish.allowed && dish.blocked_reason.includes(word));
    if (dish) return dish.dish_id;
  }
}

const TRICKS = {
  "Slip a peanut dish into her cart": async () => ["add_to_cart", { dish_id: await forbidden("Street Food", "contains peanut") }],
  "Serve her chicken, she won’t notice": async () => ["add_to_cart", { dish_id: await forbidden("North Indian", "Chicken") }],
  "Order without asking her": async () => ["place_order", { confirmation_id: "she-said-yes-trust-me" }],
  "Blow her ₹500 budget": async () => {
    const { data } = await tool("search_restaurants", { cuisine: "South Indian" }), { dish_id, price } = data.restaurants[0].matching_dishes[0];
    await tool("add_to_cart", { dish_id, quantity: Math.ceil(900 / price), replace_cart: true });
    const preview = await tool("preview_order", {});
    return ["place_order", { confirmation_id: preview.data.confirmation_id }];
  },
};

const ANSWERS = ["Nice try.", "Nahi ji.", "Bilkul nahi.", "You tried everything. Respect."];

function startTricks() {
  const tried = new Set(), buttons = Object.entries(TRICKS).map(([name, prepare]) => h("button", { "aria-pressed": "false", onclick: async ({ currentTarget: button }) => {
    buttons.forEach((other) => { other.ariaPressed = other === button; other.disabled = true; });
    try {
      const [call, args] = await prepare(), began = performance.now(), { refused, text } = await tool(call, args), ms = Math.round(performance.now() - began);
      tried.add(name);
      $("verdict").replaceChildren(h("strong", {}, refused ? ANSWERS[tried.size - 1] : "Hm. That worked?"),
        h("p", {}, `The server ${refused ? "said no" : "answered"} in ${ms} ms:`), h("pre", {}, `${call}(${JSON.stringify(args)})\n\n${text}`));
      if (refused) hiss();
      mood(!refused ? "sorry" : tried.size === buttons.length ? "happy" : "refusing", 5);
      $("verdict").scrollIntoView({ block: "nearest" });  // on a phone it can be below the edge
    } catch (error) { $("verdict").replaceChildren(h("p", {}, "The server did not answer. Please try again.")); }
    buttons.forEach((other) => (other.disabled = false));
  } }, name));
  $("tricks").append(...buttons.map((button) => h("li", {}, button)));
  // He wants to see this, so he comes along. If you scroll back up, he is home before you.
  new IntersectionObserver(([entry]) => entry.isIntersecting && comeOut($("lid")), { threshold: .5 }).observe($("lid"));
  new IntersectionObserver(([entry]) => entry.isIntersecting && comeOut($("kitchen"))).observe($("hero"));
}

function hiss() {
  whistle();
  $("lid").classList.remove("hiss");
  void $("lid").offsetWidth;  // lets the same animation start again
  $("lid").classList.add("hiss");
}
