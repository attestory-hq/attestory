import {workerReader} from "./inflate.js";
// A worker checks one save at a time, of any spreadsheet. Between
// spreadsheets it is told to forget the ZIP parts it kept (inflate.js).
// Older WebKit needs the main window to relay raw DEFLATE requests to Rust.
import {fullCheck} from "./report.js";

import {createSaveAnalyzer} from "./vendor/attestory-core.mjs";

// Bound to this worker, discarded on a workbook switch or idle termination.
let analyze = createSaveAnalyzer();
self.onmessage = workerReader(async (data, inflate) => {
  try {
    const result = await fullCheck(data.bytes, data.previous, data.name, inflate, phase => self.postMessage({phase}),
      data.reuseHash, early => self.postMessage({early}), data.reviewOnly, data.pending, analyze);
    self.postMessage({result}, result.next ? [result.next.buffer] : []);
  } catch (error) {
    self.postMessage({error: error.message ?? String(error)});
  }
}, () => { analyze = createSaveAnalyzer(); });
self.postMessage({ready: true});
