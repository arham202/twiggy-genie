// The orders page: what this person has ordered, newest first. A running order can be followed or cancelled, an old one repeated.

import { $, api, h, picture, rupees, vegMark } from "./common.js";
import { STAGES, cancelOrder, follow, isRunning, orderAgain } from "./board.js";

const when = (time) => new Date(time).toLocaleString("en-IN", { day: "numeric", month: "short", hour: "numeric", minute: "2-digit", timeZone: "Asia/Kolkata" });

function orderCard(order) {
  const mine = order.items.filter((item) => !item.for_person);
  return h("article", { class: "past-order" },
    h("h2", {}, order.restaurant),
    h("p", { class: "about" }, h("b", { class: isRunning(order) ? "running" : "" }, STAGES[order.status] ?? "Cancelled"), `, ${when(order.placed_at)}`),
    h("ul", {}, order.items.map((item) => h("li", { class: "dish" }, picture(item.name),
      h("span", { class: "name" }, vegMark(item.veg_type), item.name),
      h("span", { class: "facts" }, `× ${item.quantity}`, item.for_person && ` for ${item.for_person}`),
      h("span", { class: "price" }, rupees(item.line_total))))),
    h("div", { class: "row" },
      h("strong", {}, rupees(order.total)),
      isRunning(order) && h("button", { class: "yes", onclick: () => follow(order) }, "Track it"),
      order.can_cancel && h("button", { class: "outline", onclick: () => cancelOrder(order.order_id).then(showOrders) }, "Cancel"),
      mine.length > 0 && h("button", { class: "outline", onclick: () => orderAgain(mine) }, "Order again")));
}

let painted;

export async function showOrders() {
  try {
    const orders = await api("GET", "/orders"), news = JSON.stringify(orders);
    if (news === painted && $("past-orders").children.length) return;  // so that the page and its focus stay as they are
    painted = news;
    $("orders-note").textContent = orders.length ? "" : "Nothing here yet. Your first order will wait for you on this page, ready to be ordered again.";
    $("no-orders").hidden = orders.length > 0;
    $("past-orders").replaceChildren(...orders.map(orderCard));
  } catch (error) {
    $("orders-note").textContent = error.message;
  }
}

export function startOrders() {
  document.addEventListener("order", () => $("orders").hidden || showOrders());  // the status of the order on the board has changed
}
