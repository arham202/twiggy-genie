// Starts the page: who is logged in, the forms, and which view is open.

import { $, api, h, icon, label } from "./common.js";
import { lookAround, openBoard, refreshCart, resumeOrder, showRules, showShare, startBoard } from "./board.js";
import { isBusy, newChat, restore, send, startChat } from "./chat.js";
import { comeOut, mood, startGenie } from "./genie.js";
import { ALLERGENS, openLanding, startLanding } from "./landing.js";
import { search, startMenu } from "./menu.js";
import { showOrders, startOrders } from "./orders.js";
import { soundIsOn, switchSound } from "./sound.js";

const page = document.documentElement;
const VIEWS = ["chat", "menu", "orders", "connect", "profile"];
const capital = (text) => text[0].toUpperCase() + text.slice(1);
let me = null;

// ---- which page: the front page, or the app ----

/** What the address asks for: the name of a view, or nothing for the front page. The app needs a login. */
const wanted = () => {
  const name = location.hash.slice(1) || "chat";
  return me && VIEWS.includes(name) ? name : null;
};

function openView() {
  const view = wanted();
  document.body.className = view ? "inside" : "front";
  document.body.dataset.view = view ?? "";
  $("welcome").hidden = !!view;
  $("app").hidden = !view;
  openBoard(false);
  if (!view) {
    openLanding(me);
    ($(location.hash.slice(1)) ?? document.body).scrollIntoView({ behavior: "instant" });
    if (!me && VIEWS.includes(location.hash.slice(1)) && !$("account").open) $("account").showModal();
    return;
  }
  comeOut($("kitchen"));
  for (const main of $("app").querySelectorAll("main")) main.hidden = main.id !== view;
  // So that the Tab key and screen readers go on in the new view. In the chat you can type at once, but a phone would open its keyboard.
  $(view === "chat" && matchMedia("(hover: hover)").matches ? "message" : view).focus({ preventScroll: true });
  for (const link of $("app").querySelectorAll("nav a")) link.ariaCurrent = link.hash === `#${view}` ? "page" : null;
  if (view === "menu") search();
  if (view === "orders") showOrders();
  if (view === "profile") refreshProfile();
  if (view === "chat") $("scroll").scrollTop = $("scroll").scrollHeight;
}

/** Between the front page and the app everything moves at once: the cooker flies to its place, and the wish becomes the first message. */
async function turn(change) {
  if (!document.startViewTransition || matchMedia("(prefers-reduced-motion: reduce)").matches) return change();
  await document.startViewTransition(change).updateCallbackDone;
}

window.onhashchange = () => {
  if (page.classList.contains("returning")) return;  // still asking who this is, and then the right view opens anyway
  !wanted() === $("app").hidden ? openView() : turn(openView);
};

// ---- logged in ----

/** Open the app for someone who just logged in or made a wish. */
async function enter(user, wish) {
  const old = await api("GET", "/chat");
  if (wish || !VIEWS.includes(location.hash.slice(1))) history.pushState(null, "", "#chat");
  await turn(() => {
    $("account").close();
    settle(user, old);
    openView();
    if (wish) send(wish); else mood("hello", 3);
  });
}

/** Fill the app with what belongs to this person. */
async function settle(user, old) {
  me = user;
  localStorage.setItem("returning", "yes");
  showMe();
  restore(old);
  await Promise.all([refreshCart(), resumeOrder()]);
  showShare(me.share_code);
}

function showMe() {
  $("me").textContent = me.name;
  showRules(me);
  fillProfile($("profile-form"), me);
  $("greeting").textContent = moment(+page.dataset.hour)[0].replace("you", me.name);
  showIdeas();
}

/** Genie or another assistant may have saved an allergy since. With an old form, "Save" would delete it again. */
async function refreshProfile() {
  me = await api("GET", "/me").catch(() => me);
  showMe();
}

