// Twiggy's web page, in plain JavaScript (no libraries).
// It talks to our own server:
//   /api/...                  accounts, profile and the cart
//   /api/chat                 Genie's answer, as a stream of events (tool_start, tool_result, text, dishes, cart, done)
//   /api/orders/{id}/events   an order's live status, as a stream of events
// Safety: every name and message goes on the page with textContent, never innerHTML, so text from the
// server (a restaurant name, a reply) is always shown as plain text and can never run as code.

"use strict";

const DEMO_PROFILE = { diet: "veg", allergens: ["peanut"], city: "Bengaluru", budget: 500 };
const STAGES = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"];
const STAGE_NAMES = {
  PLACED: "Placed", ACCEPTED: "Accepted", PREPARING: "Preparing",
  OUT_FOR_DELIVERY: "Out for delivery", DELIVERED: "Delivered",
};
const DIET_NAMES = { veg: "Veg", jain: "Jain", eggetarian: "Eggetarian", nonveg: "Non-veg" };

let token = localStorage.getItem("twiggy_token");   // the login token, kept between visits
let profile = null;            // the logged-in user's profile
let busy = false;              // true while Genie is answering
let speakReplies = false;      // the speaker button is on
let yesButtons = [];           // "Yes, place order" buttons that still apply
const dishNames = {};          // dish id -> name, for readable tool lines

const $ = (id) => document.getElementById(id);


// ---------- Small helpers ----------

function el(tag, className, text) {
  // A new element. Text always goes in with textContent.
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

function rupees(amount) {
  return "Rs " + Number(amount || 0).toLocaleString("en-IN");
}

class ApiError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

function errorText(data) {
  // FastAPI sends {"detail": "reason"}, or a list of problems when a form field has the wrong type.
  if (typeof data.detail === "string") return data.detail;
  if (Array.isArray(data.detail)) {
    return "Please check the form: " + data.detail.map((problem) => problem.msg).join("; ");
  }
  return "Something went wrong. Please try again.";
}

function authHeaders(extra) {
  const headers = Object.assign({}, extra);
  if (token) headers.Authorization = "Bearer " + token;
  return headers;
}

async function api(method, path, body) {
  // One request to our server. Returns the JSON reply, or throws an ApiError with a readable message.
  const options = { method, headers: authHeaders() };
  if (body !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  let response;
  try {
    response = await fetch(path, options);
  } catch {
    throw new ApiError(0, "Couldn't reach Twiggy. Check your internet and try again.");
  }
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new ApiError(response.status, errorText(data));
  return data;
}

async function readEvents(response, onEvent) {
  // Reads a stream of server-sent events. Each event is an "event:" line, a "data:" line and an empty line.
  // (fetch, not EventSource, because EventSource can't send our Bearer token.)
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) return;
    buffer = (buffer + decoder.decode(value, { stream: true })).replace(/\r\n/g, "\n");
    let end;
    while ((end = buffer.indexOf("\n\n")) >= 0) {
      const block = buffer.slice(0, end);
      buffer = buffer.slice(end + 2);
      let kind = "message";
      let data = "";
      for (const line of block.split("\n")) {
        if (line.startsWith("event:")) kind = line.slice(6).trim();
        else if (line.startsWith("data:")) data += line.slice(5).trim();
      }
      if (data) onEvent(kind, JSON.parse(data));
    }
  }
}

let toastTimer;
function showError(message) {
  const toast = $("toast");
  toast.textContent = message;
  toast.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { toast.hidden = true; }, 6000);
}

function handleError(error) {
  if (error.status === 401 && token) {          // the token stopped working: back to the login screen
    forgetLogin();
    showError("Your session ended. Please log in again.");
    return;
  }
  showError(error.message);
}


// ---------- Logging in and out ----------

function saveToken(newToken) {
  token = newToken;
  localStorage.setItem("twiggy_token", newToken);
}

function forgetLogin() {
  token = null;
  profile = null;
  localStorage.removeItem("twiggy_token");
  $("messages").replaceChildren();
  $("account").hidden = true;
  $("app-screen").hidden = true;
  $("auth-screen").hidden = false;
}

