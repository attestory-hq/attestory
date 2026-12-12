// Runs the JavaScript core on the cases in a manifest written by
// tests/test_js_parity.py and writes snapshots and reports for comparison.
import {readFile, writeFile} from "node:fs/promises";
import {audit, lint, readWorkbook, receiptPage} from "../../web/attestory-core.mjs";

const [manifestPath, outputPath] = process.argv.slice(2);
const manifest = JSON.parse(await readFile(manifestPath, "utf8"));
const results = {};
for (const item of manifest.cases) {
  try {
    if (item.lint) {
      // One workbook checked on its own (attestory.core.lint).
      const edited = await readWorkbook(await readFile(item.edited));
      results[item.id] = {edited, report: lint(edited, item.lint.select ?? null, item.lint.ignore ?? null, item.lint.time_limit ?? null, item.lint.fail_on ?? "error")};
      if (item.meta) results[item.id].receipt = receiptPage(results[item.id].report, item.meta);
      continue;
    }
    const original = item.original ? await readWorkbook(await readFile(item.original)) : null;
    const edited = await readWorkbook(await readFile(item.edited));
    results[item.id] = {
      original,
      edited,
      report: audit(original, edited, item.rules ?? null,
        {artifact: item.artifact ?? null, changeList: item.change_list ?? null}),
    };
    if (item.meta) results[item.id].receipt = receiptPage(results[item.id].report, item.meta);
  } catch (error) {
    results[item.id] = {error: `${error.name}: ${error.message}`};
  }
}
await writeFile(outputPath, JSON.stringify(results));
