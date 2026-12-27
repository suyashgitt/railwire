const $ = (id) => document.getElementById(id);
const modal = $("modal");
let user,
  routes,
  offset,
  view = "search",
  trains = [],
  query,
  version = 0;
const now = () => (Date.now() + offset) / 1000;
const plus = (day, n) =>
  new Date(Date.parse(day) + n * 86400000).toISOString().slice(0, 10);

async function api(path, body) {
  const response = await fetch(
    "/api/" + path,
    body
      ? {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        }
      : {},
  );
  const data = await response.json();
  if (!response.ok) {
    if (response.status === 401 && path !== "login") setUser(null);
    throw new Error(data.error);
  }
  return data;
}

function report(error) {
  $(modal.open ? "error" : "message").textContent = error.message;
}
window.addEventListener("unhandledrejection", (event) => report(event.reason));

function show(html) {
  $("content").innerHTML = html;
  $("error").textContent = "";
  if (!modal.open) modal.showModal();
}
$("close").onclick = () => modal.close();
function setUser(value) {
  user = value;
  $("account").textContent = user ? user.username + " · Sign out" : "Sign in";
  $("admin").hidden = user?.role !== "admin";
}

function auth(next, register = false) {
  show(`<h2>${register ? "Create account" : "Sign in"}</h2>
    <form id="login">
    <label>Username<input name="username" required pattern="[A-Za-z0-9_]{3,32}" autocomplete="username"></label>
    <label>Password · 10 characters minimum<input name="password" type="password" minlength="10" maxlength="128" required autocomplete="${register ? "new" : "current"}-password"></label>
    <div class="row"><button class="primary">${register ? "Register" : "Sign in"}</button>
    <button type="button" id="toggle">${register ? "Use existing account" : "Create account"}</button></div></form>`);
  $("toggle").onclick = () => auth(next, !register);
  $("login").onsubmit = async (event) => {
    event.preventDefault();
    const body = Object.fromEntries(new FormData(event.target));
    setUser(await api(register ? "register" : "login", body));
    modal.close();
    next?.();
  };
}
$("account").onclick = async () => {
  if (!user) return auth();
  await api("logout", {});
  setUser(null);
  search();
};

function destinations(preferred) {
  $("destination").innerHTML = routes
    .filter(([a]) => a === $("origin").value)
    .map(
      ([, b]) => `<option ${b === preferred ? "selected" : ""}>${b}</option>`,
    )
    .join("");
}
$("origin").onchange = () => destinations($("destination").value);
$("swap").onclick = () => {
  const old = $("origin").value;
  $("origin").value = $("destination").value;
  destinations(old);
};
const title = (t) =>
  `<div><small>#${t.train} · ${t.day}</small><h3>${t.name}</h3></div>`;
const route = (
  t,
) => `<div class="route"><b>${t.departure}<br><small>${t.origin}</small></b>
<span>${t.hours}h · Direct</span><b>${t.arrival}${t.overnight ? " +1" : ""}<br><small>${t.destination}</small></b></div>`;

