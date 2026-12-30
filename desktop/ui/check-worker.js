import {workerReader} from "./inflate.js";
// A worker checks one save at a time, of any spreadsheet. Between
// spreadsheets it is told to forget the ZIP parts it kept (inflate.js).
// Older WebKit needs the main window to relay raw DEFLATE requests to Rust.
import {fullCheck} from "./report.js";

self.onmessage = workerReader(async (data, inflate) => {
  try {
    const result = await fullCheck(data.bytes, data.previous, data.name, inflate, phase => self.postMessage({phase}),
      data.reuseHash, early => self.postMessage({early}), data.reviewOnly, data.pending);
    self.postMessage({result}, result.next ? [result.next.buffer] : []);
  } catch (error) {
    self.postMessage({error: error.message ?? String(error)});
  }
});
self.postMessage({ready: true});
