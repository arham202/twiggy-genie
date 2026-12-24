// The conversation with Genie: sends a message, then shows the events of the reply as they arrive.

import { $, api, chillies, count, h, icon, label, picture, rupees, vegMark } from "./common.js";
import * as board from "./board.js";
import { freeCoriander, mood, whistle } from "./genie.js";

let busy = false;
let early = null;         // an answer given while Genie was still talking. It is sent as soon as he has finished
let words = null;         // the paragraph Genie is writing now
let found = null;         // the pictures of his latest search
let ending = "idle";      // his mood when the answer is complete
const steps = new Map();  // tool call id -> its line in the chat
const spice = new Map();  // dish id -> how hot it is

// ---- sending ----

/** Delete the conversation and start again. The cart, the orders and the allergies stay. */
export async function newChat() {
  await api("DELETE", "/chat");
  $("log").replaceChildren();
  $("chat-empty").hidden = false;
}

/** While Genie talks there is no new chat: the rest of his answer would end up in it. */
function setBusy(now) {
  busy = $("new-chat").disabled = $("forget").disabled = now;
}

export async function send(text, spoken = false) {
  if (!text.trim()) return;
  closeOldButtons();
  if (busy) return void (early = text);
  setBusy(true);
  board.clearMarks();
  show({ type: "user", text: text.trim() });
  if (matchMedia("(hover: hover)").matches) $("message").focus();  // to type on. Not on a phone, where the keyboard would cover the chat
  $("thinking").hidden = false;
  $("thinking").textContent = "Cooking";
  const patience = Object.entries({ 7: "Still cooking", 15: "The free AI is slow right now. Still cooking" })
    .map(([seconds, words]) => setTimeout(() => ($("thinking").textContent = words), seconds * 1000));
  ending = "idle";
  mood("cooking");
  try {
    const response = await fetch("/api/chat", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ message: text.trim() }),
    });
    if (!response.ok) throw new Error("Genie could not read that. Please try again.");
    for await (const event of readEvents(response)) {
      show(event);
      react(event);
      await updateBoard(event);
    }
  } catch (error) {
    ending = "sorry";
    show({ type: "error", message: navigator.onLine ? error.message : "You are offline. Please try again when you are connected." });
  }
  patience.forEach(clearTimeout);
  $("thinking").hidden = true;
  setBusy(false);
  mood(ending, ending === "asking" ? 0 : 6);
  if (early) {
    const answer = early;
    early = null;
    return send(answer);
  }
  if (spoken) speechSynthesis.speak(Object.assign(new SpeechSynthesisUtterance(lastWords()), { lang: "en-IN" }));
}

/** Server-sent events from a POST request (EventSource can only do GET). */
async function* readEvents(response) {
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) return;
    buffer += value;
    const events = buffer.split("\n\n");
    buffer = events.pop();  // the last one may be incomplete
    for (const event of events) yield JSON.parse(event.slice("data: ".length));
  }
}

/** Genie's mood follows what really happens. Not a part of show(), which also rebuilds old chats after a reload. */
function react({ type, name, status, result, arguments: sent }) {
  $("thinking").hidden = type === "text";
  if (type === "text") return mood(ending);
  if (type === "error") ending = "sorry";
  if (type === "question") ending = "asking";
  if (type !== "tool" || status === "running") return;
  whistle();
  ending = status === "refused" ? "refusing" : name === "preview_order" ? "asking" : name === "place_order" ? "happy"
    : name === "add_to_cart" && spice.get(sent.dish_id) >= 4 ? "hot" : ending;
  if (status === "refused") mood("refusing");
  if (name === "preview_order" && status === "done") knock("Genie needs your yes");
  if (name === "place_order" && status === "done") freeCoriander();
}

const TITLE = document.title;
/** A hidden tab says in its title that something happened. */
const knock = (text) => { if (document.hidden) document.title = text; };

// ---- showing ----

function add(element) {
  $("log").append(element);
  if (!element.classList.contains("news")) $("chat-empty").hidden = true;  // news alone is not a conversation yet
  $("scroll").scrollTop = $("scroll").scrollHeight;
  return element;
}

/** Show one event. Also used to rebuild the chat after a reload. */
export function show(event) {
  if (event.type === "text") {
    words ??= add(h("li", { class: "genie" }));
    words.append(event.text.replaceAll("*", ""));  // some models write **bold** anyway
    $("scroll").scrollTop = $("scroll").scrollHeight;
    return;
  }
  words = null;
  if (event.type === "user") { add(h("li", { class: "user" }, event.text)); found = null; }
  if (event.type === "tool") showStep(event);
  if (event.type === "question") {
    add(h("li", { class: "question" }, h("p", {}, event.question),
      h("div", { class: "row" }, event.options.map((option) => h("button", { class: "outline", onclick: () => send(option) }, option)))));
  }
  // Indian recipes count whistles, not minutes. Here each one is a tool he used.
  if (event.type === "done" && event.tool_calls) add(h("li", { class: "whistles" }, `Done in ${count(event.tool_calls, "whistle")}, ${event.seconds} s`));
  if (event.type === "error") {
    add(h("li", { class: "problem", role: "alert" }, icon("alert"), h("p", {}, event.message, " ", h("a", { href: "#menu" }, "Open the menu"))));
  }
}