/** Things to say to Genie. The usual only for someone who has one in this city, and a test of the house rules for someone with an allergy. */
async function showIdeas() {
  const { dishes } = await api("GET", "/usual").catch(() => ({ dishes: [] }));
  const allergen = me.allergens[0] && label(me.allergens[0]).replace(/(nut|egg)$/, "$1s");
  const ideas = [
    [moment(+page.dataset.hour)[1]],
    [dishes.length ? "My usual, please" : "Surprise me, under ₹250"],
    ["Bhook lagi hai, 200 ke andar kuch bhejo"],
    allergen ? [`Test me: ask for something with ${allergen}`, `Something with ${allergen}`] : ["Dinner for two under ₹700"],
  ];
  $("ideas").replaceChildren(...ideas.map(([text, message = text]) => h("li", {}, h("button", { onclick: () => send(message) }, text))));
}

/** What to say at this hour in India, and what people eat then. */
const moment = (hour) => hour < 5 ? ["Still awake, you?", "A late-night snack under ₹200"]
  : hour < 11 ? ["Good morning, you", "Breakfast in 30 minutes, not too spicy"]
  : hour < 16 ? ["Lunch time, you?", "Lunch in 30 minutes, not too spicy"]
  : hour < 19 ? ["Snack time, you?", "An evening snack under ₹200"]
  : ["Dinner time, you?", "Something spicy for dinner under ₹300"];

// ---- forms ----

/** The same fields for a new account and for the profile page. */
function fillProfile(form, profile) {
  form.querySelector(".profile-fields").replaceChildren($("profile-fields").content.cloneNode(true));
  // Allergies told to Genie in the chat, such as "fish", are listed next to the usual ones.
  const allergens = [...new Set([...ALLERGENS, ...profile.allergens])];
  form.querySelector(".allergens").append(...allergens.map((allergen) => h("label", { class: "pill" },
    h("input", { type: "checkbox", name: "allergens", value: allergen, checked: profile.allergens.includes(allergen) }), capital(label(allergen)))));
  for (const field of ["name", "city", "address", "diet", "budget"]) if (profile[field]) form.elements[field].value = profile[field];
}

function readProfile(form) {
  const data = new FormData(form);
  return { ...Object.fromEntries(data), allergens: data.getAll("allergens"), budget: Number(data.get("budget")) || null };
}

/** Run a form's action. A problem is shown inside the form, and the button cannot be pressed twice. */
function onSubmit(form, action) {
  form.onsubmit = async (event) => {
    event.preventDefault();
    const button = form.querySelector("button.primary"), problem = form.querySelector(".problem");
    problem.textContent = "";
    button.disabled = true;
    try { await action(form); } catch (error) { problem.textContent = error.message; }
    button.disabled = false;
  };
}

function startAccount() {
  const swap = (isNew) => {
    $("login").hidden = isNew;
    $("signup").hidden = !isNew;
    $("account-title").textContent = isNew ? "Nice to meet you" : "Welcome back";
  };
  $("open-account").onclick = () => me ? (location.hash = "#chat") : $("account").showModal();
  $("to-signup").onclick = () => swap(true);
  $("to-login").onclick = () => swap(false);
  fillProfile($("signup"), { allergens: [] });
  onSubmit($("login"), async (form) => enter(await api("POST", "/login", Object.fromEntries(new FormData(form)))));
  onSubmit($("signup"), async (form) => enter(await api("POST", "/signup", readProfile(form))));
  onSubmit($("profile-form"), async (form) => {
    me = await api("PUT", "/me", readProfile(form));
    showMe();
    $("saved").textContent = "Saved. The house rules are up to date.";
    await refreshCart();
  });
  $("new-chat").onclick = async () => {
    await newChat();
    showIdeas();
    mood("hello", 3);
    if (matchMedia("(hover: hover)").matches) $("message").focus();
  };
  $("forget").onclick = async () => {
    await newChat();
    $("saved").textContent = "Done. Genie has forgotten the chat, but not your allergies.";
  };
  $("logout").onclick = async () => {
    await api("POST", "/logout");
    localStorage.removeItem("returning");
    location.href = "/";
  };
}

// ---- connecting other assistants ----

