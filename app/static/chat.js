// The conversation with Genie: sends a message, then shows the events of the reply as they arrive.

import { $, api, chillies, count, h, human, icon, label, picture, rupees, vegMark } from "./common.js";
import * as board from "./board.js";
import { freeCoriander, mood, whistle } from "./genie.js";
import { record } from "./voice.js";

let busy = false;
let early = null;         // an answer given while Genie was still talking. It is sent as soon as he has finished
let talking = null;       // the open connection to Genie, to hang up when the user stops him
let words = null;         // the paragraph Genie is writing now
let found = null;         // the pictures of his latest search
let ending = "idle";      // his mood when the answer is complete
let waiting = null;       // the preview that can be answered now: { card, contents, total }
let ears = null;          // the recording that is running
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
  busy = $("new-chat").disabled = $("forget").disabled = $("mic").disabled = $("send").hidden = now;
  $("stop").hidden = !now;
  $("stop").disabled = true;  // for a moment, because the second click of a double click on "Send" lands here
  if (now) setTimeout(() => ($("stop").disabled = false), 600);
}

/** Stop Genie. The server decides what that means: after it nothing is ordered any more, or it says that it was too late.
 *  Only then we hang up, so the page never says "stopped" while he goes on. */
async function stop() {
  if (!busy) return;
  $("stop").disabled = true;
  early = null;  // an answer that was waiting for him to finish may have been a yes
  window.speechSynthesis?.cancel();
  try {
    const { text } = await api("POST", "/chat/stop");
    talking?.abort();
    $("log").querySelectorAll(".step.running").forEach((line) => line.remove());
    closeOldButtons();
    words = null;
    show({ type: "text", text });
    words = null;
    await board.lookAround();
  } catch (error) {
    show({ type: "error", message: `He could not be stopped: ${error.message}` });
    $("stop").disabled = false;
  }
}

export const isBusy = () => busy;

/** Show a stored chat again. If its last answer is not complete, the page was reloaded while Genie was still talking. He goes on
 *  without us, so look for the rest for a while. */
export async function restore(events) {
  paint(events);
  if (isComplete(events)) return;
  setBusy(true);
  $("thinking").hidden = false;
  $("thinking").textContent = "Cooking";
  mood("cooking");
  for (let i = 0; i < 10 && !isComplete(events); i++) {
    await new Promise((done) => setTimeout(done, 3000));
    const latest = await api("GET", "/chat").catch(() => events);
    if (latest.length !== events.length) paint(events = latest);
  }
  $("thinking").hidden = true;
  setBusy(false);
  mood("idle");
  if (isComplete(events)) return board.lookAround().catch(() => {});
  const question = events.findLast((event) => event.type === "user").text;
  add(h("li", { class: "question" }, h("p", {}, "That answer got lost on the way."),
    h("div", { class: "row" }, h("button", { class: "outline", onclick: () => send(question) }, "Send it again"))));
}

/** Genie ends with words, a question, a preview or an order. */
function isComplete(events) {
  const last = events.at(-1);
  return !last || ["text", "question"].includes(last.type) || (last.status === "done" && ["preview_order", "place_order"].includes(last.name));
}

function paint(events) {
  $("log").replaceChildren();
  words = found = null;
  steps.clear();
  for (const event of events) {
    if (event.type === "user") closeOldButtons();
    show(event);
  }
}

export async function send(text, spoken = false) {
  if (!text.trim()) return;
  ears?.abort("cancel");  // typed or tapped instead
  ears = null;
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
  talking = new AbortController();
  try {
    const response = await fetch("/api/chat", {
      signal: talking.signal, method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ message: text.trim() }),
    });
    if (response.status === 401) document.dispatchEvent(new Event("loggedout"));
    if (!response.ok) throw new Error("Genie could not read that. Please try again.");
    for await (const event of readEvents(response)) {
      show(event);
      react(event);
      await updateBoard(event);
    }
  } catch (error) {
    ending = error.name === "AbortError" ? "idle" : "sorry";
    if (ending === "sorry") show({ type: "error", message: !navigator.onLine ? "You are offline. Please try again when you are connected."
      : error instanceof TypeError ? "The connection broke. Reload the page to see his answer." : error.message });
  }
  talking = null;
  patience.forEach(clearTimeout);
  $("thinking").hidden = true;
  setBusy(false);
  mood(ending, ending === "asking" ? 0 : 6);
  if (early) {
    const answer = early;
    early = null;
    return send(answer);
  }
  if (spoken) speak(lastWords() + (waiting ? ` That is ${waiting.total} rupees. Say yes to order it.` : ""));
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

