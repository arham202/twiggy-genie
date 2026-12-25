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
    const hidden = Object.values(found.left_out).reduce((a, b) => a + b, 0), { city } = found.filters_from_profile;
    const words = found.read_as || $("search").query.value.trim(), wanted = words ? `“${words}”` : "what you picked";
    const nothing = found.note.includes("it is closed now") ? `Every place in ${city} with ${wanted} is closed now. `
      : hidden ? `${city} has ${wanted}, but nothing that you can eat. `
      : `No open place in ${city} has ${wanted}. ${found.sold_in.length ? `You can get it in ${found.sold_in.join(", ")}. ` : ""}`;
    $("search-note").replaceChildren(
      found.read_as && found.restaurants.length ? `Showing results for ${wanted}. ` : "",
      found.restaurants.length ? found.exact_match ? "" : "No exact match. These are the closest. " : nothing,
      hidden ? `Kept out by your house rules: ${count(hidden, "dish")}. ` : "",
      found.restaurants.length ? "" : h("button", { type: "button", class: "plain", onclick: () => { $("search").reset(); search(); } }, "Show everything that is open"));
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