async function startApp() {
  try {
    showProfile(await api("GET", "/api/profile"));
    renderCart(await api("GET", "/api/cart"));
  } catch (error) {
    handleError(error);                // a 401 also logs out; other errors leave the login screen showing
    $("auth-screen").hidden = false;
    return;
  }
  $("auth-screen").hidden = true;
  $("app-screen").hidden = false;
  $("account").hidden = false;
  if (!$("messages").children.length) welcome();
  $("chat-input").focus();
}

function showProfile(newProfile) {
  profile = newProfile;
  $("who").textContent = profile.name || profile.email || "Demo user";
  const allergies = profile.allergens.length ? profile.allergens.join(", ").replace(/_/g, " ") : "none";
  const budget = profile.default_budget ? rupees(profile.default_budget) : "no budget";
  $("profile-line").textContent =
    `${DIET_NAMES[profile.diet] || profile.diet} · allergies: ${allergies} · ${budget} · ${profile.city}`;
}

function addProfileFields() {
  // The sign-up form and the profile dialog share the same fields, from one <template>.
  for (const slot of document.querySelectorAll(".profile-slot")) {
    slot.replaceWith($("profile-fields").content.cloneNode(true));
  }
}

function readProfile(form) {
  const data = new FormData(form);
  const budget = data.get("default_budget");
  return {
    name: data.get("name") || null,
    address: data.get("address") || null,
    city: data.get("city"),
    diet: data.get("diet"),
    allergens: data.getAll("allergens"),
    default_budget: budget ? Number(budget) : null,
  };
}

function fillProfile(form, values) {
  form.elements.name.value = values.name || "";
  form.elements.address.value = values.address || "";
  form.elements.city.value = values.city;
  form.elements.diet.value = values.diet;
  form.elements.default_budget.value = values.default_budget || "";
  for (const box of form.querySelectorAll('input[name="allergens"]')) {
    box.checked = values.allergens.includes(box.value);
  }
}

function showTab(name) {
  $("login-form").hidden = name !== "login";
  $("signup-form").hidden = name !== "signup";
  $("tab-login").classList.toggle("active", name === "login");
  $("tab-signup").classList.toggle("active", name === "signup");
}


// ---------- Chat ----------

function setBusy(value) {
  busy = value;
  $("send-button").disabled = value;
  for (const button of document.querySelectorAll(".chip, .dish-card button, .yes-button, #cart-order")) {
    button.disabled = value;
  }
}

function scrollDown() {
  const messages = $("messages");
  messages.scrollTop = messages.scrollHeight;
}

function addToChat(node) {
  $("messages").append(node);
  scrollDown();
  return node;
}

function cleanText(text) {
  // Genie sometimes writes **bold**; show it as plain text.
  return text.replace(/\*\*(.+?)\*\*/g, "$1");
}

function welcome() {
  addToChat(el("div", "bubble genie",
    "Hi! I'm Genie. Tell me what you feel like eating, and I'll find dishes that fit your diet and allergies."));
}

function toolLabel(name, args) {
  args = args || {};
  const dish = dishNames[args.dish_id] || args.dish_id || "a dish";
  if (name === "search_restaurants") {
    const parts = [];
    if (args.text) parts.push(`"${args.text}"`);
    if (args.cuisine) parts.push(args.cuisine);
    if (args.veg_only) parts.push("veg");
    if (args.min_spice >= 3) parts.push("spicy");
    if (args.max_price) parts.push("under " + rupees(args.max_price));
    if (args.min_rating) parts.push(`rated ${args.min_rating}+`);
    if (args.max_eta) parts.push(`within ${args.max_eta} min`);
    return "Searching restaurants" + (parts.length ? ": " + parts.join(", ") : "");
  }
  if (name === "get_menu") return "Opening the menu";
  if (name === "add_to_cart") return `Adding ${dish} to your cart`;
  if (name === "update_cart_item") return args.quantity === 0 ? `Removing ${dish}` : `Changing ${dish} to ${args.quantity}`;
  if (name === "view_cart") return "Checking your cart";
  if (name === "preview_order") return "Preparing your order preview";
  if (name === "place_order") return "Placing your order";
  if (name === "track_order") return "Checking your order";
  if (name === "cancel_order") return "Cancelling your order";
  return name;
}

