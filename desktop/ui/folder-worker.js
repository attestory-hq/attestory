import {workerReader} from "./inflate.js";
import {compareFolder, lintFolder} from "./folder-report.js";

self.onmessage = workerReader(async (data, inflate) => {
  try {
    if (data.lint) {
      self.postMessage({found: await lintFolder(data.edited, inflate)});
      return;
    }
    const {summary, html, screen} = await compareFolder(data.original, data.edited, data.show, inflate);
    self.postMessage({summary, html, screen});
  } catch {
    self.postMessage({error: "Couldn’t compare these files. Try again after saving."});
  }
});
self.postMessage({ready: true});
