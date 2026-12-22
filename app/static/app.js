// Starts the page: who is logged in, the forms, and which view is open.

import { $, api, h, label } from "./common.js";
import { openBoard, refreshCart, resumeOrder, showRules, showShare, startBoard } from "./board.js";
import { closeOldButtons, send, show, startChat } from "./chat.js";
import { search, startMenu } from "./menu.js";

const ALLERGENS = ["dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"];
const capital = (text) => text[0].toUpperCase() + text.slice(1);

// ---- profile form, used for sign-up and for the profile page ----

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

// ---- signed out ----

function welcome() {
  document.body.className = "signed-out";
  $("app").hidden = true;
  $("welcome").hidden = false;
  const example = { diet: "veg", allergens: ["peanut"], budget: 300 };  // what the sentence on the page says
  showRules(example);
  fillProfile($("signup"), { allergens: [] });
  // While someone fills in the form, the board shows the rules they will get.
  $("signup").oninput = () => showRules(readProfile($("signup")));
  $("signup-box").ontoggle = () => showRules($("signup-box").open ? readProfile($("signup")) : example);
}

// ---- signed in ----

async function enter(me) {
  document.body.className = "signed-in";
  $("welcome").hidden = true;
  $("app").hidden = false;
  showMe(me);
  for (const event of await api("GET", "/chat")) {
    if (event.type === "user") closeOldButtons();
    show(event);
  }
  openView();
  await Promise.all([refreshCart(), resumeOrder()]);
  showShare(me.share_code);
}

function showMe(me) {
  $("me").textContent = me.name;
  showRules(me);
  fillProfile($("profile-form"), me);
  $("greeting").textContent = `What would you like to eat, ${me.name}?`;
  $("ideas").replaceChildren(...ideas(me).map((idea) => h("li", {}, h("button", { onclick: () => send(idea) }, idea))));
}

/** A few things to try, to suit the time of day and the person. */
function ideas(me) {
  const hour = new Date().getHours();
  const now = hour < 5 || hour > 21 ? "A late-night snack under ₹150" : hour < 11 ? "A light breakfast under ₹200"
    : hour < 16 ? "Lunch in 30 minutes, not too spicy" : hour < 19 ? "An evening snack under ₹150" : "Something spicy for dinner under ₹300";
  const treat = me.allergens.includes("peanut") ? "Something with peanuts" : "A dessert under ₹200";
  return [now, "My usual, please", "Kuch halka sa khana hai, 300 ke andar", treat];
}

function openView() {
  const view = ["menu", "connect", "profile"].find((name) => location.hash === `#${name}`) ?? "chat";
  for (const main of $("app").querySelectorAll("main")) main.hidden = main.id !== view;
  for (const link of $("app").querySelectorAll("nav a")) link.ariaCurrent = link.hash === `#${view}` ? "page" : null;
  openBoard(false);
  if (view === "menu") search();
  if (view === "chat") $("scroll").scrollTop = $("scroll").scrollHeight;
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

// ---- start ----

startBoard();
startChat();
startMenu();
window.onhashchange = openView;

$("demo").onclick = async () => {
  $("demo").disabled = true;
  try { await enter(await api("POST", "/demo")); } catch (error) { $("demo-problem").textContent = error.message; }
  $("demo").disabled = false;
};
onSubmit($("login"), async (form) => enter(await api("POST", "/login", Object.fromEntries(new FormData(form)))));
onSubmit($("signup"), async (form) => enter(await api("POST", "/signup", readProfile(form))));
onSubmit($("profile-form"), async (form) => {
  showMe(await api("PUT", "/me", readProfile(form)));
  $("saved").textContent = "Saved. The board is up to date.";
  await refreshCart();
});
$("logout").onclick = async () => { await api("POST", "/logout"); location.href = "/"; };
$("new-token").onclick = () => newToken().catch((error) => ($("connect").querySelector(".problem").textContent = error.message));

$("revoke").onclick = async () => {
  await api("DELETE", "/me/mcp-token");
  $("token-box").hidden = true;
  $("revoked").textContent = "Done. All tokens are switched off, and other devices are logged out.";
};

// Any button with data-copy="id" copies the text of that element.
document.onclick = async ({ target }) => {
  const source = target.dataset?.copy && $(target.dataset.copy);
  if (!source) return;
  await navigator.clipboard.writeText(source.value ?? source.textContent);
  target.textContent = "Copied";
  setTimeout(() => (target.textContent = "Copy"), 1500);
};

const me = await api("GET", "/me").catch(() => null);
if (me) await enter(me); else welcome();
