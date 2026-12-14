const form = document.getElementById("login");
const field = document.getElementById("token");
const button = form.querySelector("button");
const error = document.getElementById("error");

async function prepare() {
  await navigator.serviceWorker.register("/auth/worker.js", {scope: "/"});
  await navigator.serviceWorker.ready;
  if (!navigator.serviceWorker.controller) {
    await new Promise(resolve => navigator.serviceWorker.addEventListener("controllerchange", resolve, {once: true}));
  }
  button.disabled = false;
}
prepare().catch(() => { error.textContent = "Enable service workers to pair in this browser."; });

form.addEventListener("submit", async event => {
  event.preventDefault();
  button.disabled = true;
  error.textContent = "";
  const token = field.value.trim();
  field.value = "";
  try {
    const response = await fetch("/auth/pair", {
      method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({token})
    });
    if (response.ok) {
      location.reload();
      return;
    }
    error.textContent = response.status === 429 ? "Try again in one minute." : "Request a new token and try again.";
  } catch (_) {
    error.textContent = "Could not pair. Check your connection and browser storage.";
  }
  button.disabled = false;
});
