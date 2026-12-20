/* Direct and shared streams use the same subscription protocol. A revision
   ties each snapshot to the ordered set of files that requested it. */
function bindEmbedChannel(source, deliver) {
  const endpoint = '/api/embeds' + new URL(source.url).search;
  let channel, revision = 0, paths = [], latest, retry;
  async function register() {
    clearTimeout(retry);
    const mine = ++revision;
    if (!channel || source.readyState === EventSource.CLOSED) return;
    try {
      const response = await fetch(endpoint, {
        method:'POST', headers:{'Content-Type':'application/json'},
        body:JSON.stringify({channel, revision:mine, paths})
      });
      if (response.status < 500) return;
    } catch (_) {}
    if (mine === revision && source.readyState === EventSource.OPEN)
      retry = setTimeout(register, 1000);
  }
  source.addEventListener('embed-channel', event => {
    channel = event.data;
    if (paths.length) register();
  });
  source.addEventListener('embeds', event => {
    const snapshot = JSON.parse(event.data);
    if (snapshot.revision !== revision) return;
    latest = new Map(paths.map((p, i) => [p, snapshot.stamps[i]]));
    deliver(latest);
  });
  return function update(files) {
    const next = [...new Set(files)].sort();
    if (next.length === paths.length && paths.every((p, i) => p === next[i])) {
      if (latest) deliver(latest);
      return;
    }
    paths = next;
    latest = null;
    register();
  };
}

if (typeof window === 'undefined') {
  /* The worker URL includes the worktree. All tabs at that URL share one
     EventSource, including its native reconnect and last-client teardown. */
  const ports = new Set();
  const names = new Set();
  let stream, summary, subscribe;

  function collectFiles() {
    subscribe([...ports].flatMap(port => port.files || []));
  }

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
      subscribe = bindEmbedChannel(stream, versions => {
        for (const tab of ports) {
          if (tab.files?.length) tab.postMessage({type:'embed-versions',
            data:tab.files.map(path => [path, versions.get(path)])});
        }
      });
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
      if (!ports.delete(port)) return;
      if (ports.size) {
        if (port.files?.length) collectFiles();
        return;
      }
      stream.close();
      stream = summary = subscribe = null;
      names.clear();
    }
    port.onmessage = e => {
      if (e.data === 'close') detach();
      else if (e.data.files) {
        port.files = e.data.files;
        collectFiles();
      } else e.data.forEach(listen);
    };
    port.onclose = detach;
  };
}
