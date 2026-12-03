// Copies web/attestory-core.mjs into the app unchanged. The desktop app must
// run exactly the checks the browser checker runs, so it never keeps its own
// copy in the repository: this runs before every dev and release build.
import {copyFile, mkdir} from "node:fs/promises";
import {dirname, join} from "node:path";
import {fileURLToPath} from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const source = join(here, "..", "..", "web", "attestory-core.mjs");
const target = join(here, "..", "ui", "vendor", "attestory-core.mjs");
await mkdir(dirname(target), {recursive: true});
await copyFile(source, target);
console.log(`Copied ${source} -> ${target}`);
