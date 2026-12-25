// The page a friend opens from a shared link: join, then add dishes to the host's cart.
// The friend's own diet and allergies are checked by the server, just like the host's.

import { $, allowedFirst, api, dishRow, h, picture, rupees, stepper, vegMark } from "./common.js";
import { fillTiffin, showRules } from "./board.js";

const link = `/group/${location.pathname.split("/").at(-1)}`;
let host, token = localStorage.getItem(link), menu, me, showing;  // the token stays, so opening the link again does not make a second person

const readForm = () => {
  const data = new FormData($("join"));
  return { name: data.get("name").trim(), diet: data.get("diet"), allergens: data.getAll("allergens") };
};
const paintRules = (profile) => showRules(profile, [["host", `${host} orders and pays`]]);

/** Look how things stand, now and every few seconds, but not in a hidden tab. So a lost connection or an empty cart mends itself. */
async function look() {
  try {
    if (!document.hidden) await (token ? showMenu() : invite());
  } catch (error) {
    if (error.code?.startsWith("GROUP_")) return end();
    if (error.status === 401) { forget(); return look(); }
    // The host may be switching to another restaurant.
    $("problem").textContent = error.code === "CART_EMPTY" ? `${host ?? "The host"} has nothing in the cart right now. This page waits.` : "No connection. Trying again...";
  }
  setTimeout(look, 4000);
}

async function invite() {
  const group = await api("GET", link);
  host = group.host;
  $("problem").textContent = "";
  $("title").textContent = `${host} is ordering from ${group.restaurant ?? "Twiggy"}`;
  if (token || !$("join").hidden) return;
  $("about").textContent = "Add your own dishes to the same order. Tell us what you eat, and we only offer what is safe for you.";
  $("join").hidden = false;
  paintRules(readForm());
}

$("join").oninput = () => paintRules(readForm());
$("join").onsubmit = async (event) => {
  event.preventDefault();
  const button = $("join").querySelector("button");
  button.disabled = true;
  try {
    token = (await api("POST", `${link}/join`, readForm())).token;
    localStorage.setItem(link, token);
    await showMenu();
  } catch (error) {
    if (error.code?.startsWith("GROUP_")) end();
    $("problem").textContent = error.message;
  }
  button.disabled = false;
};

/** Start again as someone new: on a shared phone, or if the server no longer knows us. */
function forget() {
  localStorage.removeItem(link);
  token = showing = null;
  $("menu-card").hidden = $("table").hidden = true;
}

/** The menu as this friend may have it, and the shared cart. */
async function showMenu() {
  let cart;
  if (!host) await invite();  // for the name of the host
  ({ menu, me, cart } = await api("GET", `${link}/menu`, null, token));
  menu.dishes.sort(allowedFirst);
  $("problem").textContent = "";
  $("join").hidden = true;
  $("menu-card").hidden = $("table").hidden = false;
  showTable(cart);
}

const setQuantity = async (dish, quantity) => {
  $("problem").textContent = "";
  try { showTable(await api("PUT", `${link}/items/${dish.dish_id}`, { quantity }, token)); } catch (error) {
    showing = null;  // paint again, with the number that the server knows
    await showMenu().catch(() => {});
    $("problem").textContent = error.message;
  }
};

function showTable(cart) {
  const now = JSON.stringify([cart, menu.restaurant]);
  if (showing === now) return;  // nothing changed, so keep the page and its focus as they are
  showing = now;
  $("title").textContent = `${host} is ordering from ${menu.restaurant.name}`;
  $("about").replaceChildren(`Hello ${me.name}. Pick what you like. ${host} sees it right away. `,
    h("button", { class: "plain", onclick: () => { forget(); invite().catch(() => {}); } }, `Not ${me.name}?`));
  paintRules(me);
  const isMine = (item) => item.guest_id === me.id;
  $("cart-lines").replaceChildren(...cart.items.map((item) => h("li", {}, picture(item.name),
    h("span", { class: "name" }, vegMark(item.veg_type), item.name, h("small", {}, isMine(item) ? "you" : item.for_person ?? host)),
    h("span", { class: "times" }, `× ${item.quantity}`), h("span", { class: "price" }, rupees(item.line_total)))));
  fillTiffin($("tiffin"), cart.items.length, "open");
  $("cart-total").textContent = rupees(cart.total);
  $("cart-eta").textContent = `about ${cart.eta_minutes} min`;
  const mine = Object.fromEntries(cart.items.filter(isMine).map((item) => [item.dish_id, item.quantity]));
  $("dishes").replaceChildren(...menu.dishes.map((dish) => dishRow(dish, mine[dish.dish_id]
    ? stepper(dish.name, mine[dish.dish_id], (quantity) => setQuantity(dish, quantity))
    : h("button", { class: "outline add", "aria-label": `Add ${dish.name}`, onclick: () => setQuantity(dish, 1) }, "Add"))));
}

/** The order is on its way, or the host has closed the group. The server does not tell friends which. */
function end() {
  $("title").textContent = "The group order is closed";
  $("about").textContent = host ? `Ask ${host} about your food. If it was ordered, it is already on its way.` : "Ask the friend who sent you this link for a new one.";
  $("join").hidden = $("menu-card").hidden = $("table").hidden = true;
  $("problem").textContent = "";
}

look();
