// Attestory Excel audit core for the browser.
//
// A JavaScript port of attestory.core (src/attestory/core) and of the parts of
// openpyxl it relies on: reading cells, shared and array formulas, defined
// names and dates, the formula tokenizer and the shared-formula translator.
// tests/test_js_parity.py runs both versions on the same workbooks and fails
// on any difference, so change them together.
//
// Runs in modern browsers and Node 18+ with no dependencies: it unzips with
// DecompressionStream, parses XML itself and hashes with Web Crypto.

// ---------------------------------------------------------------- formulas

export class TokenizerError extends Error {
  name = "TokenizerError";
}

const T = {
  LITERAL: "LITERAL", OPERAND: "OPERAND", FUNC: "FUNC", ARRAY: "ARRAY", PAREN: "PAREN",
  SEP: "SEP", OP_PRE: "OPERATOR-PREFIX", OP_IN: "OPERATOR-INFIX", OP_POST: "OPERATOR-POSTFIX",
  WSPACE: "WHITE-SPACE", TEXT: "TEXT", NUMBER: "NUMBER", LOGICAL: "LOGICAL", ERROR: "ERROR",
  RANGE: "RANGE", OPEN: "OPEN", CLOSE: "CLOSE", ARG: "ARG", ROW: "ROW",
};

// Python's float() accepts these spellings; openpyxl uses it to spot numbers.
const PY_FLOAT = /^\s*[+-]?(?:(?:\d(?:_?\d)*)?\.\d(?:_?\d)*(?:[eE][+-]?\d(?:_?\d)*)?|\d(?:_?\d)*\.?(?:[eE][+-]?\d(?:_?\d)*)?|inf(?:inity)?|nan)\s*$/i;

function token(value, type, subtype = "") {
  return {value, type, subtype};
}

function makeOperand(value) {
  let subtype;
  if (value.startsWith('"')) subtype = T.TEXT;
  else if (value.startsWith("#")) subtype = T.ERROR;
  else if (value === "TRUE" || value === "FALSE") subtype = T.LOGICAL;
  else subtype = PY_FLOAT.test(value) ? T.NUMBER : T.RANGE;
  return token(value, T.OPERAND, subtype);
}

function makeSubexp(value, func = false) {
  let type;
  if (func) type = T.FUNC;
  else if ("{}".includes(value)) type = T.ARRAY;
  else if ("()".includes(value)) type = T.PAREN;
  else type = T.FUNC;
  return token(value, type, ")}".includes(value) ? T.CLOSE : T.OPEN);
}

function closer(open) {
  return makeSubexp(open.type === T.ARRAY ? "}" : ")", open.type === T.FUNC);
}

