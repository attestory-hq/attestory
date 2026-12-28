import {compareFolder} from "./folder-report.js";

self.onmessage = async ({data}) => {
  try {
    const {summary, html} = await compareFolder(data.original, data.edited, data.show);
    self.postMessage({summary, html});
  } catch {
    self.postMessage({error: "Couldn’t compare these files. Try again after saving."});
  }
};