async function search(event) {
  event?.preventDefault();
  view = "search";
  $("planner").hidden = false;
  query = new URLSearchParams(new FormData($("search")));
  $("message").textContent = "";
  $("results").textContent = "Checking availability…";
  await refresh();
}
async function refresh() {
  const id = ++version;
  const data = await api(view === "search" ? "search?" + query : view);
  if (id !== version) return;
  if (
    view === "history" &&
    $("message").textContent.startsWith("Joined") &&
    !data.some((t) => t.status === "waiting")
  )
    $("message").textContent = "";
  if (view === "search") {
    trains = data;
    $("results").innerHTML =
      `<div class="row"><h2>${data.length} trains</h2><small>Availability refreshes every 5s</small></div>` +
      (data
        .map(
          (t, i) => `<article><div class="row">${title(t)}${route(t)}</div>
      <div class="classes">${Object.entries(t.cabins)
        .map(
          ([name, c]) => `
      <button data-train="${i}" data-cabin="${name}" >${name} <b>₹${c.fare}</b>
      <em>${c.free.length ? c.free.length + " available" : "Join waitlist"}</em></button>`,
        )
        .join("")}</div></article>`,
        )
        .join("") || "<p>No departures left on this day. Try tomorrow.</p>");
    document.querySelectorAll("[data-train]").forEach((button) => {
      const t = trains[button.dataset.train];
      button.onclick = () => {
        const choose = () => seats(t, button.dataset.cabin);
        user ? choose() : auth(choose);
      };
    });
  } else {
    $("results").innerHTML =
      `<h2>${view === "admin" ? "All bookings" : "My trips"}</h2>` +
      (data
        .map(
          (t) => `<article><div class="row">${title(t)}${route(t)}</div>
      <p>${t.cabin} · Seat ${t.seat} · ₹${t.fare} · ${t.username}</p>
      <div class="row"><div><b>${t.status.toUpperCase()}${t.refunded ? " · Refunded" : ""}</b><br><small>Ref ${t.ref}</small></div>
      ${t.status === "held" ? `<em>Pay by ${new Date(t.expires * 1000).toLocaleTimeString("en-IN", { timeZone: "Asia/Kolkata" })} IST</em>` : ""}
      ${view === "history" && ["held", "confirmed", "waiting"].includes(t.status) ? `<button data-ref="${t.ref}">${t.status === "held" ? "Resume payment" : t.status === "waiting" ? "View waitlist" : "Manage booking"}</button>` : ""}</div></article>`,
        )
        .join("") ||
        "<p>No trips yet. Choose a train and class to reserve a seat.</p>");
    document
      .querySelectorAll("[data-ref]")
      .forEach(
        (b) =>
          (b.onclick = () => manage(data.find((t) => t.ref === b.dataset.ref))),
      );
  }
}

function historyView(scope = "history") {
  if (!user) return auth(() => historyView(scope));
  view = scope;
  $("planner").hidden = true;
  $("message").textContent = "";
  $("results").textContent = "Loading trips…";
  return refresh();
}
$("search").onsubmit = search;
$("home").onclick = () => search();
$("trips").onclick = () => historyView();
$("admin").onclick = () => historyView("admin");

function seats(t, cabin) {
  const c = t.cabins[cabin];
  show(`${title(t)}<p>${cabin} · ₹${c.fare}</p><p>Choose a seat for a 3-minute hold. Select an amber seat to join its waitlist.</p>
    <div class="grid">${Array.from({ length: c.capacity }, (_, i) => `<button ${c.free.includes(i + 1) ? "" : 'class="taken" title="Join waitlist"'}>${i + 1}</button>`).join("")}</div>`);
  const grid = document.querySelector(".grid");
  const buttons = [...grid.querySelectorAll("button")];
  let pending = false;
  const timer = setInterval(async () => {
    if (!grid.isConnected || !modal.open) return clearInterval(timer);
    if (pending || document.hidden) return;
    const data = await api(
      "search?" +
        new URLSearchParams({
          origin: t.origin,
          destination: t.destination,
          day: t.day,
        }),
    );
    const service = data.find((item) => item.train === t.train);
    if (!grid.isConnected || !modal.open || pending) return;
    if (!service) {
      clearInterval(timer);
      modal.close();
      return refresh();
    }
    buttons.forEach((b) => {
      const taken = !service.cabins[cabin].free.includes(Number(b.textContent));
      b.classList.toggle("taken", taken);
      b.title = taken ? "Join waitlist" : "Hold seat";
    });
  }, 3000);
  buttons.forEach((b) => {
    const request_id = crypto.randomUUID();
    b.onclick = async () => {
      const waitlist = b.classList.contains("taken");
      if (
        waitlist &&
        !confirm(
          "Join the queue for seat " +
            b.textContent +
            "? Check My trips for a 3-minute payment window when it becomes available.",
        )
      )
        return;
      pending = true;
      buttons.forEach((x) => (x.disabled = true));
      try {
        const booking = await api("hold", {
          train: t.train,
          day: t.day,
          cabin,
          seat: Number(b.textContent),
          request_id,
          waitlist,
        });
        if (booking.status === "waiting") {
          modal.close();
          await historyView();
          $("message").textContent =
            "Joined the waitlist. Keep this page open to see when your payment window starts.";
          return;
        }
        if (grid.isConnected && modal.open) manage(booking);
        await refresh();
      } catch (error) {
        pending = false;
        buttons.forEach((x) => (x.disabled = false));
        report(error);
        await refresh();
      }
    };
  });
}

