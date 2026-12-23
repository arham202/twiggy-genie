// The menu page: everything Genie can find, you can find and order by hand too.

import { $, allowedFirst, api, dishRow, h, icon } from "./common.js";
import { addDish } from "./board.js";

const addButton = (dish) =>
  h("button", { class: "outline add", "aria-label": `Add ${dish.name}`, onclick: () => addDish(dish.dish_id) }, "Add");

function restaurantCard(restaurant, dishes) {
  const list = h("ul", {}, dishes.map((dish) => dishRow(dish, addButton(dish))));
  const more = h("button", { class: "plain", onclick: async () => {
    // The full menu also lists what this person may not have, and why.
    const { dishes } = await api("GET", `/restaurants/${restaurant.restaurant_id}/menu`);
    list.replaceChildren(...dishes.sort(allowedFirst).map((dish) => dishRow(dish, addButton(dish))));
    more.remove();
  } }, "See the full menu");
  return h("article", {},
    h("h2", {}, restaurant.name),
    h("p", { class: "about" }, `${restaurant.cuisine}, `, icon("star"), `${restaurant.rating.toFixed(1)}, ${restaurant.distance_km} km away`),
    list, more);
}

export async function search() {
  const filters = [...new FormData($("search"))].filter(([, value]) => value);
  if (!$("results").children.length) $("search-note").textContent = "Reading the menus...";
  try {
    const found = await api("GET", `/restaurants?${new URLSearchParams(filters)}`);
    const hidden = Object.values(found.left_out).reduce((a, b) => a + b, 0);
    $("search-note").textContent = (found.restaurants.length ? found.exact_match ? "" : "No exact match. These are the closest. " : "Nothing fits. Try the name of a dish, or fewer filters. ")
      + (hidden ? `${hidden} dishes are hidden because of your house rules.` : "");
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
