/* The worker URL includes the worktree. All tabs at that URL share one
   EventSource, including its native reconnect and last-client teardown. */
const ports = new Set();
const names = new Set();
let stream, summary;

function send(message) {
  for (const port of ports) port.postMessage(message);
}

function listen(name) {
  if (names.has(name)) return;
  names.add(name);
  stream.addEventListener(name, event => {
    const message = {type: name, data: event.data};
    if (name === 'summary-updated') summary = message;
    send(message);
  });
}

self.onconnect = event => {
  const port = event.ports[0];
  ports.add(port);
  if (!stream) {
    const wt = new URLSearchParams(location.search).get('wt');
    stream = new EventSource('/events' + (wt ? '?wt=' + encodeURIComponent(wt) : ''));
    stream.onopen = () => send({type:'open'});
    stream.onerror = () => send({type:'error', state:stream.readyState});
    listen('summary-updated');
    listen('full-reload');
    listen('repro-updated');
  } else if (stream.readyState === EventSource.OPEN) {
    port.postMessage({type:'open'});
    if (summary) port.postMessage(summary);
  }
  function detach() {
    if (!ports.delete(port) || ports.size) return;
    stream.close();
    stream = summary = null;
    names.clear();
  }
  port.onmessage = e => {
    if (e.data === 'close') detach();
    else e.data.forEach(listen);
  };
  port.onclose = detach;
};
