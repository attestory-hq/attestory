// Each worker handles a single workbook and is terminated when it closes.
// Older WebKit needs the main window to relay raw DEFLATE requests to Rust.
import {fullCheck} from "./report.js";

let pending;
function inflate(data) {
  return new Promise((resolve, reject) => {
    const bytes = data.slice().buffer;
    pending = {resolve, reject};
    self.postMessage({inflate: bytes}, [bytes]);
  });
}
self.onmessage = async ({data}) => {
  if (pending) {
    if (data.error) pending.reject(new Error(data.error));
    else pending.resolve(new Uint8Array(data.inflated));
    pending = null;
    return;
  }
  try {
    const result = await fullCheck(data.bytes, data.previous, data.name, inflate, phase => self.postMessage({phase}));
    self.postMessage({result}, result.next ? [result.next.buffer] : []);
  } catch (error) {
    self.postMessage({error: error.message ?? String(error)});
  }
};
self.postMessage({ready: true});
