// The board: the user's rules, the cart and the running order.
// Everything on it comes from the server. Genie's own words never appear here.

import { $, api, count, h, icon, label, picture, rupees, stepper, vegMark } from "./common.js";
import { freeCoriander, mood, whistle } from "./genie.js";

const DIETS = { veg: "Vegetarian only", jain: "Jain only", eggetarian: "No meat or fish" };
const STAGES = {
  PLACED: "Placed", ACCEPTED: "Accepted", PREPARING: "Being prepared",
  OUT_FOR_DELIVERY: "Out for delivery", DELIVERED: "Delivered",
};
const EMPTY = { items: [], warnings: [], total: 0 };
let cart = EMPTY, order = null, orderEvents = null, sharing = null;

// ---- rules ----

const orderRules = ({ budget }) => [
  ["budget", `Ask above ${rupees(Math.min(budget || 2000, 2000))}`],
  ["yes", "No order without your yes"],
];

/** Paint the rules that follow from a profile. Lines that are already there stay, so only a new rule is painted in. */
export function showRules(profile, others = orderRules(profile)) {
  const rules = [
    [profile.diet, DIETS[profile.diet]],
    ...profile.allergens.map((allergen) => [allergen, `No ${label(allergen)}`]),
    ...others,
  ].filter(([, text]) => text);
  const lines = $("rules");
  for (const line of [...lines.children]) if (!rules.some(([rule]) => rule === line.dataset.rule)) line.remove();
  rules.forEach(([rule, text], i) => {
    const line = findRule(rule) ?? lines.insertBefore(h("li", { "data-rule": rule }, h("span"), h("small")), lines.children[i] ?? null);
    line.firstChild.textContent = text;
  });
}

const findRule = (rule) => [...$("rules").children].find((line) => line.dataset.rule === rule);

/** Write next to a rule what it just did, such as "46 dishes kept out". */
export function markRule(rule, text) {
  const line = findRule(rule);
  if (line) line.lastChild.textContent = text;
}

export const clearMarks = () => [...$("rules").children].forEach((line) => (line.lastChild.textContent = ""));

// ---- cart ----

export function showCart(next) {
  cart = next;
  decide(null);
  $("cart-lines").replaceChildren(...cart.items.map((item) =>
    h("li", {},
      picture(item.name),
      h("span", { class: "name" }, vegMark(item.veg_type), item.name, item.for_person && h("small", {}, `for ${item.for_person}`)),
      item.for_person ? h("span", { class: "times" }, `× ${item.quantity}`)
        : stepper(item.name, item.quantity, (quantity) => tryTo(() => api("PUT", `/cart/items/${item.dish_id}`, { quantity }).then(showCart))),
      h("span", { class: "price" }, rupees(item.line_total)))));
  $("cart-restaurant").textContent = cart.restaurant ?? "";
  $("cart-warnings").replaceChildren(...cart.warnings.map((text) => h("li", {}, icon("alert"), text)));
  $("cart-total").textContent = rupees(cart.total);
  $("cart-eta").textContent = `about ${cart.eta_minutes} min`;
  $("cart-empty").hidden = cart.items.length > 0;
  $("cart-full").hidden = cart.items.length === 0;
  if (!cart.items.length) showShare(null);  // ordered or emptied: nothing left to share
  fillTiffin($("tiffin"), cart.items.length, cart.items.length ? "open" : "");
  updateBar();
}

/** The cart as a steel tiffin: one box for each dish, up to four. The lid is missing, "open" or "closed", and only an order closes it. */
export function fillTiffin(tiffin, dishes, lid) {
  const boxes = Math.max(1, Math.min(dishes, 4)), old = tiffin.querySelectorAll(".box").length;
  if (old === boxes && !!lid === !!tiffin.querySelector(".top")) return;  // no change, so nothing falls into place again
  tiffin.style.setProperty("--boxes", boxes);
  tiffin.replaceChildren(...Array.from({ length: boxes }, (_, i) => h("i", { class: i < old ? "box there" : "box", style: `--i:${i}` })));
  if (lid) tiffin.append(h("i", { class: `top ${lid}`, style: `--i:${boxes}` }));
}

export const refreshCart = async () => showCart(await api("GET", "/cart"));

export async function addDish(dish_id, replace_cart = false) {
  try {
    showCart(await api("POST", "/cart/items", { dish_id, replace_cart }));
  } catch (error) {
    if (error.code !== "DIFFERENT_RESTAURANT") return decide(error.message);
    decide(`Your cart has dishes from ${cart.restaurant}. One order can only come from one restaurant.`,
      ["Start a new cart", () => addDish(dish_id, true)], ["Keep my cart", () => decide(null)]);
  }
}

// ---- ordering by hand, without Genie ----

/** Show a question on the board with its answers as buttons, or clear it with decide(null). */
function decide(text, ...answers) {
  $("decide").hidden = !text;
  $("decide").replaceChildren(h("p", {}, text ?? ""),
    h("div", { class: "row" }, answers.map(([answer, onclick], i) => h("button", { class: i ? "outline" : "yes", onclick }, answer))));
  if (!text) return;
  openBoard(true);
  $("decide").focus();
}

