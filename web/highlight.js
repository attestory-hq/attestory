// As in Excel: each reference in a selected formula gets a colour, a border
// round its range on the sheet, and that colour in the formula bar.
// Inlined into the game pages by scripts/build_race.py and build_quick.py.
// The brand's range colours (web/index.template.html): blue, orange, green,
// then two more in the same weight. line: the border; fill: the tint;
// text: the reference in the formula bar, on the tint.
const COLORS = [
  {line: "#315abe", fill: "#e5edff", text: "#203f88"},
  {line: "#dd5400", fill: "#ffebda", text: "#8d3400"},
  {line: "#157549", fill: "#ddf7e9", text: "#145c39"},
  {line: "#7a3fb0", fill: "#f1e6fb", text: "#5a2a86"},
  {line: "#0a7f8a", fill: "#dcf3f5", text: "#075f67"},
];
const REF = /"[^"]*"|(\$?([A-Z]{1,3})\$?(\d+)(?::\$?([A-Z]{1,3})\$?(\d+))?)(?![A-Za-z0-9(])/g;
const column = s => [...s].reduce((n, ch) => n * 26 + ch.charCodeAt(0) - 64, 0);
function letters(n) {
  let s = "";
  while (n) { const m = (n - 1) % 26; s = String.fromCharCode(65 + m) + s; n = (n - 1 - m) / 26; }
  return s;
}
function references(formula) {
  const out = [];
  for (const m of formula.matchAll(REF)) {
    if (!m[1]) continue;  // text in quotes
    const c1 = column(m[2]), c2 = column(m[4] || m[2]), r1 = +m[3], r2 = +(m[5] || m[3]);
    out.push({text: m[1], index: m.index, top: Math.min(r1, r2), bottom: Math.max(r1, r2),
              left: Math.min(c1, c2), right: Math.max(c1, c2)});
  }
  return out;
}
// cells: a function from "B3" to its <td> (or nothing); bar: the formula bar.
function highlighter(cells, bar) {
  let marked = [];
  function clear() {
    marked.forEach(node => { node.style.boxShadow = ""; node.style.backgroundColor = ""; });
    marked = [];
  }
  function show(formula) {
    clear();
    const refs = references(formula), colour = new Map(), edges = new Map();
    for (const r of refs) if (!colour.has(r.text)) colour.set(r.text, COLORS[colour.size % COLORS.length]);
    for (const r of refs) {
      const {line: c, fill} = colour.get(r.text);
      for (let row = r.top; row <= r.bottom; row++) {
        for (let col = r.left; col <= r.right; col++) {
          const td = cells(letters(col) + row);
          if (!td) continue;
          const node = td.querySelector("button") || td;
          const list = edges.get(node) || [];
          if (row === r.top) list.push("inset 0 2px 0 " + c);
          if (row === r.bottom) list.push("inset 0 -2px 0 " + c);
          if (col === r.left) list.push("inset 2px 0 0 " + c);
          if (col === r.right) list.push("inset -2px 0 0 " + c);
          node.style.backgroundColor = fill;
          edges.set(node, list);
        }
      }
    }
    edges.forEach((list, node) => { node.style.boxShadow = list.join(","); marked.push(node); });
    bar.textContent = "";
    let last = 0;
    for (const r of refs) {
      bar.append(formula.slice(last, r.index));
      const span = document.createElement("span");
      span.textContent = r.text;
      span.style.color = colour.get(r.text).text;
      span.style.backgroundColor = colour.get(r.text).fill;
      bar.append(span);
      last = r.index + r.text.length;
    }
    bar.append(formula.slice(last));
  }
  return {show, clear};
}
