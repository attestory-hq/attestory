import {Cache} from "./session.js";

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
export function workerReader(check, forget) {
  let pending;
  // Avoid serial IPC round trips for repeated ZIP parts on older WebKit.
  // Keep at most 32 small parts in this worker. Length only selects a
  // candidate; every compressed byte must match before we reuse it.
  let parts = new Cache(2 * 1024 * 1024);
  const maxPart = 256 * 1024;
  async function inflate(data) {
    const key = data.byteLength;
    if (key > maxPart) return request(data);
    const hit = parts.get(key);
    if (hit && hit.bytes.every((byte, i) => byte === data[i])) return hit.value.slice();
    const value = await request(data);
    const size = key + value.byteLength;
    if (size <= maxPart) {
      parts.set(key, {
        bytes: new Uint8Array(data), value: value.slice(), byteLength: Math.max(65536, size),
      });
    }
    return value;
  }
  function request(data) {
    return new Promise((resolve, reject) => {
      const bytes = new Uint8Array(data).buffer;
      pending = {resolve, reject};
      self.postMessage({inflate: bytes}, [bytes]);
    });
  }
  return async ({data}) => {
    if (!pending && data.forget) {
      forget?.();
      parts = new Cache(2 * 1024 * 1024);
      return;
    }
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