const TOKEN_ENDERS = ",;}) +-*/^&=><%";
const ERROR_CODES = ["#NULL!", "#DIV/0!", "#VALUE!", "#REF!", "#NAME?", "#NUM!", "#N/A", "#GETTING_DATA"];
const STRING_RE = {'"': /^"(?:[^"]*"")*[^"]*"(?!")/, "'": /^'(?:[^']*'')*[^']*'(?!')/};
const SN_RE = /^[1-9](\.[0-9]+)?[Ee]$/;

/** Port of openpyxl.formula.Tokenizer; returns its items. */
export function tokenize(formula) {
  const items = [];
  const stack = [];
  let tok = [];
  let offset = 0;
  if (!formula) return items;
  if (formula[0] !== "=") return [token(formula, T.LITERAL)];
  offset = 1;
  const save = () => {
    if (tok.length) { items.push(makeOperand(tok.join(""))); tok = []; }
  };
  const assertEmpty = (canFollow = "") => {
    if (tok.length && !(canFollow && canFollow.includes(tok[tok.length - 1]))) {
      throw new TokenizerError(`Unexpected character at position ${offset} in '${formula}'`);
    }
  };
  const consumers = {
    string() {
      assertEmpty(":");
      const delim = formula[offset];
      const match = STRING_RE[delim].exec(formula.slice(offset));
      if (!match) throw new TokenizerError(`Reached end of formula while parsing in ${formula}`);
      if (delim === '"') items.push(makeOperand(match[0]));
      else tok.push(match[0]);
      return match[0].length;
    },
    brackets() {
      const rest = formula.slice(offset);
      const marks = [];
      for (let i = 0; i < rest.length; i++) {
        if (rest[i] === "[") marks.push([i, 1]);
        else if (rest[i] === "]") marks.push([i, -1]);
      }
      let open = 0;
      for (const [index, change] of marks) {
        open += change;
        if (open === 0) {
          tok.push(rest.slice(0, index + 1));
          return index + 1;
        }
      }
      throw new TokenizerError(`Encountered unmatched '[' in ${formula}`);
    },
    error() {
      assertEmpty("!");
      const rest = formula.slice(offset);
      for (const code of ERROR_CODES) {
        if (rest.startsWith(code)) {
          items.push(makeOperand(tok.join("") + code));
          tok = [];
          return code.length;
        }
      }
      throw new TokenizerError(`Invalid error code at position ${offset} in '${formula}'`);
    },
    whitespace() {
      items.push(token(formula[offset], T.WSPACE));
      return /^[ \n]+/.exec(formula.slice(offset))[0].length;
    },
    operator() {
      const two = formula.slice(offset, offset + 2);
      if (two === ">=" || two === "<=" || two === "<>") { items.push(token(two, T.OP_IN)); return 2; }
      const c = formula[offset];
      let t;
      if (c === "%") t = token("%", T.OP_POST);
      else if ("*/^&=><".includes(c)) t = token(c, T.OP_IN);
      else if (!items.length) t = token(c, T.OP_PRE);
      else {
        const prev = [...items].reverse().find((i) => i.type !== T.WSPACE);
        const infix = prev && (prev.subtype === T.CLOSE || prev.type === T.OP_POST || prev.type === T.OPERAND);
        t = token(c, infix ? T.OP_IN : T.OP_PRE);
      }
      items.push(t);
      return 1;
    },
    opener() {
      let t;
      if (formula[offset] === "{") { assertEmpty(); t = makeSubexp("{"); }
      else if (tok.length) { t = makeSubexp(tok.join("") + "("); tok = []; }
      else t = makeSubexp("(");
      items.push(t);
      stack.push(t);
      return 1;
    },
    closer() {
      const open = stack.pop();
      if (!open) throw new TokenizerError(`Mismatched ( and { pair in '${formula}'`);
      const t = closer(open);
      if (t.value !== formula[offset]) throw new TokenizerError(`Mismatched ( and { pair in '${formula}'`);
      items.push(t);
      return 1;
    },
    separator() {
      const c = formula[offset];
      let t;
      if (c === ";") t = token(";", T.SEP, T.ROW);
      else if (!stack.length || stack[stack.length - 1].type === T.PAREN) t = token(",", T.OP_IN);
      else t = token(",", T.SEP, T.ARG);
      items.push(t);
      return 1;
    },
  };
  const dispatch = {};
  for (const [chars, name] of [["\"'", "string"], ["[", "brackets"], ["#", "error"], [" \n", "whitespace"],
    ["+-*/^&=><%", "operator"], ["{(", "opener"], [")}", "closer"], [";,", "separator"]]) {
    for (const ch of chars) dispatch[ch] = consumers[name];
  }
  while (offset < formula.length) {
    const c = formula[offset];
    if ("+-".includes(c) && tok.length >= 1 && SN_RE.test(tok.join(""))) {
      tok.push(c);
      offset += 1;
      continue;
    }
    if (TOKEN_ENDERS.includes(c)) save();
    if (dispatch[c]) offset += dispatch[c]();
    else { tok.push(c); offset += 1; }
  }
  save();
  return items;
}

/** Port of attestory.core.formulas.normalize_formula. */
export function normalizeFormula(formula) {
  if (!formula || typeof formula !== "string" || !formula.startsWith("=")) return null;
  let tokens;
  try { tokens = tokenize(formula); } catch (error) {
    if (error instanceof TokenizerError) return formula;
    throw error;
  }
  const out = [];
  const isRangeEnd = (t, side) => t && (
    (t.type === T.PAREN && t.subtype === (side === "before" ? T.CLOSE : T.OPEN))
    || (t.type === T.OPERAND && t.subtype === T.RANGE));
  tokens.forEach((t, index) => {
    if (t.type === T.WSPACE) {
      const previous = tokens.slice(0, index).reverse().find((i) => i.type !== T.WSPACE);
      const following = tokens.slice(index + 1).find((i) => i.type !== T.WSPACE);
      if (previous && following && isRangeEnd(previous, "before") && isRangeEnd(following, "after")) out.push(" ");
      return;
    }
    out.push(t.type === T.OPERAND && t.subtype === T.TEXT ? t.value : t.value.toUpperCase());
  });
  return out.join("");
}

export const EXTERNAL_REFERENCE = /\[[^[\]]+\][^![\]]*!/;

export function hasExternalReference(formula) {
  let operands;
  try {
    operands = tokenize(formula).filter((t) => t.type === T.OPERAND && t.subtype === T.RANGE).map((t) => t.value);
  } catch (error) {
    if (!(error instanceof TokenizerError)) throw error;
    operands = [formula];
  }
  return operands.some((value) => EXTERNAL_REFERENCE.test(value));
}

// Column letters and the shared-formula translator (openpyxl.formula.translate).

function columnIndex(letters) {
  if (!/^[A-Za-z]{1,3}$/.test(letters)) throw new RangeError(`Invalid column ${letters}`);
  let index = 0;
  for (const ch of letters.toUpperCase()) index = index * 26 + (ch.charCodeAt(0) - 64);
  if (index > 18278) throw new RangeError(`Invalid column ${letters}`);
  return index;
}

function columnLetter(index) {
  if (!(index >= 1 && index <= 18278)) throw new RangeError(`Invalid column index ${index}`);
  let letters = "";
  while (index > 0) {
    const rem = (index - 1) % 26;
    letters = String.fromCharCode(65 + rem) + letters;
    index = Math.floor((index - 1) / 26);
  }
  return letters;
}

const COORD_RE = /^[$]?([A-Za-z]{1,3})[$]?(\d+)$/;

function coordinateToTuple(coordinate) {
  const m = COORD_RE.exec(coordinate);
  if (!m || !Number(m[2])) throw new RangeError(`Invalid cell coordinates (${coordinate})`);
  return [Number(m[2]), columnIndex(m[1])];
}

class TranslatorError extends Error {}

function translateRow(row, delta) {
  if (row.startsWith("$")) return row;
  const value = Number(row) + delta;
  if (value <= 0) throw new TranslatorError("Formula out of range");
  return String(value);
}

function translateCol(col, delta) {
  if (col.startsWith("$")) return col;
  try { return columnLetter(columnIndex(col) + delta); } catch { throw new TranslatorError("Formula out of range"); }
}

function translateRange(range, rdelta, cdelta) {
  let ws = "";
  let rest = range;
  const bang = range.lastIndexOf("!");
  if (bang >= 0) { ws = range.slice(0, bang + 1); rest = range.slice(bang + 1); }
  let m = /^(\$?[1-9][0-9]{0,6}):(\$?[1-9][0-9]{0,6})$/.exec(rest);
  if (m) return `${ws}${translateRow(m[1], rdelta)}:${translateRow(m[2], rdelta)}`;
  m = /^(\$?[A-Za-z]{1,3}):(\$?[A-Za-z]{1,3})$/.exec(rest);
  if (m) return `${ws}${translateCol(m[1], cdelta)}:${translateCol(m[2], cdelta)}`;
  if (rest.includes(":")) return ws + rest.split(":").map((p) => translateRange(p, rdelta, cdelta)).join(":");
  m = /^(\$?[A-Za-z]{1,3})(\$?[1-9][0-9]{0,6})$/.exec(rest);
  if (!m) return rest;
  return `${ws}${translateCol(m[1], cdelta)}${translateRow(m[2], rdelta)}`;
}

function translateFormula(formula, origin, dest) {
  const tokens = tokenize(formula);
  if (!tokens.length) return "";
  if (tokens[0].type === T.LITERAL) return tokens[0].value;
  let rdelta = 0;
  let cdelta = 0;
  if (dest) {
    const [row, col] = coordinateToTuple(dest);
    const [orow, ocol] = coordinateToTuple(origin);
    rdelta = row - orow;
    cdelta = col - ocol;
  }
  return "=" + tokens.map((t) => (t.type === T.OPERAND && t.subtype === T.RANGE
    ? translateRange(t.value, rdelta, cdelta) : t.value)).join("");
}

// ---------------------------------------------------------------- package

export class WorkbookReadError extends Error {
  name = "WorkbookReadError";
}

async function inflateRaw(bytes) {
  const stream = new Blob([bytes]).stream().pipeThrough(new DecompressionStream("deflate-raw"));
  return new Uint8Array(await new Response(stream).arrayBuffer());
}

/** Read a ZIP archive's entries into {name: () => Promise<Uint8Array>}. */
function readZip(bytes) {
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  let end = -1;
  for (let i = bytes.length - 22; i >= Math.max(0, bytes.length - 65557); i--) {
    if (view.getUint32(i, true) === 0x06054b50) { end = i; break; }
  }
  if (end < 0) throw new WorkbookReadError("Not a readable .xlsx workbook: File is not a zip file");
  const count = view.getUint16(end + 10, true);
  let offset = view.getUint32(end + 16, true);
  const decoder = new TextDecoder();
  const entries = new Map();
  for (let i = 0; i < count; i++) {
    if (view.getUint32(offset, true) !== 0x02014b50) {
      throw new WorkbookReadError("Not a readable .xlsx workbook: Bad zip directory");
    }
    const method = view.getUint16(offset + 10, true);
    const size = view.getUint32(offset + 20, true);
    const nameLength = view.getUint16(offset + 28, true);
    const extraLength = view.getUint16(offset + 30, true);
    const commentLength = view.getUint16(offset + 32, true);
    const local = view.getUint32(offset + 42, true);
    const name = decoder.decode(bytes.subarray(offset + 46, offset + 46 + nameLength));
    entries.set(name, async () => {
      const start = local + 30 + view.getUint16(local + 26, true) + view.getUint16(local + 28, true);
      const data = bytes.subarray(start, start + size);
      if (method === 0) return data;
      if (method === 8) return inflateRaw(data);
      throw new WorkbookReadError(`Not a readable .xlsx workbook: unsupported compression in ${name}`);
    });
    offset += 46 + nameLength + extraLength + commentLength;
  }
  return entries;
}

// A small XML parser: elements with local names, attributes and text.
const ENTITY = {lt: "<", gt: ">", amp: "&", quot: '"', apos: "'"};
function decode(text) {
  return text.replace(/&(#x[0-9a-fA-F]+|#\d+|lt|gt|amp|quot|apos);/g, (_, e) => (
    e[0] === "#" ? String.fromCodePoint(e[1] === "x" ? parseInt(e.slice(2), 16) : parseInt(e.slice(1), 10)) : ENTITY[e]));
}
const local = (name) => name.slice(name.indexOf(":") + 1);

function parseXml(text) {
  const root = {name: "#root", attrs: {}, children: [], text: ""};
  const stack = [root];
  const re = /<!--[\s\S]*?-->|<\?[\s\S]*?\?>|<!\[CDATA\[([\s\S]*?)\]\]>|<!DOCTYPE[^>]*>|<(\/?)([^\s>/]+)((?:\s+[^\s=/>]+\s*=\s*(?:"[^"]*"|'[^']*'))*)\s*(\/?)>|([^<]+)/g;
  const attrRe = /([^\s=/>]+)\s*=\s*(?:"([^"]*)"|'([^']*)')/g;
  let m;
  while ((m = re.exec(text))) {
    const top = stack[stack.length - 1];
    if (m[1] !== undefined) { top.text += m[1]; continue; }
    if (m[6] !== undefined) { top.text += decode(m[6]); continue; }
    if (m[3] === undefined) continue;
    if (m[2] === "/") { stack.pop(); continue; }
    const node = {name: local(m[3]), qname: m[3], attrs: {}, children: [], text: ""};
    let a;
    attrRe.lastIndex = 0;
    while ((a = attrRe.exec(m[4] || ""))) node.attrs[a[1]] = decode(a[2] ?? a[3]);
    top.children.push(node);
    if (m[5] !== "/") stack.push(node);
  }
  return root;
}

const child = (node, name) => node.children.find((c) => c.name === name);
const children = (node, name) => node.children.filter((c) => c.name === name);
const attr = (node, name) => {
  for (const [key, value] of Object.entries(node.attrs)) if (local(key) === name) return value;
  return undefined;
};

function joinPath(base, target) {
  const parts = (target.startsWith("/") ? target.slice(1) : `${base}/${target}`).split("/");
  const out = [];
  for (const part of parts) {
    if (part === "..") out.pop();
    else if (part && part !== ".") out.push(part);
  }
  return out.join("/");
}

// ---------------------------------------------------------------- dates

const DATE_BUILTINS = {14: "mm-dd-yy", 15: "d-mmm-yy", 16: "d-mmm", 17: "mmm-yy", 18: "h:mm AM/PM",
  19: "h:mm:ss AM/PM", 20: "h:mm", 21: "h:mm:ss", 22: "m/d/yy h:mm", 45: "mm:ss", 46: "[h]:mm:ss", 47: "mmss.0"};
const STRIP_RE = /".*?"|\[(?!hh?\]|mm?\]|ss?\])[^\]]*\]/g;
const TIMEDELTA_RE = /\[hh?\](:mm(:ss(\.0*)?)?)?|\[mm?\](:ss(\.0*)?)?|\[ss?\](\.0*)?/i;
const isDateFormat = (fmt) => fmt != null && /(?<![_\\])[dmhysDMHYS]/.test(fmt.split(";")[0].replace(STRIP_RE, ""));
const isTimedeltaFormat = (fmt) => fmt != null && TIMEDELTA_RE.test(fmt.split(";")[0]);