const lastWords = () => [...$("log").querySelectorAll(".genie, .question p")].at(-1)?.textContent ?? "";

/** A question or preview can only be answered while it is the latest one. */
export const closeOldButtons = () => $("log").querySelectorAll("button:not(.add)").forEach((button) => (button.disabled = true));

// ---- what Genie did ----

const amount = (n, name) => (n > 1 ? `${n} × ${name}` : name);
const inCart = (cart, id) => cart.items.find((item) => item.dish_id === id);

// Tool name -> [icon, text while it runs, text when it is done].
const STEPS = {
  search_restaurants: ["search", "Searching the menus", (sent, got) => {
    const wanted = [sent.query ?? sent.cuisine, sent.min_spice >= 3 && !/spicy/i.test(sent.query) && "spicy", sent.max_spice <= 1 && "mild", sent.veg_only && "veg",
      sent.max_price && `up to ${rupees(sent.max_price)}`, sent.max_eta_minutes && `within ${sent.max_eta_minutes} min`].filter(Boolean);
    const hidden = Object.values(got.left_out).reduce((a, b) => a + b, 0);
    return `Searched ${got.filters_from_profile.city}${wanted.length ? ` for ${wanted.join(", ")}` : ""}: `
      + `${count(got.restaurants.length, "restaurant")} found${hidden ? `, ${count(hidden, "dish")} kept out` : ""}`;
  }],
  get_menu: ["list", "Reading a menu", (sent, got) => `Read the menu of ${got.restaurant.name}`],
  add_to_cart: ["plus", "Adding to the cart", (sent, got) => `Added ${amount(sent.quantity, inCart(got, sent.dish_id).name)}`],
  update_cart_item: ["bag", "Changing the cart", (sent, got) =>
    sent.quantity ? `Changed the cart to ${amount(sent.quantity, inCart(got, sent.dish_id).name)}` : "Removed a dish from the cart"],
  view_cart: ["bag", "Looking at the cart", () => "Looked at the cart"],
  preview_order: ["bag", "Preparing the order", () => "Prepared the order. It needs your yes"],
  place_order: ["check", "Placing the order", (sent, got) => `Placed order ${got.order_id}`],
  track_order: ["clock", "Checking the order", (sent, got) => `Checked the order: ${got.status.toLowerCase().replaceAll("_", " ")}`],
  cancel_order: ["stop", "Cancelling the order", () => "Cancelled the order"],
  get_usual: ["history", "Looking up your usual", (sent, got) => got.dishes.length ? "Looked up your usual" : "No past orders to go by"],
  add_allergy: ["alert", "Saving your allergy", (sent, got) => `Your allergies: ${got.allergens.map(label).join(", ")}`],
};

/** One tool call: a plain sentence, with the exact request and answer behind it. */
function showStep({ id, name, arguments: sent, status, result, ms }) {
  const [image, doing, done] = STEPS[name] ?? ["alert", name, () => name];  // an AI can make up a tool name
  const text = status === "running" ? doing : status === "done" ? done(sent, result) : refusal(result);
  const line = h("li", { class: `step ${status}` },
    h("details", {},
      h("summary", {}, icon(status === "refused" ? "stop" : image), h("span", {}, text), h("small", {}, ms != null ? `${ms} ms` : ""), icon("chevron")),
      h("pre", {}, `${name}(${JSON.stringify(sent, null, 1)})\n\n${typeof result === "string" ? result : JSON.stringify(result, null, 1) ?? ""}`)));
  if (steps.has(id)) steps.get(id).replaceWith(line); else add(line);
  steps.set(id, line);
  if (status === "done" && name === "preview_order") add(previewCard(result));
  if (status === "done" && name === "search_restaurants") showFound(result.restaurants);
}

/** The best dishes of a search as pictures, so you can also pick one yourself. A second search replaces the first. */
function showFound(restaurants) {
  const dishes = restaurants.flatMap((place) => place.matching_dishes.map((dish, rank) => ({ ...dish, rank, place: place.name })));
  dishes.forEach((dish) => spice.set(dish.dish_id, dish.spice_level));
  found?.remove();
  found = null;
  const best = dishes.sort((a, b) => a.rank - b.rank).slice(0, 8);  // the first choice of every restaurant, then the second
  if (best.length) found = add(h("li", {}, h("ul", { class: "found", tabindex: "0", "aria-label": "Dishes that fit" }, best.map((dish) => h("li", {},
    picture(dish.name),
    h("strong", {}, vegMark(dish.veg_type), dish.name),
    chillies(dish.spice_level) || "",
    h("p", {}, h("b", {}, rupees(dish.price)), `${dish.eta_minutes} min`),
    h("button", { class: "add", "aria-label": `Add ${dish.name} from ${dish.place}`, onclick: () => pick(dish) }, "Add"))))));
}

