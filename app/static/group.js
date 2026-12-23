// The page a friend opens from a shared link: join, then add dishes to the host's cart.
// The friend's own diet and allergies are checked by the server, just like the host's.

import { $, allowedFirst, api, dishRow, h, picture, rupees, stepper, vegMark } from "./common.js";
import { fillTiffin, showRules } from "./board.js";

const link = `/group/${location.pathname.split("/").at(-1)}`;
let host, token = sessionStorage.getItem(link), menu, me, showing, timer;

const readForm = () => {
  const data = new FormData($("join"));
  return { name: data.get("name").trim(), diet: data.get("diet"), allergens: data.getAll("allergens") };
};
const paintRules = (profile) => showRules(profile, [["host", `${host} orders and pays`]]);

async function start() {
  try {
    const group = await api("GET", link);
    host = group.host;
    $("title").textContent = `${host} is ordering from ${group.restaurant}`;
    if (token) return await open();
    $("about").textContent = "Add your own dishes to the same order. Tell us what you eat, and we only offer what is safe for you.";
    $("join").hidden = false;
    paintRules(readForm());
  } catch (error) {
    end(error.message);
  }
}

$("join").oninput = () => paintRules(readForm());
$("join").onsubmit = async (event) => {
  event.preventDefault();
  try {
    token = (await api("POST", `${link}/join`, readForm())).token;
    sessionStorage.setItem(link, token);
    await open();
  } catch (error) {
    $("problem").textContent = error.message;
  }
};

/** Show the menu and the shared cart, and look for changes every few seconds, but not in a hidden tab. */
async function open() {
  ({ menu, me } = await api("GET", `${link}/menu`, null, token));
  menu.dishes.sort(allowedFirst);
  paintRules(me);
  $("join").hidden = true;
  $("menu-card").hidden = $("table").hidden = false;
  $("about").textContent = `Hello ${me.name}. Pick what you like. ${host} sees it right away.`;
  timer = setInterval(() => document.hidden || refresh(), 4000);
  await refresh();
}

async function refresh() {
  try { showTable((await api("GET", `${link}/menu`, null, token)).cart); } catch (error) { end(error.message); }
}

const setQuantity = async (dish, quantity) => {
  $("problem").textContent = "";
  try { showTable(await api("PUT", `${link}/items/${dish.dish_id}`, { quantity }, token)); } catch (error) { $("problem").textContent = error.message; }
};

function showTable(cart) {
  if (showing === JSON.stringify(cart)) return;  // nothing changed, so keep the page and its focus as they are
  showing = JSON.stringify(cart);
  $("cart-lines").replaceChildren(...cart.items.map((item) => h("li", {}, picture(item.name),
    h("span", { class: "name" }, vegMark(item.veg_type), item.name, h("small", {}, item.for_person === me.name ? "you" : item.for_person ?? host)),
    h("span", { class: "times" }, `× ${item.quantity}`), h("span", { class: "price" }, rupees(item.line_total)))));
  fillTiffin($("tiffin"), cart.items.length, "open");
  $("cart-total").textContent = rupees(cart.total);
  $("cart-eta").textContent = `about ${cart.eta_minutes} min`;
  const mine = Object.fromEntries(cart.items.filter((item) => item.for_person === me.name).map((item) => [item.dish_id, item.quantity]));
  $("dishes").replaceChildren(...menu.dishes.map((dish) => dishRow(dish, mine[dish.dish_id]
    ? stepper(dish.name, mine[dish.dish_id], (quantity) => setQuantity(dish, quantity))
    : h("button", { class: "outline add", "aria-label": `Add ${dish.name}`, onclick: () => setQuantity(dish, 1) }, "Add"))));
}

function end(message) {
  clearInterval(timer);
  $("title").textContent = "This group order has ended";
  $("about").textContent = message;
  $("join").hidden = $("menu-card").hidden = $("table").hidden = true;
}

start();