const pad = (n, w = 2) => String(n).padStart(w, "0");
function pyRound(x) {
  const r = Math.round(x);
  return Math.abs(x % 1) === 0.5 && r % 2 !== 0 ? r - 1 : r;
}
const DAY_MS = 86400000;

function isoDateTime(ms) {
  const d = new Date(ms);
  const year = d.getUTCFullYear();
  if (year < 1 || year > 9999) throw new RangeError("date out of range");
  const micro = d.getUTCMilliseconds() ? `.${pad(d.getUTCMilliseconds() * 1000, 6)}` : "";
  return `${pad(year, 4)}-${pad(d.getUTCMonth() + 1)}-${pad(d.getUTCDate())}T${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}:${pad(d.getUTCSeconds())}${micro}`;
}

/** openpyxl.utils.datetime.from_excel, as an isoformat() string. */
function fromExcel(value, mac) {
  const day = Math.floor(value);
  const fraction = value - day;
  const diff = pyRound(fraction * 86400 * 1000);
  if (value >= 0 && value < 1 && diff < DAY_MS) {
    const t = new Date(diff);
    const micro = t.getUTCMilliseconds() ? `.${pad(t.getUTCMilliseconds() * 1000, 6)}` : "";
    return `${pad(t.getUTCHours())}:${pad(t.getUTCMinutes())}:${pad(t.getUTCSeconds())}${micro}`;
  }
  const epoch = mac ? Date.UTC(1904, 0, 1) : Date.UTC(1899, 11, 30);
  const days = value > 0 && value < 60 && !mac ? day + 1 : day;
  return isoDateTime(epoch + days * DAY_MS + diff);
}

/** str(datetime.timedelta(days=value)) after openpyxl's millisecond rounding. */
function timedeltaText(value) {
  let micro = pyRound(value * 86400 * 1e6);
  if (micro % 1e6) micro = Math.floor(micro / 1e6) * 1e6 + pyRound((micro % 1e6) / 1000) * 1000;
  const days = Math.floor(micro / (DAY_MS * 1000));
  let rest = micro - days * DAY_MS * 1000;
  const us = rest % 1e6;
  rest = (rest - us) / 1e6;
  const text = `${Math.floor(rest / 3600)}:${pad(Math.floor(rest / 60) % 60)}:${pad(rest % 60)}${us ? `.${pad(us, 6)}` : ""}`;
  return days ? `${days} day${Math.abs(days) === 1 ? "" : "s"}, ${text}` : text;
}