const TITLE = document.title, PLACEHOLDER = $("message").placeholder;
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
function show(event) {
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

/** What Genie has said since the user's last message. */
const lastWords = () => [...$("log").querySelectorAll(".user, .genie, .question p, .problem p")]
  .map((line) => (line.className === "user" ? null : line.textContent)).reduce((said, text) => (text === null ? "" : `${said} ${text}`), "").trim();

/** A question or preview can only be answered while it is the latest one. */
function closeOldButtons() {
  waiting = null;
  $("log").querySelectorAll("button:not(.add)").forEach((button) => (button.disabled = true));
}

/** Take the buttons off a preview that no longer shows what would be ordered. */
function retire(old, reason) {
  if (!old || old !== waiting) return;
  waiting = null;
  old.card.querySelector(".row").replaceWith(h("p", { class: "ask" }, reason));
}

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
  add_to_cart: ["plus", "Adding to the cart", (sent, got) => `Added ${amount(sent.quantity, inCart(got, sent.dish_id)?.name ?? "a dish")}`],
  update_cart_item: ["bag", "Changing the cart", (sent, got) => {
    const item = inCart(got, sent.dish_id);
    return item && sent.quantity !== 0 ? `Changed the cart to ${amount(item.quantity, item.name)}` : "Removed a dish from the cart";
  }],
  view_cart: ["bag", "Looking at the cart", () => "Looked at the cart"],
  preview_order: ["bag", "Preparing the order", () => "Prepared the order. It needs your yes"],
  place_order: ["check", "Placing the order", (sent, got) => `Placed order ${got.order_id}`],
  track_order: ["clock", "Checking the order", (sent, got) => `Checked the order: ${got.status.toLowerCase().replaceAll("_", " ")}`],
  cancel_order: ["stop", "Cancelling the order", () => "Cancelled the order"],
  get_usual: ["history", "Looking up your usual", (sent, got) => got.dishes.length ? "Looked up your usual" : "No past orders to go by"],
  add_allergy: ["alert", "Saving your allergy", (sent, got) => `Your allergies: ${got.allergens.map(label).join(", ")}`],
  set_diet: ["check", "Saving your diet", (sent, got) => `Saved as a house rule: ${board.DIETS[got.diet] ?? "you eat everything"}`],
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
  // Genie can only add a rule. If he misread someone, this is the way back.
  if (status === "done" && ["add_allergy", "set_diet"].includes(name)) add(h("li", { class: "whistles" }, "Not right? ", h("a", { href: "#profile" }, "Change it in your profile")));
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
  if (!await board.addDish(dish.dish_id)) return;
  whistle();
  mood(dish.spice_level >= 4 ? "hot" : "happy", 3);
}

/** A refusal reads "CODE: what happened". */
const refusal = (result) => result.startsWith("NOT_ALLOWED") ? "Stopped: no order without your yes" : human(result.replace(/^[A-Z_]+: /, ""));

