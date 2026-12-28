import {workerReader} from "./inflate.js";
import {compareFolder} from "./folder-report.js";

self.onmessage = workerReader(async (data, inflate) => {
  try {
    const {summary, html} = await compareFolder(data.original, data.edited, data.show, inflate);
    self.postMessage({summary, html});
  } catch {
    self.postMessage({error: "Couldn’t compare these files. Try again after saving."});
  }
});
self.postMessage({ready: true});