function fromIso(text) {
  const m = /^(\d{4})-(\d\d)-(\d\d)(?:T(\d\d):(\d\d):(\d\d)(?:\.(\d+))?)?/.exec(text)
    || /^()()()(\d\d):(\d\d):(\d\d)(?:\.(\d+))?/.exec(text);
  if (!m) return text;
  const micro = m[7] ? `.${m[7].padEnd(6, "0").slice(0, 6)}` : "";
  if (!m[1]) return `${m[4]}:${m[5]}:${m[6]}${micro}`;
  if (!m[4]) return `${m[1]}-${m[2]}-${m[3]}`;
  return `${m[1]}-${m[2]}-${m[3]}T${m[4]}:${m[5]}:${m[6]}${micro}`;
}

// ---------------------------------------------------------------- workbook

export const SNAPSHOT_FORMAT = "attestory.workbook/1";
export const EXCEL_ERRORS = new Set(["#NULL!", "#DIV/0!", "#VALUE!", "#REF!", "#NAME?", "#NUM!", "#N/A",
  "#GETTING_DATA", "#SPILL!", "#CALC!", "#FIELD!", "#DATA!", "#BLOCKED!", "#UNKNOWN!", "#CONNECT!", "#BUSY!"]);
const UNINSPECTED_PARTS = [["xl/externalLinks/", "links to other workbooks"], ["xl/pivotTables/", "pivot tables"],
  ["xl/vbaProject.bin", "macros (VBA)"], ["xl/connections.xml", "data connections or queries"]];
const RESERVED_NAME = /^_xlnm\.(Print_Area|Print_Titles|Criteria|_FilterDatabase|Extract|Consolidate_Area|Sheet_Title)/;
const SHEETRANGE_RE = /^(?:'((?:[^']|'')*)'|([^'^ ^!]*))!([$]?([A-Za-z]{1,3})?[$]?(\d+)?(?::[$]?([A-Za-z]{1,3})?[$]?(\d+)?)?)/;
const ABSOLUTE_RE = /^[$]?([A-Za-z]{1,3})?[$]?(\d+)?(:[$]?([A-Za-z]{1,3})?[$]?(\d+)?)?$/;

function rangeCells(sheet, ref) {
  const m = ABSOLUTE_RE.exec(ref);
  if (!m) return null;
  const [, minCol, minRow, sep, maxCol, maxRow] = m;
  if (sep) {
    const cols = [minCol, maxCol];
    const rows = [minRow, maxRow];
    const ok = [...cols, ...rows].every(Boolean) || (cols.every(Boolean) && !rows.some(Boolean))
      || (rows.every(Boolean) && !cols.some(Boolean));
    if (!ok) return null;
  }
  if (!minCol || !minRow || (sep && (!maxCol || !maxRow))) return null;
  const c1 = columnIndex(minCol);
  const r1 = Number(minRow);
  const c2 = maxCol ? columnIndex(maxCol) : c1;
  const r2 = maxRow ? Number(maxRow) : r1;
  const out = [];
  for (let r = r1; r <= r2; r++) for (let c = c1; c <= c2; c++) out.push(`${sheet}!${columnLetter(c)}${r}`);
  return out;
}

function describeName(text) {
  if (EXTERNAL_REFERENCE.test(text)) return {status: "external", refers_to: text};
  let cells = [];
  try {
    const tokens = tokenize(`=${text}`);
    if (tokens.length && tokens[0].type === T.OPERAND && tokens[0].subtype === T.RANGE) {
      for (const part of tokens) {
        if (part.subtype !== T.RANGE) continue;
        const m = SHEETRANGE_RE.exec(part.value);
        if (!m) return {status: "unsupported", refers_to: text};
        const found = rangeCells(m[2] || m[1] || "", m[3]);
        if (!found) return {status: "unsupported", refers_to: text};
        cells.push(...found);
      }
    }
  } catch {
    return {status: "unsupported", refers_to: text};
  }
  if (cells.length === 1) return {status: "single", location: cells[0]};
  if (cells.length) return {status: "range", locations: [...new Set(cells)].sort()};
  return {status: "unsupported", refers_to: text};
}

function textContent(node) {
  // openpyxl Text.content: the plain <t> plus each run's <t>; phonetic runs are skipped.
  const parts = [];
  const plain = child(node, "t");
  if (plain) parts.push(plain.text);
  for (const run of children(node, "r")) {
    const t = child(run, "t");
    if (t) parts.push(t.text);
  }
  return parts.join("");
}

function cast(raw, type, style, ctx) {
  // openpyxl WorkSheetParser.parse_cell for a stored value.
  if (type === "n") {
    const number = Number(raw);
    if (ctx.dateStyles.has(style)) {
      if (ctx.timedeltaStyles.has(style)) return {value: timedeltaText(number), type: "text"};
      try { return {value: fromExcel(number, ctx.mac), type: "date"}; } catch { return {value: "#VALUE!", type: "error"}; }
    }
    return {value: number, type: "number"};
  }
  if (type === "s") return {value: ctx.strings[Number(raw)], type: "text"};
  if (type === "b") return {value: Boolean(Number(raw)), type: "bool"};
  if (type === "str") return {value: raw, type: "text"};
  if (type === "d") return {value: fromIso(raw), type: "date"};
  if (type === "e") return {value: raw, type: "error"};
  return {value: raw, type: "text"};
}

function classify(result) {
  // attestory.core.workbook._value
  if (result.value == null) return [null, "empty"];
  if (result.type === "error" || (typeof result.value === "string" && EXCEL_ERRORS.has(result.value))) {
    return [String(result.value), "error"];
  }
  return [result.value, result.type];
}

function readSheet(root, ctx) {
  const cells = [];
  const shared = new Map();
  const data = child(root, "sheetData");
  if (!data) return cells;
  let rowCounter = 0;
  for (const row of children(data, "row")) {
    rowCounter = row.attrs.r ? Math.trunc(Number(row.attrs.r)) : rowCounter + 1;
    let colCounter = 0;
    for (const c of children(row, "c")) {
      let rowIndex;
      let col;
      let coordinate = c.attrs.r;
      if (coordinate) {
        [rowIndex, col] = coordinateToTuple(coordinate);
      } else {
        rowIndex = rowCounter;
        col = colCounter + 1;
        coordinate = `${columnLetter(col)}${rowIndex}`;
      }
      colCounter = col;
      const type = c.attrs.t || "n";
      const style = Number(c.attrs.s || 0);
      const v = child(c, "v");
      const raw = type === "inlineStr" ? null : (v && v.text) || null;
      let stored = null;
      if (raw !== null) stored = cast(raw, type, style, ctx);
      else if (type === "inlineStr" && child(c, "is")) stored = {value: textContent(child(c, "is")), type: "text"};

      let formula = null;
      let kind = null;
      const f = child(c, "f");
      if (f) {
        const ft = f.attrs.t;
        let text = "=" + f.text;
        if (ft === "array") { kind = "array"; formula = text; }
        else if (ft === "dataTable") {
          kind = "data_table";
          formula = `=TABLE(${[f.attrs.r1, f.attrs.r2].filter(Boolean).join(",")})`;
        } else {
          if (ft === "shared") {
            const si = f.attrs.si;
            if (shared.has(si)) text = translateFormula(shared.get(si).formula, shared.get(si).origin, c.attrs.r);
            else if (text !== "=") shared.set(si, {formula: text, origin: c.attrs.r});
          }
          kind = "normal";
          formula = text;
        }
      } else if (stored && typeof stored.value === "string" && stored.value.startsWith("=")) {
        // openpyxl reads any text starting with "=" as a formula.
        kind = "normal";
        formula = stored.value;
        stored = {...stored};
      }
      if (formula === null && (!stored || stored.value == null)) continue;
      cells.push({row: rowIndex, col, coordinate, formula, kind, stored});
    }
  }
  return cells;
}