function showDishes(turn, dishes) {
  const cards = el("div", "dish-cards");
  dishes.forEach((dish, index) => {
    dishNames[dish.id] = dish.name;
    const card = el("div", "dish-card");
    const top = el("div", "dish-top");
    top.append(el("span", "dish-number", index + 1), el("span", "dish-name", dish.name));
    const meta = el("div", "dish-meta");
    const spice = dish.spice ? "🌶".repeat(Math.min(dish.spice, 5)) : "Mild";
    meta.append(el("span", "dish-price", rupees(dish.price)), el("span", "", spice));
    const add = el("button", "primary", "Add");
    add.type = "button";
    add.setAttribute("aria-label", `Add ${dish.name} from ${dish.restaurant}`);
    add.addEventListener("click", () => addDish(dish, turn, add));
    card.append(top, el("span", "muted small", dish.restaurant), meta, add);
    cards.append(card);
  });
  turn.append(cards);
}

async function addDish(dish, turn, button) {
  // The Add button adds the dish straight through our cart URL, without the AI, so it can't be skipped.
  // The server still checks allergens, diet and that the restaurant is open.
  const line = el("div", "tool-line running");
  line.append(el("span", "icon", "◌"), el("span", "", `Adding ${dish.name} to your cart`));
  turn.append(line);
  button.disabled = true;
  scrollDown();
  try {
    const cart = await api("POST", "/api/cart/items", { dish_id: dish.id });
    renderCart(cart);
    dropYesButtons();                       // the cart changed, so an old preview no longer applies
    line.className = "tool-line ok";
    line.querySelector(".icon").textContent = "✓";
    line.lastChild.textContent = `Added ${dish.name} (${rupees(dish.price)}) to your cart`;
    for (const warning of cart.warnings || []) line.append(el("span", "tool-error", warning));
  } catch (error) {
    if (error.status === 401) return handleError(error);
    line.className = "tool-line failed";
    line.querySelector(".icon").textContent = "✗";
    line.append(el("span", "tool-error", error.message));   // the server's reason, e.g. "contains peanut"
  } finally {
    button.disabled = false;
    scrollDown();
  }
}

function addYesButton(turn) {
  const button = el("button", "primary yes-button", "Yes, place order");
  button.type = "button";
  button.addEventListener("click", () => sendMessage("yes"));
  turn.append(button);
  yesButtons.push(button);
}

function dropYesButtons() {
  // The cart changed, so the preview no longer applies.
  for (const button of yesButtons) button.remove();
  yesButtons = [];
}

async function sendMessage(text) {
  text = text.trim();
  if (!text || busy) return;
  dropYesButtons();
  setBusy(true);
  addToChat(el("div", "bubble user", text));
  const turn = addToChat(el("div", "turn"));
  const typing = addToChat(el("div", "typing"));
  typing.append(el("span"), el("span"), el("span"));
  typing.setAttribute("aria-label", "Genie is typing");

  const running = [];     // tool lines waiting for their result, in order
  const outcome = { preview: false, askAgain: false, placed: null };

  function onEvent(kind, data) {
    if (kind === "tool_start") {
      const line = el("div", "tool-line running");
      line.append(el("span", "icon", "◌"), el("span", "", toolLabel(data.name, data.arguments)));
      line.dataset.tool = data.name;
      running.push(line);
      turn.append(line);
    } else if (kind === "tool_result") {
      const index = running.findIndex((line) => line.dataset.tool === data.name);
      const line = index >= 0 ? running.splice(index, 1)[0] : null;
      if (line) {
        line.className = "tool-line " + (data.ok ? "ok" : "failed");
        line.querySelector(".icon").textContent = data.ok ? "✓" : "✗";
        if (!data.ok && data.result && data.result.error) line.append(el("span", "tool-error", data.result.error));
      }
      if (data.ok && data.name === "preview_order") outcome.preview = true;
      if (data.ok && data.name === "place_order") {
        if (data.result.placed) outcome.placed = data.result;
        else outcome.askAgain = true;
      }
    } else if (kind === "text") {
      const reply = cleanText(data.text);
      turn.append(el("div", "bubble genie", reply));
      speak(reply);
    } else if (kind === "dishes") {
      showDishes(turn, data.dishes);
    } else if (kind === "cart") {
      renderCart(data);
    }
    scrollDown();
  }

  try {
    let response;
    try {
      response = await fetch("/api/chat", {
        method: "POST",
        headers: authHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({ message: text }),
      });
    } catch {
      throw new ApiError(0, "Couldn't reach Twiggy. Check your internet and try again.");
    }
    if (!response.ok) {
      throw new ApiError(response.status, errorText(await response.json().catch(() => ({}))));
    }
    await readEvents(response, onEvent);
  } catch (error) {
    if (error.status === 401) handleError(error);
    else turn.append(el("div", "bubble error", error.message));   // e.g. too many messages this hour
  } finally {
    typing.remove();
    setBusy(false);
  }
  if (outcome.preview || outcome.askAgain) addYesButton(turn);
  if (outcome.placed) trackOrder(outcome.placed);
  scrollDown();
}