function previewCard(preview) {
  const left = new Date(preview.expires_at) - new Date();
  const card = h("li", { class: "preview" },
    h("h2", {}, "Ready to order?"),
    h("ul", {}, preview.items.map((item) => h("li", {}, h("span", {}, amount(item.quantity, item.name)), h("span", { class: "price" }, rupees(item.line_total))))),
    h("p", { class: "sum" }, h("strong", {}, rupees(preview.total)), ` from ${preview.restaurant}, about ${preview.eta_minutes} min`),
    h("p", {}, `To ${preview.deliver_to}`),
    [...preview.ask_reasons, ...preview.warnings].map((reason) => h("p", { class: "ask" }, icon("alert"), reason)),
    h("div", { class: "row" },
      h("button", { class: "yes", onclick: () => send("Yes, place the order") }, "Yes, place the order"),
      h("button", { class: "outline", onclick: () => $("message").focus() }, "Change it")));
  retire(waiting, "There is a newer preview below.");
  const mine = waiting = { card, contents: board.contents(preview), total: preview.total };
  setTimeout(retire, Math.max(0, left), mine, "This preview has expired. Ask Genie for a new one.");
  return card;
}

/** Keep the board in step with what the tools just did. */
async function updateBoard({ type, name, status, result, arguments: sent }) {
  if (type !== "tool" || status === "running") return;
  if (status === "refused") {
    const [, allergen, diet] = result.match(/contains? (\w+)[,:]|fit an? (\w+) diet/) ?? [];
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
  if (["add_allergy", "set_diet"].includes(name)) board.showRules(await api("GET", "/me"));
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
  // Ordered or changed on the board, or by another assistant: a yes to the old preview would be a yes to something else.
  document.addEventListener("cart", ({ detail: cart }) => {
    if (waiting && waiting.contents !== board.contents(cart)) retire(waiting, "Your cart has changed since. The board shows what is in it now.");
  });
  document.addEventListener("visibilitychange", () => { if (!document.hidden) document.title = TITLE; });
  $("message").oninput = () => busy || mood("listening", 2);
  $("composer").onsubmit = (event) => {
    event.preventDefault();
    if (busy) return;
    send($("message").value);
    $("message").value = "";
  };
  $("stop").onclick = stop;
  startVoice();
}

function speak(text) {
  const lang = /[\u0900-\u097F]/.test(text) ? "hi-IN" : "en-IN";
  window.speechSynthesis?.speak(Object.assign(new SpeechSynthesisUtterance(text), { lang }));
}

const DEAF = {
  NotAllowedError: "The microphone is blocked. Allow it next to the address of this page, or type instead.",
  NotFoundError: "I found no microphone. Connect one, or type instead.",
  NotReadableError: "Another program is using the microphone. Close it and try again, or type instead.",
};

/** Voice ordering. A spoken message gets a spoken reply. */
function startVoice() {
  if (!navigator.mediaDevices || !window.MediaRecorder) return;
  $("mic").hidden = false;
  $("mic").onclick = () => (ears ? ears.abort("stop") : hear());
}

async function hear() {
  window.speechSynthesis?.cancel();  // or he would hear himself
  const mine = ears = new AbortController();
  let again = false;
  $("mic").classList.add("listening");
  $("mic").setAttribute("aria-label", "Stop listening");
  try {
    const wav = await record(mine.signal, () => { again = true; mine.abort("cancel"); });
    if (again || mine.signal.reason === "cancel") return;
    if (!wav) throw new Error("I did not hear anything. Tap the microphone, check which one is chosen, and try again.");
    $("mic").disabled = true;
    $("message").placeholder = "Writing down what you said";
    const response = await fetch("/api/voice", { method: "POST", headers: { "Content-Type": "audio/wav" }, body: wav });
    const { text, message } = await response.json().catch(() => ({}));
    if (response.status === 401) document.dispatchEvent(new Event("loggedout"));
    if (!response.ok) throw new Error(message ?? "That did not work. Please try again, or type instead.");
    if (ears === mine) send(text, true);  // unless they have typed something in the meantime
  } catch (error) {
    show({ type: "error", message: DEAF[error.name] ?? (error instanceof TypeError ? "The connection broke. Please try again." : error.message) });
  } finally {
    if (ears === mine) ears = null;
    $("mic").classList.remove("listening");
    $("mic").setAttribute("aria-label", "Speak your order");
    $("mic").disabled = busy;
    $("message").placeholder = PLACEHOLDER;
    if (again) hear();
  }
}