async function tryTo(action) {
  try { await action(); } catch (error) { decide(error.message); }
}

const reviewOrder = () => tryTo(async () => {
  const preview = await api("POST", "/orders/preview", {});
  decide(`${rupees(preview.total)}, delivered to ${preview.deliver_to} in about ${preview.eta_minutes} minutes.`,
    ["Yes, place the order", () => placeOrder(preview)], ["Not yet", () => decide(null)]);
});

const placeOrder = (preview, acknowledged_total) => tryTo(async () => {
  try {
    const placed = await api("POST", "/orders", { confirmation_id: preview.confirmation_id, acknowledged_total });
    showCart(EMPTY);
    track(placed.order_id);
    whistle();
    mood("happy", 6);
    freeCoriander();
  } catch (error) {
    if (error.code !== "ASK_USER") throw error;
    decide(`Not ordered yet. ${preview.ask_reasons.join(" ")} What should we do?`,
      ["Place it anyway", () => placeOrder(preview, preview.total)], ["Change the cart", () => decide(null)]);
  }
});

// ---- the running order ----

/** Follow an order live. Each change is also announced to the chat as an "order" event. */
export function track(orderId) {
  orderEvents?.close();
  orderEvents = new EventSource(`/api/orders/${orderId}/events`);
  orderEvents.onmessage = ({ data }) => {
    const before = order;
    order = JSON.parse(data);
    if (["DELIVERED", "CANCELLED"].includes(order.status)) orderEvents.close();
    showOrder();
    // After a lost connection the server repeats the current status. That is not news.
    if (order.order_id === before?.order_id && order.status === before.status) return;
    document.dispatchEvent(new CustomEvent("order", { detail: order }));
  };
}

function showOrder() {
  const reached = Object.keys(STAGES).indexOf(order.status);
  $("order").hidden = false;
  $("order-title").textContent = order.status === "CANCELLED" ? "Order cancelled" : "Your order";
  if ($("packed").dataset.order !== order.order_id) fillTiffin($("packed"), order.items.length, "closed");
  $("packed").dataset.order = order.order_id;
  $("order-about").textContent = `${order.items.map((item) => `${item.quantity} × ${item.name}`).join(", ")} from ${order.restaurant}, ${rupees(order.total)}`;
  $("stages").hidden = order.status === "CANCELLED";
  $("stages").replaceChildren(...Object.values(STAGES).map((text, i) =>
    h("li", { class: i < reached || reached === 4 ? "past" : i === reached ? "now" : "", "aria-current": i === reached && "step" }, text)));
  $("cancel").hidden = !order.can_cancel;
  updateBar();
}

const cancelOrder = () => tryTo(async () => {
  await api("POST", `/orders/${order.order_id}/cancel`);
  track(order.order_id);
});

export async function resumeOrder() {
  const latest = await api("GET", "/orders/latest").catch(() => null);
  if (latest && !["DELIVERED", "CANCELLED"].includes(latest.status)) track(latest.order_id);
}

// ---- group order ----

const shareCart = () => tryTo(async () => showShare((await api("POST", "/group")).code));

/** Show the link for friends, and look for their dishes every few seconds while the group is open.
 *  Not in a hidden tab: a forgotten one would keep the free database awake day and night. */
export function showShare(code) {
  clearInterval(sharing);
  $("share").hidden = !code;
  if (!code) return;
  const link = `${location.origin}/g/${code}`;
  $("share-link").value = link;
  $("whatsapp").href = `https://wa.me/?text=${encodeURIComponent(`I am ordering from ${cart.restaurant}. Add what you want here: ${link}`)}`;
  sharing = setInterval(async () => {
    if (document.hidden) return;
    const latest = await api("GET", "/cart").catch(() => cart);
    if (JSON.stringify(latest) !== JSON.stringify(cart)) showCart(latest);
  }, 4000);
}

const stopSharing = () => tryTo(async () => { await api("DELETE", "/group"); showShare(null); });

// ---- on a phone the board is a sheet that slides up from a bar ----

function updateBar() {
  const running = order && !["DELIVERED", "CANCELLED"].includes(order.status);
  const dishes = cart.items.reduce((sum, item) => sum + item.quantity, 0);
  $("bar-text").textContent = dishes ? `${count(dishes, "dish")}, ${rupees(cart.total)}` : running ? `Your order: ${STAGES[order.status].toLowerCase()}` : "House rules and cart";
}

export function openBoard(open) {
  document.body.classList.toggle("board-open", open);
  $("bar").setAttribute("aria-expanded", open);
}

export function startBoard() {
  $("review").onclick = reviewOrder;
  $("cancel").onclick = cancelOrder;
  $("group").onclick = shareCart;
  $("stop-sharing").onclick = stopSharing;
  $("bar").onclick = () => openBoard(!document.body.classList.contains("board-open"));
}