function manage(t) {
  const held = t.status === "held";
  const waiting = t.status === "waiting";
  const confirmed = t.status === "confirmed";
  const departed =
    Date.parse(t.day + "T" + t.departure + ":00+05:30") <= now() * 1000;
  show(`<h2>${held ? "Simulated payment" : t.status.toUpperCase()}</h2>${title(t)}
    ${route(t)}<p>${t.cabin} · Seat ${t.seat} · ₹${t.fare}</p>
    <small>Ref ${t.ref}</small>
    ${waiting ? "<p>When this seat is released, the next passenger gets up to three minutes to pay. Check My trips for updates.</p>" : ""}
    ${confirmed ? `<p>Passenger · ${t.username}</p><button id="print">Print ticket</button>` : ""}
    ${
      held
        ? `<p>Hold expires in <b id="timer"></b></p><div class="row"><button class="primary" id="pay">Pay ₹${t.fare}</button>
    <button id="decline">Simulate decline</button></div>`
        : ""
    }
    <div class="row"><button id="cancel" ${departed || !(held || waiting || confirmed) ? "hidden" : ""}>${held ? "Release hold" : waiting ? "Leave waitlist" : "Cancel booking"}</button><button id="mine">My trips</button></div>`);
  if (confirmed) $("print").onclick = () => window.print();
  $("mine").onclick = () => {
    modal.close();
    historyView();
  };
  $("cancel").onclick = async () => {
    if (
      !confirm(
        held
          ? "Release this seat?"
          : waiting
            ? "Cancel this request, including any newly allocated hold?"
            : "Cancel ticket and simulate a full refund?",
      )
    )
      return;
    await api("cancel", { ref: t.ref });
    modal.close();
    await historyView();
  };
  if (!held) return;
  const target = $("timer");
  const tick = () => {
    if (!modal.open || !target.isConnected) return clearInterval(timer);
    const left = Math.ceil(t.expires - now());
    if (left <= 0) {
      modal.close();
      historyView();
      $("message").textContent = "Hold expired. Please select a seat again.";
      return;
    }
    $("timer").textContent =
      Math.floor(left / 60) + ":" + String(left % 60).padStart(2, "0");
  };
  const timer = setInterval(tick, 500);
  for (const button of ["pay", "decline"]) {
    $(button).onclick = async () => {
      const controls = [$("pay"), $("decline"), $("cancel")];
      controls.forEach((b) => (b.disabled = true));
      try {
        const booking = await api("confirm", {
          ref: t.ref,
          payment: button === "pay" ? "success" : "decline",
        });
        clearInterval(timer);
        if (target.isConnected && modal.open) manage(booking);
        await refresh();
      } catch (error) {
        report(error);
      } finally {
        controls.forEach((b) => (b.disabled = false));
      }
    };
  }
  tick();
}

async function init() {
  const info = await api("info");
  offset = info.now * 1000 - Date.now();
  setUser(info.user);
  routes = info.routes;
  $("origin").innerHTML = [...new Set(routes.map((r) => r[0]))]
    .map((a) => `<option>${a}</option>`)
    .join("");
  destinations();
  $("day").min = info.today;
  $("day").max = plus(info.today, 90);
  $("day").value = plus(info.today, 1);
  await search();
  setInterval(() => {
    if (!modal.open && !document.hidden) refresh();
  }, 5000);
}
init();
