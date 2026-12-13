// Copies web/attestory-core.mjs into the app unchanged. The desktop app must
// run exactly the checks the browser checker runs, so it never keeps its own
// copy in the repository: this runs before every dev and release build.
import {mkdir, readFile, writeFile} from "node:fs/promises";
import {dirname, join} from "node:path";
import {RECEIPT_CSS} from "../../web/attestory-core.mjs";
import {fileURLToPath} from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const source = join(here, "..", "..", "web", "attestory-core.mjs");
const target = join(here, "..", "ui", "vendor", "attestory-core.mjs");
await mkdir(dirname(target), {recursive: true});
// Avoid reloading the running WebView and discarding its session during tests.
async function sync(path, contents) {
  const current = await readFile(path).catch(error => {
    if (error.code !== "ENOENT") throw error;
  });
  if (!current?.equals(contents)) await writeFile(path, contents);
}
await sync(target, await readFile(source));
await sync(join(dirname(target), "receipt.css"), Buffer.from(RECEIPT_CSS));
console.log("Desktop checker and report styles are in sync.");
