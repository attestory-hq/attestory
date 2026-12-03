// Runs the JavaScript core on the cases in a manifest written by
// tests/test_js_parity.py and writes snapshots and reports for comparison.
import {readFile, writeFile} from "node:fs/promises";
import {audit, readWorkbook} from "../../web/attestory-core.mjs";

const [manifestPath, outputPath] = process.argv.slice(2);
const manifest = JSON.parse(await readFile(manifestPath, "utf8"));
const results = {};
for (const item of manifest.cases) {
  try {
    const original = item.original ? await readWorkbook(await readFile(item.original)) : null;
    const edited = await readWorkbook(await readFile(item.edited));
    results[item.id] = {
      original,
      edited,
      report: audit(original, edited, item.rules ?? null,
        {artifact: item.artifact ?? null, changeList: item.change_list ?? null}),
    };
  } catch (error) {
    results[item.id] = {error: `${error.name}: ${error.message}`};
  }
}
await writeFile(outputPath, JSON.stringify(results));
