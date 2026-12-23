// Small helpers shared by the app and the group page.

export const $ = (id) => document.getElementById(id);
export const rupees = (amount) => "₹" + amount.toLocaleString("en-IN");
export const count = (n, word) => `${n} ${n === 1 ? word : word.endsWith("h") ? word + "es" : word + "s"}`;
export const label = (allergen) => allergen.replace("_", " ");

/** Create an element: h("button", {class: "primary", onclick: save}, "Save").
 *  Children are added as text, never as HTML, so a dish or guest name cannot inject anything. */
export function h(tag, props = {}, ...children) {
  const element = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key.startsWith("on")) element.addEventListener(key.slice(2), value);
    else if (value != null && value !== false) element.setAttribute(key, value === true ? "" : value);
  }
  element.append(...children.flat().filter((child) => child != null && child !== false && child !== ""));
  return element;
}

export function icon(name) {
  const box = h("span", { class: "icon", "aria-hidden": "true" });
  box.innerHTML = `<svg><use href="/static/icons.svg#${name}"></use></svg>`;  // name is always one of ours
  return box;
}

/** Call our API. A refusal becomes an Error whose message can be shown to the user. */
export async function api(method, path, body, token) {
  const response = await fetch("/api" + path, {
    method,
    headers: { "Content-Type": "application/json", ...(token && { Authorization: `Bearer ${token}` }) },
    body: body && JSON.stringify(body),
  });
  const data = await response.json().catch(() => ({}));
  if (response.ok) return data;
  const text = data.message ?? (typeof data.detail === "string" ? data.detail : "Please check what you entered.");
  throw Object.assign(new Error(response.status >= 500 ? "Something went wrong. Please try again." : text), { code: data.code });
}

/** The picture of a dish. Sizes share one: "Masala Dosa (Large)" and "Masala Dosa (Combo)" look the same. */
export const picture = (name) => h("img", {
  src: `/static/img/dishes/${name.split(" (")[0].toLowerCase().replaceAll(" ", "-")}.webp`, alt: "", width: 320, height: 320, loading: "lazy" });

/** The mark on every food label in India. The shape differs too, so it never depends on colour alone. */
export const vegMark = (type) =>
  h("span", { class: `mark ${type}`, role: "img", "aria-label": { veg: "Veg", egg: "Contains egg", nonveg: "Non-veg" }[type] });

export const chillies = (level) => level > 0 && h("span", { class: "spice", role: "img", "aria-label": `Spice ${level} of 5` },
  Array.from({ length: level }, () => icon("chilli")));

/** Why a dish is kept from someone, in three words. rule is the allergen or the diet that blocks it. */
export const why = (rule) => ({ veg: "Not vegetarian", jain: "Not Jain", eggetarian: "Has meat or fish" })[rule] ?? `Has ${label(rule)}`;

/** For sorting a full menu: what this person can have comes first. */
export const allowedFirst = (a, b) => b.allowed - a.allowed;

/** One dish on a menu. action is what goes on the right, unless the dish is not allowed for this person. */
export function dishRow(dish, action) {
  const [, allergen, diet] = dish.blocked_reason?.match(/contains (\w+),|fit a (\w+) diet/) ?? [];
  const blocked = dish.allowed === false;
  return h("li", { class: blocked ? "dish blocked" : "dish" },
    picture(dish.name),
    h("span", { class: "name" }, vegMark(dish.veg_type), dish.name),
    h("span", { class: "facts" }, h("b", {}, rupees(dish.price)), `, ${dish.eta_minutes} min`, chillies(dish.spice_level)),
    blocked ? h("span", { class: "why" }, why(allergen ?? diet)) : action);
}

/** − 2 + */
export function stepper(name, quantity, onchange) {
  return h("span", { class: "stepper" },
    h("button", { type: "button", "aria-label": `One less ${name}`, onclick: () => onchange(quantity - 1) }, icon("minus")),
    h("output", {}, quantity),
    h("button", { type: "button", "aria-label": `One more ${name}`, onclick: () => onchange(quantity + 1) }, icon("plus")));
}
