const form = document.getElementById("login");
const field = document.getElementById("token");
const button = form.querySelector("button");
const error = document.getElementById("error");

async function prepare() {
  const link = location.pathname === "/auth/link";
  const token = link ? new URLSearchParams(location.hash.slice(1)).get("pair") : null;
  if (link) {
    history.replaceState(null, "", "/" + location.search);
    if (!token) return location.reload();
    form.hidden = true;
    error.textContent = "Opening dashboard…";
  }
  await navigator.serviceWorker.register("/auth/worker.js", {scope: "/"});
  await navigator.serviceWorker.ready;
  if (!navigator.serviceWorker.controller) {
    await new Promise(resolve => navigator.serviceWorker.addEventListener("controllerchange", resolve, {once: true}));
  }
  if (token) return pair(token);
  button.disabled = false;
}
prepare().catch(() => {
  form.hidden = false;
  error.textContent = "Enable service workers to pair in this browser.";
});

form.addEventListener("submit", event => {
  event.preventDefault();
  const token = field.value.trim();
  field.value = "";
  pair(token);
});

async function pair(token) {
  button.disabled = true;
  if (!form.hidden) error.textContent = "";
  try {
    const response = await fetch("/auth/pair", {
      method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({token})
    });
    if (response.status === 204) {
      location.reload();
      return;
    }
    error.textContent = response.status === 429 ? "Try again in one minute." : "Link or token invalid or expired. Run superra dashboard again for a new link.";
  } catch (_) {
    error.textContent = "Could not pair. Check your connection and browser storage.";
  }
  form.hidden = false;
  button.disabled = false;
}
