// Cookies would reach unrelated services on other ports of this hostname.
// The exact HTTPS origin must remain reserved for this dashboard.
self.addEventListener("install", event => event.waitUntil(self.skipWaiting()));
self.addEventListener("activate", event => event.waitUntil(self.clients.claim()));

function grant(value) {
  return new Promise((resolve, reject) => {
    const open = indexedDB.open("superra", 1);
    open.onupgradeneeded = () => open.result.createObjectStore("pairing");
    open.onerror = () => reject(open.error);
    open.onsuccess = () => {
      const db = open.result;
      const tx = db.transaction("pairing", value === undefined ? "readonly" : "readwrite");
      const store = tx.objectStore("pairing");
      const request = value === undefined ? store.get("grant") :
          value === null ? store.delete("grant") : store.put(value, "grant");
      tx.oncomplete = () => { db.close(); resolve(request.result); };
      tx.onabort = () => { db.close(); reject(tx.error); };
    };
  });
}

async function dashboard(request, path) {
  // A blocked storage API must still let the user see the login page.
  const value = await grant().catch(() => null);
  const headers = new Headers(request.headers);
  if (value) headers.set("Authorization", "Bearer " + value);
  if (path === "/auth/pair" && request.method === "POST") {
    const response = await fetch(request, {headers, mode: "same-origin", redirect: "error"});
    if (!response.ok || response.status === 204) return response;
    await grant((await response.json()).grant);
    return new Response(null, {status: 204});
  }
  if (!value) return fetch(request);
  const response = await fetch(request, {headers, mode: "same-origin", redirect: "error"});
  if ((path === "/auth/logout" && response.ok && request.method === "POST") ||
      response.status === 401 || response.headers.get("X-SuperRA-Pair") === "required") {
    await grant(null);
    if (path === "/events" && response.status === 401) {
      const windows = await self.clients.matchAll({type: "window"});
      await Promise.all(windows.map(client => client.navigate(client.url)));
    }
  }
  return response;
}

self.addEventListener("fetch", event => {
  const url = new URL(event.request.url);
  if (url.origin === self.location.origin) event.respondWith(dashboard(event.request, url.pathname));
});
