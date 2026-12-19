const form = document.getElementById("login");
const field = document.getElementById("token");
const button = form.querySelector("button");
const error = document.getElementById("error");

async function prepare() {
  const link = location.pathname === "/auth/link";
  const params = link ? new URLSearchParams(location.hash.slice(1)) : null;
  const token = params?.get("pair");
  if (link) {
    const route = params.get("route");
    const target = route?.startsWith("/") && !route.startsWith("//") ? "#" + route : "";
    history.replaceState(null, "", "/" + location.search + target);
    if (!token) return location.reload();
    form.hidden = true;
    error.textContent = "Opening dashboard…";
  }
  // Wait for the updated worker to take over from versions that lost Safari's Origin.
  const worker = new URL("/auth/worker.js?v=2", location.origin);
  await navigator.serviceWorker.register(worker, {scope: "/"});
  while (navigator.serviceWorker.controller?.scriptURL !== worker.href) {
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
    if (response.status === 401) {
      error.textContent = "Link or token invalid or expired. Run superra dashboard again for a new link.";
    } else if (response.status === 403) {
      error.textContent = "The dashboard could not verify the request. Check the Tailscale account and reopen the original HTTPS link.";
    } else if (response.status === 429) {
      error.textContent = "Try again in one minute.";
    } else {
      error.textContent = "Pairing failed. Check the connection and browser storage.";
    }
  } catch (_) {
    error.textContent = "Could not pair. Check your connection and browser storage.";
  }
  form.hidden = false;
  button.disabled = false;
}