// ---------- Live order status ----------

async function trackOrder(order) {
  const card = addToChat(el("div", "order-card"));
  card.append(el("div", "order-title", `Order #${order.order_id} · ${order.restaurant.name}`));
  const steps = el("ol", "steps");
  const stepNodes = {};
  for (const stage of STAGES) {
    stepNodes[stage] = el("li", "step", STAGE_NAMES[stage]);
    steps.append(stepNodes[stage]);
  }
  const note = el("p", "muted small", "Live status. In this demo each step takes about 30 seconds.");
  card.append(steps, note);
  scrollDown();

  function showStatus(status) {
    const reached = STAGES.indexOf(status);
    STAGES.forEach((stage, index) => {
      stepNodes[stage].classList.toggle("done", index <= reached);
      stepNodes[stage].classList.toggle("current", index === reached);
    });
    if (status === "CANCELLED") {
      card.classList.add("cancelled");
      note.textContent = "This order was cancelled.";
    } else if (status === "DELIVERED") {
      note.textContent = "Delivered. Enjoy your meal!";
    }
  }

  try {
    const response = await fetch(`/api/orders/${order.order_id}/events`, { headers: authHeaders() });
    if (!response.ok) throw new ApiError(response.status, errorText(await response.json().catch(() => ({}))));
    await readEvents(response, (kind, data) => { if (kind === "status") showStatus(data.status); });
  } catch (error) {
    note.textContent = "Live updates stopped: " + error.message;
  }
}


// ---------- Cart ----------

function renderCart(cart) {
  const items = (cart && cart.items) || [];
  const list = $("cart-items");
  list.replaceChildren();
  $("cart-restaurant").textContent = cart && cart.restaurant ? cart.restaurant.name : "";
  $("cart-empty").hidden = items.length > 0;
  $("cart-total-row").hidden = items.length === 0;
  $("cart-order").hidden = items.length === 0;
  $("cart-total").textContent = rupees(cart ? cart.total : 0);

  for (const item of items) {
    dishNames[item.dish_id] = item.name;
    const row = el("li", "cart-item");
    const info = el("div", "cart-info");
    info.append(el("span", "cart-name", item.name));
    if (item.price) info.append(el("span", "muted small", rupees(item.price) + " each"));
    const quantity = el("div", "qty");
    const less = el("button", "qty-button", "−");
    less.type = "button";
    less.setAttribute("aria-label", "One less " + item.name);
    less.addEventListener("click", () => changeQuantity(item.dish_id, item.quantity - 1));
    const more = el("button", "qty-button", "+");
    more.type = "button";
    more.setAttribute("aria-label", "One more " + item.name);
    more.addEventListener("click", () => changeQuantity(item.dish_id, item.quantity + 1));
    quantity.append(less, el("span", "qty-count", item.quantity), more);
    row.append(info, quantity, el("span", "line-total", rupees(item.line_total)));
    list.append(row);
  }
}

async function changeQuantity(dishId, quantity) {
  try {
    renderCart(await api("PUT", "/api/cart/items/" + encodeURIComponent(dishId), { quantity }));
    dropYesButtons();
  } catch (error) {
    handleError(error);
  }
}


// ---------- Voice: the browser's own speech recognition and speech synthesis ----------

function speak(text) {
  if (!speakReplies) return;
  speechSynthesis.cancel();
  const words = new SpeechSynthesisUtterance(text.replace(/\bRs\.?\s?/g, "rupees ").replace(/₹/g, "rupees "));
  words.lang = "en-IN";
  speechSynthesis.speak(words);
}

