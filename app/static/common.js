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

/** The mark on every food label in India. The shape differs too, so it never depends on colour alone. */
export const vegMark = (type) =>
  h("span", { class: `mark ${type}`, role: "img", "aria-label": { veg: "Veg", egg: "Contains egg", nonveg: "Non-veg" }[type] });

/** One dish on a menu. action is what goes on the right, unless the dish is not allowed for this person. */
export function dishRow(dish, action) {
  const blocked = dish.allowed === false;
  const allergen = blocked && dish.blocked_reason.match(/contains (\w+),/)?.[1];
  return h("li", { class: blocked ? "dish blocked" : "dish" },
    vegMark(dish.veg_type),
    h("span", { class: "name" }, dish.name,
      dish.spice_level > 0 && h("span", { class: "spice", role: "img", "aria-label": `Spice ${dish.spice_level} of 5` },
        Array.from({ length: dish.spice_level }, () => icon("chilli")))),
    h("span", { class: "eta" }, `${dish.eta_minutes} min`),
    h("span", { class: "price" }, rupees(dish.price)),
    blocked ? h("span", { class: "why" }, icon("stop"), allergen ? `Has ${label(allergen)}` : "Not your diet") : action);
}

/** − 2 + */
export function stepper(name, quantity, onchange) {
  return h("span", { class: "stepper" },
    h("button", { type: "button", "aria-label": `One less ${name}`, onclick: () => onchange(quantity - 1) }, icon("minus")),
    h("output", {}, quantity),
    h("button", { type: "button", "aria-label": `One more ${name}`, onclick: () => onchange(quantity + 1) }, icon("plus")));
}