async function sha256Hex(bytes) {
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

/** Port of attestory.core.read_workbook: bytes -> snapshot. */
export async function readWorkbook(input) {
  const bytes = input instanceof Uint8Array ? input : new Uint8Array(input);
  const entries = readZip(bytes);
  const decoder = new TextDecoder();
  const xml = async (name) => {
    const entry = entries.get(name);
    if (!entry) return null;
    return parseXml(decoder.decode(await entry()));
  };
  const rels = async (part) => {
    const slash = part.lastIndexOf("/");
    const doc = await xml(`${part.slice(0, slash + 1)}_rels/${part.slice(slash + 1)}.rels`);
    const map = new Map();
    for (const r of doc ? children(doc.children[0] || doc, "Relationship") : []) {
      map.set(r.attrs.Id, {target: joinPath(part.slice(0, slash), r.attrs.Target), type: r.attrs.Type || ""});
    }
    return map;
  };
  const top = await rels("");
  const officeDocument = [...top.values()].find((r) => r.type.endsWith("/officeDocument"));
  const bookPart = officeDocument ? officeDocument.target : "xl/workbook.xml";
  const book = await xml(bookPart);
  if (!book || !book.children.length) {
    throw new WorkbookReadError(`Not a readable .xlsx workbook: "There is no item named '${bookPart}' in the archive"`);
  }
  const workbook = book.children[0];
  const bookRels = await rels(bookPart);
  const byType = (suffix) => [...bookRels.values()].find((r) => r.type.endsWith(suffix));

  const strings = [];
  const sst = byType("/sharedStrings") && await xml(byType("/sharedStrings").target);
  if (sst) for (const si of children(sst.children[0], "si")) strings.push(textContent(si).replaceAll("x005F_", ""));

  const dateStyles = new Set();
  const timedeltaStyles = new Set();
  const styles = byType("/styles") && await xml(byType("/styles").target);
  if (styles) {
    const sheet = styles.children[0];
    const custom = new Map();
    for (const fmt of children(child(sheet, "numFmts") || {children: []}, "numFmt")) {
      custom.set(Number(fmt.attrs.numFmtId), fmt.attrs.formatCode);
    }
    children(child(sheet, "cellXfs") || {children: []}, "xf").forEach((xf, index) => {
      const id = Number(xf.attrs.numFmtId || 0);
      const fmt = custom.has(id) ? custom.get(id) : DATE_BUILTINS[id] ?? null;
      if (isDateFormat(fmt)) dateStyles.add(index);
      if (isTimedeltaFormat(fmt)) timedeltaStyles.add(index);
    });
  }
  const props = child(workbook, "workbookPr");
  const mac = !!props && ["1", "true"].includes(props.attrs.date1904);
  const ctx = {strings, dateStyles, timedeltaStyles, mac};

  const allSheets = children(child(workbook, "sheets") || {children: []}, "sheet").map((s) => {
    const rel = bookRels.get(attr(s, "id"));
    return {name: s.attrs.name, rel};
  });
  const worksheets = allSheets.filter((s) => s.rel && !s.rel.type.endsWith("/chartsheet"));
  const order = new Map(worksheets.map((s, i) => [s.name, i]));

  const cells = new Map();
  const external = new Set();
  for (const sheet of worksheets) {
    const doc = await xml(sheet.rel.target);
    if (!doc) continue;
    for (const cell of readSheet(doc.children[0], ctx)) {
      const key = `${sheet.name}!${cell.coordinate}`;
      let value;
      let valueType;
      let normalized = null;
      if (cell.formula !== null) {
        [value, valueType] = cell.stored ? classify(cell.stored) : [null, "empty"];
        normalized = normalizeFormula(cell.formula);
        if (cell.kind !== "normal" && normalized) normalized = `{${normalized}}`;
        if (hasExternalReference(cell.formula)) external.add(key);
      } else {
        [value, valueType] = classify(cell.stored);
      }
      cells.set(key, {
        formula: cell.formula,
        formula_kind: cell.formula !== null ? cell.kind : null,
        normalized_formula: cell.formula !== null ? normalized : null,
        value,
        value_type: valueType,
        _sort: [order.get(sheet.name), sheet.name, cell.row, cell.col],
      });
    }
  }

  const definedNames = {};
  for (const d of children(child(workbook, "definedNames") || {children: []}, "definedName")) {
    const name = d.attrs.name;
    const text = d.text;
    if (d.attrs.localSheetId === undefined) {
      if (["_xlnm.Print_Titles", "_xlnm.Print_Area", "_xlnm._FilterDatabase"].includes(name)) continue;
      definedNames[name] = describeName(text);
    } else {
      const sheet = allSheets[Number(d.attrs.localSheetId)];
      if (!sheet || !order.has(sheet.name) || RESERVED_NAME.test(name)) continue;
      definedNames[`${sheet.name}!${name}`] = describeName(text);
    }
  }
  for (const [name, info] of Object.entries(definedNames)) if (info.status === "external") external.add(`name:${name}`);

  const sortKey = (key) => cells.get(key)?._sort ?? fallbackSort(key, order);
  const ordered = [...cells.keys()].sort((a, b) => compareKeys(sortKey(a), sortKey(b)));
  const snapshotCells = {};
  for (const key of ordered) {
    const {_sort, ...cell} = cells.get(key);
    snapshotCells[key] = cell;
  }
  const names = [...entries.keys()];
  return {
    format: SNAPSHOT_FORMAT,
    sha256: await sha256Hex(bytes),
    sheets: worksheets.map((s) => s.name),
    cells: snapshotCells,
    defined_names: definedNames,
    external_references: [...external].sort((a, b) => compareKeys(sortKey(a), sortKey(b))),
    uninspected: [...new Set(UNINSPECTED_PARTS.filter(([p]) => names.some((n) => n.startsWith(p))).map(([, l]) => l))].sort(),
  };
}

function fallbackSort(location, order) {
  const bang = location.lastIndexOf("!");
  const sheet = bang >= 0 ? location.slice(0, bang) : "";
  const ref = location.slice(bang + 1);
  const m = COORD_RE.exec(ref);
  if (m && Number(m[2])) return [order.has(sheet) ? order.get(sheet) : order.size, sheet, Number(m[2]), columnIndex(m[1])];
  return [order.size + 1, location, 0, 0];
}

function compareKeys(a, b) {
  for (let i = 0; i < a.length; i++) {
    if (a[i] < b[i]) return -1;
    if (a[i] > b[i]) return 1;
  }
  return 0;
}

// ---------------------------------------------------------------- python-style text

function commas(digits) {
  return digits.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
}

/** Python repr() of a float. */
function floatRepr(x) {
  if (Number.isNaN(x)) return "nan";
  if (!Number.isFinite(x)) return x > 0 ? "inf" : "-inf";
  if (x === 0) return Object.is(x, -0) ? "-0.0" : "0.0";
  const [mantissa, exp] = x.toExponential().split("e");
  const e = Number(exp);
  const sign = mantissa.startsWith("-") ? "-" : "";
  const digits = mantissa.replace("-", "").replace(".", "");
  if (e < -4 || e >= 16) {
    const m = digits.length > 1 ? `${digits[0]}.${digits.slice(1)}` : digits;
    return `${sign}${m}e${e < 0 ? "-" : "+"}${pad(Math.abs(e))}`;
  }
  let intPart;
  let frac;
  if (e >= 0) {
    intPart = digits.slice(0, e + 1).padEnd(e + 1, "0");
    frac = digits.slice(e + 1) || "0";
  } else {
    intPart = "0";
    frac = "0".repeat(-e - 1) + digits;
  }
  return `${sign}${intPart}.${frac}`;
}

/** f"{value:,}" for a Python float. */
function floatComma(x) {
  const repr = floatRepr(x);
  if (!/^-?\d+\.\d+$/.test(repr)) return repr;
  const [i, f] = repr.split(".");
  const sign = i.startsWith("-") ? "-" : "";
  return `${sign}${commas(i.replace("-", ""))}.${f}`;
}

/** f"{value:,}" for a number from rules (whole numbers read as ints). */
function numberComma(x) {
  if (typeof x === "number" && Number.isInteger(x)) return (x < 0 ? "-" : "") + commas(String(Math.abs(x)));
  return floatComma(Number(x));
}

function pyStr(value) {
  if (value === null || value === undefined) return "None";
  if (value === true) return "True";
  if (value === false) return "False";
  if (typeof value === "number") return Number.isInteger(value) ? String(value) : floatRepr(value);
  return String(value);
}

function pyReprStr(text) {
  const quote = text.includes("'") && !text.includes('"') ? '"' : "'";
  const body = [...text].map((ch) => {
    if (ch === "\\") return "\\\\";
    if (ch === quote) return `\\${quote}`;
    if (ch === "\n") return "\\n";
    if (ch === "\r") return "\\r";
    if (ch === "\t") return "\\t";
    const code = ch.codePointAt(0);
    if (code < 32 || code === 127) return `\\x${pad(code.toString(16))}`;
    return ch;
  }).join("");
  return quote + body + quote;
}

// ---------------------------------------------------------------- locations

const CELL_RE = /^\$?([A-Za-z]{1,3})\$?([1-9][0-9]*)$/;

export function splitSheet(reference) {
  const bang = reference.lastIndexOf("!");
  if (bang < 0) return [null, reference.trim()];
  let sheet = reference.slice(0, bang).trim();
  const rest = reference.slice(bang + 1).trim();
  if (sheet.length >= 2 && sheet[0] === "'" && sheet[sheet.length - 1] === "'") {
    sheet = sheet.slice(1, -1).replaceAll("''", "'");
  }
  return [sheet, rest];
}

export function normalizeCell(reference) {
  const [sheet, ref] = splitSheet(reference);
  const m = CELL_RE.exec(ref);
  if (sheet === null || !m) return null;
  return `${sheet}!${m[1].toUpperCase()}${m[2]}`;
}

const fold = (text) => text.toLowerCase();

function resolve(reference, sheets, definedNames) {
  const cell = normalizeCell(reference);
  if (cell !== null) {
    const bang = cell.lastIndexOf("!");
    const sheet = cell.slice(0, bang);
    const canonical = sheets.find((n) => fold(n) === fold(sheet)) ?? sheet;
    return [`${canonical}!${cell.slice(bang + 1)}`, null];
  }
  const [sheet, name] = splitSheet(reference);
  const folded = new Map();
  for (const key of Object.keys(definedNames)) folded.set(fold(key), key);
  let keys;
  if (sheet !== null) {
    keys = [`${sheet}!${name}`, name].filter((c) => folded.has(fold(c))).map((c) => folded.get(fold(c))).slice(0, 1);
  } else if (folded.has(fold(name))) {
    keys = [folded.get(fold(name))];
  } else {
    keys = [...folded].filter(([lowered]) => lowered.includes("!")
      && lowered.slice(lowered.lastIndexOf("!") + 1) === fold(name)).map(([, original]) => original);
  }
  if (!keys.length) return [null, `There is no cell or name called ${pyReprStr(reference)} in this workbook.`];
  if (keys.length > 1) {
    return [null, `The name ${pyReprStr(reference)} is defined on several sheets; write it as 'Sheet name'!Name.`];
  }
  const info = definedNames[keys[0]];
  if (info.status === "single") return [info.location, null];
  if (info.status === "range") {
    return [null, `The name ${pyReprStr(reference)} covers ${info.locations.length} cells; rules need a name that refers to one cell.`];
  }
  if (info.status === "external") return [null, `The name ${pyReprStr(reference)} refers to another workbook.`];
  return [null, `The name ${pyReprStr(reference)} isn't a simple cell reference.`];
}

// ---------------------------------------------------------------- messages

const upperFirst = (text) => text.slice(0, 1).toUpperCase() + text.slice(1);

function place(location) {
  const [sheet, ref] = splitSheet(location);
  return sheet === null ? location : `cell ${ref} on the ${sheet} sheet`;
}

function show(value, valueType) {
  if (valueType === "empty" || value === null || value === undefined) return "nothing";
  if (valueType === "text") return `the text "${value}"`;
  if (typeof value === "number") return Number.isInteger(value) ? numberComma(value) : floatComma(value);
  return pyStr(value);
}

function describe(kind, location, data) {
  const where = place(location);
  const before = data.before || {};
  const after = data.after || {};
  const get = (obj, key) => pyStr(obj[key]);
  switch (kind) {
    case "formula_replaced":
      return ["Formula replaced by a typed value",
        `${upperFirst(where)} used to calculate its value with ${get(before, "formula")}. It now holds the fixed value ${show(after.value, after.value_type)}, so it won't update when its inputs change, even if the number looks right today.`,
        "Put the formula back, or confirm with the workbook's owner that a fixed value is intended."];
    case "formula_removed":
      return ["Formula deleted", `${upperFirst(where)} had the formula ${get(before, "formula")}. It is now empty.`,
        "Put the formula back, or confirm the deletion was intended."];
    case "new_error":
      return [`New ${get(after, "value")} error`,
        `${upperFirst(where)} now shows ${get(after, "value")}${after.formula ? ` (formula ${after.formula})` : ""}. It didn't before the edit.`,
        "Fix the formula or the cells it refers to."];
    case "existing_error":
      return [`Existing ${get(after, "value")} error`,
        `${upperFirst(where)} shows ${get(after, "value")}. It already did before the edit, so the edit didn't cause it.`,
        "No action needed for this check; fix it if the error isn't intended."];
    case "formula_changed":
      return ["Formula changed", `${upperFirst(where)} changed from ${get(before, "formula")} to ${get(after, "formula")}.`,
        "Check that the new formula covers the right cells and is intended."];
    case "formula_added":
      return ["Formula added", `${upperFirst(where)} now has the formula ${get(after, "formula")}.`, "Check the new formula is intended."];
    case "value_changed": {
      const what = after.formula ? "calculated value" : "value";
      let note = "";
      if (![undefined, null, "empty"].includes(before.value_type)
        && ![undefined, null, "empty", before.value_type].includes(after.value_type)) {
        note = ` It also changed from a ${before.value_type} to a ${after.value_type}, which formulas may treat differently.`;
      }
      return ["Value changed",
        `The ${what} in ${where} changed from ${show(before.value, before.value_type)} to ${show(after.value, after.value_type)}.${note}`,
        "Check the change is intended."];
    }
    case "not_calculated": {
      const count = data.count ?? 1;
      return ["Formulas without calculated results",
        `${count} formula${count !== 1 ? "s have" : " has"} no saved result, which happens when a file is saved by a script instead of Excel. Without results, Attestory can't check them for errors or test rules on them.`,
        "Open the workbook in Excel or LibreOffice, save it, and check again."];
    }
    case "rule_failed":
      return ["Rule not met", `${pyStr(data.rule_label)}: ${pyStr(data.reason)}`,
        "Fix the workbook, or update the rule if the requirement has changed."];
    case "rule_not_checked":
      return ["Rule couldn't be checked", `${pyStr(data.rule_label)}: ${pyStr(data.reason)}`,
        "Fix the rule or the workbook so the rule can run."];
    case "no_baseline":
      return ["No original to compare with",
        "Attestory doesn't have the workbook as it was before the edit, so it can't tell what changed. It still checked the edited file for errors and rules.",
        "Check the original and the edited workbook together."];
    default:
      return [upperFirst(kind.replaceAll("_", " ").toLowerCase()), pyStr(data.reason ?? ""), ""];
  }
}

// ---------------------------------------------------------------- audit

const BLOCKING = "blocking";
const REVIEW = "review";
const INFO = "info";
const NO_CELL = {formula: null, formula_kind: null, normalized_formula: null, value: null, value_type: "empty"};
const isFormula = (cell) => cell.formula !== null && cell.formula !== undefined;
const uncalculated = (cell) => isFormula(cell) && cell.value_type === "empty";
const count = (n, singular, plural) => `${n} ${n === 1 ? singular : plural}`;

function state(cell) {
  const s = {value: cell.value, value_type: cell.value_type};
  if (cell.formula) s.formula = cell.formula;
  return s;
}

function finding(kind, location, severity, data = {}) {
  const [title, explanation, nextStep] = describe(kind, location, data);
  const f = {kind, location, severity, title, explanation, next_step: nextStep};
  if (data.before) f.before = data.before;
  if (data.after) f.after = data.after;
  if (data.locations) f.locations = data.locations;
  return f;
}

function compare(baseline, candidate) {
  const findings = [];
  const keys = [...Object.keys(baseline.cells), ...Object.keys(candidate.cells).filter((k) => !(k in baseline.cells))];
  for (const location of keys) {
    const old = baseline.cells[location] ?? NO_CELL;
    const now = candidate.cells[location] ?? NO_CELL;
    const before = state(old);
    const after = state(now);
    if (isFormula(old)) {
      if (!isFormula(now)) {
        findings.push(finding(now.value_type === "empty" ? "formula_removed" : "formula_replaced", location, BLOCKING, {before, after}));
        continue;
      }
      if ((old.normalized_formula || old.formula) !== (now.normalized_formula || now.formula)) {
        findings.push(finding("formula_changed", location, REVIEW, {before, after}));
        continue;
      }
    } else if (isFormula(now)) {
      findings.push(finding("formula_added", location, INFO, {before, after}));
      continue;
    }
    if (!(old.value_type === now.value_type && old.value === now.value) && !uncalculated(now)) {
      findings.push(finding("value_changed", location, INFO, {before, after}));
    }
  }
  return findings;
}

function errors(baseline, candidate) {
  const out = [];
  for (const [location, cell] of Object.entries(candidate.cells)) {
    if (cell.value_type !== "error") continue;
    const old = baseline ? baseline.cells[location] : undefined;
    const existing = old !== undefined && old.value_type === "error" && old.value === cell.value;
    const data = {after: state(cell)};
    if (old) data.before = state(old);
    out.push(finding(existing ? "existing_error" : "new_error", location, existing ? INFO : BLOCKING, data));
  }
  return out;
}

function applies(entry, artifact) {
  const target = entry.file;
  if (target === undefined || target === null || artifact === null || artifact === undefined) return true;
  let t = String(target).replaceAll("\\", "/");
  if (t.startsWith("./")) t = t.slice(2);
  const a = artifact.replaceAll("\\", "/");
  return t === a || (!t.includes("/") && a.slice(a.lastIndexOf("/") + 1) === t);
}

function isClose(a, b, absTol) {
  return Math.abs(a - b) <= Math.max(1e-12 * Math.max(Math.abs(a), Math.abs(b)), absTol);
}

function evaluateRules(rules, candidate, artifact) {
  const checks = [];
  const findings = [];
  const result = (label, location, status, reason = "") => {
    checks.push({id: "rule", label, status, required: true, detail: reason});
    if (status === "failed") findings.push(finding("rule_failed", location, BLOCKING, {rule_label: label, reason}));
    else if (status === "incomplete") findings.push(finding("rule_not_checked", location, BLOCKING, {rule_label: label, reason}));
  };
  const locate = (reference) => {
    if (typeof reference !== "string" || !reference.trim()) return [null, null, "The rule has no cell or name."];
    const [location, problem] = resolve(reference, candidate.sheets, candidate.defined_names);
    if (problem) return [null, null, problem];
    return [location, candidate.cells[location] ?? NO_CELL, null];
  };
  for (let entry of rules.must_be_formula || []) {
    entry = entry && typeof entry === "object" && !Array.isArray(entry) ? entry : {location: entry};
    if (!applies(entry, artifact)) continue;
    const reference = entry.location;
    const label = `${pyStr(reference)} must stay a formula`;
    const [location, cell, problem] = locate(reference);
    if (problem) result(label, pyStr(reference), "incomplete", problem);
    else if (!isFormula(cell)) result(label, location, "failed", "the cell no longer contains a formula.");
    else result(label, location, "passed");
  }
  const assertions = (rules.assertions && rules.assertions.length ? rules.assertions : rules.numeric_assertions) || [];
  for (const entry of assertions) {
    if (!entry || typeof entry !== "object" || Array.isArray(entry)) {
      result("Assertion", "rules", "incomplete", "Each assertion must be a mapping.");
      continue;
    }
    if (!applies(entry, artifact)) continue;
    const reference = entry.location;
    const label = entry.description || `${pyStr(reference)} must meet its limits`;
    const [location, cell, problem] = locate(reference);
    if (problem) { result(label, pyStr(reference), "incomplete", problem); continue; }
    if (uncalculated(cell)) { result(label, location, "incomplete", "the formula has no calculated result."); continue; }
    if (isFormula(cell) && candidate.external_references.includes(location)) {
      result(label, location, "incomplete", "the value comes from another workbook.");
      continue;
    }
    if (cell.value_type !== "number") {
      result(label, location, "failed", `the cell holds ${cell.value_type !== "empty" ? cell.value_type : "nothing"}, not a number.`);
      continue;
    }
    const value = Number(cell.value);
    const problems = [];
    if ("min_value" in entry && value < Number(entry.min_value)) {
      problems.push(`${floatComma(value)} is below the minimum ${numberComma(entry.min_value)}`);
    }
    if ("max_value" in entry && value > Number(entry.max_value)) {
      problems.push(`${floatComma(value)} is above the maximum ${numberComma(entry.max_value)}`);
    }
    if ("equals" in entry) {
      const tolerance = Number(entry.tolerance ?? 0);
      if (!isClose(value, Number(entry.equals), Math.max(tolerance, 1e-9))) {
        problems.push(`${floatComma(value)} doesn't equal ${numberComma(entry.equals)}`);
      }
    }
    result(label, location, problems.length ? "failed" : "passed", problems.join("; "));
  }
  if (rules.cross_file_checks && (!Array.isArray(rules.cross_file_checks) || rules.cross_file_checks.length)) {
    checks.push({id: "cross_file_checks", label: "Cross-file checks", status: "incomplete", required: true,
      detail: "Checks across several files aren't run when auditing one workbook."});
    findings.push(finding("rule_not_checked", "rules", BLOCKING, {rule_label: "Cross-file checks",
      reason: "checks across several files aren't run when auditing one workbook."}));
  }
  return [checks, findings];
}

const INCOMPLETE_REASONS = {
  baseline: "the original workbook wasn't provided, so changes couldn't be compared",
  no_new_errors: "some formulas have no calculated results; open and save the file in Excel, then check again",
  rule: "a rule couldn't be checked",
  cross_file_checks: "checks across several files can't run on one workbook",
};

function headline(outcome, checks, findings) {
  if (outcome === "FAIL") {
    const problems = findings.filter((f) => f.severity === BLOCKING
      && !["not_calculated", "rule_not_checked", "no_baseline"].includes(f.kind)).length;
    return problems === 1 ? "1 problem found. Review it before sharing this workbook."
      : `${problems} problems found. Review them before sharing this workbook.`;
  }
  if (outcome === "INCOMPLETE") {
    const reasons = [];
    for (const c of checks) {
      const reason = INCOMPLETE_REASONS[c.id];
      if (reason && c.required && c.status === "incomplete" && !reasons.includes(reason)) reasons.push(reason);
    }
    return `Not fully checked: ${reasons.join("; ")}.`;
  }
  const reviews = findings.filter((f) => f.severity === REVIEW).length;
  if (reviews) return `No problems found. ${reviews} formula ${reviews === 1 ? "change" : "changes"} to look over.`;
  return "No problems found in the checks that ran.";
}

/** Port of attestory.core.audit: returns the same dict as AuditReport.to_dict(). */
export function audit(baseline, candidate, rules = null, {artifact = null} = {}) {
  const findings = [];
  const checks = [];
  if (!baseline) {
    checks.push({id: "baseline", label: "Original available for comparison", status: "incomplete", required: true,
      detail: "No original workbook was provided."});
    checks.push({id: "formulas_kept", label: "No formulas replaced or deleted", status: "incomplete", required: true,
      detail: "Needs the original workbook."});
    findings.push(finding("no_baseline", "workbook", BLOCKING));
  } else {
    checks.push({id: "baseline", label: "Original available for comparison", status: "passed", required: true, detail: ""});
    const comparison = compare(baseline, candidate);
    const broken = comparison.filter((f) => f.severity === BLOCKING);
    checks.push({id: "formulas_kept", label: "No formulas replaced or deleted", status: broken.length ? "failed" : "passed",
      required: true, detail: broken.length ? `${count(broken.length, "formula was", "formulas were")} replaced or deleted.` : ""});
    findings.push(...comparison);
  }
  const errorFindings = errors(baseline, candidate);
  findings.push(...errorFindings);
  const newErrors = errorFindings.filter((f) => f.kind === "new_error");
  const missing = Object.entries(candidate.cells).filter(([, c]) => uncalculated(c)).map(([k]) => k);
  let status = "passed";
  let detail = "";
  if (newErrors.length) { status = "failed"; detail = `${count(newErrors.length, "new error", "new errors")}.`; }
  else if (missing.length) { status = "incomplete"; detail = `${count(missing.length, "formula has", "formulas have")} no result.`; }
  checks.push({id: "no_new_errors", label: "No new Excel errors", status, required: true, detail});
  if (missing.length) findings.push(finding("not_calculated", missing[0], BLOCKING, {count: missing.length, locations: missing}));

  const [ruleChecks, ruleFindings] = evaluateRules(rules || {}, candidate, artifact);
  checks.push(...ruleChecks);
  findings.push(...ruleFindings);

  const required = checks.filter((c) => c.required);
  const outcome = required.some((c) => c.status === "failed") ? "FAIL"
    : required.some((c) => c.status === "incomplete") ? "INCOMPLETE" : "PASS";
  const notInspected = [...candidate.uninspected];
  if (candidate.external_references.length) {
    notInspected.push(`values that come from other workbooks (${count(candidate.external_references.length, "reference", "references")})`);
  }
  notInspected.push("whether formulas are financially correct; only the checks listed ran");
  const rank = {[BLOCKING]: 0, [REVIEW]: 1, [INFO]: 2};
  return {
    outcome,
    passed: outcome === "PASS",
    headline: headline(outcome, checks, findings),
    baseline_sha256: baseline ? baseline.sha256 : null,
    candidate_sha256: candidate.sha256,
    findings: findings.map((f, i) => [f, i]).sort((a, b) => rank[a[0].severity] - rank[b[0].severity] || a[1] - b[1]).map(([f]) => f),
    checks,
    not_inspected: notInspected,
  };
}

/** Read and audit two workbooks; original may be null. */
export async function auditFiles(original, edited, rules = null, options = {}) {
  const baseline = original && original.byteLength ? await readWorkbook(original) : null;
  return audit(baseline, await readWorkbook(edited), rules, options);
}