function setUpVoice() {
  const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (Recognition) {
    const mic = $("mic-button");
    const recognizer = new Recognition();
    recognizer.lang = "en-IN";
    recognizer.interimResults = true;
    let listening = false;
    recognizer.onresult = (event) => {
      $("chat-input").value = Array.from(event.results).map((result) => result[0].transcript).join("");
    };
    recognizer.onend = () => {
      listening = false;
      mic.classList.remove("listening");
    };
    recognizer.onerror = (event) => {
      if (event.error !== "aborted" && event.error !== "no-speech") {
        showError("Voice input didn't work (" + event.error + "). You can type instead.");
      }
    };
    mic.addEventListener("click", () => {
      if (listening) {
        recognizer.stop();
        return;
      }
      try {
        recognizer.start();
        listening = true;
        mic.classList.add("listening");
      } catch {
        showError("Voice input didn't start. You can type instead.");
      }
    });
    mic.hidden = false;
  }

  if ("speechSynthesis" in window) {
    const speaker = $("speaker-button");
    speaker.addEventListener("click", () => {
      speakReplies = !speakReplies;
      speaker.setAttribute("aria-pressed", String(speakReplies));
      speaker.textContent = speakReplies ? "🔊" : "🔈";
      if (!speakReplies) speechSynthesis.cancel();
    });
    speaker.hidden = false;
  }
}


// ---------- Light and dark theme ----------

function showTheme(theme) {
  // The page's colours all come from CSS variables; data-theme="dark" swaps them (see style.css).
  document.documentElement.dataset.theme = theme;
  const button = $("theme-button");
  button.textContent = theme === "dark" ? "☀️" : "🌙";
  button.setAttribute("aria-label", theme === "dark" ? "Switch to light mode" : "Switch to dark mode");
}

function setUpTheme() {
  showTheme(document.documentElement.dataset.theme || "light");
  $("theme-button").addEventListener("click", () => {
    const theme = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    localStorage.setItem("twiggy_theme", theme);     // remembered for the next visit
    showTheme(theme);
  });
}


// ---------- Buttons and forms ----------

function setUp() {
  addProfileFields();
  setUpVoice();
  setUpTheme();

  $("tab-login").addEventListener("click", () => showTab("login"));
  $("tab-signup").addEventListener("click", () => showTab("signup"));

  $("demo-button").addEventListener("click", async () => {
    try {
      saveToken((await api("POST", "/api/eval/token", DEMO_PROFILE)).token);
      startApp();
    } catch (error) {
      handleError(error);
    }
  });

  $("login-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = event.target;
    try {
      const reply = await api("POST", "/api/login", { email: form.elements.email.value, password: form.elements.password.value });
      saveToken(reply.token);
      startApp();
    } catch (error) {
      handleError(error);              // e.g. "Wrong email or password."
    }
  });

  $("signup-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = event.target;
    try {
      const reply = await api("POST", "/api/signup", {
        email: form.elements.email.value, password: form.elements.password.value, profile: readProfile(form),
      });
      saveToken(reply.token);
      startApp();
    } catch (error) {
      handleError(error);
    }
  });

  $("logout-button").addEventListener("click", async () => {
    try {
      await api("POST", "/api/logout");
    } catch {
      // Logged out on this page anyway.
    }
    forgetLogin();
  });

  $("profile-button").addEventListener("click", () => {
    fillProfile($("profile-form"), profile);
    $("profile-dialog").showModal();
  });
  $("profile-cancel").addEventListener("click", () => $("profile-dialog").close());
  $("profile-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    try {
      showProfile(await api("PUT", "/api/profile", readProfile(event.target)));
      $("profile-dialog").close();
    } catch (error) {
      handleError(error);
    }
  });

  $("chat-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const input = $("chat-input");
    const text = input.value;
    if (!text.trim() || busy) return;
    input.value = "";
    sendMessage(text);
  });
  for (const chip of document.querySelectorAll(".chip")) {
    chip.addEventListener("click", () => sendMessage(chip.dataset.message));
  }
  $("cart-order").addEventListener("click", () => sendMessage("order it"));

  $("new-chat").addEventListener("click", async () => {
    if (busy) return;
    try {
      await api("POST", "/api/chat/reset");
      dropYesButtons();
      $("messages").replaceChildren();
      welcome();
    } catch (error) {
      handleError(error);
    }
  });

  if (token) startApp();
  else $("auth-screen").hidden = false;
}

setUp();