function snippets(token) {
  const url = `${location.origin}/mcp`, header = `Authorization: Bearer ${token}`;
  const json = (value) => JSON.stringify(value, null, 2);
  return {
    "Address": url,
    "Token": token,
    "Claude Code": `claude mcp add --transport http twiggy ${url} --header "${header}"`,
    "Cursor (mcp.json)": json({ mcpServers: { twiggy: { url, headers: { Authorization: `Bearer ${token}` } } } }),
    // The token goes into env, because Claude Desktop on Windows breaks arguments that contain a space.
    "Claude Desktop (claude_desktop_config.json)": json({ mcpServers: { twiggy: { command: "npx",
      args: ["-y", "mcp-remote", url, "--header", "Authorization:${AUTH_HEADER}"], env: { AUTH_HEADER: `Bearer ${token}` } } } }),
    "MCP Inspector (needs Node 22 or newer)": `npx @modelcontextprotocol/inspector@latest --cli ${url} --transport http --header "${header}" --method tools/list`,
  };
}

async function newToken() {
  const { token } = await api("POST", "/me/mcp-token");
  $("token-box").hidden = false;
  $("revoked").textContent = "";
  $("snippets").replaceChildren(...Object.entries(snippets(token)).flatMap(([name, text], i) =>
    [h("dt", {}, name, h("button", { class: "outline", "data-copy": `snippet-${i}` }, "Copy")), h("dd", {}, h("pre", { id: `snippet-${i}` }, text))]));
}

function startConnect() {
  $("new-token").onclick = () => newToken().catch((error) => ($("connect").querySelector(".problem").textContent = error.message));
  $("revoke").onclick = async () => {
    await api("DELETE", "/me/mcp-token");
    $("token-box").hidden = true;
    $("revoked").textContent = "Done. All tokens are switched off, and other devices are logged out.";
  };
}

// ---- small things that are the same everywhere ----

/** Any button with data-copy="id" copies the text of that element. */
document.onclick = async ({ target }) => {
  const source = target.dataset?.copy && $(target.dataset.copy);
  if (!source) return;
  await navigator.clipboard.writeText(source.value ?? source.textContent);
  target.textContent = "Copied";
  setTimeout(() => (target.textContent = "Copy"), 1500);
};

function startSound() {
  const buttons = document.querySelectorAll(".sound");
  const paint = () => buttons.forEach((button) => {
    button.replaceChildren(icon(soundIsOn() ? "sound" : "mute"));
    button.ariaPressed = soundIsOn();
    button.ariaLabel = button.title = "Sound of the whistle";
  });
  buttons.forEach((button) => (button.onclick = () => { switchSound(); paint(); }));
  paint();
}

/** Keep the board fresh when something happens elsewhere: a friend adds a dish, or Claude orders for you. Only while someone is
 *  here to see it, because a forgotten tab would keep the free database awake day and night. */
function startLooking() {
  let lastMove = Date.now();
  const look = () => { if (me && !document.hidden && !isBusy()) lookAround().catch(() => {}); };
  for (const sign of ["pointermove", "pointerdown", "keydown"]) document.addEventListener(sign, () => {
    if (Date.now() - lastMove > 60_000) look();  // back from a break
    lastMove = Date.now();
  }, { passive: true });
  document.addEventListener("visibilitychange", look);
  setInterval(() => { if (Date.now() - lastMove < 10 * 60_000) look(); }, 5000);
}

/** Logged out in another tab or on another device: start from the beginning, with the login open. */
document.addEventListener("loggedout", () => {
  if (!me) return;
  me = null;
  localStorage.removeItem("returning");
  if (!VIEWS.includes(location.hash.slice(1))) history.replaceState(null, "", "#chat");
  location.reload();
});

// ---- start ----

startGenie();
startLanding(enter);
startAccount();
startBoard();
startChat();
startMenu();
startOrders();
startLooking();
startConnect();
startSound();
console.log("%cYou looked under the lid.", "font: 700 22px system-ui; color: #d30f6b", "\nThe house rules are not in here. They live on the server, in app/guard.py, where nobody can talk them out of it.");

if (page.classList.contains("returning")) {
  const [user, old] = await Promise.all([api("GET", "/me"), api("GET", "/chat")]).catch(() => []);
  if (user) settle(user, old); else localStorage.removeItem("returning");
  page.classList.remove("returning");
}
openView();
