// The board: the user's rules, the cart and the running order.
// Everything on it comes from the server. Genie's own words never appear here.

import { $, api, count, h, icon, label, picture, rupees, stepper, vegMark } from "./common.js";
import { freeCoriander, mood, whistle } from "./genie.js";

export const DIETS = { veg: "Vegetarian only", jain: "Jain only", eggetarian: "No meat or fish" };
export const STAGES = {
  PLACED: "Placed", ACCEPTED: "Accepted", PREPARING: "Being prepared",
  OUT_FOR_DELIVERY: "Out for delivery", DELIVERED: "Delivered",
};
const EMPTY = { items: [], warnings: [], total: 0 };
const told = new Map();  // order id -> the last status that was announced
let cart = EMPTY, order = null, orderEvents = null, paints = 0;

export const isRunning = (order) => order && !["DELIVERED", "CANCELLED"].includes(order.status);
/** What a cart or a preview is about, to see if two of them are the same. */
export const contents = ({ items }) => JSON.stringify(items.map((item) => [item.dish_id, item.guest_id, item.quantity, item.price]));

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
  paints++;
  decide(null);
  $("cart-lines").replaceChildren(...cart.items.map((item) =>
    h("li", {},
      picture(item.name),
      h("span", { class: "name" }, vegMark(item.veg_type), item.name, item.for_person && h("small", {}, `for ${item.for_person}`)),
      stepper(item.for_person ? `${item.name} for ${item.for_person}` : item.name, item.quantity, (quantity) => setQuantity(item, quantity)),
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
  document.dispatchEvent(new CustomEvent("cart", { detail: cart }));
}

/** guest_id: the host of a group order may also change what a friend has added. */
async function setQuantity({ dish_id, guest_id }, quantity) {
  try { showCart(await api("PUT", `/cart/items/${dish_id}`, { quantity, guest_id })); } catch (error) {
    await refreshCart().catch(() => {});  // back to the number that the server knows
    if (error.code !== "NOT_IN_CART") decide(error.message);
  }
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

/** True if the dish is in the cart now. */
export async function addDish(dish_id, replace_cart = false) {
  try {
    showCart(await api("POST", "/cart/items", { dish_id, replace_cart }));
    return true;
  } catch (error) {
    if (error.code !== "DIFFERENT_RESTAURANT") return decide(error.message);
    askToReplace(() => addDish(dish_id, true));
  }
}

const askToReplace = (replace) => decide(`Your cart has dishes from ${cart.restaurant}. One order can only come from one restaurant.`,
  ["Start a new cart", replace], ["Keep my cart", () => decide(null)]);

/** Fill the cart with an old order. Friends who ate along then are not here now, so only with your own dishes. */
export function orderAgain(dishes) {
  const fill = () => tryTo(async () => {
    let next = null;
    const missing = [];
    for (const { dish_id, name, quantity } of dishes) {
      // The first dish that still works empties the old cart. A dish can be closed today, or against a new allergy.
      try { next = await api("POST", "/cart/items", { dish_id, quantity, replace_cart: !next }); } catch (error) {
        if (!error.code) throw error;
        missing.push(dishes.length > 1 ? `${name} is left out: ${error.message}` : error.message);
      }
    }
    if (!next) return decide(missing.join(" "));
    showCart(next);
    await review(missing.join(" "));
  });
  if (cart.items.length) askToReplace(fill); else fill();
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

export async function tryTo(action) {
  try { await action(); } catch (error) { decide(error.message); }
}

/** Show what would be ordered and wait for the yes. first: something to say before it. */
async function review(first = "") {
  const preview = await api("POST", "/orders/preview", {});
  if (contents(preview) !== contents(cart)) showCart(preview);  // changed somewhere else
  decide(`${first} ${rupees(preview.total)}, delivered to ${preview.deliver_to} in about ${preview.eta_minutes} minutes.`.trim(),
    ["Yes, place the order", () => placeOrder(preview)], ["Not yet", () => decide(null)]);
}

const placeOrder = (preview, acknowledged_total) => tryTo(async () => {
  try {
    const placed = await api("POST", "/orders", { confirmation_id: preview.confirmation_id, acknowledged_total });
    showCart(EMPTY);
    follow(placed);
    whistle();
    mood("happy", 6);
    freeCoriander();
  } catch (error) {
    if (error.code === "CART_CHANGED") return review("The cart has changed in the meantime. Now it is");
    if (error.code?.startsWith("CONFIRMATION_")) return review("That took a while, so please look once more.");
    if (error.code !== "ASK_USER") throw error;
    decide(`Not ordered yet. ${preview.ask_reasons.join(" ")} What should we do?`,
      ["Place it anyway", () => placeOrder(preview, preview.total)], ["Change the cart", () => decide(null)]);
  }
});

// ---- the running order ----

/** Put this order on the board, and follow it. */
export function follow(next) {
  order = next;
  showOrder();
  track(next.order_id);
  openBoard(true, "order");
}

/** Follow an order live. Each change is also announced to the chat as an "order" event. */
export function track(orderId) {
  orderEvents?.close();
  orderEvents = new EventSource(`/api/orders/${orderId}/events`);
  orderEvents.onmessage = ({ data }) => {
    order = JSON.parse(data);
    if (!isRunning(order)) orderEvents.close();
    showOrder();
    // After a lost connection the server repeats the current status. That is not news.
    if (told.get(order.order_id) === order.status) return;
    told.set(order.order_id, order.status);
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
  $("order").querySelector(".hint").hidden = !isRunning(order);
  $("stages").replaceChildren(...Object.values(STAGES).map((text, i) =>
    h("li", { class: i < reached || reached === 4 ? "past" : i === reached ? "now" : "", "aria-current": i === reached && "step" }, text)));
  $("cancel").hidden = !order.can_cancel;
  updateBar();
}

export const cancelOrder = (id) => tryTo(async () => {
  await api("POST", `/orders/${id}/cancel`);
  track(id);
});

export async function resumeOrder() {
  const newest = (await api("GET", "/orders").catch(() => [])).find(isRunning);
  if (newest && !told.has(newest.order_id)) track(newest.order_id);
}

/** Did something change elsewhere? A friend adds a dish, or you order from Claude while this page is open. */
export async function lookAround() {
  const before = paints, latest = await api("GET", "/cart");
  // Not if the cart was painted while we waited: then this answer is older than what is shown.
  if (paints === before && JSON.stringify([contents(latest), latest.warnings]) !== JSON.stringify([contents(cart), cart.warnings])) showCart(latest);
  await resumeOrder();
}

// ---- group order ----

const shareCart = () => tryTo(async () => showShare((await api("POST", "/group")).code));

/** Show the link for friends. */
export function showShare(code) {
  $("share").hidden = !code;
  if (!code) return;
  const link = `${location.origin}/g/${code}`;
  $("share-link").value = link;
  $("whatsapp").href = `https://wa.me/?text=${encodeURIComponent(`I am ordering from ${cart.restaurant}. Add what you want here: ${link}`)}`;
}

const stopSharing = () => tryTo(async () => { await api("DELETE", "/group"); showShare(null); });

// ---- on a phone the board is a sheet that slides up from a bar ----

function updateBar() {
  const dishes = cart.items.reduce((sum, item) => sum + item.quantity, 0);
  $("bar-text").textContent = dishes ? `${count(dishes, "dish")}, ${rupees(cart.total)}` : isRunning(order) ? `Your order: ${STAGES[order.status].toLowerCase()}` : "House rules and cart";
}

/** section: what to look at first. Without one, the board stays where it was. */
export function openBoard(open, section) {
  document.body.classList.toggle("board-open", open);
  $("bar").setAttribute("aria-expanded", open);
  if (section) $("board-body").scrollTop = $(section).offsetTop - $("board-body").offsetTop;
}

export function startBoard() {
  $("review").onclick = () => tryTo(() => review());
  $("cancel").onclick = () => cancelOrder(order.order_id);
  $("group").onclick = shareCart;
  $("stop-sharing").onclick = stopSharing;
  // The bar talks about the cart or the order, so that is what it opens, and not the rules above it.
  $("bar").onclick = () => openBoard(!document.body.classList.contains("board-open"), cart.items.length ? "cart" : isRunning(order) ? "order" : "board-body");
}
