// The menu page: everything Genie can find, you can find and order by hand too.

import { $, allowedFirst, api, count, dishRow, h, icon } from "./common.js";
import { addDish } from "./board.js";

const addButton = (dish) =>
  h("button", { class: "outline add", "aria-label": `Add ${dish.name}`, onclick: () => addDish(dish.dish_id) }, "Add");

function restaurantCard(restaurant, dishes) {
  const list = h("ul", {}, dishes.map((dish) => dishRow(dish, addButton(dish))));
  const more = h("button", { class: "plain", onclick: async () => {
    // The full menu also lists what this person may not have, and why.
    try {
      const { dishes } = await api("GET", `/restaurants/${restaurant.restaurant_id}/menu`);
      list.replaceChildren(...dishes.sort(allowedFirst).map((dish) => dishRow(dish, addButton(dish))));
      more.remove();
    } catch { more.textContent = "The menu did not load. Try again"; }
  } }, "See the full menu");
  return h("article", {},
    h("h2", {}, restaurant.name),
    h("p", { class: "about" }, `${restaurant.cuisine}, `, icon("star"), `${restaurant.rating.toFixed(1)}, ${restaurant.distance_km} km away`),
    list, more);
}

let searches = 0;

export async function search() {
  const mine = ++searches;
  const filters = [...new FormData($("search"))].filter(([, value]) => value);
  if (!$("results").children.length) $("search-note").textContent = "Reading the menus...";
  try {
    const found = await api("GET", `/restaurants?${new URLSearchParams(filters)}`);
    if (mine !== searches) return;  // an answer to words that have changed since
    const hidden = Object.values(found.left_out).reduce((a, b) => a + b, 0);
    $("search-note").textContent = (found.restaurants.length ? found.exact_match ? "" : "No exact match. These are the closest. "
      : found.note.includes("it is closed now") ? "It is closed now. " : "Nothing fits. Try the name of a dish, or fewer filters. ")
      + (hidden ? `Kept out by your house rules: ${count(hidden, "dish")}.` : "");
    $("results").replaceChildren(...found.restaurants.map((restaurant) => restaurantCard(restaurant, restaurant.matching_dishes)));
  } catch (error) {
    $("search-note").textContent = error.message;
  }
}

export function startMenu() {
  let typing;
  $("search").oninput = () => { clearTimeout(typing); typing = setTimeout(search, 250); };
  $("search").onsubmit = (event) => event.preventDefault();
}