async function pick(dish) {
  await board.addDish(dish.dish_id);
  whistle();
  mood(dish.spice_level >= 4 ? "hot" : "happy", 3);
}

/** "CODE: what happened. Ask the user..." The last part is meant for the AI, so people do not see it here. */
const refusal = (result) => result.startsWith("NOT_ALLOWED") ? "Stopped: no order without your yes"
  : result.replace(/^\w+: /, "").split(/ (?:Ask|Call|Tell) /)[0];

function previewCard(preview) {
  const expired = new Date(preview.expires_at) < new Date();
  return h("li", { class: "preview" },
    h("h2", {}, "Ready to order?"),
    h("ul", {}, preview.items.map((item) => h("li", {}, h("span", {}, amount(item.quantity, item.name)), h("span", { class: "price" }, rupees(item.line_total))))),
    h("p", { class: "sum" }, h("strong", {}, rupees(preview.total)), ` from ${preview.restaurant}, about ${preview.eta_minutes} min`),
    h("p", {}, `To ${preview.deliver_to}`),
    preview.ask_reasons.map((reason) => h("p", { class: "ask" }, icon("alert"), reason)),
    expired ? h("p", { class: "ask" }, "This preview has expired. Ask Genie for a new one.")
      : h("div", { class: "row" },
        h("button", { class: "yes", onclick: () => send("Yes, place the order") }, "Yes, place the order"),
        h("button", { class: "outline", onclick: () => $("message").focus() }, "Change it")));
}

/** Keep the board in step with what the tools just did. */
async function updateBoard({ type, name, status, result, arguments: sent }) {
  if (type !== "tool" || status === "running") return;
  if (status === "refused") {
    const [, allergen, diet] = result.match(/contains (\w+),|fit a (\w+) diet/) ?? [];
    board.markRule(allergen ?? diet, "stopped a dish");
    if (result.startsWith("ASK_USER")) board.markRule("budget", "asking you");
    if (result.startsWith("NOT_ALLOWED")) board.markRule("yes", "stopped Genie");
    return;
  }
  if (name === "search_restaurants") Object.entries(result.left_out).forEach(([rule, n]) => board.markRule(rule, `${count(n, "dish")} kept out`));
  if (["add_to_cart", "update_cart_item", "view_cart", "preview_order"].includes(name)) board.showCart(result);
  if (name === "preview_order") {
    board.markRule("yes", "your turn");
    if (sent.max_total) board.markRule("budget", `${rupees(sent.max_total)} this time`);
    if (result.ask_reasons.length) board.markRule("budget", "will ask you");
  }
  if (name === "place_order") {
    board.markRule("yes", "you said yes");
    await board.refreshCart();
    board.track(result.order_id);
  }
  if (name === "add_allergy") board.showRules(await api("GET", "/me"));
}

// Order updates arrive from the server on their own, not from Genie.
const NEWS = {
  ACCEPTED: "accepted your order", PREPARING: "is preparing your food", OUT_FOR_DELIVERY: "has sent your food. It is on the way",
  DELIVERED: "delivered your order. Enjoy", CANCELLED: "cancelled your order",
};

export function startChat() {
  document.addEventListener("order", ({ detail: order }) => {
    if (!NEWS[order.status]) return;
    add(h("li", { class: "news" }, icon("bell"), `${order.restaurant} ${NEWS[order.status]}.`));
    if (order.status === "DELIVERED") { whistle(); mood("happy", 5); }
    knock(`${order.restaurant} ${NEWS[order.status]}`);
  });
  document.addEventListener("visibilitychange", () => { if (!document.hidden) document.title = TITLE; });
  $("message").oninput = () => busy || mood("listening", 2);
  $("composer").onsubmit = (event) => {
    event.preventDefault();
    if (busy) return;
    send($("message").value);
    $("message").value = "";
  };
  startVoice();
}

/** Voice ordering, where the browser can listen. A spoken message gets a spoken reply. */
function startVoice() {
  const Recognition = window.SpeechRecognition ?? window.webkitSpeechRecognition;
  if (!Recognition) return;
  $("mic").hidden = false;
  $("mic").onclick = () => {
    const ears = Object.assign(new Recognition(), { lang: "en-IN", interimResults: true });
    ears.onstart = () => $("mic").classList.add("listening");
    ears.onend = () => $("mic").classList.remove("listening");
    ears.onerror = ({ error }) => {
      if (error !== "no-speech") show({ type: "error", message: "The microphone is not available here. You can type instead." });
    };
    ears.onresult = ({ results }) => {
      $("message").value = results[0][0].transcript;
      if (!results[0].isFinal) return;
      send($("message").value, true);
      $("message").value = "";
    };
    ears.start();
  };
}
