// Runs before anything is painted, so that nothing jumps. The page follows the clock in India: teal, pink, or indigo at night.
const page = document.documentElement;
page.dataset.hour = new Date().toLocaleString("en-GB", { hour: "2-digit", hourCycle: "h23", timeZone: "Asia/Kolkata" });
page.dataset.time = page.dataset.hour >= 5 && page.dataset.hour < 11 ? "morning" : page.dataset.hour >= 11 && page.dataset.hour < 18 ? "day" : "night";
document.querySelector("[name=theme-color]").content = { morning: "#00807d", day: "#d30f6b", night: "#3a22b0" }[page.dataset.time];
// Someone who was logged in goes straight to the app. Until the server has confirmed it, the front page stays hidden for them.
if (localStorage.getItem("returning")) page.classList.add("returning");
