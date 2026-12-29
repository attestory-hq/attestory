// Older WebKit cannot inflate the raw DEFLATE streams inside Excel files.
// Both desktop readers use the same local Rust command in that case.
export function workbookInflater(fallback, timings) {
  try {
    new DecompressionStream("deflate-raw");
    return undefined;
  } catch {
    const decode = fallback ?? (async data =>
      new Uint8Array(await window.__TAURI__.core.invoke("inflate_entry", data.slice().buffer)));
    return data => {
      if (timings) timings.inflateCalls++;
      return decode(data);
    };
  }
}

// A suspended WebKit worker can take seconds to resume. Probe only an
// idle worker before transferring the one copy of the saved bytes. Never
// time out a check in progress or send workbook data twice.
export function wakeWorker(worker, timeout = 100) {
  return new Promise(resolve => {
    const finish = awake => {
      clearTimeout(timer);
      worker.onmessage = worker.onerror = null;
      resolve(awake);
    };
    const timer = setTimeout(() => finish(false), timeout);
    worker.onmessage = ({data}) => finish(data?.awake === true);
    worker.onerror = () => finish(false);
    try { worker.postMessage({wake: true}); }
    catch { finish(false); }
  });
}

// Workbook reads in each worker are serial. Relay only the compressed part
// to the main window, which owns the Tauri IPC connection.
export function workerReader(check) {
  let pending;
  function inflate(data) {
    return new Promise((resolve, reject) => {
      const bytes = data.slice().buffer;
      pending = {resolve, reject};
      self.postMessage({inflate: bytes}, [bytes]);
    });
  }
  return async ({data}) => {
    if (!pending && data.wake) return self.postMessage({awake: true});
    if (!pending) return check(data, inflate);
    const reply = pending;
    pending = null;
    if (data.error) reply.reject(new Error(data.error));
    else reply.resolve(new Uint8Array(data.inflated));
  };
}

export async function relayInflate(worker, bytes, invoke) {
  try {
    const inflated = await invoke("inflate_entry", bytes);
    worker.postMessage({inflated}, [inflated]);
  } catch (error) {
    worker.postMessage({error: String(error)});
  }
}
