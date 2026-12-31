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

// Port of attestory.core.memo.TextCache: results for text keys, the least
// recently used dropped once the keys' total length passes the budget, so a
// workbook of long formulas (thousands of tokens each, ~150 KB) can't fill
// the heap. A result for a key longer than the budget isn't kept.
const TEXT_CACHE_BUDGET = 4_000_000;

export class TextCache {
  constructor(budget = TEXT_CACHE_BUDGET) { this.budget = budget; this.size = 0; this.items = new Map(); }
  get(key, compute) {
    if (typeof key !== "string") return compute(key);
    if (this.items.has(key)) {
      const value = this.items.get(key);
      this.items.delete(key);  // a Map keeps insertion order: move to the end
      this.items.set(key, value);
      return value;
    }
    const value = compute(key);
    if (key.length <= this.budget) {
      this.items.set(key, value);
      this.size += key.length;
      for (const old of this.items.keys()) {
        if (this.size <= this.budget) break;
        this.items.delete(old);
        this.size -= old.length;
      }
    }
    return value;
  }
  clear() { this.items.clear(); this.size = 0; }
}

// Port of attestory.core.formulas.tokenize: each formula text is tokenized
// once. The arrays are shared (frozen); a TokenizerError is thrown again.
const TOKEN_CACHE = new TextCache();

// Emptied when a check ends: the desktop app keeps running between checks.
function forgetTokens() {
  TOKEN_CACHE.clear();
  BOX_CACHE.clear();
  RELATIVE_CACHE.clear();
  LET_CACHE.clear();
}

/** openpyxl.formula.Tokenizer's items, worked out once per formula text. */
export function tokenize(formula) {
  const cached = (activeSyntax?.tokens ?? TOKEN_CACHE).get(formula, (text) => {
    try { return Object.freeze(tokenizeOnce(text)); } catch (error) {
      if (!(error instanceof TokenizerError)) throw error;
      return error;
    }
  });
  if (cached instanceof TokenizerError) throw cached;
  return cached;
}

/** Port of openpyxl.formula.Tokenizer; returns its items. */
function tokenizeOnce(formula) {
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
// Port of attestory.core.formulas._PLAIN_FORMULA: formulas without text,
// spaces, arrays, brackets or error codes normalize to their uppercase.
const PLAIN_FORMULA = /^=[A-Za-z0-9$:!._,+\-*/^&=<>%()]*$/;

// Port of attestory.core.formulas._SHEET_ON_BOTH_ENDS / _range_once / link_name / name_links.
const SHEET_ON_BOTH_ENDS = /:(?:'[^']*'|[^,():'!]*)!/;

// Port of attestory.core.formulas._RANGE_CHAIN / _chain_bounds (CELL_PART is below).
const RANGE_CHAIN = /[A-Za-z0-9$]:\$?[A-Za-z]{1,3}\$?\d+:/;

function columnNumber(letters) {
  let number = 0;
  for (const letter of letters) number = number * 26 + letter.charCodeAt(0) - 64;
  return number;
}

function chainBounds(value) {
  const bang = value.lastIndexOf("!");
  const sheet = bang < 0 ? "" : value.slice(0, bang + 1);
  const parts = value.slice(bang + 1).split(":").map((part) => CELL_PART.exec(part));
  if (parts.length < 3 || !parts.every(Boolean) || sheet.slice(0, -1).includes("!")) return value;
  // min/max keep the first of equal parts, as Python's do.
  const pick = (key, better) => parts.reduce((best, m) => (better(key(m), key(best)) ? m : best));
  const col = (m) => columnNumber(m[2]);
  const row = (m) => Number(m[4]);
  const left = pick(col, (a, b) => a < b), right = pick(col, (a, b) => a > b);
  const top = pick(row, (a, b) => a < b), bottom = pick(row, (a, b) => a > b);
  return `${sheet}${left[1]}${left[2]}${top[3]}${top[4]}:${right[1]}${right[2]}${bottom[3]}${bottom[4]}`;
}

function rangeOnce(value) {
  const parts = value.split(":");
  if (parts.length > 2) return chainBounds(value);
  if (parts.length !== 2 || !parts[0].includes("!") || !parts[1].includes("!")) return value;
  const a = parts[0].lastIndexOf("!");
  const b = parts[1].lastIndexOf("!");
  if (parts[0].slice(0, a).toUpperCase() !== parts[1].slice(0, b).toUpperCase()) return value;
  return `${parts[0]}:${parts[1].slice(b + 1)}`;
}

function linkName(target) {
  let name = target.replaceAll("\\", "/").replace(/\/+$/, "");
  name = name.slice(name.lastIndexOf("/") + 1);
  name = pyUnquote(name);
  return name.toUpperCase().replace(/[^A-Z0-9]/g, "_") || "LINK";
}

/** urllib.parse.unquote: %XX escapes as UTF-8; malformed ones are kept. */
function pyUnquote(text) {
  return text.replace(/(?:%[0-9A-Fa-f]{2})+/g, (run) => {
    const bytes = new Uint8Array(run.length / 3);
    for (let i = 0; i < bytes.length; i++) bytes[i] = parseInt(run.slice(i * 3 + 1, i * 3 + 3), 16);
    return new TextDecoder("utf-8", {fatal: false}).decode(bytes);
  });
}

function nameLinks(text, links) {
  if (!text || !links || !links.size || !text.includes("[")) return text;
  let tokens;
  try { tokens = tokenize(`=${text}`); } catch (error) {
    if (error instanceof TokenizerError) return text;
    throw error;
  }
  return tokens.map((t) => (t.type === T.OPERAND && t.subtype === T.RANGE
    ? t.value.replace(/\[(\d+)\]/g, (m, n) => `[${links.get(n) ?? n}]`) : t.value)).join("");
}

function parensCloseInOrder(formula) {
  let depth = 0;
  for (const char of formula) {
    if (char === "(") depth += 1;
    else if (char === ")" && --depth < 0) return false;
  }
  return true;
}

export function normalizeFormula(formula) {
  if (!formula || typeof formula !== "string" || !formula.startsWith("=")) return null;
  if (PLAIN_FORMULA.test(formula) && parensCloseInOrder(formula) && !SHEET_ON_BOTH_ENDS.test(formula)
      && !RANGE_CHAIN.test(formula)) {
    return formula.slice(1).toUpperCase();
  }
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
    if (t.type === T.OPERAND && t.subtype === T.TEXT) out.push(t.value);
    else if (t.type === T.OPERAND && t.subtype === T.RANGE) out.push(rangeOnce(t.value.toUpperCase()));
    else out.push(t.value.toUpperCase());
  });
  return out.join("");
}

export const EXTERNAL_REFERENCE = /\[[^[\]]+\][^![\]]*!/;

export function hasExternalReference(formula) {
  // Every external reference has a "[": skip tokenizing most formulas.
  if (!formula.includes("[")) return false;
  let operands;
  try {
    operands = tokenize(formula).filter((t) => t.type === T.OPERAND && t.subtype === T.RANGE).map((t) => t.value);
  } catch (error) {
    if (!(error instanceof TokenizerError)) throw error;
    operands = [formula];
  }
  return operands.some((value) => EXTERNAL_REFERENCE.test(value));
}

// Port of attestory.core.formulas._operand_sheets / sheet_references.
function operandSheets(operand) {
  const sheets = [];
  let start = 0;
  let afterSheet = false;
  for (let index = 0; index < operand.length; index++) {
    const character = operand[index];
    if (character === "'") {
      index++;
      while (index < operand.length) {
        if (operand[index] === "'") {
          if (operand[index + 1] === "'") { index += 2; continue; }
          break;
        }
        index++;
      }
    } else if (character === ":" && afterSheet) {
      start = index + 1;
      afterSheet = false;
    } else if (character === "!") {
      const prefix = operand.slice(start, index);
      const parts = prefix.length >= 2 && prefix[0] === "'" && prefix[prefix.length - 1] === "'"
        ? [prefix.slice(1, -1).replaceAll("''", "'")]
        : prefix.split(":").map((part) => part.replaceAll("''", "'"));
      for (const part of parts) sheets.push(...part.split(":"));
      afterSheet = true;
    }
  }
  return sheets;
}

export function sheetReferences(formula) {
  if (!formula || !formula.startsWith("=")) return [];
  let body = formula.slice(1);
  if (body.startsWith("{") && body.endsWith("}")) body = body.slice(1, -1);
  let tokens;
  try {
    tokens = tokenize("=" + body);
  } catch (error) {
    if (!(error instanceof TokenizerError)) throw error;
    return [];
  }
  const found = new Map();
  for (const t of tokens) {
    if (t.type !== T.OPERAND || t.subtype !== T.RANGE) continue;
    if (t.value.includes("[") && EXTERNAL_REFERENCE.test(t.value)) continue;
    for (let name of operandSheets(t.value)) {
      name = name.trim();
      if (name && !name.startsWith("#") && !name.startsWith("[") && !found.has(name.toLowerCase())) {
        found.set(name.toLowerCase(), name);
      }
    }
  }
  return [...found.values()];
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
function readZip(bytes, inflate = inflateRaw) {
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
    const payload = () => {
      const start = local + 30 + view.getUint16(local + 26, true) + view.getUint16(local + 28, true);
      return bytes.subarray(start, start + size);
    };
    const read = async () => {
      const data = payload();
      if (method === 0) return data;
      if (method === 8) return inflate(data);
      throw new WorkbookReadError(`Not a readable .xlsx workbook: unsupported compression in ${name}`);
    };
    // A compressed entry match proves the same XML without a WebKit
    // decompression round trip. A different encoding is a safe cache miss.
    read.digest = async () => method + ":" + await sha256Hex(payload());
    entries.set(name, read);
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
const isDateFormat = (fmt) => fmt != null && /(?:^|[^_\\])[dmhysDMHYS]/.test(fmt.split(";")[0].replace(STRIP_RE, ""));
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

export const SNAPSHOT_FORMAT = "attestory.workbook/2";
const UNINSPECTED_PARTS = [["xl/externalLinks/", "links to other workbooks"], ["xl/pivotTables/", "pivot tables"],
  ["xl/vbaProject.bin", "macros (VBA)"], ["xl/connections.xml", "data connections or queries"]];
const RESERVED_NAME = /^_xlnm\.(Print_Area|Print_Titles|Criteria|_FilterDatabase|Extract|Consolidate_Area|Sheet_Title)/;
const SHEETRANGE_RE = /^(?:'((?:[^']|'')*)'|([^'^ ^!]*))!([$]?([A-Za-z]{1,3})?[$]?(\d+)?(?::[$]?([A-Za-z]{1,3})?[$]?(\d+)?)?)/;
const ABSOLUTE_RE = /^[$]?([A-Za-z]{1,3})?[$]?(\d+)?(:[$]?([A-Za-z]{1,3})?[$]?(\d+)?)?$/;

function rangeBox(sheet, ref) {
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
  return [sheet, c1, r1, c2, r2];
}

function describeName(text, links = new Map()) {
  if (EXTERNAL_REFERENCE.test(text)) return {status: "external", refers_to: nameLinks(text, links)};
  const boxes = [];
  try {
    const tokens = tokenize(`=${text}`);
    if (tokens.length && tokens[0].type === T.OPERAND && tokens[0].subtype === T.RANGE) {
      for (const part of tokens) {
        if (part.subtype !== T.RANGE) continue;
        const m = SHEETRANGE_RE.exec(part.value);
        if (!m) return {status: "unsupported", refers_to: text};
        const box = rangeBox(m[2] || m[1] || "", m[3]);
        if (!box) return {status: "unsupported", refers_to: text};
        boxes.push(box);
      }
    }
  } catch {
    return {status: "unsupported", refers_to: text};
  }
  if (boxes.length) return describeBoxes(boxes);
  return {status: "unsupported", refers_to: text};
}

// ---------------------------------------------------------------- names over areas
// Ports of attestory.core.locations: a name over cells is kept as canonical
// areas, never as a list of its cells. A box is [sheet, c1, r1, c2, r2].

export function canonicalBoxes(boxes) {
  const bySheet = new Map();
  for (const box of boxes) {
    if (!bySheet.has(box[0])) bySheet.set(box[0], []);
    bySheet.get(box[0]).push(box);
  }
  const runs = new Map();
  for (const [sheet, items] of bySheet) {
    // Columns between two consecutive edges are covered by the same boxes.
    const edges = [...new Set(items.flatMap((b) => [b[1], b[3] + 1]))].sort((a, b) => a - b);
    for (let i = 0; i + 1 < edges.length; i++) {
      const [first, after] = [edges[i], edges[i + 1]];
      const spans = items.filter((b) => b[1] <= first && b[3] >= after - 1).map((b) => [b[2], b[4]])
        .sort((a, b) => a[0] - b[0] || a[1] - b[1]);
      const merged = [];
      for (const [r1, r2] of spans) {
        if (merged.length && r1 <= merged[merged.length - 1][1] + 1) {
          merged[merged.length - 1][1] = Math.max(merged[merged.length - 1][1], r2);
        } else merged.push([r1, r2]);
      }
      for (const [r1, r2] of merged) {
        const key = JSON.stringify([sheet, r1, r2]);
        if (!runs.has(key)) runs.set(key, []);
        runs.get(key).push([first, after - 1]);
      }
    }
  }
  const keys = [...runs.keys()].map((key) => [JSON.parse(key), runs.get(key)]);
  keys.sort(([a], [b]) => compareCodePoints(a[0], b[0]) || a[1] - b[1] || a[2] - b[2]);
  const out = [];
  for (const [[sheet, r1, r2], strips] of keys) {
    strips.sort((a, b) => a[0] - b[0] || a[1] - b[1]);
    let [start, end] = strips[0];
    for (const [c1, c2] of strips.slice(1)) {
      if (c1 === end + 1) end = c2;
      else { out.push([sheet, start, r1, end, r2]); [start, end] = [c1, c2]; }
    }
    out.push([sheet, start, r1, end, r2]);
  }
  return out;
}

function areaText([sheet, c1, r1, c2, r2]) {
  const first = `${columnLetter(c1)}${r1}`;
  if (c1 === c2 && r1 === r2) return `${sheet}!${first}`;
  return `${sheet}!${first}:${columnLetter(c2)}${r2}`;
}

const AREA_RE = /^([A-Z]{1,3})([1-9][0-9]*)(?::([A-Z]{1,3})([1-9][0-9]*))?$/;

function parseNameArea(area) {
  const at = area.lastIndexOf("!");
  const m = AREA_RE.exec(area.slice(at + 1));
  if (!m) return null;
  const sheet = at >= 0 ? area.slice(0, at) : "";
  const [c1, r1] = [columnIndex(m[1]), Number(m[2])];
  if (m[3] === undefined) return [sheet, c1, r1, c1, r1];
  return [sheet, c1, r1, columnIndex(m[3]), Number(m[4])];
}

const boxSize = (b) => (b[3] - b[1] + 1) * (b[4] - b[2] + 1);

export function describeBoxes(boxes) {
  const canonical = canonicalBoxes(boxes);
  if (canonical.reduce((n, b) => n + boxSize(b), 0) === 1) return {status: "single", location: areaText(canonical[0])};
  return {status: "range", areas: canonical.map(areaText)};
}

function nameBoxesOf(info) {
  let texts;
  if (info.status === "single") texts = [info.location];
  else if (info.status === "range") texts = info.areas;
  else return null;
  const boxes = texts.map(parseNameArea);
  return boxes.includes(null) ? null : boxes;
}

function nameCellCount(info) {
  return (nameBoxesOf(info) || []).reduce((n, b) => n + boxSize(b), 0);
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
  // attestory.core.workbook._value: only the stored type (t="e") makes an error.
  if (result.value == null) return [null, "empty"];
  if (result.type === "error") return [String(result.value), "error"];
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
      // <c t="str"><f>..</f><v></v></c>: a formula's saved result is empty text.
      const emptyText = raw === null && type === "str" && v !== null && v !== undefined;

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
      }
      if (formula === null && (!stored || stored.value == null)) continue;
      cells.push({row: rowIndex, col, coordinate, formula, kind, stored, emptyText});
    }
  }
  return cells;
}

async function sha256Hex(bytes) {
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

/** Port of attestory.core.read_workbook: bytes -> snapshot. */
export async function readWorkbook(input, {inflate, reuse, timings} = {}) {
  const bytes = input instanceof Uint8Array ? input : new Uint8Array(input);
  const sha256 = await sha256Hex(bytes);
  const prior = reuse?.previous;
  if (prior && prior.sha256 === sha256) {
    reuse.index = reuse.previousIndex;
    reuse.hits = prior.sheets.length;
    return prior;
  }
  const entries = readZip(bytes, inflate);
  const decoder = new TextDecoder();
  const readPart = async entry => {
    const started = timings && performance.now();
    const data = await entry();
    if (timings) timings.inflateMs += performance.now() - started;
    return data;
  };
  const parse = data => {
    const started = timings && performance.now();
    const doc = parseXml(decoder.decode(data));
    if (timings) timings.xmlMs += performance.now() - started;
    return doc;
  };
  const xml = async (name) => {
    const entry = entries.get(name);
    if (!entry) return null;
    return parse(await readPart(entry));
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

  // Each external link's number ([1], [2]...) -> the workbook it points to, as
  // openpyxl reads it: the first relationship of each link part, in order.
  const links = new Map();
  const references = children(child(workbook, "externalReferences") || {children: []}, "externalReference");
  for (let index = 0; index < references.length; index++) {
    const rel = bookRels.get(attr(references[index], "id"));
    if (!rel) continue;
    const slash = rel.target.lastIndexOf("/");
    const doc = await xml(`${rel.target.slice(0, slash + 1)}_rels/${rel.target.slice(slash + 1)}.rels`);
    const first = doc ? children(doc.children[0] || doc, "Relationship")[0] : undefined;
    if (first && first.attrs.Target) links.set(String(index + 1), linkName(first.attrs.Target));
  }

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
  // openpyxl's Bool, like <calcPr iterate>: "on" is the 1904 system too.
  const mac = openpyxlBool(props ? props.attrs.date1904 : undefined);
  const ctx = {strings, dateStyles, timedeltaStyles, mac};

  const allSheets = children(child(workbook, "sheets") || {children: []}, "sheet").map((s) => {
    const rel = bookRels.get(attr(s, "id"));
    return {name: s.attrs.name, rel};
  });
  const worksheets = allSheets.filter((s) => s.rel && !s.rel.type.endsWith("/chartsheet"));
  const order = new Map(worksheets.map((s, i) => [s.name, i]));

  const cells = new Map();
  const external = new Set();
  // A sheet's XML alone cannot identify its values. Style interpretation,
  // shared strings, the date system and external link normalization matter.
  const bySheet = new Map();
  const oldExternal = new Set(prior?.external_references);
  if (reuse) {
    const context = await sha256Hex(new TextEncoder().encode(JSON.stringify(
      [strings, [...dateStyles], [...timedeltaStyles], mac, [...links]])));
    reuse.index = {context, digests: []};
    reuse.hits = 0;
    if (prior && reuse.previousIndex?.context === context && new Set(prior.sheets).size === prior.sheets.length) {
      for (const key of Object.keys(prior.cells)) {
        const name = key.slice(0, key.lastIndexOf("!"));
        if (!bySheet.has(name)) bySheet.set(name, []);
        bySheet.get(name).push(key);
      }
    }
  }
  for (const [i, sheet] of worksheets.entries()) {
    const entry = entries.get(sheet.rel.target);
    if (!entry) continue;
    if (reuse) {
      const digest = await entry.digest();
      reuse.index.digests[i] = digest;
      if (bySheet.has(sheet.name) && prior.sheets[i] === sheet.name &&
          reuse.previousIndex.digests[i] === digest) {
        for (const key of bySheet.get(sheet.name)) {
          const [row, col] = coordinateToTuple(key.slice(key.lastIndexOf("!") + 1));
          cells.set(key, {...prior.cells[key], _sort: [i, sheet.name, row, col]});
          if (oldExternal.has(key)) external.add(key);
        }
        reuse.hits++;
        continue;
      }
    }
    const doc = parse(await readPart(entry));
    for (const cell of readSheet(doc.children[0], ctx)) {
      const key = `${sheet.name}!${cell.coordinate}`;
      let value;
      let valueType;
      let normalized = null;
      if (cell.formula !== null) {
        [value, valueType] = cell.stored ? classify(cell.stored) : cell.emptyText ? ["", "text"] : [null, "empty"];
        normalized = nameLinks(normalizeFormula(cell.formula), links);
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
      definedNames[name] = describeName(text, links);
    } else {
      const sheet = allSheets[Number(d.attrs.localSheetId)];
      if (!sheet || !order.has(sheet.name) || RESERVED_NAME.test(name)) continue;
      definedNames[`${sheet.name}!${name}`] = describeName(text, links);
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
    sha256,
    sheets: worksheets.map((s) => s.name),
    cells: snapshotCells,
    defined_names: definedNames,
    external_references: [...external].sort((a, b) => compareKeys(sortKey(a), sortKey(b))),
    uninspected: [...new Set(UNINSPECTED_PARTS.filter(([p]) => names.some((n) => n.startsWith(p))).map(([, l]) => l))].sort(),
    iterative_calculation: iterativeCalculation(child(workbook, "calcPr")),
    date1904: mac,
  };
}

// Port of openpyxl's Bool for <calcPr iterate="...">: any text but "false",
// "f", "0" and "" is true.
function iterativeCalculation(calcPr) {
  return openpyxlBool(calcPr ? calcPr.attrs.iterate : undefined);
}

function openpyxlBool(value) {
  return value !== undefined && value !== "" && !["false", "f", "0"].includes(value);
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
    return [null, `The name ${pyReprStr(reference)} covers ${nameCellCount(info)} cells; rules need a name that refers to one cell.`];
  }
  if (info.status === "external") return [null, `The name ${pyReprStr(reference)} refers to another workbook.`];
  return [null, `The name ${pyReprStr(reference)} isn't a simple cell reference.`];
}

// ---------------------------------------------------------------- messages

const upperFirst = (text) => text.slice(0, 1).toUpperCase() + text.slice(1);

const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August",
  "September", "October", "November", "December"];

// Port of messages._date_readings: a date typed as text, read month first
// (United States) and day first. Two-digit years as Excel reads them.
function dateReadings(text) {
  const [first, second, typedYear] = text.split(/[/.-]/);
  let year = Number(typedYear);
  if (typedYear.length === 2) year += year < 30 ? 2000 : 1900;
  return [`${Number(second)} ${MONTHS[Number(first) - 1]} ${year}`, `${Number(first)} ${MONTHS[Number(second) - 1]} ${year}`];
}
// Port of attestory.core.messages._first_few: "B5", "B5 and B9", "B5, B9 and
// B12", or the first three "and 4 more".
function firstFew(items) {
  if (items.length > 4) return `${items.slice(0, 3).join(", ")} and ${items.length - 3} more`;
  if (items.length > 1) return `${items.slice(0, -1).join(", ")} and ${items[items.length - 1]}`;
  return items.length ? items[0] : "";
}

const sentence = (text) => (/[.!?]$/.test(text) ? text : `${text}.`);

// A formula replaced or deleted that is elsewhere now (messages' moved branch).
function movedFormulaMessage(kind, where, before, after, data) {
  const target = (data.references || [""])[0];
  const now = kind === "formula_removed" ? "is now empty" : `now holds ${show(after.value, after.value_type)}`;
  const there = data.header ? `beside the same label "${pyStr(data.header)}"`
    : "further along the same row, in a column added since the original";
  return ["Formula moved and changed",
    `${upperFirst(where)} had the formula ${pyStr(before.formula)} and ${now}. ${upperFirst(place(target))}, ${there}, has ${pyStr(data.moved_formula)}: the same formula, adjusted to its new place. It looks moved, not deleted, but moving a formula looks the same as deleting it and writing a similar one elsewhere, so this needs a look.`,
    `Check that ${splitSheet(target)[1]} is where this formula belongs now.`];
}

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

// Port of attestory.core.messages._span: 'Revenue!4:5' -> [sheet, 'rows 4 to 5', 'row', 2].
function span(location) {
  const [sheet, ref] = splitSheet(location);
  const at = ref.indexOf(":");
  const start = at < 0 ? ref : ref.slice(0, at);
  const end = (at < 0 ? "" : ref.slice(at + 1)) || start;
  const isRow = /^[0-9]+$/.test(start);
  const axis = isRow ? "row" : "column";
  const n = isRow ? Number(end) - Number(start) + 1 : columnIndex(end) - columnIndex(start) + 1;
  const noun = n === 1 ? axis : `${axis}s`;
  return [sheet, `${noun} ${start === end ? start : `${start} to ${end}`}`, axis, n];
}

// Port of attestory.core.messages._SIDES / _OPPOSITE.
const MISALIGNED_SIDES = {above: "above", below: "below", left: "to the left of", right: "to the right of"};
const MISALIGNED_OPPOSITE = {above: "below", below: "above", left: "right", right: "left"};

// Port of messages._copies: a finding over several formulas names them.
function lintCopies(where, location, data, alike) {
  const cells = data.locations || [];
  if (cells.length < 2) return where;
  const shown = cells.map((cell) => splitSheet(cell)[1]);
  const listed = shown.slice(0, 5).join(", ") + (shown.length > 5 ? ` and ${shown.length - 5} more` : "");
  return `${cells.length} formulas on the ${pyStr(splitSheet(location)[0])} sheet (${listed}) ${alike}; ${shown[0]}`;
}

function describe(kind, location, data) {
  let where = place(location);
  if (data.moved_from) where += ` (previously ${splitSheet(data.moved_from)[1]})`;
  const before = data.before || {};
  const after = data.after || {};
  const get = (obj, key) => pyStr(obj[key]);
  switch (kind) {
    case "rows_inserted":
    case "rows_deleted":
    case "columns_inserted":
    case "columns_deleted": {
      const [sheet, lines, axis, n] = span(location);
      const inserted = kind.endsWith("inserted");
      const title = `${n} ${axis}${n !== 1 ? "s" : ""} ${inserted ? "inserted" : "deleted"}`;
      const verb = n === 1 ? "was" : "were";
      const them = n === 1 ? "it" : "them";
      if (inserted) {
        return [title, `${upperFirst(lines)} ${verb} inserted on the ${pyStr(sheet)} sheet. The cells after ${them} moved, and each was compared with where it moved to.`,
          "Check the inserted cells, listed below as new values."];
      }
      return [title, `${upperFirst(lines)} ${verb} deleted from the ${pyStr(sheet)} sheet. The cells after ${them} moved, and each was compared with where it moved to. Values and formulas that were on the deleted cells are listed separately.`,
        "Check that the deleted cells held nothing still needed."];
    }
    case "rows_reordered": {
      const [sheet, lines, , n] = span(location);
      return [`${n} rows reordered`,
        `${upperFirst(lines)} on the ${pyStr(sheet)} sheet hold the same rows as before in another order, as a sort leaves them. Each row's values and formulas are unchanged, so its cells aren't listed as edits.`,
        "Check that formulas elsewhere still read the rows they should: a sort moves values, not the references to them."];
    }
    case "name_redirected": {
      const n = data.count || 0;
      const uses = n
        ? `${n} formula${n !== 1 ? "s use" : " uses"} ${location}, so ${n !== 1 ? "they" : "it"} now calculate${n !== 1 ? "" : "s"} from different cells without ${n !== 1 ? "their" : "its"} text changing.`
        : "No formula uses it, but other parts of the workbook, such as charts or data validation, might.";
      return ["Name points to different cells",
        `The name ${location} referred to ${get(before, "refers_to")}. It now refers to ${get(after, "refers_to")}. ${uses}`,
        `Point ${location} back to ${get(before, "refers_to")}, or confirm the change is intended.`];
    }
    case "name_removed": {
      const n = data.count || 0;
      // A name saved without a definition, as some apps leave them.
      const was = before.refers_to ? `The name ${location} referred to ${get(before, "refers_to")}. It was`
        : `The name ${location}, which had no definition, was`;
      const again = before.refers_to ? `, pointing at ${get(before, "refers_to")},` : "";
      if (n) {
        return ["Name deleted while formulas use it",
          `${was} deleted, but ${n} formula${n !== 1 ? "s still use" : " still uses"} it, so ${n !== 1 ? "they show" : "it shows"} #NAME? instead of a result once the workbook is recalculated.`,
          `Define ${location} again${again} or change the formulas that use it.`];
      }
      return ["Name deleted", `${was} deleted. No formula uses it.`,
        "No action needed if the name isn't needed."];
    }
    case "name_added":
      return ["Name added", after.refers_to ? `The name ${location} was added. It refers to ${get(after, "refers_to")}.`
        : `The name ${location} was added, with no definition.`,
        "Check the new name is intended."];
    case "result_out_of_date":
      return ["Saved result out of date",
        `${upperFirst(where)} has the formula ${get(after, "formula")}. Calculated from the values saved in the file, it gives ${show(data.calculated)}, but the file's saved result is ${show(after.value, "number")}. Its inputs were changed without recalculating, so this result, and anything that uses it, is out of date wherever the saved results are shown.`,
        "Recalculate and save a copy in Excel or LibreOffice Calc, then check again."];
    case "sheet_renamed":
      return ["Sheet renamed",
        `The ${pyStr(data.moved_from)} sheet was renamed to ${location}. Its cells were compared with the renamed sheet.`,
        "No action needed if the new name is intended."];
    case "references_not_updated":
      if (data.detail === "uncertain") {
        return ["Formula may not have been updated after cells moved",
          `${upperFirst(where)} still has the formula ${get(after, "formula")}. Cells around it moved, and if the cells it reads moved with them, Excel would have changed it to ${pyStr(data.expected)}. The cells it reads still have the row labels they had, but they hold something else now, so it may still point to the old position.`,
          `Check that ${get(after, "formula")} reads the lines you expect; if not, change it to ${pyStr(data.expected)}.`];
      }
      return ["Formula not updated after cells moved",
        `${upperFirst(where)} still has the formula ${get(after, "formula")}, but the cells it referred to have moved. Excel would have changed it to ${pyStr(data.expected)}. As written, it now calculates from different cells than before. This happens when a file is edited by a script that moves cells without adjusting formulas.`,
        `Change the formula to ${pyStr(data.expected)}, or make the edit again in Excel, which adjusts formulas when cells move.`];
    case "lookup_columns_reordered":
      return ["Lookup reads columns that moved",
        `${upperFirst(where)} looks up ${pyStr(data.range)} by column position, with the formula ${get(after, "formula")}. Columns inside that range were moved past each other, so the column it matches on or the one it returns now holds other data. Excel keeps the formula as it was after such a move, so its result is wrong without any error.`,
        "Put the columns back in their order, or change the column number in the formula to the column it should return."];
    case "range_narrowed":
      return ["Range narrowed",
        `${upperFirst(where)} changed from ${get(before, "formula")} to ${get(after, "formula")}. It now uses ${pyStr(data.narrowed_to)} instead of ${pyStr(data.range)}, so it leaves out cells it used to include. A total that quietly drops cells is a common way to change a result.`,
        "Restore the full range, or confirm the cells left out should be excluded."];
    case "subtotal_counted_twice":
    case "existing_subtotal_counted_twice": {
      if (kind === "subtotal_counted_twice" && data.detail === "single_input") {
        return ["A sum repeats a single input",
          "The total includes both a cell and a SUM of that cell. The repeated amount may be intentional.",
          "Check whether the repeated amount belongs in the total."];
      }
      const locations = data.subtotal_locations || [];
      const many = locations.length !== 1;
      const listed = firstFew(locations.map((item) => splitSheet(item)[1]));
      // The cells counted twice: all or part of what the subtotals add up.
      const overlaps = [...new Set(data.references || [])];
      const cells = overlaps.length
        ? `${firstFew(overlaps)}, which ${many ? "they add" : "it adds"} up too`
        : `the cells ${many ? "they add" : "it adds"} up`;
      let explanation = `${upperFirst(where)} adds up ${pyStr(data.range)}, which includes the subtotal${many ? "s" : ""} in ${listed} as well as ${cells}, so those amounts are counted twice.`;
      if (!data.range) {
        explanation = `${upperFirst(where)} counts ${firstFew(overlaps)} twice across separate terms. These are the cells summed in ${listed}.`;
      }
      if (data.detail === "rounded") {
        explanation += `${many ? " Some of these subtotals round their sums" : ` ${listed} rounds its sum`}, so the amount counted twice can differ slightly from what those cells add up to.`;
      }
      if (kind === "existing_subtotal_counted_twice") {
        return ["Subtotal already counted twice", `${explanation} The original workbook already did this.`,
          "Check the total is meant to include the subtotal."];
      }
      return ["Subtotal counted twice", `${explanation} The total is off by those amounts: higher if they add up to more than 0, lower if less.`,
        "Leave the subtotal rows out of the range, or add up only the subtotals."];
    }
    case "cell_counted_twice": {
      const cells = [...new Set(data.references || [])];
      const one = cells.length === 1 && !cells[0].includes(":");
      const subtotals = data.subtotal_locations || [];
      const shown = `${upperFirst(where)} has the formula ${get(after, "formula")}`;
      if (subtotals.length) {
        const subtotal = splitSheet(subtotals[0])[1];
        return ["Subtotal and its cells both added",
          `${shown}. It adds ${subtotal} and also ${firstFew(cells)}, which ${subtotal} already adds up, so the result counts ${one ? "that amount" : "those amounts"} twice.`,
          `Add either ${subtotal} or the cells it adds up, not both.`];
      }
      return ["Cell counted twice",
        `${shown}. It adds ${firstFew(cells)} twice, so the result is off by ${one ? "that amount" : "those amounts"}, unless ${one ? "it is" : "they are"} meant to count double.`,
        "Add each cell once, or write the doubling out (2*cell) if it's meant."];
    }
    case "total_misses_inserted":
      return ["Total leaves out inserted lines",
        `${upperFirst(where)} uses ${pyStr(data.range)}, but the cells inserted at ${pyStr(data.inserted)}, between that range and the formula, hold values it doesn't include. A line added to a list without extending its total quietly drops out of the total.`,
        "Extend the range to include the inserted lines, or confirm they should be left out."];
    case "range_not_extended":
      return ["Range may leave out inserted cells",
        `${upperFirst(where)} uses ${pyStr(data.range)}, which ends next to the cells inserted at ${pyStr(data.inserted)}. Those cells hold values the range doesn't include, so a total or lookup may be missing them.`,
        "Extend the range if the inserted cells should be included."];
    case "number_stored_as_text":
      if (before.value_type === "empty") {
        return ["Number entered as text",
          `${upperFirst(where)} was empty. It now holds ${show(after.value, after.value_type)}, which looks like a number but is text, and formulas use it. SUM and most formulas skip text, so totals that depend on this cell leave it out without showing an error.`,
          "Enter it as a number, without quotes or text formatting."];
      }
      return ["Number replaced by text",
        `${upperFirst(where)} held the number ${show(before.value, before.value_type)}. It now holds ${show(after.value, after.value_type)}, which looks like a number but is text. SUM and most formulas skip text, so totals that depend on this cell change without showing an error.`,
        "Enter it as a number, without quotes or text formatting."];
    case "constant_added": {
      const constants = data.constants || [];
      return ["Typed number added to a formula",
        `${upperFirst(where)} changed from ${get(before, "formula")} to ${get(after, "formula")}. It still uses the same cells, but now also adds the typed number${constants.length !== 1 ? "s" : ""} ${constants.map(pyStr).join(", ")}. A fixed adjustment like this is a common way to force a result.`,
        "Remove the typed number, or confirm the adjustment is intended."];
    }
    case "same_change": {
      const n = data.count || 0;
      const [sheet, cells] = splitSheet(location);
      const example = splitSheet(data.example || "")[1];
      if (data.kind === "formula_added") {
        return [`The same formula added in ${n} cells`,
          `${n} formulas were added in ${cells} on the ${sheet} sheet, all following the same pattern. For example, ${example} has ${get(after, "formula")}. Each is still listed in the full results.`,
          "Check one of them, and that the new formulas are intended."];
      }
      const change = data.change ? ` (${data.change})` : "";
      return [`The same change in ${n} cells`,
        `${n} formulas in ${cells} on the ${sheet} sheet changed the same way${change}. For example, ${example} changed from ${get(before, "formula")} to ${get(after, "formula")}. Each is still listed in the full results.`,
        "Check one of them, and confirm the change is right for all of them."];
    }
    case "partially_applied": {
      const [sheet, cells] = splitSheet(location);
      const n = data.count || 0;
      const unchanged = data.unchanged || 0;
      const example = splitSheet(data.example || "")[1];
      return ["Change applied to only part of a block",
        `${n} formulas in ${pyStr(data.range)} on the ${sheet} sheet changed the same way: for example, ${example} changed from ${get(before, "formula")} to ${get(after, "formula")}. ${unchanged} formula${unchanged !== 1 ? "s" : ""} next to them in ${cells}, which followed the same pattern, didn't change. A change applied to only part of a block usually means some rows or columns were missed.`,
        `Apply the same change to ${cells}, or confirm they should stay as they are.`];
    }
    case "inconsistent_with_neighbours": {
      const references = data.references || [];
      const constants = data.constants || [];
      const typed = references.length
        ? ` It has the typed number${constants.length !== 1 ? "s" : ""} ${constants.map(pyStr).join(", ")} where they use ${references.join(", ")}, so it won't follow that input.`
        : "";
      const cells = data.locations || [];
      if (cells.length > 1) {
        const shown = cells.slice(0, 5).map((cell) => splitSheet(cell)[1]);
        const listed = shown.join(", ") + (cells.length > 5 ? ` and ${cells.length - 5} more` : "");
        const first = splitSheet(cells[0])[1];
        return [`${cells.length} formulas differ from their neighbours`,
          `${cells.length} cells on the ${pyStr(data.sheet)} sheet (${listed}) break the pattern of their neighbours the same way: `
          + `${first} has the formula ${get(after, "formula")}, but its neighbours ${pyStr(data.range)} follow a pattern that would read `
          + `${pyStr(data.expected)} there.${typed} A cell that breaks the pattern of its row or column is a common slip when a model `
          + "is extended; the same break in many places may be on purpose.",
          "Change them to follow their neighbours, or confirm they should differ."];
      }
      return ["Formula differs from its neighbours",
        `${upperFirst(where)} has the formula ${get(after, "formula")}, but its neighbours ${pyStr(data.range)} follow a pattern that would read ${pyStr(data.expected)} here.${typed} A cell that breaks the pattern of its row or column is a common slip when a model is extended.`,
        `Change it to ${pyStr(data.expected)}, or confirm it should differ from its neighbours.`];
    }
    case "error_hidden": {
      const clauses = (data.hidden || []).map(([fn, fallback]) => {
        // IFERROR(x,) shows 0; IFERROR(x,"") an empty cell.
        const shown = fallback === "" ? "0" : fallback === '""' ? "an empty cell" : fallback;
        if (fn === "XLOOKUP") return `XLOOKUP now returns ${shown} when it finds no match, instead of #N/A`;
        if (fn === "IFNA") return `IFNA(..., ${fallback}) now shows ${shown} instead of #N/A`;
        return `IFERROR(..., ${fallback}) now shows ${shown} instead of any error`;
      });
      return ["Error hidden",
        `${upperFirst(where)} changed from ${get(before, "formula")} to ${get(after, "formula")}. ${upperFirst(clauses.join(" and "))}, so a missing key, a broken input or a division by zero would look like a real result.`,
        "Remove it and fix what causes the error, or confirm the replacement value is intended."];
    }
    case "lookup_made_approximate": {
      const clauses = (data.lookups || []).map(([fn, was, now]) =>
        `${fn}'s match type changed from ${was || "omitted"} (exact) to ${now || "omitted"} (approximate)`);
      return ["Lookup changed to an approximate match",
        `${upperFirst(where)} changed from ${get(before, "formula")} to ${get(after, "formula")}. ${upperFirst(clauses.join(" and "))}: when the key isn't there it returns the nearest value instead of an error, and it gives wrong results unless the data is sorted.`,
        "Restore the exact match, or confirm the data is sorted and an approximate match is intended."];
    }
    case "limit_added": {
      const clauses = (data.limits || []).map(([fn, number]) =>
        `${fn}(..., ${number}) keeps it from going ${fn === "MAX" ? "below" : "above"} ${number}`).join(" and ");
      return ["Limit added to a formula",
        `${upperFirst(where)} changed from ${get(before, "formula")} to ${get(after, "formula")}. It still uses the same cells, but now ${clauses}, whatever its inputs are. A fixed floor or cap like this is a common way to force a result.`,
        "Remove the limit, or confirm it is intended."];
    }
    case "reference_replaced": {
      const constants = data.constants || [];
      const references = data.references || [];
      return ["Cell reference replaced by a typed number",
        `${upperFirst(where)} changed from ${get(before, "formula")} to ${get(after, "formula")}. It no longer uses ${references.map(pyStr).join(", ")}, and now has the typed number${constants.length !== 1 ? "s" : ""} ${constants.map(pyStr).join(", ")} instead. A fixed number doesn't change when the input it replaced does, a common way to force a result.`,
        "Put the reference back, or confirm the fixed number is intended."];
    }
    case "lookup_key_changed": {
      const label = data.header || "";
      const key = (data.constants || [""])[0];
      return ["Lookup key changed away from the row's label",
        `${upperFirst(where)}, labelled ${label}, changed from ${get(before, "formula")} to ${get(after, "formula")}. Its ${data.function} now looks up ${key} instead of ${label}, so the row labelled ${label} shows ${key}'s value.`,
        `Look up ${label} again, or relabel the row if it should show ${key}.`];
    }
    case "input_rescaled": {
      const factor = data.detail || "x1000";
      const how = {"x1000": "1,000 times what it was", "/1000": "a thousandth of what it was",
        "x100": "100 times what it was", "/100": "a hundredth of what it was"}[factor];
      const changed = `${upperFirst(where)} changed from ${show(before.value, before.value_type)} to ${show(after.value, after.value_type)}, ${how}`;
      if (data.block) {
        return ["Typed numbers rescaled",
          `${changed}, as did the typed numbers next to it: the block may have been converted to other units on purpose. Formulas that use these cells now calculate with the new scale.`,
          "Confirm the whole block is meant to be in the new units."];
      }
      return [factor.includes("1000") ? "Typed number in other units" : "Rate typed in other units",
        `${changed}, and formulas use it. A number typed in other units (thousands instead of units, 25 instead of 25%) scales every result that depends on it.`,
        "Check its units, and type it the way the cells around it are typed."];
    }
    case "reads_empty_cells": {
      const news = data.references || [];
      const olds = data.instead_of || [];
      const values = data.previous_values || [];
      let reads;
      if (news.length === 1) {
        const value = values.length ? values[0] : null;
        const shown = value ? ` (${show(value.value, value.value_type)})` : "";
        reads = `It now reads ${news[0]}, which is empty, where it read ${olds[0]}${shown}.`;
      } else {
        reads = `It now reads ${news.join(", ")}, which are empty, where it read ${olds.join(", ")}.`;
      }
      return [news.length === 1 ? "Formula now reads an empty cell" : "Formula now reads empty cells",
        `${upperFirst(where)} changed from ${get(before, "formula")} to ${get(after, "formula")}. ${reads} An empty cell counts as 0, so the result changed though no input did. Dropped $ signs often do this when a formula is copied along a row or down a column.`,
        `Point it back at ${olds.join(", ")}, or fill in ${news.join(", ")}.`];
    }
    case "reference_repointed": {
      const news = data.references || [];
      const olds = data.instead_of || [];
      const labels = data.labels || news.map(() => null);
      const previous = data.previous_labels || olds.map(() => null);
      const named = (references, names) => references.map((reference, i) => (names[i] ? `${reference} (${names[i]})` : reference)).join(", ");
      return ["Formula reads a different cell",
        `${upperFirst(where)} changed from ${get(before, "formula")} to ${get(after, "formula")}. It now reads ${named(news, labels)} where it read ${named(olds, previous)}. Fixing a wrong reference looks the same as breaking a right one, so this needs a look.`,
        `Check that ${news.join(", ")} is what it should read.`];
    }
    case "sign_flipped": {
      const terms = data.references || [];
      const nowDone = data.detail || "subtracted";
      const was = nowDone === "subtracted" ? "added" : "subtracted";
      const listed = terms.join(", ");
      return ["Sign flipped in a formula",
        `${upperFirst(where)} changed from ${get(before, "formula")} to ${get(after, "formula")}: ${listed} is now ${nowDone} where it was ${was}. The rest of the formula is unchanged. Correcting a wrong sign looks the same as breaking a right one, so this needs a look.`,
        `Check that ${listed} should be ${nowDone}.`];
    }
    case "formula_replaced":
      if (data.detail === "moved") return movedFormulaMessage(kind, where, before, after, data);
      if (after.value_type === "text" && pyStr(after.value).startsWith("=")) {
        return ["Formula turned into text",
          `${upperFirst(where)} had the formula ${get(before, "formula")}. It now holds ${show(after.value, "text")}, which reads like a formula but is plain text: Excel shows it instead of calculating it, and formulas that use this cell get text instead of a number.`,
          "Enter it again as a formula: set the cell's format to General, then confirm the formula."];
      }
      return ["Formula replaced by a typed value",
        `${upperFirst(where)} used to calculate its value with ${get(before, "formula")}. It now holds the fixed value ${show(after.value, after.value_type)}, so it won't update when its inputs change, even if the number looks right today.`,
        "Put the formula back, or confirm with the workbook's owner that a fixed value is intended."];
    case "formula_deleted":
      return ["Formula deleted with its row or column",
        `${upperFirst(where)} had the formula ${get(before, "formula")} and was removed when its row or column was deleted. Formulas that used it would now show #REF!, and are reported if so.`,
        "Check the rows or columns were meant to be deleted."];
    case "formula_removed":
      if (data.detail === "moved") return movedFormulaMessage(kind, where, before, after, data);
      return ["Formula deleted", `${upperFirst(where)} had the formula ${get(before, "formula")}. It is now empty.`,
        "Put the formula back, or confirm the deletion was intended."];
    // attestory.core.lint's findings.
    case "ranges_misaligned": {
      where = lintCopies(where, location, data, "are built the same way");
      const fn = data.function;
      const other = (data.references || [""])[0];
      const direction = data.direction;
      const header = data.header;
      const count = data.count || 1;
      const across = direction === "left" || direction === "right";
      const span = `${count === 1 ? "one" : count} ${across ? "column" : "row"}${count === 1 ? "" : "s"}`;
      let role;
      let pairing;
      if (fn === "INDEX/MATCH") {
        role = `INDEX returns from ${pyStr(data.range)} the position MATCH finds in ${other}`;
        // The value INDEX returns lies the other way from the cell MATCH finds.
        const side = MISALIGNED_SIDES[MISALIGNED_OPPOSITE[direction] ?? "below"];
        pairing = `The value it returns is ${span} ${side} the matching ${header ? header : "cell"}.`;
      } else if (fn === "XLOOKUP") {
        const line = across ? "column" : "row";
        role = `XLOOKUP finds the key in ${pyStr(data.range)} and returns the value on the same ${line} of ${other}`;
        pairing = `Each ${header ? header : "value"} it returns is ${span} ${MISALIGNED_SIDES[direction || "below"]} the key it matched.`;
      } else if (fn === "FILTER") {
        const line = across ? "column" : "row";
        role = `FILTER keeps the ${line}s of ${pyStr(data.range)} where its test on ${other} is true`;
        pairing = `Each ${line} is kept or left out by the ${header ? header : "cell"} ${span} ${MISALIGNED_SIDES[direction || "below"]} it.`;
      } else {
        role = `${fn} pairs ${pyStr(data.range)} with ${other} cell by cell`;
        pairing = `Each value is matched with ${header ? `the ${header}` : "its criteria"} ${span} ${MISALIGNED_SIDES[direction || "above"]} it.`;
      }
      return [`${fn} ranges don't line up`,
        `${upperFirst(where)} has the formula ${get(after, "formula")}. ${role}, but the two ${data.detail}. ${pairing} Check whether that offset is intentional.`,
        "If it isn't intentional, make the ranges start and end on the same rows (or columns)."];
    }
    case "number_in_formula": {
      const numbers = data.constants || [];
      const many = numbers.length !== 1;
      return ["Typed number in a formula",
        `${upperFirst(where)} has the formula ${get(after, "formula")}, with the typed number${many ? "s" : ""} ${numbers.join(", ")} next to cell references. An assumption typed into a formula is easy to miss and isn't updated when the inputs are.`,
        `Put ${many ? "these numbers" : "the number"} in an input cell and refer to it, or confirm ${many ? "they are" : "it is"} fixed.`];
    }
    case "spill_blocked":
      return ["Dynamic array blocked (#SPILL!)",
        `${upperFirst(where)} has the formula ${get(after, "formula")}, whose results need more cells than are free: other cells are in the way, so it shows #SPILL! instead of its results.`,
        "Clear the cells below or beside it, or move the formula."];
    case "circular_reference": {
      const cells = data.locations || [location];
      const sheets = new Set(cells.map((cell) => splitSheet(cell)[0]));
      const shown = cells.slice(0, 5).map((cell) => (sheets.size === 1 ? splitSheet(cell)[1] : cell));
      const listed = shown.join(", ") + (cells.length > 5 ? ` and ${cells.length - 5} more` : "");
      let title;
      let explanation;
      if (cells.length === 1) {
        title = "Formula uses its own result";
        explanation = `${upperFirst(where)} has the formula ${get(after, "formula")}, which uses the cell's own result.`;
      } else if (data.own_result) {
        title = `${cells.length} formulas use their own result`;
        explanation = `${cells.length} formulas on the ${pyStr(data.sheet)} sheet each use their own result (${listed}), `
          + `as ${splitSheet(cells[0])[1]} does with ${get(after, "formula")}.`;
      } else if ((data.repeats || 1) > 1) {
        const repeats = data.repeats;
        const size = Math.floor(cells.length / repeats);
        const loops = [];
        for (let i = 0; i < cells.length; i += size) loops.push(cells.slice(i, i + size));
        const named = (loop) => {
          const refs = loop.map((cell) => splitSheet(cell)[1]);
          return refs.length === 2 ? refs.join(" and ") : `${refs.slice(0, -1).join(", ")} and ${refs[refs.length - 1]}`;
        };
        const more = repeats > 3 ? ` and ${repeats - 3} more` : "";
        const others = loops.slice(1, 3).map(named).join(", ");
        title = "Circular reference";
        explanation = `The same loop repeats ${repeats} times on the ${pyStr(data.sheet)} sheet: `
          + `${named(loops[0])} depend on each other, as do ${others}${more}. Each result needs the others first.`;
      } else {
        title = "Circular reference";
        const on = sheets.size === 1 ? ` on the ${[...sheets][0]} sheet` : "";
        explanation = `${cells.length} cells${on} depend on each other in a loop (${listed}): each result needs the others first.`;
      }
      // Conditionality and iterative calculation are independent: each is said
      // when it applies (messages.describe).
      if (data.through_if) {
        explanation += " The loop runs only through the results of IF functions, so it matters only when the conditions pick those results.";
      }
      if (data.iterative) {
        explanation += " Iterative calculation is on in this workbook, so the loop may be deliberate "
          + "(interest on an average balance, for example): Excel repeats the calculation up to its iteration limit, "
          + "and the results may not settle.";
        return [title, explanation, data.through_if
          ? "Check whether the conditions can pick those results together; if they can, check the loop is intended and its results settle."
          : "Check the loop is intended and its results settle."];
      }
      if (data.through_if) {
        return [title, `${explanation} Excel still reports a circular reference, because it counts every reference a formula contains.`,
          "Check whether the conditions can pick those results together; if they can, point the reference that closes the loop at an input instead."];
      }
      return [title, `${explanation} Excel can't calculate ${cells.length === 1 ? "it" : "them"}: it warns about a `
        + "circular reference and shows 0 or an old result until the loop is broken.",
      "Find the reference that closes the loop and point it at an input instead."];
    }
    case "whole_line_in_array": {
      const cells = (data.locations || [location]).map((item) => splitSheet(item)[1]);
      const n = cells.length;
      const listed = cells.slice(0, 5).join(", ") + (n > 5 ? ` and ${n - 5} more` : "");
      const ranges = data.references || [];
      const shown = ranges.slice(0, 3).join(", ") + (ranges.length > 3 ? ` and ${ranges.length - 3} more` : "");
      const who = n === 1
        ? `${upperFirst(where)} calculates over ${shown} in SUMPRODUCT or an array formula`
        : `${n} formulas on the ${pyStr(data.sheet)} sheet calculate over whole columns or rows (${shown}) in SUMPRODUCT or array formulas (${listed})`;
      return ["Whole columns in an array calculation",
        `${who}. Excel works through every row of a whole column, over a million, each time it recalculates, which makes the workbook slow.`,
        "Limit the ranges to the rows with data, or use a table or SUMIFS."];
    }
    case "recent_function": {
      const cells = (data.locations || [location]).map((item) => splitSheet(item)[1]);
      const n = cells.length;
      const listed = cells.slice(0, 5).join(", ") + (n > 5 ? ` and ${n - 5} more` : "");
      const functions = data.references || [];
      const names = functions.length === 1 ? functions[0] : `${functions.slice(0, -1).join(", ")} and ${functions[functions.length - 1]}`;
      const verb = functions.length !== 1 ? "need" : "needs";
      const needs = data.version === "Microsoft 365" ? `${verb} Microsoft 365` : `${verb} ${pyStr(data.version)} or Microsoft 365`;
      const who = n === 1
        ? `${upperFirst(where)} uses ${names} (${get(after, "formula")})`
        : `${n} formulas on the ${pyStr(data.sheet)} sheet use ${names} (${listed})`;
      return ["Functions older Excel doesn't have",
        `${who}, which ${needs}. In older versions of Excel ${n !== 1 ? "these formulas show" : "this formula shows"} #NAME? instead of a result.`,
        "Check everyone who opens the workbook has a recent Excel, or use older functions."];
    }
    case "date_typed_as_text": {
      const cells = (data.locations || [location]).map((item) => splitSheet(item)[1]);
      const n = cells.length;
      const dates = data.references || [];
      const [us, other] = dateReadings(dates[0]);
      let shown;
      let reading;
      if (n === 1 && dates.length === 1) {
        shown = `${upperFirst(where)} has the formula ${get(after, "formula")}, with the date typed as text "${dates[0]}"`;
        reading = `it is ${us} in the United States and ${other} in most other countries`;
      } else {
        const listed = cells.slice(0, 5).join(", ") + (n > 5 ? ` and ${n - 5} more` : "");
        const quoted = dates.map((d) => `"${d}"`);
        const typed = quoted.slice(0, 2).join(", ") + (quoted.length > 2 ? ` and ${quoted.length - 2} more` : "");
        shown = n === 1
          ? `${upperFirst(where)} has the formula ${get(after, "formula")}, with dates typed as text: ${typed}`
          : `${n} formulas on the ${pyStr(data.sheet)} sheet (${listed}) have dates typed as text: ${typed}`;
        reading = `"${dates[0]}" is ${us} in the United States and ${other} in most other countries`;
      }
      return [n === 1 ? "Date typed as text" : `${n} formulas with dates typed as text`,
        `${shown}. Excel reads such text by the computer's regional settings: ${reading}, so the result depends on who opens the workbook.`,
        "Use DATE(year, month, day), or a cell holding the date, instead."];
    }
    case "sheet_name_in_text": {
      const cells = (data.locations || [location]).map((item) => splitSheet(item)[1]);
      const n = cells.length;
      const listed = cells.slice(0, 5).join(", ") + (n > 5 ? ` and ${n - 5} more` : "");
      const named = data.references || [];
      const sheets = named.length === 1 ? named[0] : `${named.slice(0, -1).join(", ")} and ${named[named.length - 1]}`;
      const noun = `the ${sheets} sheet${named.length !== 1 ? "s" : ""}`;
      const who = n === 1
        ? `${upperFirst(where)} reads ${noun} through INDIRECT, with the sheet's name typed as text (${get(after, "formula")})`
        : `${n} formulas on the ${pyStr(data.sheet)} sheet read ${noun} through INDIRECT, with the sheet's name typed as text (${listed})`;
      return ["Sheet name typed in INDIRECT",
        `${who}. Renaming a sheet updates ordinary references but not text, so ${n !== 1 ? "these formulas" : "this formula"} would show #REF! with no warning.`,
        "Refer to the sheet directly where you can, or keep its name in one cell the formulas read."];
    }
    case "result_not_saved": {
      const cells = (data.locations || [location]).map((item) => splitSheet(item)[1]);
      const n = cells.length;
      const listed = cells.slice(0, 5).join(", ") + (n > 5 ? ` and ${n - 5} more` : "");
      const shown = n === 1
        ? `${upperFirst(where)} has the formula ${get(after, "formula")} but no saved result`
        : `${n} formulas on the ${pyStr(data.sheet)} sheet have no saved result (${listed})`;
      return [n === 1 ? "Formula without a saved result" : `${n} formulas without saved results`,
        `${shown}. The file was probably written by a script or tool that doesn't calculate: Excel calculates `
        + "them when it opens the file, but previews, other apps and code that read the file see them as empty.",
        "Recalculate and save a copy in Excel or LibreOffice Calc to store the results."];
    }
    case "error_shown": {
      if (data.detail === "non_excel_error") {
        return ["Unrecognized error text",
          "Another program appears to have saved this workbook with error text that Excel does not use.",
          "Open the workbook in Excel and recalculate it before checking again."];
      }
      const error = get(after, "value");
      const cells = (data.locations || [location]).map((item) => splitSheet(item)[1]);
      const n = cells.length;
      const listed = cells.slice(0, 5).join(", ") + (n > 5 ? ` and ${n - 5} more` : "");
      const causes = data.causes || {};
      const start = splitSheet(location)[1];
      let shown;
      if (n === 1) {
        shown = causes.pasted
          ? `${upperFirst(where)} holds ${error} as a typed or pasted value, with no formula`
          : `${upperFirst(where)} shows ${error}` + (after.formula ? ` (formula ${get(after, "formula")})` : "")
            + (causes.lost_reference ? ": it refers to deleted cells" : "")
            + (causes.carried ? ": it uses a cell that shows an error" : "");
      } else {
        shown = `${n} cells on the ${pyStr(data.sheet)} sheet show ${error} (${listed})`;
        const parts = [];
        if (causes.carried) {
          parts.push(causes.carried === n ? "all of them use cells that show an error"
            : `${causes.carried} of them use cells that show an error`);
        }
        if (causes.lost_reference) parts.push(`${causes.lost_reference} refer to deleted cells`);
        if (causes.pasted) parts.push(`${causes.pasted} hold the error as a typed or pasted value, with no formula`);
        if (parts.length) shown += ". " + upperFirst(parts.join("; "));
      }
      let fix = null;
      if (n > 1 && causes.carried && causes.carried < n) fix = `Start with ${start}, then the cells that use it.`;
      else if (causes.pasted === n) fix = `Put back the formula or the value ${n === 1 ? "this cell" : "these cells"} should hold.`;
      const title = n === 1 ? `${error} error` : `${n} ${error} errors`;
      if (error === "#N/A") {
        return [title,
          `${shown}. #N/A usually means a lookup found nothing: fine when that's expected, but formulas that use these cells show #N/A too.`,
          fix || "Check the lookups should find nothing here, or wrap them in IFNA with a clear value."];
      }
      return [title,
        `${shown}. Formulas that use ${n === 1 ? "this cell" : "these cells"} show an error too, or skip them.`,
        fix || "Fix the formula or the cells it refers to."];
    }
    case "number_typed_in_many_formulas": {
      const cells = (data.locations || [location]).map((item) => splitSheet(item)[1]);
      const listed = cells.slice(0, 5).join(", ") + (cells.length > 5 ? ` and ${cells.length - 5} more` : "");
      const number = (data.constants || [""])[0];
      return ["Number typed into many formulas",
        `On the ${pyStr(data.sheet)} sheet, the number ${number} is typed into ${cells.length} formulas, built ${data.shapes} different ways (${listed}). `
          + "It may be a fixed constant. If it's an assumption, such as a rate, changing it means finding every copy, and a copy that's missed keeps the old value without an error.",
        `If ${number} is an assumption, put it in one input cell and refer to that cell; if it's a fixed constant, nothing needs to change.`];
    }
    case "total_leaves_out_above": {
      const cells = (data.references || []).map((item) => splitSheet(item)[1]);
      const values = data.constants || [];
      const many = cells.length !== 1;
      const left = many ? `${cells[0]}:${cells[cells.length - 1]}` : cells[0];
      const holds = many
        ? `${left}, right above it, hold ${values.join(" and ")} and aren't included`
        : `${left}, right above it, holds ${values[0]} and isn't included`;
      return ["Total leaves out the numbers above it",
        `${upperFirst(where)} adds up ${pyStr(data.range)}, but ${holds}. Excel doesn't extend a total's range to a row added right above the total.`,
        `If ${left} belong${many ? "" : "s"} in the total, extend the range to ${cells[cells.length - 1] || ""}.`];
    }
    case "deleted_reference_hidden": {
      where = lintCopies(where, location, data, "are built the same way");
      return ["Formula refers to deleted cells",
        `${upperFirst(where)} has the formula ${get(after, "formula")}, which refers to #REF!: a cell, range or sheet it used was deleted. `
          + "It shows no error, because IFERROR, an ISERROR or ISNUMBER test, or an IF branch not taken keeps the error out of the result, "
          + "so the result leaves out whatever that reference pointed to.",
        "Find what the formula used to refer to (an earlier version, or the same formula in a neighbouring cell) and point it there, or remove that part of the formula."];
    }
    case "lookup_on_unsorted_data": {
      where = lintCopies(where, location, data, "look up the same data this way");
      const [first, second] = (data.references || ["", ""]).slice(0, 2).map((item) => splitSheet(item)[1]);
      const others = (data.others || []).map((item) => splitSheet(item)[1]);
      const compared = {number: "numbers", text: "text values", boolean: "TRUE/FALSE values"};
      const expects = `${upperFirst(where)} has the formula ${get(after, "formula")}. This ${data.function} matches approximately, which expects ${pyStr(data.range)} sorted in ${data.detail} order. `;
      if (data.lookup_class === "mixed") {
        let what;
        if (!data.key_type) {
          what = `Its keys mix types out of Excel's order (numbers, then text, then TRUE/FALSE; ${first} comes before ${second}), `
            + "and the formula doesn't show the type of the value it looks up, so which keys it compares can't be told.";
        } else {
          const listed = others.slice(0, 5).join(", ") + (others.length > 5 ? ` and ${others.length - 5} more` : "");
          const many = others.length !== 1;
          const types = data.other_types || [];
          const named = {number: "number", text: "text", boolean: "TRUE/FALSE"};
          const kind = types.length === 1 ? `${named[types[0]]} ` : "";
          let cells = `${others.length} ${kind}cell${many ? "s" : ""}`;
          if (!kind) cells += " of other types";
          what = `Its ${compared[data.key_type]} are in order, with ${cells} (${listed}) among them`
            + (data.numbers_as_text ? " that look like numbers but are text" : "")
            + ". An approximate lookup usually skips keys of another type than the value it looks up, so those cells are usually never matched.";
        }
        return ["Approximate lookup range mixes types", expects + what,
          "If those cells are meant to be found, give them the same type as the rest (numbers stored as text: convert them to numbers); if not, leave them out of the range. Or use an exact match (FALSE or 0 as the last argument)."];
      }
      if (data.header !== null && data.header !== undefined && others.length > 1) {
        return ["Approximate lookup range includes text above its values",
          expects + `Its values are in order except ${others.length} text cells above them (${others[0]}:${others[others.length - 1]}, "${data.header}" first): Excel sorts text after numbers, so the range isn't in the order Excel expects. `
            + "The lookup usually still finds the right row, but that isn't guaranteed while the text is in the range.",
          `Start the range below ${others[others.length - 1]}, or use an exact match (FALSE or 0 as the last argument).`];
      }
      if (data.header !== null && data.header !== undefined) {
        return ["Approximate lookup range includes a heading",
          `${upperFirst(where)} has the formula ${get(after, "formula")}. This ${data.function} matches approximately, which expects ${pyStr(data.range)} sorted in ${data.detail} order. `
            + `Its values are in order except the heading "${data.header}" in ${first}, above them: Excel sorts text after numbers, so the range isn't in the order Excel expects. `
            + "The lookup usually still finds the right row, but that isn't guaranteed while the heading is in the range.",
          `Start the range at ${second}, below the heading, or use an exact match (FALSE or 0 as the last argument).`];
      }
      return ["Approximate lookup on unsorted data",
        `${upperFirst(where)} has the formula ${get(after, "formula")}. This ${data.function} matches approximately, which only works when ${pyStr(data.range)} is sorted in ${data.detail} order, and it isn't (${first} comes before ${second}). It can return a value from the wrong row without any error.`,
        "Use an exact match (FALSE or 0 as the last argument), or sort the data if a nearest match is intended, as for rate brackets."];
    }
    case "numbers_stored_as_text": {
      const cells = (data.locations || []).map((item) => splitSheet(item)[1]);
      const listed = cells.slice(0, 5).join(", ") + (cells.length > 5 ? ` and ${cells.length - 5} more` : "");
      const many = cells.length !== 1;
      return ["Numbers stored as text",
        `On the ${pyStr(splitSheet(location)[0])} sheet, ${listed} ${many ? "hold" : "holds"} text that looks like a number, in a column of numbers. SUM and most formulas skip text, so ${many ? "these amounts are" : "this amount is"} left out without an error.`,
        `Convert ${many ? "them" : "it"} to numbers.`];
    }
    case "volatile_function": {
      const fn = data.function;
      const cells = (data.locations || []).map((item) => splitSheet(item)[1]);
      const n = cells.length;
      const listed = cells.slice(0, 5).join(", ") + (n > 5 ? ` and ${n - 5} more` : "");
      const why = ["NOW", "TODAY", "RAND", "RANDBETWEEN"].includes(fn)
        ? "changes every time the workbook recalculates, so the saved results depend on when it was opened"
        : "makes Excel recalculate on every change and hides which cells a formula uses";
      return [`Volatile function ${fn}`,
        `${n} formula${n !== 1 ? "s" : ""} on the ${pyStr(data.sheet)} sheet use${n !== 1 ? "" : "s"} ${fn} (${listed}). ${fn} ${why}.`,
        ["INDIRECT", "OFFSET"].includes(fn) ? "Use INDEX or a direct reference instead."
          : "Put it in one input cell that other formulas refer to, or type the value."];
    }
    case "new_error":
      return [`New ${get(after, "value")} error`,
        `${upperFirst(where)} now shows ${get(after, "value")}${after.formula ? ` (formula ${after.formula})` : ""}. It didn't before the edit.`,
        "Fix the formula or the cells it refers to."];
    case "existing_error": {
      const was = before.value;
      const already = was === undefined || was === null || was === after.value
        ? "It already did before the edit" : `It showed ${pyStr(was)} before the edit`;
      return [`Existing ${get(after, "value")} error`,
        `${upperFirst(where)} shows ${get(after, "value")}. ${already}, so the edit didn't cause it.`,
        "No action needed for this check; fix it if the error isn't intended."];
    }
    case "missing_sheet":
    case "existing_missing_sheet": {
      const sheet = data.sheet;
      const uses = `${upperFirst(where)} has the formula ${get(after, "formula")}, which uses the ${sheet} sheet.`;
      if (kind === "existing_missing_sheet") {
        return ["Formula refers to a missing sheet",
          `${uses} The workbook has no sheet called ${sheet}, and didn't before the edit either, so the edit didn't cause it.`,
          "No action needed for this check; fix the formula if it should use another sheet."];
      }
      const cause = data.renamed_to ? `That sheet was renamed to ${data.renamed_to} without updating this formula.`
        : data.deleted ? "That sheet was deleted." : `The workbook has no sheet called ${sheet}.`;
      const result = ["number", "text", "bool", "date"].includes(after.value_type)
        ? ` Its saved result, ${show(after.value, after.value_type)}, is left over from before, and Excel will show #REF! when it recalculates.`
        : " Excel will show #REF! when it recalculates.";
      return [data.deleted ? "Formula refers to a deleted sheet" : "Formula refers to a missing sheet",
        `${uses} ${cause}${result}`,
        `Restore the ${sheet} sheet, or point the formula at the cells it should use.`];
    }
    case "formula_changed":
      return ["Formula changed", `${upperFirst(where)} changed from ${get(before, "formula")} to ${get(after, "formula")}.`,
        formulaChangedNextStep(before.formula, after.formula)];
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
        "Recalculate and save a copy in Excel or LibreOffice Calc, then check again."];
    }
    case "not_calculated_untouched": {
      const count = data.count ?? 1;
      const many = count !== 1;
      return ["Formulas without results, not affected by the edit",
        `${count} formula${many ? "s have" : " has"} no saved result, which happens when a file is saved by a script instead of Excel. ${many ? "They and the cells they use are" : "It and the cells it uses are"} unchanged since the original, so the edit can't have given ${many ? "them" : "it"} a new error.`,
        "Nothing to do. To see their results, open the workbook in Excel or LibreOffice and save it."];
    }
    case "rule_failed":
      return ["Rule not met", `${pyStr(data.rule_label)}: ${pyStr(data.reason)}`,
        "Fix the workbook, or update the rule if the requirement has changed."];
    case "rule_not_checked":
      return ["Rule couldn't be checked", `${pyStr(data.rule_label)}: ${pyStr(data.reason)}`,
        "Fix the rule or the workbook so the rule can run."];
    case "request_done_wrong":
      return ["Request done wrong",
        `Request ${pyStr(data.request)} in the change list ("${pyStr(data.request_text)}") was edited, but its check doesn't pass: ${pyStr(data.reason)}`,
        "Fix the cells, or correct the request in the change list if it was wrong."];
    case "request_not_done": {
      const note = data.note;
      return ["Request not done",
        `Request ${pyStr(data.request)} in the change list ("${pyStr(data.request_text)}") covers ${location}, but none of those cells was edited.` +
          (note ? ` The editor's note: ${sentence(note)}` : ""),
        "Make the change, or check that leaving it out is intended."];
    }
    case "edit_not_requested": {
      const n = data.count ?? 1;
      const cells = data.locations && data.locations.length ? data.locations : [location];
      const listed = cells.slice(0, 5).join(", ") + (n > 5 ? ` and ${n - 5} more` : "");
      return [n !== 1 ? "Edits nobody asked for" : "Edit nobody asked for",
        `${n} ${n !== 1 ? "cells were" : "cell was"} edited without being covered by any new request in the change list: ${listed}.`,
        "Check these edits are intended, and add them to the change list if they are."];
    }
    case "change_list_removed": {
      const n = data.count ?? 0;
      return ["Change list removed",
        `The original had a change list on the ${location} sheet (${n} request${n !== 1 ? "s" : ""}), but the edited workbook has none, so the edits can't be checked against what was asked.`,
        "Restore the change list sheet, or check the edits by hand."];
    }
    case "change_list_unreadable":
      return ["Change list couldn't be read", pyStr(data.reason ?? ""),
        "Fix the change list sheet so it follows the format in docs/CHANGE_LIST.md."];
    case "no_baseline":
      return ["No original to compare with",
        "Attestory doesn't have the workbook as it was before the edit, so it can't tell what changed. It still checked the edited file for errors and rules.",
        "Check the original and the edited workbook together."];
    default:
      return [upperFirst(kind.replaceAll("_", " ").toLowerCase()), pyStr(data.reason ?? ""), ""];
  }
}

// ---------------------------------------------------------------- difflib

// Port of Python's difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes().
// Elements are compared with ===, so callers pass strings.
function opcodes(a, b) {
  const b2j = new Map();
  b.forEach((element, index) => {
    if (!b2j.has(element)) b2j.set(element, []);
    b2j.get(element).push(index);
  });
  const longest = (alo, ahi, blo, bhi) => {
    let besti = alo;
    let bestj = blo;
    let bestsize = 0;
    let j2len = new Map();
    for (let i = alo; i < ahi; i++) {
      const next = new Map();
      for (const j of b2j.get(a[i]) || []) {
        if (j < blo) continue;
        if (j >= bhi) break;
        const k = (j2len.get(j - 1) || 0) + 1;
        next.set(j, k);
        if (k > bestsize) { besti = i - k + 1; bestj = j - k + 1; bestsize = k; }
      }
      j2len = next;
    }
    while (besti > alo && bestj > blo && a[besti - 1] === b[bestj - 1]) { besti--; bestj--; bestsize++; }
    while (besti + bestsize < ahi && bestj + bestsize < bhi && a[besti + bestsize] === b[bestj + bestsize]) bestsize++;
    return [besti, bestj, bestsize];
  };
  const queue = [[0, a.length, 0, b.length]];
  const blocks = [];
  while (queue.length) {
    const [alo, ahi, blo, bhi] = queue.pop();
    const [i, j, k] = longest(alo, ahi, blo, bhi);
    if (k) {
      blocks.push([i, j, k]);
      if (alo < i && blo < j) queue.push([alo, i, blo, j]);
      if (i + k < ahi && j + k < bhi) queue.push([i + k, ahi, j + k, bhi]);
    }
  }
  blocks.sort((x, y) => x[0] - y[0] || x[1] - y[1] || x[2] - y[2]);
  const merged = [];
  let [i1, j1, k1] = [0, 0, 0];
  for (const [i2, j2, k2] of blocks) {
    if (i1 + k1 === i2 && j1 + k1 === j2) k1 += k2;
    else {
      if (k1) merged.push([i1, j1, k1]);
      [i1, j1, k1] = [i2, j2, k2];
    }
  }
  if (k1) merged.push([i1, j1, k1]);
  merged.push([a.length, b.length, 0]);
  const codes = [];
  let i = 0;
  let j = 0;
  for (const [ai, bj, size] of merged) {
    let tag = "";
    if (i < ai && j < bj) tag = "replace";
    else if (i < ai) tag = "delete";
    else if (j < bj) tag = "insert";
    if (tag) codes.push([tag, i, ai, j, bj]);
    i = ai + size;
    j = bj + size;
    if (size) codes.push(["equal", ai, i, bj, j]);
  }
  return codes;
}

// ---------------------------------------------------------------- align

// Port of attestory.core.align: realign an original's cells across inserted
// and deleted rows and columns.

const MAX_ALIGNED_CELLS = 200000;
const MAX_LCS_CELLS = 250000;
const CELL_PART = /^(\$?)([A-Z]{1,3})(\$?)([0-9]+)$/;
const COL_PART = /^(\$?)([A-Z]{1,3})$/;
const ROW_PART = /^(\$?)([0-9]+)$/;
const CELL_ID = /^([A-Z]{1,3})([0-9]+)$/;
const DELETED_SUFFIX = " (deleted)";

// Python's string order (by code point), without copying the strings: UTF-16
// order is the same except that a surrogate (a code point past U+FFFF) sorts
// after U+E000-U+FFFF. Workbook text is XML, which has no lone surrogates.
function compareCodePoints(a, b) {
  if (a === b) return 0;
  const n = Math.min(a.length, b.length);
  for (let k = 0; k < n; k++) {
    const x = a.charCodeAt(k);
    const y = b.charCodeAt(k);
    if (x === y) continue;
    const xs = x >= 0xd800 && x <= 0xdfff;
    if (xs !== (y >= 0xd800 && y <= 0xdfff)) return xs ? 1 : -1;
    return x - y;
  }
  return a.length - b.length; // a prefix sorts first
}

/** target.push(...items) for any number of items: a call takes only so many arguments. */
function pushAll(target, items) {
  for (const item of items) target.push(item);
  return target.length;
}

/** Math.max(...values) for any number of values. */
function maxOf(values) {
  let max = -Infinity;
  for (const value of values) if (value > max) max = value;
  return max;
}

class AxisMap {
  constructor(mapping, oldCount, newCount) {
    this.mapping = mapping;
    this.oldCount = oldCount;
    this.newCount = newCount;
    this.lastOld = mapping.size ? maxOf(mapping.keys()) : 0;
    const ordered = [...mapping].sort(([a], [b]) => a - b);
    this.nonMonotonic = ordered.some(
      ([, now], index) => index > 0 && ordered[index - 1][1] > now);
    const lastNew = mapping.size ? maxOf(mapping.values()) : 0;
    const image = new Set(mapping.values());
    this.deleted = [];
    for (let i = 1; i <= this.lastOld; i++) if (!mapping.has(i)) this.deleted.push(i);
    this.inserted = [];
    for (let j = 1; j <= lastNew; j++) if (!image.has(j)) this.inserted.push(j);
  }

  get isIdentity() {
    return !this.deleted.length && !this.inserted.length
      && [...this.mapping].every(([old, now]) => old === now);
  }

  // JavaScript only, for desktop alerts: where a line of the edited sheet
  // was in the original, as [line, 0]. A line inserted since then is the
  // next original line after it and how many lines above that it sits, so
  // a line inserted above it later doesn't change the answer.
  originOf(index) {
    if (!this.mapping.size) return [index, 0];
    this.inverse ??= new Map([...this.mapping].map(([old, now]) => [now, old]));
    if (this.inverse.has(index)) return [this.inverse.get(index), 0];
    const shifted = index - this.mapping.get(this.lastOld) + this.lastOld;
    if (shifted > this.lastOld && this.mapIndex(shifted) === index) return [shifted, 0];
    for (let next = index + 1; next <= index + this.newCount; next++) {
      if (this.inverse.has(next)) return [this.inverse.get(next), next - index];
    }
    return [index, 0];
  }

  mapIndex(index) {
    if (this.mapping.has(index)) return this.mapping.get(index);
    if (!this.mapping.size) return index;
    if (index > this.lastOld) return index + this.mapping.get(this.lastOld) - this.lastOld;
    return null;
  }

  // Port of AxisMap.map_span: the span's first and last lines that weren't
  // deleted, looked for from each end; where lines inside it were reordered,
  // its surviving lines' new places, first to last.
  mapSpan(start, end) {
    if (this.nonMonotonic) {
      let min = null;
      let max = null;
      for (let i = start; i <= end; i++) {
        const index = this.mapIndex(i);
        if (index === null) continue;
        min = min === null ? index : Math.min(min, index);
        max = max === null ? index : Math.max(max, index);
      }
      return min === null ? null : [min, max];
    }
    let first = null;
    for (let i = start; i <= end && first === null; i++) first = this.mapIndex(i);
    if (first === null) return null;
    let last = null;
    for (let i = end; i >= start && last === null; i--) last = this.mapIndex(i);
    return [first, last];
  }
}

function mapCell(alignment, col, row) {
  const newRow = alignment.rows.mapIndex(row);
  const newCol = alignment.cols.mapIndex(col);
  return newRow === null || newCol === null ? null : [newCol, newRow];
}

function splitCellId(cellId) {
  const match = CELL_ID.exec(cellId || "");
  return match ? [columnIndex(match[1]), Number(match[2])] : null;
}

function splitOperand(value) {
  let sheet;
  let reference;
  if (value.startsWith("'")) {
    let index = 1;
    while (index < value.length) {
      if (value[index] === "'") {
        if (index + 1 < value.length && value[index + 1] === "'") { index += 2; continue; }
        break;
      }
      index++;
    }
    if (index + 1 >= value.length || value[index + 1] !== "!") return null;
    sheet = value.slice(1, index).replaceAll("''", "'");
    reference = value.slice(index + 2);
  } else if (value.includes("!")) {
    const at = value.lastIndexOf("!");
    sheet = value.slice(0, at);
    reference = value.slice(at + 1);
  } else {
    return [null, value];
  }
  if (sheet.includes("[") || sheet.includes(":")) return null;
  return [sheet.toUpperCase(), reference];
}

function parseReference(reference) {
  const parts = reference.replace(/[a-z]+/g, s => s.toUpperCase()).split(":");
  if (parts.length !== 1 && parts.length !== 2) return null;
  if (parts.every((p) => CELL_PART.test(p))) return parts.map((p) => ["cell", CELL_PART.exec(p)]);
  if (parts.length === 2 && parts.every((p) => COL_PART.test(p))) return parts.map((p) => ["col", COL_PART.exec(p)]);
  if (parts.length === 2 && parts.every((p) => ROW_PART.test(p))) return parts.map((p) => ["row", ROW_PART.exec(p)]);
  return null;
}

// Port of attestory.core.align._split_external: a reference into another
// workbook as [book and sheet as written, reference]; not one across sheets.
function splitExternal(value) {
  const at = value.lastIndexOf("!");
  if (at < 0) return null;
  const prefix = value.slice(0, at);
  if (!prefix.includes("[") || prefix.includes(":")) return null;
  return [prefix, value.slice(at + 1)];
}

// external: references into other workbooks are rewritten too (relativeForm).
function rewriteFormula(normFormula, rewriteOperand, external = false) {
  if (!normFormula) return normFormula;
  let body = normFormula;
  const wrapped = body.startsWith("{") && body.endsWith("}");
  if (wrapped) body = body.slice(1, -1);
  let tokens;
  try { tokens = tokenize(`=${body}`); } catch (error) {
    if (error instanceof TokenizerError) return normFormula;
    throw error;
  }
  const pieces = tokens.map((t) => {
    let value = t.value;
    if (t.type === T.OPERAND && t.subtype === T.RANGE) {
      const split = splitOperand(value) ?? (external ? splitExternal(value) : null);
      if (split !== null) {
        const [sheet, reference] = split;
        const parsed = parseReference(reference);
        if (parsed !== null) {
          const replacement = rewriteOperand(sheet, parsed);
          if (replacement !== null && replacement !== undefined) {
            value = value.slice(0, value.length - reference.length) + replacement;
          }
        }
      }
    }
    return value;
  });
  const rebuilt = pieces.join("");
  return wrapped ? `{${rebuilt}}` : rebuilt;
}

// Port of attestory.core.align.sheet_prefix / rename_sheets / narrowed_ranges.
const PLAIN_SHEET = /^[A-Za-z_][A-Za-z0-9_.]*$/;

function sheetPrefix(name) {
  if (PLAIN_SHEET.test(name) && !CELL_PART.test(name.toUpperCase())) return name;
  return `'${name.replaceAll("'", "''")}'`;
}

function formulaTokens(normFormula) {
  let body = normFormula;
  const wrapped = body.startsWith("{") && body.endsWith("}");
  if (wrapped) body = body.slice(1, -1);
  try { return [tokenize(`=${body}`), wrapped]; } catch (error) {
    if (error instanceof TokenizerError) return [null, wrapped];
    throw error;
  }
}

function renameSheets(normFormula, renames, upper = true) {
  if (!normFormula || !renames.size) return normFormula;
  const [tokens, wrapped] = formulaTokens(normFormula);
  if (tokens === null) return normFormula;
  const rebuilt = tokens.map((t) => {
    if (t.type === T.OPERAND && t.subtype === T.RANGE) {
      const split = splitOperand(t.value);
      if (split !== null && split[0] !== null && renames.has(split[0])) {
        const value = `${sheetPrefix(renames.get(split[0]))}!${split[1]}`;
        return upper ? value.toUpperCase() : value;
      }
    }
    return t.value;
  }).join("");
  return wrapped ? `{${rebuilt}}` : rebuilt;
}

// Port of attestory.core.align.MAX_COLUMN / MAX_ROW / _box.
const MAX_COLUMN = 16384;
const MAX_ROW = 1048576;

function box(parsed) {
  if (parsed === null || parsed.length !== 2) return null;
  if (parsed[0][0] === "col") {
    const cols = parsed.map(([, m]) => columnIndex(m[2]));
    return [Math.min(...cols), 1, Math.max(...cols), MAX_ROW];
  }
  if (parsed[0][0] === "row") {
    const rows = parsed.map(([, m]) => Number(m[2]));
    return [1, Math.min(...rows), MAX_COLUMN, Math.max(...rows)];
  }
  const cols = parsed.map(([, m]) => columnIndex(m[2]));
  const rows = parsed.map(([, m]) => Number(m[4]));
  return [Math.min(...cols), Math.min(...rows), Math.max(...cols), Math.max(...rows)];
}

function narrowedRanges(oldFormula, newFormula) {
  if (!oldFormula || !newFormula) return [];
  const [oldTokens] = formulaTokens(oldFormula);
  const [newTokens] = formulaTokens(newFormula);
  if (oldTokens === null || newTokens === null || oldTokens.length !== newTokens.length) return [];
  const narrowed = [];
  for (let i = 0; i < oldTokens.length; i++) {
    const a = oldTokens[i];
    const b = newTokens[i];
    if (a.type === b.type && a.subtype === b.subtype && a.value === b.value) continue;
    if (!(a.type === T.OPERAND && b.type === T.OPERAND && a.subtype === T.RANGE && b.subtype === T.RANGE)) return [];
    const oldSplit = splitOperand(a.value);
    const newSplit = splitOperand(b.value);
    if (oldSplit === null || newSplit === null || oldSplit[0] !== newSplit[0]) return [];
    const outer = box(parseReference(oldSplit[1]));
    let inner = parseReference(newSplit[1]);
    if (inner !== null && inner.length === 1 && inner[0][0] === "cell") inner = [inner[0], inner[0]];
    inner = box(inner);
    if (outer === null || inner === null) return [];
    if (!(outer[0] <= inner[0] && outer[1] <= inner[1] && inner[2] <= outer[2] && inner[3] <= outer[3])) return [];
    if (inner.some((value, k) => value !== outer[k])) narrowed.push([a.value, b.value]);
  }
  return narrowed;
}

// Alignment, sort detection and lint all ask for the same copied formula.
// Only position and the normalized text determine this representation.
const RELATIVE_CACHE = new TextCache(1_000_000);
function relativeForm(normFormula, col, row, absolute = false) {
  if (!normFormula) return normFormula;
  const key = `${absolute ? 1 : 0}:${col}:${row}:${normFormula}`;
  return (activeSyntax?.relative ?? RELATIVE_CACHE).get(key, () => copiedFormula(normFormula, col, row, absolute));
}

function copiedFormula(normFormula, col, row, absolute) {
  const part = (index, anchored, own, axis) => (absolute && anchored ? `${axis}${index}` : `${axis}[${index - own}]`);
  return rewriteFormula(normFormula, (sheet, parsed) => parsed.map(([kind, m]) => {
    if (kind === "cell") return part(Number(m[4]), m[3], row, "R") + part(columnIndex(m[2]), m[1], col, "C");
    if (kind === "col") return part(columnIndex(m[2]), m[1], col, "C");
    return part(Number(m[2]), m[1], row, "R");
  }).join(":"), true);  // Excel copies a reference into another workbook as any other
}

function translateMoved(normFormula, ownSheet, alignments) {
  const own = ownSheet.toUpperCase();
  return rewriteFormula(normFormula, (sheet, parsed) => {
    const alignment = alignments.get(sheet || own);
    if (alignment === undefined) return null;
    const kind = parsed[0][0];
    if (kind === "cell") {
      const cols = parsed.map(([, m]) => columnIndex(m[2]));
      const rows = parsed.map(([, m]) => Number(m[4]));
      if (parsed.length === 1) {
        const mapped = mapCell(alignment, cols[0], rows[0]);
        if (mapped === null) return "#REF!";
        const m = parsed[0][1];
        return `${m[1]}${columnLetter(mapped[0])}${m[3]}${mapped[1]}`;
      }
      const colSpan = alignment.cols.mapSpan(Math.min(...cols), Math.max(...cols));
      const rowSpan = alignment.rows.mapSpan(Math.min(...rows), Math.max(...rows));
      if (colSpan === null || rowSpan === null) return "#REF!";
      const [first, last] = [parsed[0][1], parsed[1][1]];
      return `${first[1]}${columnLetter(colSpan[0])}${first[3]}${rowSpan[0]}:`
        + `${last[1]}${columnLetter(colSpan[1])}${last[3]}${rowSpan[1]}`;
    }
    const axis = kind === "col" ? alignment.cols : alignment.rows;
    const values = parsed.map(([, m]) => (kind === "col" ? columnIndex(m[2]) : Number(m[2])));
    const span = axis.mapSpan(Math.min(...values), Math.max(...values));
    if (span === null) return "#REF!";
    const render = kind === "col" ? columnLetter : String;
    const [first, last] = [parsed[0][1], parsed[1][1]];
    return `${first[1]}${render(span[0])}:${last[1]}${render(span[1])}`;
  });
}

// (col,row) -> [kind, value], keyed "col,row".
function grid(rows) {
  const cells = new Map();
  for (const record of rows) {
    const position = splitCellId(record.cell_id || "");
    if (position === null) continue;
    const [col, row] = position;
    if (record.is_formula) cells.set(`${col},${row}`, {
      col, row, sig: ["=", relativeForm(record.norm_formula || "", col, row, true)],
    });
    else if (record.val_str) cells.set(`${col},${row}`, {col, row, sig: ["v", record.val_str]});
  }
  return cells;
}

const sameSig = (x, y) => x !== undefined && y !== undefined && x[0] === y[0] && x[1] === y[1];

function looseSig(sig) {
  return sig[0] === "=" || PY_FLOAT.test(sig[1]) ? null : sig;
}

function lineSignatures(cells, axis, count, loose) {
  const lines = Array.from({length: count}, () => []);
  for (const cell of cells.values()) {
    const sig = loose ? looseSig(cell.sig) : cell.sig;
    if (sig === null) continue;
    const at = axis === 1 ? cell.row : cell.col;
    const other = axis === 1 ? cell.col : cell.row;
    lines[at - 1].push([other, sig[0], sig[1]]);
  }
  return lines.map((line) => JSON.stringify(line.sort((x, y) => x[0] - y[0])));
}

function uniqueLines(lines, taken) {
  const counts = new Map();
  lines.forEach((line) => counts.set(line, (counts.get(line) || 0) + 1));
  return new Map(lines.flatMap((line, index) => (
    line !== "[]" && counts.get(line) === 1 && !taken.has(index + 1) ? [[line, index + 1]] : []
  )));
}

// Port of align._unique_matches: old line -> new line for lines that occur
// once on each side, leaving out lines already matched; by old line.
function uniqueMatches(oldLines, newLines, takenOld, takenNew) {
  const old = uniqueLines(oldLines, takenOld);
  const now = uniqueLines(newLines, takenNew);
  return [...old].filter(([line]) => now.has(line))
    .map(([line, index]) => [index, now.get(line)]).sort((a, b) => a[0] - b[0] || a[1] - b[1]);
}

// Port of align._typed: the grid's typed values, without its formulas.
function typedCells(cells) {
  return new Map([...cells].filter(([, cell]) => cell.sig[0] !== "="));
}

function lcsOpcodes(old, now) {
  const width = now.length + 1;
  const scores = new Uint32Array((old.length + 1) * width);
  for (let i = old.length - 1; i >= 0; i--) {
    for (let j = now.length - 1; j >= 0; j--) {
      scores[i * width + j] = old[i] === now[j]
        ? scores[(i + 1) * width + j + 1] + 1
        : Math.max(scores[(i + 1) * width + j], scores[i * width + j + 1]);
    }
  }
  const matches = [];
  let i = 0;
  let j = 0;
  while (i < old.length && j < now.length) {
    if (old[i] === now[j]) matches.push([i++, j++]);
    else if (scores[(i + 1) * width + j] > scores[i * width + j + 1]) i++;
    else j++;
  }
  const result = [];
  let i1 = 0;
  let j1 = 0;
  for (const [i, j] of [...matches, [old.length, now.length]]) {
    if (i > i1 || j > j1) {
      result.push([i > i1 ? (j > j1 ? "replace" : "delete") : "insert", i1, i, j1, j]);
    }
    if (i < old.length) result.push(["equal", i, i + 1, j, j + 1]);
    i1 = i + 1;
    j1 = j + 1;
  }
  return result;
}

function matchLines(old, now, oldLoose, nowLoose) {
  const mapping = new Map();
  const pair = (i1, j1, length) => { for (let o = 0; o < length; o++) mapping.set(i1 + o + 1, j1 + o + 1); };
  const changes = old.length && now.length && old.length * now.length <= MAX_LCS_CELLS
    ? lcsOpcodes(old, now) : opcodes(old, now);
  for (const [tag, i1, i2, j1, j2] of changes) {
    if (tag === "equal" || (tag === "replace" && i2 - i1 === j2 - j1)) pair(i1, j1, i2 - i1);
    else if (tag === "replace") {
      for (const [inner, a1, a2, b1, b2] of opcodes(oldLoose.slice(i1, i2), nowLoose.slice(j1, j2))) {
        if (inner === "equal" || (inner === "replace" && a2 - a1 === b2 - b1)) pair(i1 + a1, j1 + b1, a2 - a1);
      }
    }
  }
  return mapping;
}

const maxAxis = (cells, axis) => {
  let max = 0;
  for (const cell of cells.values()) max = Math.max(max, axis === 1 ? cell.row : cell.col);
  return max;
};

function axisMap(oldGrid, newGrid, axis) {
  const oldCount = maxAxis(oldGrid, axis);
  const newCount = maxAxis(newGrid, axis);
  const oldExact = lineSignatures(oldGrid, axis, oldCount, false);
  const newExact = lineSignatures(newGrid, axis, newCount, false);
  const oldLoose = lineSignatures(oldGrid, axis, oldCount, true);
  const newLoose = lineSignatures(newGrid, axis, newCount, true);
  const mapping = matchLines(oldExact, newExact, oldLoose, newLoose);
  if (axis === 0) {
    // Port of align._axis_map's column anchors: whole column, then typed
    // values alone, then text labels, each occurring once on each side.
    const oldValues = lineSignatures(typedCells(oldGrid), axis, oldCount, false);
    const newValues = lineSignatures(typedCells(newGrid), axis, newCount, false);
    const anchors = new Map();
    for (const [oldLines, newLines] of [[oldExact, newExact], [oldValues, newValues], [oldLoose, newLoose]]) {
      const found = uniqueMatches(oldLines, newLines, new Set(anchors.keys()), new Set(anchors.values()));
      for (const [i, j] of found) anchors.set(i, j);
    }
    const anchoredNew = new Set(anchors.values());
    const kept = [...mapping].filter(([i, j]) => !anchors.has(i) && !anchoredNew.has(j));
    mapping.clear();
    for (const [i, j] of [...kept, ...anchors]) mapping.set(i, j);
  }
  return new AxisMap(mapping, oldCount, newCount);
}

function identityAxis(oldCount, newCount) {
  const mapping = new Map();
  for (let i = 1; i <= Math.min(oldCount, newCount); i++) mapping.set(i, i);
  return new AxisMap(mapping, oldCount, newCount);
}

function score(oldGrid, newGrid, alignment) {
  let total = 0;
  for (const cell of oldGrid.values()) {
    const mapped = mapCell(alignment, cell.col, cell.row);
    if (mapped !== null && sameSig(newGrid.get(`${mapped[0]},${mapped[1]}`)?.sig, cell.sig)) total++;
  }
  return total;
}

function hasMoves(oldGrid, newGrid, map, axis) {
  // Old lines pushed past the end of the sheet by the last match's offset are gone too.
  const gone = [...map.deleted];
  if (map.mapping.size) {
    for (let i = map.lastOld + 1; i <= map.oldCount; i++) if (map.mapIndex(i) > map.newCount) gone.push(i);
  }
  if (!gone.length || !map.inserted.length) return false;
  const oldLines = lineSignatures(oldGrid, axis, map.oldCount, false);
  const newLines = lineSignatures(newGrid, axis, map.newCount, false);
  const deleted = new Set(gone.map((i) => oldLines[i - 1]).filter((line) => line !== "[]"));
  return map.inserted.some((j) => deleted.has(newLines[j - 1]));
}

// Port of attestory.core.align._contents: what grid() reads from each cell,
// before working out relative forms.
function alignContents(rows) {
  const contents = new Map();
  for (const record of rows) {
    if (record.is_formula) contents.set(record.cell_id || "", `=${record.norm_formula || ""}`);
    else if (record.val_str) contents.set(record.cell_id || "", `v${record.val_str}`);
  }
  return contents;
}

function sameContents(a, b) {
  if (a.size !== b.size) return false;
  for (const [key, value] of a) if (b.get(key) !== value) return false;
  return true;
}

function alignSheet(oldRows, newRows) {
  // The same cells give the same grids, whose alignment is the identity:
  // most sheets of a saved workbook weren't touched.
  if (sameContents(alignContents(oldRows), alignContents(newRows))) return null;
  const oldGrid = grid(oldRows);
  const newGrid = grid(newRows);
  if (!oldGrid.size || !newGrid.size) return null;
  if (oldGrid.size + newGrid.size > MAX_ALIGNED_CELLS) return null;
  const oldRowCount = maxAxis(oldGrid, 1);
  const newRowCount = maxAxis(newGrid, 1);
  const oldColCount = maxAxis(oldGrid, 0);
  const newColCount = maxAxis(newGrid, 0);
  const identity = {rows: identityAxis(oldRowCount, newRowCount), cols: identityAxis(oldColCount, newColCount)};

  const rows = axisMap(oldGrid, newGrid, 1);
  if (hasMoves(oldGrid, newGrid, rows, 1)) return null;
  const shifted = new Map();
  for (const cell of oldGrid.values()) {
    const newRow = rows.mapIndex(cell.row);
    if (newRow !== null) shifted.set(`${cell.col},${newRow}`, {col: cell.col, row: newRow, sig: cell.sig});
  }
  let cols = shifted.size ? axisMap(shifted, newGrid, 0) : identity.cols;
  cols = new AxisMap(cols.mapping, oldColCount, newColCount);
  if (hasMoves(shifted, newGrid, cols, 0)) return null;
  const candidate = {rows, cols};
  if (candidate.rows.isIdentity && candidate.cols.isIdentity) return null;
  if (score(oldGrid, newGrid, candidate) <= score(oldGrid, newGrid, identity)) return null;
  return candidate;
}

function alignSnapshots(oldRows, newRows) {
  const group = (rows) => {
    const bySheet = new Map();
    for (const record of rows) {
      const sheet = record.sheet_name || "";
      if (!bySheet.has(sheet)) bySheet.set(sheet, []);
      bySheet.get(sheet).push(record);
    }
    return bySheet;
  };
  const oldBySheet = group(oldRows);
  const newBySheet = group(newRows);
  const alignments = new Map();
  for (const [sheet, rows] of oldBySheet) {
    if (!sheet || !newBySheet.has(sheet)) continue;
    const alignment = alignSheet(rows, newBySheet.get(sheet));
    if (alignment !== null) alignments.set(sheet.toUpperCase(), alignment);
  }
  return alignments;
}

function remapOldRows(oldRows, alignments) {
  const moved = new Map();
  const remapped = oldRows.map((original) => {
    const record = {...original};
    const sheet = record.sheet_name || "";
    const alignment = alignments.get(sheet.toUpperCase());
    const position = splitCellId(record.cell_id || "");
    if (alignment !== undefined && position !== null) {
      const mapped = mapCell(alignment, ...position);
      if (mapped === null) record.cell_id += DELETED_SUFFIX;
      else {
        const newId = `${columnLetter(mapped[0])}${mapped[1]}`;
        if (newId !== record.cell_id) moved.set(`${sheet}!${newId}`, `${sheet}!${record.cell_id}`);
        record.cell_id = newId;
      }
    }
    if (record.is_formula && record.norm_formula) record.norm_formula = translateMoved(record.norm_formula, sheet, alignments);
    return record;
  });
  return [remapped, moved];
}

function runs(indices) {
  const out = [];
  for (const index of [...indices].sort((a, b) => a - b)) {
    if (out.length && index === out[out.length - 1][1] + 1) out[out.length - 1][1] = index;
    else out.push([index, index]);
  }
  return out;
}

function structuralChanges(alignments, sheetNames) {
  const changes = [];
  for (const key of [...alignments.keys()].sort(compareCodePoints)) {
    const alignment = alignments.get(key);
    const sheet = sheetNames.get(key) ?? key;
    for (const [axisName, axis, render] of [["row", alignment.rows, String], ["column", alignment.cols, columnLetter]]) {
      for (const [action, indices] of [["inserted", axis.inserted], ["deleted", axis.deleted]]) {
        for (const [start, end] of runs(indices)) {
          changes.push({location: `${sheet}!${render(start)}:${render(end)}`, change: `${axisName}s_${action}`, count: end - start + 1});
        }
      }
    }
  }
  return changes;
}

function rangesNotExtended(newRows, alignments, newValues) {
  const findings = [];
  const insertedRows = new Map([...alignments].map(([k, a]) => [k, runs(a.rows.inserted)]));
  const insertedCols = new Map([...alignments].map(([k, a]) => [k, runs(a.cols.inserted)]));
  for (const record of newRows) {
    if (!record.is_formula || !record.norm_formula) continue;
    const own = (record.sheet_name || "").toUpperCase();
    const seen = new Set();
    rewriteFormula(record.norm_formula, (sheet, parsed) => {
      const key = sheet || own;
      if (!alignments.has(key) || parsed[0][0] !== "cell" || parsed.length !== 2) return null;
      const cols = parsed.map(([, m]) => columnIndex(m[2])).sort((a, b) => a - b);
      const rows = parsed.map(([, m]) => Number(m[4])).sort((a, b) => a - b);
      const text = parsed.map(([, m]) => m[0]).join(":");
      const hasData = (c0, c1, r0, r1) => {
        for (let c = c0; c <= c1; c++) for (let r = r0; r <= r1; r++) if (newValues.get(`${key}|${c}|${r}`)) return true;
        return false;
      };
      // Where the formula is, when the range is on its own sheet.
      const here = key === own ? splitCellId(record.cell_id || "") : null;
      // Only a range that runs down rows can miss inserted rows, and only one
      // that runs across columns can miss inserted columns.
      for (const [start, end] of rows[1] > rows[0] ? insertedRows.get(key) || [] : []) {
        if ((rows[1] === start - 1 || rows[0] === end + 1) && hasData(cols[0], cols[1], start, end) && !seen.has(text)) {
          seen.add(text);
          const between = here !== null && cols[0] <= here[0] && here[0] <= cols[1]
            && ((rows[1] === start - 1 && here[1] > end) || (rows[0] === end + 1 && here[1] < start));
          findings.push({location: `${record.sheet_name}!${record.cell_id}`, formula: record.formula || "", range: text,
            inserted: `${start}:${end}`, between});
        }
      }
      for (const [start, end] of cols[1] > cols[0] ? insertedCols.get(key) || [] : []) {
        if ((cols[1] === start - 1 || cols[0] === end + 1) && hasData(start, end, rows[0], rows[1]) && !seen.has(text)) {
          seen.add(text);
          const between = here !== null && rows[0] <= here[1] && here[1] <= rows[1]
            && ((cols[1] === start - 1 && here[0] > end) || (cols[0] === end + 1 && here[0] < start));
          findings.push({location: `${record.sheet_name}!${record.cell_id}`, formula: record.formula || "", range: text,
            inserted: `${columnLetter(start)}:${columnLetter(end)}`, between});
        }
      }
      return null;
    });
  }
  return findings;
}

// ---------------------------------------------------------------- values and constants

// Port of attestory.core.values.looks_numeric (Python's \d is any Unicode digit).
// Spaces only after a part that is there, the number right after: a long run
// of spaces can be split one way only (see the Python comment).
const NUMERIC_TEXT = /^\s*(?:[-+−(]\s*)?(?:[$€£¥]\s*)?(?=[\p{Nd}.eE])(\p{Nd}{1,3}(,\p{Nd}{3})+|\p{Nd}+)?(\.\p{Nd}+)?([eE][-+]?\p{Nd}+)?(?:\s*%)?(?:\s*\))?\s*$/u;

function looksNumeric(text) {
  return typeof text === "string" && /\p{Nd}/u.test(text) && NUMERIC_TEXT.test(text);
}

const ARITHMETIC = new Set(["+", "-", "*", "/"]);

// Port of attestory.core.formulas._formula_terms: multisets as insertion-ordered Maps.
// Port of attestory.core.messages._formula_changed_next_step.
function formulaChangedNextStep(oldFormula, newFormula) {
  const oldTerms = formulaTerms(oldFormula);
  const newTerms = formulaTerms(newFormula);
  const same = (a, b) => a.size === b.size && [...a].every(([key, n]) => b.get(key) === n);
  if (oldTerms !== null && newTerms !== null && same(oldTerms[0], newTerms[0])) {
    return "The formula uses the same cells as before: check that the rest of the change is intended.";
  }
  return "Check that the new formula covers the right cells and is intended.";
}

function formulaTerms(formula) {
  if (!formula) return null;
  let body = formula.startsWith("=") ? formula.slice(1) : formula;
  if (body.startsWith("{") && body.endsWith("}")) body = body.slice(1, -1);
  let tokens;
  try { tokens = tokenize(`=${body}`).filter((t) => t.type !== T.WSPACE); } catch (error) {
    if (error instanceof TokenizerError) return null;
    throw error;
  }
  const add = (map, key) => map.set(key, (map.get(key) || 0) + 1);
  const isArithmetic = (t) => t !== undefined && t.type === T.OP_IN && ARITHMETIC.has(t.value);
  const references = new Map();
  const constants = new Map();
  const numbers = new Map();
  tokens.forEach((t, index) => {
    if (t.type !== T.OPERAND) return;
    if (t.subtype === T.RANGE) { add(references, t.value.toUpperCase()); return; }
    if (t.subtype !== T.NUMBER) return;
    let start = index;
    let sign = "";
    if (index && tokens[index - 1].type === T.OP_PRE) {
      start = index - 1;
      sign = tokens[index - 1].value === "-" ? "-" : "";
    }
    let end = index;
    if (index + 1 < tokens.length && tokens[index + 1].type === T.OP_POST) end = index + 1;
    const before = start ? tokens[start - 1] : undefined;
    const after = end + 1 < tokens.length ? tokens[end + 1] : undefined;
    const number = `${sign}${t.value}${end !== index ? tokens[end].value : ""}`;
    add(numbers, number);
    if (isArithmetic(before) || isArithmetic(after)) add(constants, number);
  });
  return [references, constants, numbers];
}

// Port of collections.Counter subtraction: (a - b).elements(), in a's order.
function counterMinus(a, b) {
  const out = [];
  for (const [key, n] of a) for (let k = 0; k < n - (b.get(key) || 0); k++) out.push(key);
  return out;
}

// Port of attestory.core.formulas._edit_tokens / _gaps / _shape / _small_edit /
// _number_inserted / _swaps_reference_for_number.
const MAX_ALIGNMENT = 200000;

function editTokens(formula) {
  if (!formula) return null;
  let body = formula.startsWith("=") ? formula.slice(1) : formula;
  if (body.startsWith("{") && body.endsWith("}")) body = body.slice(1, -1);
  let tokens;
  try { tokens = tokenize(`=${body}`); } catch (error) {
    if (error instanceof TokenizerError) return null;
    throw error;
  }
  return tokens.filter((t) => t.type !== T.WSPACE).map((t) => [t.type, t.subtype, t.value.toUpperCase()]);
}

const sameToken = (a, b) => a[0] === b[0] && a[1] === b[1] && a[2] === b[2];

function tokenGaps(old, now) {
  if (old.length * now.length > MAX_ALIGNMENT) return null;
  const width = now.length + 1;
  const lengths = new Int32Array((old.length + 1) * width);
  for (let i = old.length - 1; i >= 0; i--) {
    for (let j = now.length - 1; j >= 0; j--) {
      lengths[i * width + j] = sameToken(old[i], now[j])
        ? lengths[(i + 1) * width + j + 1] + 1
        : Math.max(lengths[(i + 1) * width + j], lengths[i * width + j + 1]);
    }
  }
  const gaps = [];
  let i = 0;
  let j = 0;
  let gapOld = [];
  let gapNew = [];
  while (i < old.length && j < now.length) {
    if (sameToken(old[i], now[j])) {
      if (gapOld.length || gapNew.length) { gaps.push([gapOld, gapNew, j]); gapOld = []; gapNew = []; }
      i++; j++;
    } else if (lengths[(i + 1) * width + j] >= lengths[i * width + j + 1]) {
      gapOld.push(old[i]); i++;
    } else {
      gapNew.push(now[j]); j++;
    }
  }
  gapOld.push(...old.slice(i));
  gapNew.push(...now.slice(j));
  // Each gap: [old tokens, new tokens, index in `now` of the token after it].
  if (gapOld.length || gapNew.length) gaps.push([gapOld, gapNew, now.length]);
  return gaps;
}

// Port of attestory.core.formulas.retyped_lookup_keys: lookups whose typed
// text key changed, when that is the whole edit.
const LOOKUPS = ["HLOOKUP", "MATCH", "VLOOKUP", "XLOOKUP", "XMATCH"];

function retypedLookupKeys(oldFormula, newFormula) {
  const old = editTokens(oldFormula);
  const now = editTokens(newFormula);
  const gaps = old !== null && now !== null ? tokenGaps(old, now) : null;
  if (!gaps || !gaps.length || !gaps.every(([gapOld, gapNew]) => gapOld.length === 1 && gapNew.length === 1
      && gapOld[0][0] === T.OPERAND && gapOld[0][1] === T.TEXT && gapNew[0][0] === T.OPERAND && gapNew[0][1] === T.TEXT)) {
    return [];
  }
  const oldCalls = callsOf(oldFormula);
  const newCalls = callsOf(newFormula);
  if (oldCalls === null || newCalls === null) return [];
  const names = new Set(LOOKUPS);
  const before = callsByName(oldCalls, names);
  const after = callsByName(newCalls, names);
  const quoted = (key) => key.length >= 2 && key.startsWith('"') && key.endsWith('"');
  const changed = [];
  for (const name of LOOKUPS) {
    const was = before.get(name) || [];
    const now2 = after.get(name) || [];
    if (was.length !== now2.length) continue;
    was.forEach((a, i) => {
      const b = now2[i];
      const [oldKey, newKey] = [a.length ? a[0].trim() : "", b.length ? b[0].trim() : ""];
      const rest = a.length === b.length && a.slice(1).every((arg, j) => arg === b[j + 1]);
      if (oldKey !== newKey && quoted(oldKey) && quoted(newKey) && rest) {
        changed.push([name, oldKey.slice(1, -1).replaceAll('""', '"'), newKey.slice(1, -1).replaceAll('""', '"')]);
      }
    });
  }
  return changed;
}

// Port of attestory.core.formulas.swapped_terms: references swapped one for
// one, and terms whose sign flipped, when that is the whole edit.
function swappedTerms(oldFormula, newFormula) {
  const old = editTokens(oldFormula);
  const now = editTokens(newFormula);
  if (old === null || now === null) return null;
  const gaps = tokenGaps(old, now);
  if (!gaps || !gaps.length) return null;
  const isOp = (tokens, type, value) => tokens.length === 1 && tokens[0][0] === type && tokens[0][1] === "" && tokens[0][2] === value;
  const swaps = [];
  const flips = [];
  for (const [gapOld, gapNew, after] of gaps) {
    if (gapOld.length === 1 && gapNew.length === 1 && gapOld[0][0] === T.OPERAND && gapOld[0][1] === T.RANGE
        && gapNew[0][0] === T.OPERAND && gapNew[0][1] === T.RANGE) {
      swaps.push([gapOld[0][2], gapNew[0][2]]);
      continue;
    }
    let nowDone;
    if ((isOp(gapOld, T.OP_IN, "+") && isOp(gapNew, T.OP_IN, "-")) || (!gapOld.length && isOp(gapNew, T.OP_PRE, "-"))) nowDone = "subtracted";
    else if ((isOp(gapOld, T.OP_IN, "-") && isOp(gapNew, T.OP_IN, "+")) || (isOp(gapOld, T.OP_PRE, "-") && !gapNew.length)) nowDone = "added";
    else return null;
    const term = after < now.length ? now[after] : null;
    if (term === null || (term[0] !== T.OPERAND && term[0] !== T.FUNC)) return null;
    flips.push([term[0] === T.OPERAND ? term[2] : `${term[2]}...)`, nowDone]);
  }
  return [swaps, flips];
}

const shapeOf = (tokens) => tokens.map(([type, sub, value]) =>
  (type === T.OPERAND && sub === T.RANGE ? [type, sub, "REF"] : [type, sub, value]));

function shapeGaps(oldFormula, newFormula) {
  const old = editTokens(oldFormula);
  const now = editTokens(newFormula);
  if (old === null || now === null) return null;
  return tokenGaps(shapeOf(old), shapeOf(now));
}

// A small edit adds at most this many tokens (or half the original's, if more).
const SMALL_EDIT_TOKENS = 8;

function smallEdit(oldFormula, newFormula, {newReferences = true} = {}) {
  const old = editTokens(oldFormula);
  const gaps = shapeGaps(oldFormula, newFormula);
  if (gaps === null) return false;
  const added = gaps.reduce((n, [, gapNew]) => n + gapNew.length, 0);
  // Added cells make it new logic, not a typed adjustment.
  if (!newReferences && gaps.some(([gapOld, gapNew]) => !gapOld.length
    && gapNew.some(([type, sub]) => type === T.OPERAND && sub === T.RANGE))) return false;
  return added <= Math.max(SMALL_EDIT_TOKENS, Math.floor(old.length / 2)) && gaps.every(([gapOld]) =>
    gapOld.every(([type, sub]) => sub === T.NUMBER || type === T.OP_PRE));
}

// Port of attestory.core.formulas._wraps.
function wraps(oldFormula, newFormula) {
  const gaps = shapeGaps(oldFormula, newFormula);
  return gaps !== null && gaps.every(([gapOld]) => !gapOld.length);
}

// x+0, x-0, x*1 and x/1 turn text into a number: not typed adjustments.
const COERCIONS = new Set(["+|0", "-|0", "*|1", "/|1"]);
const isCoercion = (gapNew) => gapNew.length === 2 && gapNew[0][0] === T.OP_IN && gapNew[1][0] === T.OPERAND
  && gapNew[1][1] === T.NUMBER && COERCIONS.has(`${gapNew[0][2]}|${gapNew[1][2]}`);

function insertedNumbers(oldFormula, newFormula) {
  const gaps = shapeGaps(oldFormula, newFormula);
  if (gaps === null) return null;
  return gaps.some(([gapOld, gapNew]) => !gapOld.length && !isCoercion(gapNew)
    && gapNew.some(([, sub]) => sub === T.NUMBER));
}

const numberInserted = (oldFormula, newFormula) => Boolean(insertedNumbers(oldFormula, newFormula));

function swapsReferenceForNumber(oldFormula, newFormula, dropped) {
  const old = editTokens(oldFormula);
  const now = editTokens(newFormula);
  if (old === null || now === null) return false;
  const gaps = tokenGaps(old, now);
  if (gaps === null) return false;
  const references = new Set(dropped);
  // References and the operators between them, swapped for numbers.
  const out = ([type, sub]) => (type === T.OPERAND && sub === T.RANGE) || type === T.OP_IN || type === T.PAREN;
  const into = ([type, sub]) => (type === T.OPERAND && sub === T.NUMBER) || type === T.OP_PRE || type === T.OP_POST;
  const isSwap = ([gapOld, gapNew]) => gapOld.length > 0 && gapNew.length > 0
    && gapOld.every(out) && gapNew.every(into)
    && gapOld.some(([type, , value]) => type === T.OPERAND && references.has(value))
    && gapNew.some(([, sub]) => sub === T.NUMBER);
  const isMinor = ([gapOld]) => gapOld.every(([type, sub]) => sub === T.NUMBER || type === T.OP_PRE);
  // The swap must be the edit, not one piece of a rewrite that lines up with it.
  return gaps.some(isSwap) && gaps.every((gap) => isSwap(gap) || isMinor(gap));
}

function addedConstants(oldFormula, newFormula) {
  const oldTerms = formulaTerms(oldFormula);
  const newTerms = formulaTerms(newFormula);
  if (oldTerms === null || newTerms === null) return [];
  const [oldReferences, oldConstants] = oldTerms;
  const [newReferences, newConstants] = newTerms;
  if (!oldReferences.size) return [];
  for (const [key, n] of oldReferences) if ((newReferences.get(key) || 0) < n) return [];
  const added = counterMinus(newConstants, oldConstants);
  // Only a small edit that adds no cells; nor x+0 or x*1, which turns text into a number.
  if (!added.length || !smallEdit(oldFormula, newFormula, {newReferences: false})) return [];
  if (insertedNumbers(oldFormula, newFormula) === false) return [];
  return added;
}

// Port of attestory.core.formulas._LIMIT_FUNCTIONS / _lone_number / _limits / added_limits.
const LIMIT_FUNCTIONS = new Set(["MAX", "MIN"]);

function loneNumber(tokens) {
  let sign = "";
  let suffix = "";
  if (tokens.length && tokens[0].type === T.OP_PRE) {
    sign = tokens[0].value === "-" ? "-" : "";
    tokens = tokens.slice(1);
  }
  if (tokens.length === 2 && tokens[1].type === T.OP_POST) {
    suffix = tokens[1].value;
    tokens = tokens.slice(0, 1);
  }
  if (tokens.length === 1 && tokens[0].type === T.OPERAND && tokens[0].subtype === T.NUMBER) return `${sign}${tokens[0].value}${suffix}`;
  return null;
}

// Port of attestory.core.formulas.inline_let: each LET call replaced by its
// last argument, its variables written out as what they hold
// (=LET(r,B2:B9,SUM(r)) reads as =SUM(B2:B9)). A value or result of more
// than one term goes in parentheses; LAMBDA's own parameters stay names.
const LET_CACHE = new TextCache();

function inlineLet(formula) {
  if (!formula || !formula.startsWith("=") || !formula.toUpperCase().includes(LOCAL_NAME)) return formula;
  return LET_CACHE.get(formula, (text) => {
    let tokens;
    try { tokens = tokenize(text); } catch (error) {
      if (error instanceof TokenizerError) return text;
      throw error;
    }
    // A tree: a token, or {opener, args: [[nodes]], seps, closer}.
    const root = {opener: null, args: [[]], seps: [], closer: null};
    const stack = [root];
    for (const t of tokens) {
      const top = stack[stack.length - 1];
      if (t.subtype === T.OPEN) {
        const node = {opener: t, args: [[]], seps: [], closer: null};
        top.args.at(-1).push(node);
        stack.push(node);
      } else if (t.subtype === T.CLOSE) {
        if (stack.length === 1) return text;
        stack.pop().closer = t.value;
      } else if (t.type === T.SEP && top.opener !== null) {
        top.args.push([]);
        top.seps.push(t.value);
      } else {
        top.args.at(-1).push(t);
      }
    }
    if (stack.length !== 1) return text;
    try {
      return "=" + letRendered(root.args[0], new Map(), letBudget(text));
    } catch (error) {
      if (error === LET_TOO_LONG) return text;
      throw error;
    }
  });
}

// Port of formulas._let_budget: past it, the formula is read as written.
const letBudget = (formula) => 4 * formula.length + 256;
const LET_TOO_LONG = new Error("LET written out too long");

const letTerms = (nodes) => nodes.filter((n) => n.opener !== undefined || n.type !== T.WSPACE);

function letLocal(nodes) {
  const terms = letTerms(nodes);
  const [only] = terms;
  if (terms.length === 1 && only.opener === undefined && only.type === T.OPERAND
      && only.value.slice(0, 6).toUpperCase() === LOCAL_NAME) return only.value.toUpperCase();
  return null;
}

const letWrapped = (nodes, text) => (letTerms(nodes).length === 1 ? text : `(${text})`);

function letRendered(nodes, held, budget) {
  const out = [];
  let size = 0;
  const add = (text) => {
    size += text.length;
    if (size > budget) throw LET_TOO_LONG;
    out.push(text);
  };
  const alone = letTerms(nodes).length === 1;  // a LET that is all of it needs no parentheses
  for (const node of nodes) {
    if (node.opener === undefined) {
      const local = node.type === T.OPERAND ? node.value.toUpperCase() : null;
      add(local !== null && held.has(local) ? held.get(local) : node.value);
      continue;
    }
    const {opener, args, seps, closer} = node;
    let name = null;
    if (opener.type === T.FUNC) {
      name = opener.value.toUpperCase();
      if (name.startsWith("_XLFN.")) name = name.slice(6);
    }
    const names = args.slice(0, -1).filter((_, i) => i % 2 === 0).map(letLocal);
    if (name === "LET(" && args.length >= 3 && args.length % 2 === 1 && names.every(Boolean)) {
      const inner = new Map(held);
      names.forEach((key, i) => {
        const value = args[2 * i + 1];
        inner.set(key, letWrapped(value, letRendered(value, inner, budget)));
      });
      const result = letRendered(args.at(-1), inner, budget);
      add(alone ? result : letWrapped(args.at(-1), result));
      continue;
    }
    let inside = held;
    if (name === "LAMBDA(") {
      // Its parameters are new names inside it, whatever outer LETs hold.
      const own = new Set(args.slice(0, -1).map(letLocal));
      inside = new Map([...held].filter(([key]) => !own.has(key)));
    }
    const parts = args.map((arg) => letRendered(arg, inside, budget));
    add(opener.value + parts[0] + seps.map((sep, i) => sep + parts[i + 1]).join("") + closer);
  }
  return out.join("");
}

// Keys are `${function}\u0000${number}`, in the order they're found.
// Port of attestory.core.formulas._calls / hidden_errors / approximate_lookups.
function callsOf(formula) {
  if (!formula) return null;
  let body = formula.startsWith("=") ? formula.slice(1) : formula;
  if (body.startsWith("{") && body.endsWith("}")) body = body.slice(1, -1);
  let tokens;
  try { tokens = tokenize(`=${body}`).filter((t) => t.type !== T.WSPACE); } catch (error) {
    if (error instanceof TokenizerError) return null;
    throw error;
  }
  const calls = [];
  const stack = [];
  const strip = (name) => name.replace(/^_XLFN\./, "").replace(/^_XLWS\./, "");
  for (const t of tokens) {
    if (t.subtype === T.OPEN) {
      if (stack.length) stack[stack.length - 1].args.at(-1).push(t.value);
      stack.push({name: t.type === T.FUNC ? strip(t.value.slice(0, -1).toUpperCase()) : null, args: [[]]});
    } else if (t.subtype === T.CLOSE && stack.length) {
      const {name, args} = stack.pop();
      const written = args.map((arg) => arg.join(""));
      // The opener is already there: add the call's arguments.
      if (stack.length) stack[stack.length - 1].args.at(-1).push(written.join(",") + t.value);
      if (name !== null) calls.push([name, written]);
    } else if (t.type === T.SEP && t.subtype === T.ARG && stack.length) {
      stack[stack.length - 1].args.push([]);
    } else if (stack.length) {
      stack[stack.length - 1].args.at(-1).push(t.value);
    }
  }
  return calls;
}

function callsByName(calls, names) {
  const found = new Map();
  for (const [name, args] of calls) {
    if (!names.has(name)) continue;
    if (!found.has(name)) found.set(name, []);
    found.get(name).push(args);
  }
  return found;
}

// Port of formulas.logical_literal: an argument upper-cased, with the functions
// TRUE() and FALSE() (as LibreOffice Calc saves a typed TRUE) read as the values.
const LOGICAL_CALL = /^(TRUE|FALSE)\s*\(\s*\)$/;
function logicalLiteral(argument) {
  const match = LOGICAL_CALL.exec(argument.trim().toUpperCase());
  return match ? match[1] : argument.toUpperCase();
}
const argumentAt = (args, index) => (index < args.length ? logicalLiteral(args[index]) : "");
const ERROR_CATCHERS = ["IFERROR", "IFNA"];

function hiddenErrors(oldFormula, newFormula) {
  const oldCalls = callsOf(oldFormula);
  const newCalls = callsOf(newFormula);
  if (oldCalls === null || newCalls === null) return [];
  // Only a wrap, or an added argument: an IFERROR that comes with a rewrite
  // is part of a new formula, shown for review.
  if (!wraps(oldFormula, newFormula)) return [];
  const names = new Set([...ERROR_CATCHERS, "XLOOKUP"]);
  const old = callsByName(oldCalls, names);
  const now = callsByName(newCalls, names);
  const hidden = [];
  const tally = (list) => {
    const counts = new Map();
    for (const args of list) { const key = argumentAt(args, 1); counts.set(key, (counts.get(key) || 0) + 1); }
    return counts;
  };
  for (const name of ERROR_CATCHERS) {
    const before = tally(old.get(name) || []);
    const after = tally(now.get(name) || []);
    const extra = (now.get(name) || []).length - (old.get(name) || []).length;
    if (extra <= 0) continue;
    // Counter(after) - Counter(before), in after's order; else all of after.
    let gained = [];
    for (const [key, n] of after) for (let i = 0; i < n - (before.get(key) || 0); i++) gained.push(key);
    if (!gained.length) for (const [key, n] of after) for (let i = 0; i < n; i++) gained.push(key);
    for (const fallback of gained.slice(0, extra)) hidden.push([name, fallback]);
  }
  const oldLookups = old.get("XLOOKUP") || [];
  const newLookups = now.get("XLOOKUP") || [];
  if (oldLookups.length === newLookups.length) {
    oldLookups.forEach((before, index) => {
      const after = newLookups[index];
      if (!argumentAt(before, 3) && argumentAt(after, 3)) hidden.push(["XLOOKUP", after[3]]);
    });
  }
  return hidden;
}

const MATCH_MODES = [
  ["MATCH", 2, new Set(["0", "FALSE"]), new Set(["", "1", "-1", "TRUE"])],  // TRUE is read as 1, FALSE as 0
  ["VLOOKUP", 3, new Set(["FALSE", "0"]), new Set(["", "TRUE", "1"])],
  ["HLOOKUP", 3, new Set(["FALSE", "0"]), new Set(["", "TRUE", "1"])],
  ["XLOOKUP", 4, new Set(["", "0"]), new Set(["1", "-1"])],
  ["XMATCH", 2, new Set(["", "0"]), new Set(["1", "-1"])],
];

function approximateLookups(oldFormula, newFormula) {
  const oldCalls = callsOf(oldFormula);
  const newCalls = callsOf(newFormula);
  if (oldCalls === null || newCalls === null) return [];
  const names = new Set(MATCH_MODES.map(([name]) => name));
  const old = callsByName(oldCalls, names);
  const now = callsByName(newCalls, names);
  const changed = [];
  for (const [name, index, exact, approximate] of MATCH_MODES) {
    const before = old.get(name) || [];
    const after = now.get(name) || [];
    if (before.length !== after.length) continue;
    before.forEach((args, i) => {
      const was = argumentAt(args, index);
      const isNow = argumentAt(after[i], index);
      // Only when the match type is all that changed.
      const others = [args, after[i]].map((list) =>
        Array.from({length: index}, (_, k) => argumentAt(list, k).replaceAll("$", "")).join("\u0000"));
      if (exact.has(was) && approximate.has(isNow) && others[0] === others[1]) changed.push([name, was, isNow]);
    });
  }
  return changed;
}

function limitsOf(formula) {
  let body = formula.startsWith("=") ? formula.slice(1) : formula;
  if (body.startsWith("{") && body.endsWith("}")) body = body.slice(1, -1);
  let tokens;
  try { tokens = tokenize(`=${body}`).filter((t) => t.type !== T.WSPACE); } catch (error) {
    if (error instanceof TokenizerError) return null;
    throw error;
  }
  const limits = new Map();
  const stack = [];
  for (const t of tokens) {
    if (t.subtype === T.OPEN) {
      if (stack.length) stack[stack.length - 1].args.at(-1).push(t);
      stack.push({name: t.type === T.FUNC ? t.value.slice(0, -1).toUpperCase() : null, args: [[]]});
    } else if (t.subtype === T.CLOSE && stack.length) {
      const {name, args} = stack.pop();
      if (LIMIT_FUNCTIONS.has(name)) {
        for (const arg of args) {
          const number = loneNumber(arg);
          if (number !== null) {
            const key = `${name}\u0000${number}`;
            limits.set(key, (limits.get(key) || 0) + 1);
          }
        }
      }
    } else if (t.type === T.SEP && t.subtype === T.ARG && stack.length) {
      stack[stack.length - 1].args.push([]);
    } else if (stack.length) {
      stack[stack.length - 1].args.at(-1).push(t);
    }
  }
  return limits;
}

function addedLimits(oldFormula, newFormula) {
  const oldTerms = formulaTerms(oldFormula);
  const newTerms = formulaTerms(newFormula);
  if (oldTerms === null || newTerms === null) return [];
  if (!oldTerms[0].size || counterMinus(oldTerms[0], newTerms[0]).length) return [];
  const oldLimits = limitsOf(oldFormula);
  const newLimits = limitsOf(newFormula);
  if (oldLimits === null || newLimits === null) return [];
  const added = counterMinus(newLimits, oldLimits);
  if (!added.length || !smallEdit(oldFormula, newFormula, {newReferences: false})) return [];
  return added.map((key) => key.split("\u0000"));
}

// Port of attestory.core.formulas.replaced_references.
function replacedReferences(oldFormula, newFormula) {
  const oldTerms = formulaTerms(oldFormula);
  const newTerms = formulaTerms(newFormula);
  if (oldTerms === null || newTerms === null) return [[], []];
  const dropped = counterMinus(oldTerms[0], newTerms[0]);
  const added = counterMinus(newTerms[2], oldTerms[2]);
  if (dropped.length && !newTerms[0].size && newTerms[2].size) {
    const literal = loneNumber(plainTokens("=" + newFormula.replace(/^=/, "")) ?? []);
    if (literal !== null) return [dropped, [literal]];
  }
  if (!dropped.length || !added.length) return [[], []];
  // The number must stand where a dropped reference was, or the formula must
  // otherwise keep its shape and gain a number.
  if (!(swapsReferenceForNumber(oldFormula, newFormula, dropped)
    || (smallEdit(oldFormula, newFormula, {newReferences: false}) && numberInserted(oldFormula, newFormula)))) return [[], []];
  return [dropped, added];
}

// ---------------------------------------------------------------- audit

// Port of attestory.core.evaluate: recompute simple formulas from saved values.
const MAX_RANGE_CELLS = 10000;
const EVAL_FUNCTIONS = new Set(["SUM(", "MIN(", "MAX(", "AVERAGE("]);
// Not an Error: thrown for every formula the evaluator can't calculate, and an
// Error records a stack trace each time.
class Skip {}
// A saved result within a millionth of the calculated one isn't out of date:
// inputs saved to 15 digits can leave a sum that should cancel to 0 at 1e-9.
const ABSOLUTE_TOLERANCE = 1e-6;
const closeEnough = (a, b) => Math.abs(a - b) <= Math.max(1e-9 * Math.max(1, Math.abs(a), Math.abs(b)), ABSOLUTE_TOLERANCE);
const isUncalculated = (cell) => cell.formula !== null && cell.formula !== undefined && cell.value_type === "empty";

// A range's numbers added up row by row from its first row: entry i covers
// rows first..first+i, added one by one from 0 in SUM's order, so a range
// ending at any of those rows gets exactly the result of adding its cells.
// Rows are kept only once every cell in them has a value.
class Stats {
  constructor(total, count, low, high) { this.total = total; this.count = count; this.low = low; this.high = high; }
}

class Evaluator {
  constructor(snapshot) {
    this.running = new Map();
    this.cells = new Map();
    for (const [location, cell] of Object.entries(snapshot.cells)) {
      const at = location.lastIndexOf("!");
      this.cells.set(`${location.slice(0, at).toUpperCase()}!${location.slice(at + 1)}`, cell);
    }
    this.names = new Map(Object.entries(snapshot.defined_names || {}).map(([k, v]) => [k.toUpperCase(), v]));
    this.sheets = new Set(snapshot.sheets.map((name) => name.toUpperCase()));
  }

  run(sheet, ref, formula) {
    let tokens;
    try { tokens = tokenize(formula); } catch (error) {
      if (error instanceof TokenizerError) throw new Skip();
      throw error;
    }
    if (tokens.some((t) => t.type === T.WSPACE)) throw new Skip();
    this.tokens = tokens;
    this.index = 0;
    this.own = `${sheet.toUpperCase()}!${ref}`;
    this.ownSheet = sheet.toUpperCase();
    const value = this.expression();
    if (this.index !== tokens.length || !Number.isFinite(value)) throw new Skip();
    return value;
  }

  peek() { return this.index < this.tokens.length ? this.tokens[this.index] : null; }
  take() {
    const t = this.peek();
    if (t === null) throw new Skip();
    this.index++;
    return t;
  }
  at(type, value = null) {
    const t = this.peek();
    return t !== null && t.type === type && (value === null || t.value === value);
  }

  expression() {
    let value = this.term();
    while (this.at(T.OP_IN, "+") || this.at(T.OP_IN, "-")) {
      const op = this.take().value;
      const other = this.term();
      value = op === "+" ? value + other : value - other;
    }
    return value;
  }

  term() {
    let value = this.power();
    while (this.at(T.OP_IN, "*") || this.at(T.OP_IN, "/")) {
      const op = this.take().value;
      const other = this.power();
      if (op === "*") value *= other;
      else if (other === 0) throw new Skip();
      else value /= other;
    }
    return value;
  }

  power() {
    let value = this.percent();
    while (this.at(T.OP_IN, "^")) {
      this.take();
      const other = this.percent();
      value = value ** other;
      if (!Number.isFinite(value)) throw new Skip();
    }
    return value;
  }

  percent() {
    let value = this.unary();
    while (this.at(T.OP_POST, "%")) { this.take(); value /= 100; }
    return value;
  }

  unary() {
    if (this.at(T.OP_PRE)) {
      const sign = this.take().value;
      const value = this.unary();
      return sign === "-" ? -value : value;
    }
    return this.operand();
  }

  operand() {
    const t = this.take();
    if (t.type === T.OPERAND && t.subtype === T.NUMBER) return Number(t.value);
    if (t.type === T.OPERAND && t.subtype === T.RANGE) {
      const locations = this.resolve(t.value);
      if (locations.length !== 1) throw new Skip();
      return this.number(locations[0]);
    }
    if (t.type === T.PAREN && t.subtype === T.OPEN) {
      const value = this.expression();
      if (!this.at(T.PAREN)) throw new Skip();
      this.take();
      return value;
    }
    if (t.type === T.FUNC && t.subtype === T.OPEN) return this.func(t.value.toUpperCase());
    throw new Skip();
  }

  func(name) {
    if (!EVAL_FUNCTIONS.has(name)) throw new Skip();
    const numbers = [];
    for (;;) {
      const t = this.peek();
      const following = this.index + 1 < this.tokens.length ? this.tokens[this.index + 1] : null;
      if (t === null) throw new Skip();
      if (t.type === T.OPERAND && t.subtype === T.RANGE && following !== null
        && (following.type === T.SEP || following.type === T.FUNC)) {
        this.take();
        const area = this.area(t.value);
        // SUM and AVERAGE add from 0 in order, so only a first argument can
        // use a running total; MIN and MAX any.
        if (area !== null && (name === "MIN(" || name === "MAX(" || !numbers.length)) numbers.push(this.stats(...area));
        else for (const location of this.resolve(t.value)) numbers.push(...this.rangeNumber(location));
      } else {
        numbers.push(this.expression());
      }
      if (this.at(T.SEP)) { this.take(); continue; }
      if (this.at(T.FUNC)) { this.take(); break; }
      throw new Skip();
    }
    if (name === "SUM(" || name === "AVERAGE(") {
      let total = 0;
      let count = 0;
      for (const n of numbers) {
        if (n instanceof Stats) { total = n.total; count = n.count; } // always the first
        else { total += n; count += 1; }
      }
      if (name === "SUM(") return total;
      if (!count) throw new Skip();
      return total / count;
    }
    // Math.min and Math.max over all the numbers, as before.
    const pick = name === "MIN(" ? Math.min : Math.max;
    let best = null;
    for (const n of numbers) {
      if (n instanceof Stats) {
        if (!n.count) continue;
        const value = name === "MIN(" ? n.low : n.high;
        best = best === null ? value : pick(best, value);
      } else {
        best = best === null ? n : pick(best, n);
      }
    }
    return best === null ? 0 : best;
  }

  area(operand) {
    const split = splitOperand(operand);
    if (split === null) throw new Skip();
    const sheet = split[0] || this.ownSheet;
    if (!this.sheets.has(sheet)) throw new Skip();
    const parsed = parseReference(split[1]);
    if (parsed === null) return null;
    if (parsed[0][0] !== "cell") throw new Skip();
    const cols = parsed.map(([, m]) => columnIndex(m[2]));
    const rows = parsed.map(([, m]) => Number(m[4]));
    const [c0, c1, r0, r1] = [Math.min(...cols), Math.max(...cols), Math.min(...rows), Math.max(...rows)];
    if ((c1 - c0 + 1) * (r1 - r0 + 1) > MAX_RANGE_CELLS) throw new Skip();
    const own = splitCellId(this.own.slice(this.own.lastIndexOf("!") + 1));
    if (sheet === this.ownSheet && c0 <= own[0] && own[0] <= c1 && r0 <= own[1] && own[1] <= r1) throw new Skip();
    return [sheet, c0, c1, r0, r1];
  }

  stats(sheet, c0, c1, r0, r1) {
    const key = `${sheet}!${c0}:${c1}:${r0}`;
    let running = this.running.get(key);
    if (running === undefined) { running = {sums: [], counts: [], lows: [], highs: []}; this.running.set(key, running); }
    const done = r0 + running.sums.length - 1;
    if (r1 > done) {
      const last = running.sums.length - 1;
      let total = last >= 0 ? running.sums[last] : 0;
      let count = last >= 0 ? running.counts[last] : 0;
      let low = last >= 0 ? running.lows[last] : null;
      let high = last >= 0 ? running.highs[last] : null;
      const letters = [];
      for (let c = c0; c <= c1; c++) letters.push(columnLetter(c));
      for (let row = done + 1; row <= r1; row++) {
        // A cell without a value throws Skip before the row is kept.
        for (const letter of letters) {
          for (const n of this.rangeNumber(`${sheet}!${letter}${row}`)) {
            total += n;
            count += 1;
            low = low === null ? n : Math.min(low, n);
            high = high === null ? n : Math.max(high, n);
          }
        }
        running.sums.push(total);
        running.counts.push(count);
        running.lows.push(low);
        running.highs.push(high);
      }
    }
    const index = r1 - r0;
    return new Stats(running.sums[index], running.counts[index], running.lows[index], running.highs[index]);
  }

  resolve(operand) {
    const split = splitOperand(operand);
    if (split === null) throw new Skip();
    const sheet = split[0] || this.ownSheet;
    if (!this.sheets.has(sheet)) throw new Skip();
    const reference = split[1];
    const parsed = parseReference(reference);
    if (parsed === null) return this.name(sheet, reference, split[0] !== null);
    if (parsed[0][0] !== "cell") throw new Skip();
    const cols = parsed.map(([, m]) => columnIndex(m[2]));
    const rows = parsed.map(([, m]) => Number(m[4]));
    const [c0, c1, r0, r1] = [Math.min(...cols), Math.max(...cols), Math.min(...rows), Math.max(...rows)];
    if ((c1 - c0 + 1) * (r1 - r0 + 1) > MAX_RANGE_CELLS) throw new Skip();
    const locations = [];
    for (let r = r0; r <= r1; r++) for (let c = c0; c <= c1; c++) locations.push(`${sheet}!${columnLetter(c)}${r}`);
    if (locations.includes(this.own)) throw new Skip();
    return locations;
  }

  name(sheet, name, explicit) {
    let info = this.names.get(`${sheet}!${name}`.toUpperCase());
    if (info === undefined && !explicit) info = this.names.get(name.toUpperCase());
    const boxes = info === undefined ? null : nameBoxesOf(info);
    // A name is read as the range it stands for, with the same limit.
    if (!boxes || !boxes.length || nameCellCount(info) > MAX_RANGE_CELLS) throw new Skip();
    const locations = [];
    for (const [sheet, c1, r1, c2, r2] of boxes) {
      const upper = sheet.toUpperCase();
      if (!this.sheets.has(upper)) throw new Skip();
      for (let r = r1; r <= r2; r++) for (let c = c1; c <= c2; c++) locations.push(`${upper}!${columnLetter(c)}${r}`);
    }
    if (locations.includes(this.own)) throw new Skip();
    return locations;
  }

  cell(location) {
    const cell = this.cells.get(location);
    if (cell !== undefined && (isUncalculated(cell) || cell.value_type === "error")) throw new Skip();
    return cell;
  }

  number(location) {
    const cell = this.cell(location);
    if (cell === undefined || cell.value_type === "empty") return 0;
    if (cell.value_type !== "number") throw new Skip();
    return Number(cell.value);
  }

  rangeNumber(location) {
    const cell = this.cell(location);
    return cell !== undefined && cell.value_type === "number" ? [Number(cell.value)] : [];
  }
}

function staleResults(snapshot) {
  const evaluator = new Evaluator(snapshot);
  const stale = [];
  for (const [location, cell] of Object.entries(snapshot.cells)) {
    if (cell.formula === null || cell.formula === undefined || cell.formula_kind !== "normal" || cell.value_type !== "number") continue;
    const at = location.lastIndexOf("!");
    let calculated;
    try { calculated = evaluator.run(location.slice(0, at), location.slice(at + 1), cell.formula); } catch (error) {
      if (error instanceof Skip) continue;
      throw error;
    }
    if (!closeEnough(calculated, Number(cell.value))) {
      stale.push({location, formula: cell.formula, saved: cell.value, calculated: Number(calculated.toPrecision(15))});
    }
  }
  return stale;
}

// Port of attestory.core.evaluate.calculate_missing.
function calculateMissing(snapshot) {
  let pending = Object.entries(snapshot.cells)
    .filter(([, cell]) => isUncalculated(cell) && cell.formula_kind === "normal").map(([location]) => location);
  if (!pending.length) return [snapshot, []];
  const evaluator = new Evaluator(snapshot);
  const cells = {...snapshot.cells};
  const filled = new Set();
  let progress = true;
  while (pending.length && progress) {
    progress = false;
    const remaining = [];
    for (const location of pending) {
      const cell = cells[location];
      const at = location.lastIndexOf("!");
      let value;
      try { value = evaluator.run(location.slice(0, at), location.slice(at + 1), cell.formula); } catch (error) {
        if (error instanceof Skip) { remaining.push(location); continue; }
        throw error;
      }
      const result = {...cell, value: Number(value.toPrecision(15)), value_type: "number"};
      cells[location] = result;
      evaluator.cells.set(`${location.slice(0, at).toUpperCase()}!${location.slice(at + 1)}`, result);
      filled.add(location);
      progress = true;
    }
    pending = remaining;
  }
  if (!filled.size) return [snapshot, []];
  return [{...snapshot, cells}, Object.keys(snapshot.cells).filter((location) => filled.has(location))];
}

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

// Port of audit.Evidence: what a lint finding shows, to tell whether the
// original had the same. Kept beside the finding, never in its JSON.
const EVIDENCE = new WeakMap();
const evidence = (signature, parts = []) => ({signature: JSON.stringify(signature), parts: new Set(parts)});
const evidenceWithin = (shows, earlier) => earlier !== undefined && shows.signature === earlier.signature
  && [...shows.parts].every((part) => earlier.parts.has(part));

function finding(kind, location, severity, data = {}) {
  const [title, explanation, nextStep] = describe(kind, location, data);
  const f = {kind, location, severity, title, explanation, next_step: nextStep};
  if (data.before) f.before = data.before;
  if (data.after) f.after = data.after;
  if (data.locations) f.locations = data.locations;
  if (data.subtotal_locations) f.subtotal_locations = data.subtotal_locations;
  if (data.moved_from) f.moved_from = data.moved_from;
  if (data.constants) f.constants = data.constants;
  if (data.references) f.references = data.references;
  if (data.instead_of) f.instead_of = data.instead_of;
  if (data.range) f.range = data.range;
  if (data.inserted) f.inserted = data.inserted;
  if (data.narrowed_to) f.narrowed_to = data.narrowed_to;
  if (data.expected) f.expected = data.expected;
  if (data.calculated !== undefined && data.calculated !== null) f.calculated = data.calculated;
  if (data.sheet) f.sheet = data.sheet;
  if (data.request !== undefined && data.request !== null) f.request = data.request;
  if (data.function) f.function = data.function;
  if (data.detail) f.detail = data.detail;
  if (data.header) f.header = data.header;
  if (data.direction) f.direction = data.direction;
  if (kind === "circular_reference") {
    // Whether the loop runs only through IF results, and whether iterative
    // calculation is on: independent (audit.Finding).
    if (data.through_if !== undefined && data.through_if !== null) f.through_if = data.through_if;
    if (data.iterative !== undefined && data.iterative !== null) f.iterative = data.iterative;
  }
  if (kind === "lookup_on_unsorted_data" && data.key_type) f.key_type = data.key_type;
  if (kind === "error_shown" && data.causes) f.causes = data.causes;
  return f;
}

// Port of attestory.core.audit._rows / _layout.
function snapshotRows(snapshot) {
  return Object.entries(snapshot.cells).map(([location, cell]) => {
    const at = location.lastIndexOf("!");
    return {
      sheet_name: location.slice(0, at), cell_id: location.slice(at + 1), is_formula: isFormula(cell),
      formula: cell.formula || "", norm_formula: cell.normalized_formula || "",
      val_str: cell.value === null || cell.value === undefined ? "" : pyStr(cell.value),
    };
  });
}

function sheetContents(snapshot) {
  const contents = new Map();
  for (const [location, cell] of Object.entries(snapshot.cells)) {
    const at = location.lastIndexOf("!");
    const sheet = location.slice(0, at);
    if (!contents.has(sheet)) contents.set(sheet, new Map());
    contents.get(sheet).set(location.slice(at + 1),
      isFormula(cell) ? "formula" : `${cell.value_type}\u0000${JSON.stringify(cell.value)}`);
  }
  return contents;
}

function renamedSheets(baseline, candidate) {
  const newNames = new Set(candidate.sheets.map((n) => n.toUpperCase()));
  const oldNames = new Set(baseline.sheets.map((n) => n.toUpperCase()));
  const gone = baseline.sheets.filter((n) => !newNames.has(n.toUpperCase()));
  const added = candidate.sheets.filter((n) => !oldNames.has(n.toUpperCase()));
  const renames = new Map();
  if (!gone.length || !added.length) return renames;
  const oldContents = sheetContents(baseline);
  const newContents = sheetContents(candidate);
  const pairs = [];
  gone.forEach((old, oldIndex) => {
    const before = oldContents.get(old) || new Map();
    added.forEach((now, newIndex) => {
      const after = newContents.get(now) || new Map();
      const size = Math.max(before.size, after.size);
      if (!size) return;
      let same = 0;
      for (const [ref, value] of before) if (after.get(ref) === value) same++;
      if (same * 2 > size) pairs.push([-same / size, oldIndex, newIndex, old, now]);
    });
  });
  pairs.sort((x, y) => x[0] - y[0] || x[1] - y[1] || x[2] - y[2]);
  const taken = new Set();
  const found = new Map();
  for (const [, , , old, now] of pairs) {
    if (!found.has(old) && !taken.has(now)) { found.set(old, now); taken.add(now); }
  }
  for (const old of gone) if (found.has(old)) renames.set(old, found.get(old));
  return renames;
}

function renameSnapshot(snapshot, renames) {
  const upper = new Map([...renames].map(([old, now]) => [old.toUpperCase(), now]));
  const cells = {};
  for (const [location, cell] of Object.entries(snapshot.cells)) {
    const at = location.lastIndexOf("!");
    const sheet = location.slice(0, at);
    cells[`${renames.get(sheet) ?? sheet}!${location.slice(at + 1)}`] =
      {...cell, normalized_formula: renameSheets(cell.normalized_formula, upper)};
  }
  return {...snapshot, sheets: snapshot.sheets.map((n) => renames.get(n) ?? n), cells};
}

function adjustedFormula(cell, sheet, renames, alignments) {
  let body = cell.formula.startsWith("=") ? cell.formula.slice(1) : cell.formula;
  if (renames.size) body = renameSheets(body, new Map([...renames].map(([o, n]) => [o.toUpperCase(), n])), false);
  if (alignments.size) body = translateMoved(body, sheet, alignments);
  return normalizeFormula(`=${body}`) === cell.normalized_formula ? `=${body}` : `=${cell.normalized_formula}`;
}

function layoutOf(baseline, candidate) {
  const originals = Object.values(baseline.cells).map((cell) => cell.normalized_formula);
  const names = {...(baseline.defined_names || {})};
  const renames = renamedSheets(baseline, candidate);
  const findings = [...renames].map(([old, now]) => finding("sheet_renamed", now, INFO, {moved_from: old}));
  if (renames.size) baseline = renameSnapshot(baseline, renames);
  const oldRows = snapshotRows(baseline);
  const newRows = snapshotRows(candidate);
  const alignments = alignSnapshots(oldRows, newRows);
  const original = new Map();
  const adjusted = new Map();
  if (!alignments.size) {
    Object.entries(baseline.cells).forEach(([location, cell], index) => {
      const first = originals[index];
      if (first && first !== cell.normalized_formula) {
        original.set(location, first);
        adjusted.set(location, adjustedFormula(cell, location.slice(0, location.lastIndexOf("!")), renames, alignments));
      }
    });
    return {cells: {...baseline.cells}, moved: new Map(), findings, original, adjusted, names, renames, alignments,
      oldCells: baseline.cells};
  }
  const [remapped, moved] = remapOldRows(oldRows, alignments);
  const cells = {};
  Object.entries(baseline.cells).forEach(([location, cell], index) => {
    const row = remapped[index];
    const sheet = location.slice(0, location.lastIndexOf("!"));
    const key = `${sheet}!${row.cell_id}`;
    const normalized = row.norm_formula || cell.normalized_formula;
    cells[key] = {...cell, normalized_formula: normalized};
    const first = originals[index];
    if (first && first !== normalized) {
      original.set(key, first);
      adjusted.set(key, adjustedFormula(cells[key], sheet, renames, alignments));
    }
  });
  const sheetNames = new Map(candidate.sheets.map((name) => [name.toUpperCase(), name]));
  pushAll(findings, structuralChanges(alignments, sheetNames)
    .map((change) => finding(change.change, change.location, INFO, {count: change.count})));
  const values = new Map();
  for (const row of newRows) {
    const position = splitCellId(row.cell_id);
    if (position && row.val_str) values.set(`${row.sheet_name.toUpperCase()}|${position[0]}|${position[1]}`, row.val_str);
  }
  for (const item of rangesNotExtended(newRows, alignments, values)) {
    findings.push(finding(item.between ? "total_misses_inserted" : "range_not_extended", item.location,
      item.between ? BLOCKING : REVIEW, {range: item.range, inserted: item.inserted, after: {formula: item.formula}}));
  }
  return {cells, moved, findings, original, adjusted, names, renames, alignments, oldCells: baseline.cells};
}

function nameTarget(info, key = "") {
  const boxes = nameBoxesOf(info);
  if (boxes !== null) {
    // Sheet names are the same in any case; canonical boxes: same cells, same boxes.
    const folded = canonicalBoxes(boxes.map(([sheet, ...rest]) => [sheet.toUpperCase(), ...rest]));
    return JSON.stringify(["cells", folded.map(areaText)]);
  }
  return JSON.stringify([info.status ?? null, nameDefinition(info.refers_to ?? null, key)]);
}

// Port of attestory.core.audit._definition: without case and the name's own sheet.
function nameDefinition(text, key) {
  if (!text) return text;
  let normalized = normalizeFormula(`=${text}`) || text.toUpperCase();
  const bang = key.lastIndexOf("!");
  if (bang >= 0) {
    const sheet = key.slice(0, bang);
    for (const prefix of [`${sheet}!`, `'${sheet.replaceAll("'", "''")}'!`]) {
      const upper = prefix.toUpperCase();
      if (normalized.startsWith(upper)) normalized = normalized.slice(upper.length);
    }
  }
  return normalized;
}

// Port of attestory.core.audit._moved_box: moved, grown or shrunk as Excel
// moves a name's range; null if all its cells were deleted.
function movedBox([sheet, c1, r1, c2, r2], layout) {
  sheet = layout.renames.get(sheet) ?? sheet;
  const alignment = layout.alignments.get(sheet.toUpperCase());
  if (alignment === undefined) return [sheet, c1, r1, c2, r2];
  const cols = alignment.cols.mapSpan(c1, c2);
  const rows = alignment.rows.mapSpan(r1, r2);
  if (cols === null || rows === null) return null;
  return [sheet, cols[0], rows[0], cols[1], rows[1]];
}

function nameText(info) {
  if (info.status === "single") return place(info.location);
  if (info.status === "range") {
    const boxes = nameBoxesOf(info) || [];
    const sheets = new Set(boxes.map(([sheet]) => sheet));
    if (sheets.size === 1) {
      let [c1, r1, c2, r2] = [Infinity, Infinity, -Infinity, -Infinity];
      for (const b of boxes) {
        c1 = Math.min(c1, b[1]); r1 = Math.min(r1, b[2]); c2 = Math.max(c2, b[3]); r2 = Math.max(r2, b[4]);
      }
      const first = `${columnLetter(c1)}${r1}`;
      const last = `${columnLetter(c2)}${r2}`;
      return `cells ${first}:${last} on the ${[...sheets][0]} sheet`;
    }
    return [...info.areas].sort(compareCodePoints).join(", ");
  }
  return pyStr(info.refers_to ?? "");
}

function nameUses(name, candidate) {
  const target = name.slice(name.lastIndexOf("!") + 1).toUpperCase();
  let uses = 0;
  for (const cell of Object.values(candidate.cells)) {
    if (!cell.normalized_formula) continue;
    const [tokens] = formulaTokens(cell.normalized_formula);
    for (const t of tokens || []) {
      if (t.type === T.OPERAND && t.subtype === T.RANGE) {
        const split = splitOperand(t.value);
        if (split !== null && split[1].toUpperCase() === target) { uses++; break; }
      }
    }
  }
  return uses;
}

function nameChanges(layout, candidate) {
  const names = candidate.defined_names || {};
  const current = new Map(Object.keys(names).map((key) => [key.toUpperCase(), key]));
  const matched = new Set();
  const findings = [];
  for (const [key, old] of Object.entries(layout.names)) {
    const at = key.lastIndexOf("!");
    const renamed = at >= 0 ? `${layout.renames.get(key.slice(0, at)) ?? key.slice(0, at)}!${key.slice(at + 1)}` : key;
    const newKey = current.get(renamed.toUpperCase());
    if (newKey === undefined) {
      const uses = nameUses(renamed, candidate);
      findings.push(finding("name_removed", renamed, uses ? BLOCKING : INFO,
        {before: {refers_to: nameText(old)}, count: uses}));
      continue;
    }
    matched.add(newKey);
    const now = names[newKey];
    let expected = old;
    const boxes = nameBoxesOf(old);
    if (boxes !== null) {
      const moved = boxes.map((box) => movedBox(box, layout));
      if (moved.includes(null)) continue; // Deleted cells: formulas using it show #REF!.
      expected = describeBoxes(moved);
    }
    if (nameTarget(expected, newKey) === nameTarget(now, newKey)) continue;
    findings.push(finding("name_redirected", newKey, BLOCKING,
      {before: {refers_to: nameText(expected)}, after: {refers_to: nameText(now)}, count: nameUses(newKey, candidate)}));
  }
  for (const [key, now] of Object.entries(names)) {
    if (!matched.has(key)) findings.push(finding("name_added", key, INFO, {after: {refers_to: nameText(now)}}));
  }
  return findings;
}

const alters = (f) => f.severity === BLOCKING && (FORMULA_INPUT_KINDS.has(f.kind)
  || ["name_redirected", "name_removed", "inconsistent_with_neighbours"].includes(f.kind));

const FORMULA_INPUT_KINDS = new Set(["references_not_updated", "lookup_columns_reordered", "constant_added", "limit_added", "reference_replaced", "range_narrowed", "reads_empty_cells", "lookup_key_changed"]);

// Port of attestory.core.audit._as_written.
function asWritten(references, formula) {
  const [tokens] = formula ? formulaTokens(formula.startsWith("=") ? formula.slice(1) : formula) : [null];
  const written = new Map();
  for (const t of tokens || []) if (t.type === T.OPERAND && t.subtype === T.RANGE) written.set(t.value.toUpperCase(), t.value);
  return references.map((reference) => written.get(reference) ?? reference);
}

const positiveInteger = (text) => (/^[0-9]+$/.test(text) && Number(text) > 0 ? Number(text) : null);

// Port of attestory.core.audit._reordered_lookup: the table of a lookup that
// reads columns by position where the columns inside it were reordered.
function reorderedLookup(layout, location, formula) {
  if (!layout.alignments || !layout.alignments.size) return null;
  const own = location.slice(0, location.lastIndexOf("!")).toUpperCase();
  for (const [name, args] of callsOf(formula) || []) {
    let table;
    let offsets;
    if (name === "VLOOKUP" && args.length >= 3) {
      table = args[1];
      const index = positiveInteger(args[2]);
      offsets = index === null ? null : [...new Set([0, index - 1])].sort((a, b) => a - b);
    } else if (name === "INDEX" && args.length >= 3 && args[2]) {
      table = args[0];
      const index = positiveInteger(args[2]);
      offsets = index === null ? null : [index - 1];
    } else continue;
    const split = splitOperand(table);
    if (split === null) continue;
    const alignment = layout.alignments.get(split[0] || own);
    const parsed = parseReference(split[1]);
    const span = box(parsed);
    if (!alignment || span === null || alignment.cols.isIdentity) continue;
    const cameFrom = new Map([...alignment.cols.mapping].map(([old, now]) => [now, old]));
    const olds = [];
    for (let col = span[0]; col <= span[2]; col++) olds.push(cameFrom.has(col) ? cameFrom.get(col) : null);
    if (olds.includes(null) || olds.every((value, i) => i === 0 || olds[i - 1] <= value)) continue;
    const first = Math.min(...olds);
    const positions = offsets === null ? olds.map((_, i) => i) : offsets;
    if (positions.some((p) => p < olds.length && olds[p] !== first + p)) return table;
  }
  return null;
}

function formulaChange(layout, location, expected, actual, where, candidate) {
  if (actual === layout.original.get(location)) {
    // Unless the cells it reads are still the lines it read, or it is a new
    // line's formula next to the one that moved.
    const labelled = sameLabelledCells(layout, location, candidate);
    if (labelled === "same" || newLineFormula(layout, location, candidate)) return null;
    const uncertain = labelled === "labels" ? {detail: "uncertain"} : {};
    return finding("references_not_updated", location, labelled === "labels" ? REVIEW : BLOCKING,
      {...where, expected: layout.adjusted.get(location), ...uncertain});
  }
  const hidden = hiddenErrors(expected, actual);
  if (hidden.length) {
    return finding("error_hidden", location, BLOCKING, {...where, constants: hidden.map(([, fallback]) => fallback), hidden});
  }
  const lookups = approximateLookups(expected, actual);
  if (lookups.length) return finding("lookup_made_approximate", location, BLOCKING, {...where, lookups});
  const constants = addedConstants(expected, actual);
  if (constants.length) return finding("constant_added", location, BLOCKING, {...where, constants});
  const limits = addedLimits(expected, actual);
  if (limits.length) {
    return finding("limit_added", location, BLOCKING, {...where, constants: limits.map(([, number]) => number), limits});
  }
  const [dropped, numbers] = replacedReferences(expected, actual);
  if (dropped.length) {
    return finding("reference_replaced", location, BLOCKING,
      {...where, references: asWritten(dropped, where.before.formula), constants: numbers});
  }
  const narrowed = narrowedRanges(expected, actual);
  if (narrowed.length) {
    return finding("range_narrowed", location, BLOCKING, {...where, range: narrowed[0][0], narrowed_to: narrowed[0][1]});
  }
  const keys = retypedLookupKeys(expected, actual);
  const label = keys.length ? rowLabel(candidate.cells, location) : null;
  if (label !== null) {
    // The row is labelled with what it looked up; now it looks up something else.
    for (const [fn, oldKey, newKey] of keys) {
      if (fold(oldKey) === fold(label) && fold(label) !== fold(newKey)) {
        return finding("lookup_key_changed", location, BLOCKING, {...where, function: fn, constants: [newKey], header: label});
      }
    }
  }
  const swapped = swappedTermsFinding(layout, candidate, location, expected, actual, where);
  if (swapped !== null) return swapped;
  return finding("formula_changed", location, REVIEW, where);
}

// Ports of attestory.core.audit._operand_cells, _filled, _row_label and
// _swapped_terms_finding.
const MAX_SWAP_CELLS = 10000; // LABEL_LENGTH: as in lint, 40

function operandCells(operand, ownSheet, sheets) {
  const split = splitOperand(operand);
  if (split === null) return null;
  const sheet = split[0] !== null ? sheets.get(split[0]) : ownSheet;
  const parsed = parseReference(split[1]);
  if (sheet === undefined || parsed === null || parsed[0][0] !== "cell") return null;
  const b = box(parsed.length === 2 ? parsed : [...parsed, ...parsed]);
  if (b === null || (b[2] - b[0] + 1) * (b[3] - b[1] + 1) > MAX_SWAP_CELLS) return null;
  const out = [];
  for (let r = b[1]; r <= b[3]; r++) for (let c = b[0]; c <= b[2]; c++) out.push(`${sheet}!${columnLetter(c)}${r}`);
  return out;
}

const filled = (cell) => cell !== undefined && cell !== null && cell.value_type !== "empty";

// Labels compared to tell lines apart (never shown) may be longer.
const COMPARED_LABEL_LENGTH = 200;

function rowLabel(cells, location, limit = LABEL_LENGTH) {
  const [sheet, position] = positionOf(location);
  if (position === null) return null;
  const [col, row] = position;
  for (let left = col - 1; left > 0; left--) {
    const cell = cells[`${sheet}!${columnLetter(left)}${row}`];
    if (!filled(cell)) continue;
    const text = cell.value_type === "text" ? pyStr(cell.value).trim() : "";
    return text && [...text].length <= limit ? text : null;
  }
  return null;
}

// Ports of attestory.core.audit._same_contents, _same_labelled_cells,
// _new_line_formula, _sheet_formulas, _zero_or_empty and _moved_to.
function normOperands(normFormula) {
  const [tokens] = formulaTokens(normFormula || "");
  return (tokens || []).filter((t) => t.type === T.OPERAND && t.subtype === T.RANGE).map((t) => t.value);
}

function sameCellContents(old, now) {
  if (!old || !now || isFormula(old) !== isFormula(now)) return false;
  if (isFormula(old)) return old.normalized_formula === now.normalized_formula;
  return sameValue(old, now);
}

const sameLabel = (a, b) => a !== null && b !== null && fold(a) === fold(b);

function sameLabelledCells(layout, location, candidate) {
  const sheet = location.slice(0, location.lastIndexOf("!"));
  const sheets = new Map(candidate.sheets.map((name) => [name.toUpperCase(), name]));
  let verdict = "same";
  let changed = false;
  for (const operand of normOperands(layout.original.get(location) || "")) {
    const moved = translateMoved(operand, sheet, layout.alignments);
    if (moved === operand) continue;
    changed = true;
    const split = splitOperand(operand);
    const alignment = split === null ? undefined : layout.alignments.get((split[0] || sheet).toUpperCase());
    if (!alignment || !alignment.cols.isIdentity) return null;
    const cells = operandCells(operand, sheet, sheets);
    if (!cells || !cells.length) return null;
    for (const cell of cells) {
      const now = rowLabel(candidate.cells, cell, COMPARED_LABEL_LENGTH);
      if (!sameLabel(rowLabel(layout.oldCells, cell, COMPARED_LABEL_LENGTH), now)) return null;
      // Labels tell nothing when Excel's cell has the same one (all Active).
      const bang = cell.lastIndexOf("!");
      const target = mapCell(alignment, ...splitCellId(cell.slice(bang + 1)));
      if (target !== null) {
        const there = rowLabel(candidate.cells, `${cell.slice(0, bang)}!${columnLetter(target[0])}${target[1]}`, COMPARED_LABEL_LENGTH);
        if (sameLabel(there, now)) return null;
      }
      if (!sameCellContents(layout.oldCells[cell], candidate.cells[cell])) verdict = "labels";
    }
  }
  return changed ? verdict : null;
}

function newLineFormula(layout, location, candidate) {
  const [sheet, position] = positionOf(location);
  const alignment = layout.alignments.get(sheet.toUpperCase());
  const old = layout.cells[location];
  const now = candidate.cells[location];
  if (!alignment || position === null || !old || !now) return false;
  const [col, row] = position;
  const letter = columnLetter(col);
  const beside = [];
  for (const r of [row - 1, row + 1]) {
    const cell = candidate.cells[`${sheet}!${letter}${r}`];
    if (cell && isFormula(cell)) beside.push([r, cell]);
  }
  if (!beside.some(([r, cell]) => cell.normalized_formula === old.normalized_formula && newLine(alignment.rows, r))) return false;
  const form = relativeForm(now.normalized_formula || "", col, row);
  if (beside.some(([r, cell]) => relativeForm(cell.normalized_formula || "", col, r) !== form)) return false;
  // A formula with a label of its own must read cells with that label.
  const label = rowLabel(candidate.cells, location, COMPARED_LABEL_LENGTH);
  if (label !== null) {
    const sheets = new Map(candidate.sheets.map((name) => [name.toUpperCase(), name]));
    for (const operand of normOperands(now.normalized_formula || "")) {
      for (const cell of operandCells(operand, sheet, sheets) || [null]) {
        if (!sameLabel(cell === null ? null : rowLabel(candidate.cells, cell, COMPARED_LABEL_LENGTH), label)) return false;
      }
    }
  }
  return true;
}

// Whether no line of the original went to this one: inserted, or added after the last.
function newLine(axis, index) {
  if (axis.inserted.includes(index)) return true;
  if (!axis.mapping.size) return index > axis.oldCount;
  const lastNew = axis.mapping.get(axis.lastOld);
  return index > lastNew && index - lastNew + axis.lastOld > axis.oldCount;
}

function sheetFormulas(candidate, sheet, by, cache) {
  const key = `${by}\u0000${sheet}`;
  if (!cache.has(key)) {
    const found = new Map();
    for (const [location, cell] of Object.entries(candidate.cells)) {
      if (!isFormula(cell) || location.slice(0, location.lastIndexOf("!")) !== sheet) continue;
      const position = splitCellId(location.slice(location.lastIndexOf("!") + 1));
      if (position === null) continue;
      const form = relativeForm(cell.normalized_formula || "", position[0], position[1], true);
      let at;
      if (by === "row") at = `${form}\u0000${position[1]}`;
      else {
        const label = rowLabel(candidate.cells, location);
        if (label === null) continue;
        at = `${form}\u0000${fold(label)}`;
      }
      if (!found.has(at)) found.set(at, []);
      found.get(at).push(location);
    }
    cache.set(key, found);
  }
  return cache.get(key);
}

const zeroOrEmpty = (cell) => !cell || (!isFormula(cell)
  && (cell.value_type === "empty" || (cell.value_type === "number" && cell.value === 0)));

function movedTo(layout, location, candidate, cache) {
  const old = layout.cells[location];
  const now = candidate.cells[location];
  const [sheet, position] = positionOf(location);
  if (!old || position === null || !old.normalized_formula) return null;
  const [col, row] = position;
  const form = relativeForm(old.normalized_formula, col, row, true);
  const label = rowLabel(layout.cells, location);
  const here = rowLabel(candidate.cells, location);
  if (label !== null && !sameLabel(here, label)) {
    const found = (sheetFormulas(candidate, sheet, "label", cache).get(`${form}\u0000${fold(label)}`) || [])
      .filter((at) => at !== location && !sameCellContents(layout.cells[at], candidate.cells[at]));
    if (found.length === 1) return [found[0], label];
  }
  if (col === 1 || !zeroOrEmpty(now) || !zeroOrEmpty(candidate.cells[`${sheet}!${columnLetter(col - 1)}${row}`])) return null;
  const found = alongRow(layout, location, candidate, cache);
  if (found === null) return null;
  // A formula reads its own period through a reference whose column isn't
  // fixed; =10 or =$F$3*10 in a new column alone proves nothing. One with
  // only fixed references (a loan payoff) moves with a formula from its old
  // column that does read its period, when that one went to the same column.
  return freeColumn(form) || movedWith(layout, location, found, candidate, cache) ? [found, null] : null;
}

// Port of _free_column: a reference whose column isn't fixed (C[0], C[-1]).
function freeColumn(form) {
  return form.replace(/"[^"]*"/g, "").includes("C[");
}

// Port of _moved_with.
function movedWith(layout, location, found, candidate, cache) {
  const [sheet, [col]] = positionOf(location);
  const column = splitCellId(found.slice(found.lastIndexOf("!") + 1))[0];
  const key = `old column\u0000${sheet}\u0000${col}`;
  if (!cache.has(key)) {
    cache.set(key, Object.keys(layout.cells).filter((at) => {
      if (!layout.cells[at].normalized_formula || at.slice(0, at.lastIndexOf("!")) !== sheet) return false;
      const p = splitCellId(at.slice(at.lastIndexOf("!") + 1));
      return p !== null && p[0] === col;
    }));
  }
  for (const other of cache.get(key)) {
    if (other === location) continue;
    const position = splitCellId(other.slice(other.lastIndexOf("!") + 1));
    if (!freeColumn(relativeForm(layout.cells[other].normalized_formula, ...position, true))) continue;
    if (!zeroOrEmpty(candidate.cells[other])
      || !zeroOrEmpty(candidate.cells[`${sheet}!${columnLetter(col - 1)}${position[1]}`])) continue;
    const moved = alongRow(layout, other, candidate, cache);
    if (moved !== null && splitCellId(moved.slice(moved.lastIndexOf("!") + 1))[0] === column) return true;
  }
  return false;
}

// Port of _along_row.
function alongRow(layout, location, candidate, cache) {
  const memo = `along\u0000${location}`;
  if (cache.has(memo)) return cache.get(memo);
  const [sheet, [col, row]] = positionOf(location);
  const form = relativeForm(layout.cells[location].normalized_formula, col, row, true);
  const alignment = layout.alignments.get(sheet.toUpperCase());
  const key = `last column\u0000${sheet}`;
  if (!cache.has(key)) {
    let last = 0;
    for (const at of Object.keys(layout.oldCells)) {
      if (at.slice(0, at.lastIndexOf("!")) !== sheet) continue;
      const p = splitCellId(at.slice(at.lastIndexOf("!") + 1));
      if (p !== null && p[0] > last) last = p[0];
    }
    cache.set(key, last);
  }
  const last = cache.get(key);
  const added = new Set(alignment ? alignment.cols.inserted : []);
  const found = (sheetFormulas(candidate, sheet, "row", cache).get(`${form}\u0000${row}`) || []).filter((at) => {
    if (at === location || sameCellContents(layout.cells[at], candidate.cells[at])) return false;
    const c = splitCellId(at.slice(at.lastIndexOf("!") + 1))[0];
    if (c <= col || !(c > last || added.has(c))) return false;
    for (let between = col + 1; between < c; between++) {
      if (!zeroOrEmpty(candidate.cells[`${sheet}!${columnLetter(between)}${row}`])) return false;
    }
    return true;
  });
  cache.set(memo, found.length === 1 ? found[0] : null);
  return cache.get(memo);
}

function swappedTermsFinding(layout, candidate, location, expected, actual, where) {
  const terms = swappedTerms(expected, actual);
  if (terms === null) return null;
  const [swaps, flips] = terms;
  const sheets = new Map(candidate.sheets.map((sheet) => [sheet.toUpperCase(), sheet]));
  const ownSheet = location.slice(0, location.lastIndexOf("!"));
  const empty = [];
  const repointed = [];
  const seen = new Set();
  for (const [oldRef, newRef] of swaps) {
    const key = JSON.stringify([oldRef, newRef]);
    if (seen.has(key)) continue;
    seen.add(key);
    const oldCells = operandCells(oldRef, ownSheet, sheets);
    const newCells = operandCells(newRef, ownSheet, sheets);
    if (oldCells === null || newCells === null) return null;
    const newSet = new Set(newCells);
    if (oldCells.some((c) => newSet.has(c))) continue; // only $ signs, or a range grew, shrank or shifted
    if (oldCells.some((c) => filled(layout.cells[c])) && !newCells.some((c) => filled(candidate.cells[c]))) {
      empty.push([oldRef, newRef, oldCells]);
    } else {
      repointed.push([oldRef, newRef, oldCells, newCells]);
    }
  }
  const beforeFormula = where.before.formula;
  const afterFormula = where.after.formula;
  if (empty.length) {
    const values = empty.map(([, , oldCells]) => {
      const found = oldCells.filter((c) => filled(layout.cells[c]));
      return oldCells.length === 1 ? state(layout.cells[found[0]]) : null;
    });
    return finding("reads_empty_cells", location, BLOCKING, {
      ...where,
      references: asWritten(empty.map(([, now]) => now), afterFormula),
      instead_of: asWritten(empty.map(([old]) => old), beforeFormula),
      previous_values: values,
    });
  }
  if (repointed.length) {
    return finding("reference_repointed", location, REVIEW, {
      ...where,
      references: asWritten(repointed.map(([, now]) => now), afterFormula),
      instead_of: asWritten(repointed.map(([old]) => old), beforeFormula),
      labels: repointed.map(([, , , newCells]) => (newCells.length === 1 ? rowLabel(candidate.cells, newCells[0]) : null)),
      previous_labels: repointed.map(([, , oldCells]) => (oldCells.length === 1 ? rowLabel(layout.cells, oldCells[0]) : null)),
    });
  }
  if (flips.length) {
    return finding("sign_flipped", location, REVIEW, {
      ...where, references: asWritten(flips.map(([term]) => term), afterFormula), detail: flips[0][1],
    });
  }
  return null;
}

// Port of attestory.core.reach.
const INDIRECT_FUNCTIONS = new Set(["INDIRECT(", "OFFSET("]);
const INDEXED_CELLS = 64;
const BLOCK_ROWS = 256;
const NARROW_COLUMNS = 16;
const MAX_BUCKETS = 4096;

function splitLocation(location) {
  const at = location.lastIndexOf("!");
  const parsed = splitCellId(location.slice(at + 1));
  return parsed === null ? null : [location.slice(0, at).toUpperCase(), parsed[0], parsed[1]];
}

function upperNames(snapshot) {
  return new Map(Object.entries(snapshot.defined_names || {}).map(([k, v]) => [k.toUpperCase(), v]));
}

function canonical(value) {
  if (Array.isArray(value)) return `[${value.map(canonical).join(",")}]`;
  if (value !== null && typeof value === "object") {
    return `{${Object.keys(value).sort().map((k) => `${JSON.stringify(k)}:${canonical(value[k])}`).join(",")}}`;
  }
  return JSON.stringify(value);
}

// How Excel saves the variables LET and LAMBDA define: =LET(_xlpm.rate,0.2,...).
const LOCAL_NAME = "_XLPM.";

// `boxes` keeps each name's boxes once worked out.
// Ranges given straight to a function in `ignoreInside` ("ROWS(") are left out.
function formulaInputs(sheet, formula, sheets, names, changed, boxes, ignoreInside = new Set()) {
  let tokens;
  try { tokens = tokenize(formula); } catch (error) {
    if (error instanceof TokenizerError) return null;
    throw error;
  }
  const inputs = [];
  const calls = []; // the enclosing functions, innermost last
  for (const token of tokens) {
    if (token.subtype === T.OPEN && (token.type === T.FUNC || token.type === T.PAREN)) {
      let name = null;
      if (token.type === T.FUNC) {
        name = token.value.toUpperCase();
        if (name.startsWith("_XLFN.")) name = name.slice(6);
      }
      // The tokenizer can return a single function token for B5:OFFSET(.
      const endpoint = name?.slice(name.lastIndexOf(":") + 1).replace(/^_XLFN[.]/, "");
      if (INDIRECT_FUNCTIONS.has(endpoint)) return null;
      calls.push(name);
      continue;
    }
    if (token.subtype === T.CLOSE && (token.type === T.FUNC || token.type === T.PAREN)) {
      calls.pop();
      continue;
    }
    if (token.type !== T.OPERAND || token.subtype !== T.RANGE) continue;
    if (calls.length && ignoreInside.has(calls[calls.length - 1])) continue;
    // A LET or LAMBDA variable (saved as _xlpm.name): its value comes from
    // the formula's own other inputs, read here anyway, not from a cell.
    if (token.value.slice(0, 6).toUpperCase() === LOCAL_NAME) continue;
    const split = splitOperand(token.value);
    if (split === null) return null;
    const [namedSheet, reference] = split;
    const target = namedSheet ?? sheet;
    const parsed = parseReference(reference);
    if (parsed !== null) {
      if (!sheets.has(target)) return null;
      const area = box(parsed.length === 2 ? parsed : [parsed[0], parsed[0]]);
      if (area === null) return null;
      inputs.push([target, area]);
      continue;
    }
    // A sheet's own name first, then the workbook's, as Excel looks them up.
    let key = `${target}!${reference}`.toUpperCase();
    if (!names.has(key) && namedSheet === null) key = reference.toUpperCase();
    if (!names.has(key) || changed.has(key)) return null;
    if (!boxes.has(key)) boxes.set(key, nameBoxes(names.get(key), sheets));
    if (boxes.get(key) === null) return null;
    inputs.push(...boxes.get(key));
  }
  return inputs;
}

// Port of attestory.core.reach._name_boxes: the name's areas (already as few
// boxes as cover exactly its cells), sheets in upper case; null if a sheet is missing.
function nameBoxes(info, sheets) {
  const boxes = nameBoxesOf(info);
  if (boxes === null || boxes.some(([sheet]) => !sheets.has(sheet.toUpperCase()))) return null;
  return boxes.map(([sheet, c1, r1, c2, r2]) => [sheet.toUpperCase(), [c1, r1, c2, r2]]);
}

// A direct numeric edit is an input when a formula explicitly references it.
// Index edits only. Whole-column references never expand to a million cells.
export function changedInputs(report, candidate) {
  const direct = new Set(report.direct_edits);
  const edits = report.findings.filter(f => f.kind === "value_changed" && direct.has(f.location)
    && f.before?.value_type === "number" && f.after?.value_type === "number"
    && !f.before.formula && !f.after.formula && f.before.value !== f.after.value);
  if (!edits.length) return [];
  const index = new Map(), used = new Set();
  for (const f of edits) {
    const point = splitLocation(f.location);
    if (!point) continue;
    const [sheet, col, row] = point;
    if (!index.has(sheet)) index.set(sheet, new Map());
    const columns = index.get(sheet);
    if (!columns.has(col)) columns.set(col, new Map());
    columns.get(col).set(row, f);
  }
  const ordered = map => [...map.keys()].sort((a, b) => a - b);
  const sheets = new Set(candidate.sheets.map(s => s.toUpperCase()));
  const names = upperNames(candidate), changed = new Set(), boxes = new Map();
  const sorted = new Map();
  function within(map, low, high, visit) {
    if (low === high) {
      if (map.has(low)) visit(map.get(low));
      return;
    }
    if (!sorted.has(map)) sorted.set(map, ordered(map));
    const keys = sorted.get(map);
    for (let i = bisectLeft(keys, low); i < keys.length && keys[i] <= high; i++) visit(map.get(keys[i]));
  }
  for (const [location, cell] of Object.entries(candidate.cells)) {
    if (!cell.formula) continue;
    const point = splitLocation(location);
    if (!point) continue;
    const inputs = formulaInputs(point[0], cell.formula, sheets, names, changed, boxes);
    for (const [sheet, [left, top, right, bottom]] of inputs ?? []) {
      const columns = index.get(sheet);
      if (columns) within(columns, left, right, rows => within(rows, top, bottom, f => used.add(f)));
    }
    if (used.size === edits.length) break;
  }
  return edits.filter(f => used.has(f));
}

function reached(baseline, candidate, edited, {includeUnknown = true} = {}) {
  const names = upperNames(candidate);
  const before = upperNames(baseline);
  const changed = new Set();
  for (const key of new Set([...before.keys(), ...names.keys()])) {
    const a = before.get(key);
    const b = names.get(key);
    if (a === undefined || b === undefined || canonical(a) !== canonical(b)) changed.add(key);
  }
  const result = new Set();
  if (!edited.length && !changed.size) return result;
  const sheets = new Set(candidate.sheets.map((name) => name.toUpperCase()));
  const editedSet = new Set(edited);
  const frontier = [];
  const byCell = new Map();
  // Large ranges: by sheet, column (0 for any column) and row block, or by sheet.
  const byBlock = new Map();
  const bySheet = new Map();
  const boxes = new Map();
  const reach = (location) => {
    if (result.has(location)) return;
    result.add(location);
    const point = splitLocation(location);
    if (point !== null) frontier.push(point);
  };
  for (const [location, cell] of Object.entries(candidate.cells)) {
    if (!isFormula(cell) || !cell.formula) continue;
    const point = splitLocation(location);
    const inputs = point === null ? null : formulaInputs(point[0], cell.formula, sheets, names, changed, boxes);
    // Unresolved dependencies affect coverage, but prove no specific input.
    if (inputs === null && !includeUnknown) continue;
    if (inputs === null || editedSet.has(location)) { reach(location); continue; }
    for (const [sheet, [c1, r1, c2, r2]] of inputs) {
      if ((c2 - c1 + 1) * (r2 - r1 + 1) <= INDEXED_CELLS) {
        for (let col = c1; col <= c2; col++) {
          for (let row = r1; row <= r2; row++) {
            const key = `${sheet}!${col},${row}`;
            if (!byCell.has(key)) byCell.set(key, []);
            byCell.get(key).push(location);
          }
        }
        continue;
      }
      const area = [[c1, r1, c2, r2], location];
      const firstBlock = Math.floor(r1 / BLOCK_ROWS);
      const lastBlock = Math.floor(r2 / BLOCK_ROWS);
      const columns = c2 - c1 < NARROW_COLUMNS ? Array.from({length: c2 - c1 + 1}, (_, i) => c1 + i) : [0];
      if ((lastBlock - firstBlock + 1) * columns.length > MAX_BUCKETS) {
        if (!bySheet.has(sheet)) bySheet.set(sheet, []);
        bySheet.get(sheet).push(area);
        continue;
      }
      for (const col of columns) {
        for (let block = firstBlock; block <= lastBlock; block++) {
          const key = `${sheet}!${col},${block}`;
          if (!byBlock.has(key)) byBlock.set(key, []);
          byBlock.get(key).push(area);
        }
      }
    }
  }
  for (const location of edited) {
    const point = splitLocation(location);
    if (point !== null) frontier.push(point);
  }
  while (frontier.length) {
    const [sheet, col, row] = frontier.pop();
    for (const location of byCell.get(`${sheet}!${col},${row}`) ?? []) reach(location);
    const block = Math.floor(row / BLOCK_ROWS);
    for (const key of [`${sheet}!${col},${block}`, `${sheet}!0,${block}`]) {
      const areas = byBlock.get(key);
      if (!areas || !areas.length) continue;
      // Drop ranges already reached, so each is checked until it is.
      const kept = [];
      for (const area of areas) {
        const [[c1, r1, c2, r2], location] = area;
        if (result.has(location)) continue;
        if (c1 <= col && col <= c2 && r1 <= row && row <= r2) reach(location);
        else kept.push(area);
      }
      byBlock.set(key, kept);
    }
    for (const [[c1, r1, c2, r2], location] of bySheet.get(sheet) ?? []) {
      if (!result.has(location) && c1 <= col && col <= c2 && r1 <= row && row <= r2) reach(location);
    }
  }
  return result;
}

const locationsOf = (layout, candidate) =>
  [...Object.keys(layout.cells), ...Object.keys(candidate.cells).filter((k) => !(k in layout.cells))];
const sameValue = (a, b) => a.value_type === b.value_type && a.value === b.value;

// Port of attestory.core.audit._edits.
function edits(layout, candidate) {
  const direct = [];
  const knockOn = [];
  for (const location of locationsOf(layout, candidate)) {
    const old = layout.cells[location] ?? NO_CELL;
    const now = candidate.cells[location] ?? NO_CELL;
    if (isFormula(old) && isFormula(now)) {
      if ((old.normalized_formula || old.formula) !== (now.normalized_formula || now.formula)) direct.push(location);
      else if (!sameValue(old, now) && !uncalculated(now)) knockOn.push(location);
    } else if (isFormula(old) || isFormula(now) || !sameValue(old, now)) {
      direct.push(location);
    }
  }
  return [direct, knockOn];
}

// Port of attestory.core.audit._row_contents: sheet -> row -> what the row
// holds (column, formula as copied, value), the same wherever the row is.
function rowContents(cells) {
  const rows = new Map();
  for (const [location, cell] of Object.entries(cells)) {
    if (location.endsWith(DELETED_SUFFIX)) continue;
    const bang = location.lastIndexOf("!");
    const position = splitCellId(location.slice(bang + 1));
    if (!position) continue;
    const [col, row] = position;
    const sheet = location.slice(0, bang);
    if (!rows.has(sheet)) rows.set(sheet, new Map());
    const lines = rows.get(sheet);
    if (!lines.has(row)) lines.set(row, []);
    const form = isFormula(cell) ? relativeForm(cell.normalized_formula || "", col, row, true) : null;
    lines.get(row).push([col, JSON.stringify([col, form, cell.value_type, cell.value])]);
  }
  for (const lines of rows.values()) {
    for (const [row, line] of lines) {
      lines.set(row, JSON.stringify(line.sort((a, b) => a[0] - b[0] || (a[1] < b[1] ? -1 : a[1] > b[1] ? 1 : 0)).map(([, key]) => key)));
    }
  }
  return rows;
}

// Port of attestory.core.audit.reordered_rows: [sheet, first row, last row] for
// each block of rows holding the same rows before and after in another order.
// Running sums of a weight per row content find where a block can end; each
// block is then checked exactly, so the weights only narrow the search.
function reorderedRows(oldCells, newCells) {
  const before = rowContents(oldCells);
  const after = rowContents(newCells);
  const blocks = [];
  const weights = new Map();
  const weight = (line) => {
    if (!weights.has(line)) weights.set(line, Number((BigInt(weights.size + 1) * 2654435761n) & 0xFFFFFFFFn));
    return weights.get(line);
  };
  const EMPTY = "[]";
  for (const sheet of [...before.keys()].filter((s) => after.has(s)).sort()) {
    const was = before.get(sheet);
    const now = after.get(sheet);
    const rows = [...new Set([...was.keys(), ...now.keys()])].sort((a, b) => a - b);
    const changed = rows.filter((row) => (was.get(row) ?? EMPTY) !== (now.get(row) ?? EMPTY));
    const sums = [0];
    for (const row of changed) {
      sums.push(Number((BigInt(sums[sums.length - 1]) + BigInt(weight(was.get(row) ?? EMPTY)) - BigInt(weight(now.get(row) ?? EMPTY))) & 0xFFFFFFFFn));
    }
    const at = new Map();
    sums.forEach((total, index) => { if (!at.has(total)) at.set(total, []); at.get(total).push(index); });
    let start = 0;
    while (start < changed.length) {
      const end = at.get(sums[start]).find((e) => e > start && e - start >= 2 && sameRows(changed.slice(start, e), was, now));
      if (end === undefined) { start += 1; continue; }
      blocks.push([sheet, changed[start], changed[end - 1]]);
      start = end;
    }
  }
  return blocks;
}

// Port of attestory.core.audit._same_rows.
function sameRows(rows, was, now) {
  if (!rows.every((row) => was.get(row) && was.get(row) !== "[]" && now.get(row) && now.get(row) !== "[]")) return false;
  const counts = new Map();
  for (const row of rows) counts.set(was.get(row), (counts.get(was.get(row)) || 0) + 1);
  for (const row of rows) {
    const left = (counts.get(now.get(row)) || 0) - 1;
    if (left < 0) return false;
    counts.set(now.get(row), left);
  }
  return true;
}

// Port of attestory.core.audit._in_blocks.
function inBlocks(location, blocks) {
  const bang = location.lastIndexOf("!");
  const position = splitCellId(location.slice(bang + 1));
  const sheet = location.slice(0, bang);
  return position !== null && position !== undefined
    && blocks.some(([on, first, last]) => sheet === on && first <= position[1] && position[1] <= last);
}

// Port of attestory.core.audit._edit_summary.
function editSummary(direct, knockOn, reordered = 0) {
  if (reordered) {
    const moved = `${count(reordered, "row", "rows")} reordered`;
    const rest = editSummary(direct, knockOn);
    if (rest === "No cell contents changed.") return `${moved}; no other cells changed.`;
    return `${moved}; ${rest[0].toLowerCase()}${rest.slice(1)}`;
  }
  if (!direct && !knockOn) return "No cell contents changed.";
  const edited = direct ? `${count(direct, "cell", "cells")} edited directly` : "No cells edited directly";
  if (!knockOn) return `${edited}.`;
  return `${edited}; ${knockOn} ${knockOn === 1 ? "value" : "values"} changed as a result.`;
}

function compare(layout, candidate) {
  const findings = [...layout.findings];
  const keys = locationsOf(layout, candidate);
  const sheetFormulaCache = new Map();
  for (const location of keys) {
    const old = layout.cells[location] ?? NO_CELL;
    const now = candidate.cells[location] ?? NO_CELL;
    const where = {before: state(old), after: state(now), moved_from: layout.moved.get(location)};
    if (isFormula(old)) {
      if (location.endsWith(DELETED_SUFFIX)) {
        // Deleted with its row or column; formulas that used it show #REF!.
        findings.push(finding("formula_deleted", location, INFO, where));
        continue;
      }
      if (!isFormula(now)) {
        const kind = now.value_type === "empty" ? "formula_removed" : "formula_replaced";
        const moved = movedTo(layout, location, candidate, sheetFormulaCache);
        if (moved === null) findings.push(finding(kind, location, BLOCKING, where));
        else {
          // The formula is elsewhere now, adjusted to its place: a move to look at.
          findings.push(finding(kind, location, REVIEW, {...where, detail: "moved", references: [moved[0]],
            header: moved[1], moved_formula: candidate.cells[moved[0]].formula}));
        }
        continue;
      }
      const expected = old.normalized_formula || old.formula;
      const actual = now.normalized_formula || now.formula;
      if (expected !== actual) {
        const change = formulaChange(layout, location, expected, actual, where, candidate);
        if (change !== null) findings.push(change);
        continue;
      }
      const reordered = reorderedLookup(layout, location, actual);
      if (reordered) {
        findings.push(finding("lookup_columns_reordered", location, BLOCKING, {...where, range: reordered}));
        continue;
      }
    } else if (isFormula(now)) {
      findings.push(finding("formula_added", location, INFO, where));
      continue;
    }
    if (!isFormula(old) && !isFormula(now) && old.value_type === "number" && now.value_type === "text" && looksNumeric(now.value)) {
      findings.push(finding("number_stored_as_text", location, BLOCKING, where));
      continue;
    }
    if (!(old.value_type === now.value_type && old.value === now.value) && !uncalculated(now)) {
      findings.push(finding("value_changed", location, INFO, where));
    }
  }
  const rescaled = newTextNumbers(layout, candidate, rescaledInputs(layout, candidate, findings));
  findings.splice(0, findings.length, ...rescaled);
  pushAll(findings, neighbourFindings(layout, candidate, findings));
  pushAll(findings, nameChanges(layout, candidate));
  assignGroups(findings);
  pushAll(findings, partiallyApplied(layout, candidate, findings));
  return findings;
}

// Port of attestory.core.audit._GROUPED_KINDS / _position / _form / _signature /
// _components / _ranges_text / _assign_groups / _range_change / groups_of /
// _follows / _partially_applied.
const GROUPED_KINDS = new Set(["formula_changed", "formula_added", "reference_repointed", "sign_flipped"]);
const STEPS = [[1, 0], [-1, 0], [0, 1], [0, -1]];
const byRowCol = (a, b) => a[1] - b[1] || a[0] - b[0];

function positionOf(location) {
  const bang = location.lastIndexOf("!");
  return [location.slice(0, bang), splitCellId(location.slice(bang + 1))];
}

function formOf(state, location) {
  const normalized = normalizeFormula((state || {}).formula);
  const [, position] = positionOf(location);
  if (!normalized || position === null) return null;
  return relativeForm(normalized, ...position, true);
}

function signatureOf(f) {
  if (!GROUPED_KINDS.has(f.kind) || f.severity === BLOCKING) return null;
  const [sheet, position] = positionOf(f.location);
  const after = formOf(f.after, f.location);
  if (position === null || after === null) return null;
  const before = formOf(f.before, f.moved_from || f.location);
  return [f.kind, sheet, before, after];
}

function components(cells, bridges) {
  const seen = new Set();
  const out = [];
  const starts = [...cells.values()].sort(byRowCol);
  for (const start of starts) {
    if (seen.has(at(...start))) continue;
    seen.add(at(...start));
    const stack = [start];
    const members = [];
    while (stack.length) {
      const [col, row] = stack.pop();
      if (cells.has(at(col, row))) members.push([col, row]);
      for (const [dc, dr] of STEPS) {
        const near = [col + dc, row + dr];
        const key = at(...near);
        if (!seen.has(key) && (cells.has(key) || bridges.has(key))) {
          seen.add(key);
          stack.push(near);
        }
      }
    }
    out.push(members);
  }
  return out;
}

function rangesText(positions) {
  const runs = new Map();
  for (const col of [...new Set(positions.map(([c]) => c))].sort((a, b) => a - b)) {
    const rows = positions.filter(([c]) => c === col).map(([, r]) => r).sort((a, b) => a - b);
    let start = rows[0];
    let previous = rows[0];
    for (const row of [...rows.slice(1), null]) {
      if (row !== null && row === previous + 1) { previous = row; continue; }
      if (!runs.has(col)) runs.set(col, []);
      runs.get(col).push([start, previous]);
      if (row !== null) { start = row; previous = row; }
    }
  }
  const rectangles = [];
  for (const col of [...runs.keys()].sort((a, b) => a - b)) {
    for (const [top, bottom] of runs.get(col)) {
      const match = rectangles.find((r) => r[1] === col - 1 && r[2] === top && r[3] === bottom);
      if (match) match[1] = col;
      else rectangles.push([col, col, top, bottom]);
    }
  }
  return rectangles.map((r, i) => [r, i]).sort((a, b) => a[0][2] - b[0][2] || a[0][0] - b[0][0] || a[1] - b[1])
    .map(([[first, last, top, bottom]]) => {
      const start = `${columnLetter(first)}${top}`;
      const end = `${columnLetter(last)}${bottom}`;
      return start === end ? start : `${start}:${end}`;
    }).join(", ");
}

function assignGroups(findings) {
  const bySignature = new Map();
  const blocking = new Map();
  findings.forEach((f, index) => {
    const [sheet, position] = positionOf(f.location);
    if (position === null) return;
    if (f.severity === BLOCKING) {
      if (!blocking.has(sheet)) blocking.set(sheet, new Set());
      blocking.get(sheet).add(at(...position));
      return;
    }
    const signature = signatureOf(f);
    if (signature === null) return;
    const key = JSON.stringify(signature);
    if (!bySignature.has(key)) bySignature.set(key, {sheet: signature[1], cells: new Map()});
    bySignature.get(key).cells.set(at(...position), {position, f, index});
  });
  const groups = [];
  for (const {sheet, cells} of bySignature.values()) {
    const positions = new Map([...cells].map(([key, item]) => [key, item.position]));
    for (const members of components(positions, blocking.get(sheet) || new Set())) {
      if (members.length > 1) {
        const group = members.map((pos) => cells.get(at(...pos))).sort((a, b) => a.index - b.index);
        groups.push([group[0].index, group.map((item) => item.f)]);
      }
    }
  }
  groups.sort((a, b) => a[0] - b[0]);
  groups.forEach(([, group], number) => { for (const f of group) f.group = `g${number + 1}`; });
}

function rangeChange(oldFormula, newFormula) {
  if (!oldFormula || !newFormula) return null;
  const [oldTokens] = formulaTokens(oldFormula);
  const [newTokens] = formulaTokens(newFormula);
  if (oldTokens === null || newTokens === null || oldTokens.length !== newTokens.length) return null;
  const changed = oldTokens.map((a, i) => [a, newTokens[i]])
    .filter(([a, b]) => !(a.type === b.type && a.subtype === b.subtype && a.value === b.value));
  if (changed.length !== 1 || changed[0][0].subtype !== T.RANGE || changed[0][1].subtype !== T.RANGE) return null;
  const [a, b] = changed[0].map((t) => splitOperand(t.value));
  if (a === null || b === null || a[0] !== b[0]) return null;
  const first = box(parseReference(a[1]));
  const second = box(parseReference(b[1]));
  if (first === null || second === null || first[0] !== second[0] || first[1] !== second[1]) return null;
  if (first[3] === second[3] && second[2] > first[2]) return `range extended ${columnLetter(first[2])} to ${columnLetter(second[2])}`;
  if (first[2] === second[2] && second[3] > first[3]) return `range extended ${first[3]} to ${second[3]}`;
  return null;
}

function groupMembers(findings, kinds = GROUPED_KINDS) {
  const members = new Map();
  for (const f of findings) {
    if (!f.group || !kinds.has(f.kind)) continue;
    if (!members.has(f.group)) members.set(f.group, []);
    members.get(f.group).push(f);
  }
  for (const group of members.values()) group.sort((a, b) => byRowCol(positionOf(a.location)[1], positionOf(b.location)[1]));
  return members;
}

function groupsOf(findings) {
  const members = groupMembers(findings);
  const groups = [];
  for (const [id, group] of members) {
    const first = group[0];
    const [sheet] = positionOf(first.location);
    const location = `${sheet}!${rangesText(group.map((f) => positionOf(f.location)[1]))}`;
    const change = first.kind === "formula_changed"
      ? rangeChange(normalizeFormula((first.before || {}).formula), normalizeFormula((first.after || {}).formula)) : null;
    const [title, explanation, nextStep] = describe("same_change", location,
      {kind: first.kind, count: group.length, change, example: first.location, before: first.before, after: first.after});
    groups.push({id, kind: first.kind, severity: first.severity, location, count: group.length,
      locations: group.map((f) => f.location), change, title, explanation, next_step: nextStep});
  }
  return groups;
}

function follows(cells, pos, pattern) {
  const cell = cells.get(at(...pos));
  return cell !== undefined && relativeForm(cell.normalized_formula, ...pos, true) === pattern;
}

function partiallyApplied(layout, candidate, findings) {
  const original = formulaGrid(layout.cells);
  const current = formulaGrid(candidate.cells);
  const added = [];
  for (const group of groupMembers(findings, new Set(["formula_changed"])).values()) {
    const first = group[0];
    const [sheet] = positionOf(first.location);
    const pattern = formOf(first.before, first.moved_from || first.location);
    const changed = group.map((f) => positionOf(f.location)[1]);
    const grid = original.get(sheet) || new Map();
    const now = current.get(sheet) || new Map();
    const block = new Map(changed.map((pos) => [at(...pos), pos]));
    const stack = [...changed];
    while (stack.length) {
      const [col, row] = stack.pop();
      for (const [dc, dr] of STEPS) {
        const near = [col + dc, row + dr];
        if (!block.has(at(...near)) && follows(grid, near, pattern)) {
          block.set(at(...near), near);
          stack.push(near);
        }
      }
    }
    const changedKeys = new Set(changed.map((pos) => at(...pos)));
    const unchanged = [...block].filter(([key, pos]) => !changedKeys.has(key) && follows(now, pos, pattern))
      .map(([, pos]) => pos).sort(byRowCol);
    if (!unchanged.length) continue;
    added.push(finding("partially_applied", `${sheet}!${rangesText(unchanged)}`, REVIEW,
      {before: first.before, after: first.after, range: rangesText(changed), count: changed.length,
        unchanged: unchanged.length, example: first.location}));
  }
  return added;
}

// Port of attestory.core.audit._AXES / _formula_grid / _covers /
// _neighbour_patterns / _inconsistency / _cells_text / _neighbour_findings.
const AXES = [[[-1, 0], [1, 0]], [[0, -1], [0, 1]]];
const at = (col, row) => `${col}|${row}`;

function formulaGrid(cells) {
  const grid = new Map();
  for (const [location, cell] of Object.entries(cells)) {
    const bang = location.lastIndexOf("!");
    const position = splitCellId(location.slice(bang + 1));
    if (!cell.normalized_formula || !position) continue;
    const sheet = location.slice(0, bang);
    if (!grid.has(sheet)) grid.set(sheet, new Map());
    grid.get(sheet).set(at(...position), cell);
  }
  return grid;
}

// Port of attestory.core.audit._boxes: [sheet or null, range box, box with a
// lone cell as a one-cell range] for each reference, once per formula text.
const BOX_CACHE = new TextCache();

function boxes(formula) {
  return BOX_CACHE.get(formula, (text) => {
    const found = [];
    const [tokens] = formulaTokens(text);
    for (const t of tokens || []) {
      if (t.type !== T.OPERAND || t.subtype !== T.RANGE) continue;
      const split = splitOperand(t.value);
      if (split === null) continue;
      const parsed = parseReference(split[1]);
      found.push([split[0], box(parsed), box(parsed && parsed.length === 1 ? [parsed[0], parsed[0]] : parsed)]);
    }
    return found;
  });
}

const inside = (b, col, row) => Boolean(b) && b[0] <= col && col <= b[2] && b[1] <= row && row <= b[3];

function covers(formula, sheet, [col, row]) {
  const upper = sheet.toUpperCase();
  return boxes(formula).some(([on, b]) => (on === null || on === upper) && inside(b, col, row));
}

// Port of attestory.core.audit._reads: whether the formula reads the cell, alone or in a range.
function reads(formula, sheet, [col, row]) {
  const upper = sheet.toUpperCase();
  return boxes(formula).some(([on, , b]) => (on === null || on === upper) && inside(b, col, row));
}

// Port of attestory.core.audit._plain_spelling / _closing: drop leading + signs
// and parentheses that wrap the whole formula, outside text and quoted names.
function plainSpelling(normFormula) {
  let text = normFormula || "";
  for (;;) {
    if (text.startsWith("+")) { text = text.slice(1); continue; }
    if (text.startsWith("(") && closingParen(text) === text.length - 1) { text = text.slice(1, -1); continue; }
    return text;
  }
}

function closingParen(text) {
  let depth = 0;
  let quote = null;
  for (let index = 0; index < text.length; index++) {
    const char = text[index];
    if (quote) { if (char === quote) quote = null; } else if (char === '"' || char === "'") quote = char;
    else if (char === "(") depth += 1;
    else if (char === ")") { depth -= 1; if (depth === 0) return index; }
  }
  return -1;
}

// The position-independent form of the formula at pos, cached in forms (a Map) when given.
function formAt(grid, pos, forms) {
  const key = at(...pos);
  if (forms && forms.has(key)) return forms.get(key);
  const form = relativeForm(grid.get(key).normalized_formula, ...pos, true);
  if (forms) forms.set(key, form);
  return form;
}

// Port of attestory.core.audit._adds_up_line_before: a range of two or more
// cells on the cell's own line, wholly before it (a subtotal of the block above).
const LONE_SUM = /^SUM\(([^(),]+)\)$/;
function addsUpLineBefore(formula, sheet, position, back) {
  // Only a formula that is a SUM of the range (=SUM(D2:D5)), not one that uses it.
  if (!LONE_SUM.test(plainSpelling(formula).toUpperCase())) return false;
  const upper = sheet.toUpperCase();
  const axis = back[0] ? 0 : 1;
  const other = 1 - axis;
  return boxes(formula).some(([on, b]) => {
    if ((on !== null && on !== upper) || !b) return false;
    const first = b.slice(0, 2);
    const last = b.slice(2);
    return first[other] === last[other] && last[other] === position[other]
      && first[axis] < last[axis] && last[axis] < position[axis];
  });
}

function neighbourPatterns(grid, sheet, [col, row], formula, forms = null) {
  const found = [];
  for (const [back, ahead] of AXES) {
    const line = (step) => {
      const cells = [];
      for (const distance of [1, 2]) {
        const pos = [col + step[0] * distance, row + step[1] * distance];
        const cell = grid.get(at(...pos));
        if (cell === undefined) break;
        cells.push([pos, formAt(grid, pos, forms)]);
      }
      return cells;
    };
    const before = line(back);
    const after = line(ahead);
    if (!before.length || covers(formula, sheet, before[0][0])) continue;
    // A subtotal under its block, the cells after it not carrying on the pattern before it.
    if (addsUpLineBefore(formula, sheet, [col, row], back) && !(after.length && after[0][1] === before[0][1])) continue;
    const patterns = new Map();
    for (const pair of [before.slice(0, 2), after.slice(0, 2), [...before.slice(0, 1), ...after.slice(0, 1)]]) {
      if (pair.length === 2 && pair[0][1] === pair[1][1]) {
        if (!patterns.has(pair[0][1])) patterns.set(pair[0][1], []);
        patterns.get(pair[0][1]).push(...pair.map(([pos]) => pos));
      }
    }
    if (patterns.size === 1) {
      const [[pattern, positions]] = [...patterns];
      const unique = [...new Map(positions.map((pos) => [at(...pos), pos])).values()];
      unique.sort((a, b) => a[1] - b[1] || a[0] - b[0]);
      // A cell that reads every neighbour setting the pattern is a variance or total of them.
      if (unique.length > 1 && unique.every((pos) => reads(formula, sheet, pos))) continue;
      found.push([pattern, unique]);
    }
  }
  return found;
}

function samePatternInputs(expected, actual, sheet, cells) {
  function spelling(token) {
    if (token.type === T.OPERAND && token.subtype === T.RANGE) {
      const part = splitOperand(token.value);
      if (part && (part[0] === null || part[0] === sheet.toUpperCase()) && parseReference(part[1])) {
        return ["local", part[1].replaceAll("$", "").toUpperCase()];
      }
    }
    return [token.type, token.subtype, token.value];
  }
  const [left, wrapped] = formulaTokens(expected);
  const [right, otherWrapped] = formulaTokens(actual);
  if (!left || !right || wrapped !== otherWrapped) return false;
  if (JSON.stringify(left.map(spelling)) === JSON.stringify(right.map(spelling))) return true;
  return !wrapped && sameAddition(left, right, sheet, cells);
}

function inconsistency(grid, sheet, position, cell, forms = null) {
  const found = neighbourPatterns(grid, sheet, position, cell.normalized_formula, forms);
  const own = grid.get(at(...position)) === cell
    ? formAt(grid, position, forms) : relativeForm(cell.normalized_formula, ...position, true);
  // Patterns come from the neighbours as written; the cell follows one even
  // when spelled differently (=+A1 or =(A1) where the neighbours have =A1).
  if (!found.length || found.some(([pattern]) => plainSpelling(pattern) === plainSpelling(own))) return null;
  return found[0];
}

function cellsText(positions) {
  const ids = positions.map(([col, row]) => `${columnLetter(col)}${row}`);
  const cols = new Set(positions.map(([col]) => col));
  const rows = new Set(positions.map(([, row]) => row));
  const span = (values) => Math.max(...values) - Math.min(...values);
  if (positions.length > 1 && ((rows.size === 1 && span(cols) === positions.length - 1)
    || (cols.size === 1 && span(rows) === positions.length - 1))) return `${ids[0]}:${ids[ids.length - 1]}`;
  return ids.join(", ");
}

// Ports of attestory.core.audit._scale and _rescaled_inputs.
const SCALES = [["x1000", 1000], ["/1000", 0.001], ["x100", 100], ["/100", 0.01]];
const SCALE_TOLERANCE = 0.005;
const MAX_RESCALED = 50;

function scaleOf(old, now) {
  if (isFormula(old) || isFormula(now) || old.value_type !== "number" || now.value_type !== "number") return null;
  const [before, after] = [Number(old.value), Number(now.value)];
  if (before === 0 || after === 0) return null;
  const ratio = after / before;
  for (const [text, factor] of SCALES) {
    if (Math.abs(ratio / factor - 1) > SCALE_TOLERANCE) continue;
    if (factor === 100 && Math.abs(before) > 1) continue;
    if (factor === 0.01 && Math.abs(after) > 1) continue;
    return text;
  }
  return null;
}

function rescaledInputs(layout, candidate, findings) {
  const scaled = new Map();
  for (const f of findings) {
    if (f.kind !== "value_changed") continue;
    const factor = scaleOf(layout.cells[f.location] ?? NO_CELL, candidate.cells[f.location] ?? NO_CELL);
    if (factor !== null) scaled.set(f.location, factor);
  }
  if (!scaled.size) return findings;
  const many = scaled.size > MAX_RESCALED;
  return findings.map((f) => {
    const factor = f.kind === "value_changed" ? scaled.get(f.location) : undefined;
    if (factor === undefined) return f;
    const [sheet, position] = positionOf(f.location);
    const block = many || position === null || [[1, 0], [-1, 0], [0, 1], [0, -1]].some(([dc, dr]) =>
      position[0] + dc >= 1 && position[1] + dr >= 1
      && scaled.get(`${sheet}!${columnLetter(position[0] + dc)}${position[1] + dr}`) === factor);
    if (!block && !reached(candidate, candidate, [f.location], {includeUnknown: false}).size) return f; // no formula uses it
    return finding("input_rescaled", f.location, block ? REVIEW : BLOCKING,
      {detail: factor, block, before: f.before, after: f.after, moved_from: f.moved_from});
  });
}

// Ports of attestory.core.audit._identifier and _new_text_numbers.
function isIdentifier(text) {
  const t = text.trim();
  return t.startsWith("0") && t.length > 1 && /[0-9]/.test(t[1]);
}

function newTextNumbers(layout, candidate, findings) {
  const numericText = (cell) => !isFormula(cell) && cell.value_type === "text" && looksNumeric(cell.value)
    && !isIdentifier(pyStr(cell.value));
  const typed = findings.filter((f) => f.kind === "value_changed"
    && (layout.cells[f.location] ?? NO_CELL).value_type === "empty"
    && numericText(candidate.cells[f.location])).map((f) => f.location);
  if (!typed.length) return findings;
  const numbers = new Map();
  const texts = new Map();
  for (const [location, cell] of Object.entries(candidate.cells)) {
    const [sheet, position] = positionOf(location);
    if (position === null) continue;
    const key = JSON.stringify([sheet, position[0]]);
    if (cell.value_type === "number") numbers.set(key, (numbers.get(key) || 0) + 1);
    else if (numericText(cell)) texts.set(key, (texts.get(key) || 0) + 1);
  }
  const flagged = new Set();
  for (const location of typed) {
    const [sheet, position] = positionOf(location);
    if (position === null) continue;
    const key = JSON.stringify([sheet, position[0]]);
    const n = numbers.get(key) || 0;
    if (n >= 3 && n >= 2 * (texts.get(key) || 0) && reached(candidate, candidate, [location], {includeUnknown: false}).size) flagged.add(location);
  }
  return findings.map((f) => (f.kind === "value_changed" && flagged.has(f.location)
    ? finding("number_stored_as_text", f.location, BLOCKING, {before: f.before, after: f.after, moved_from: f.moved_from})
    : f));
}

function neighbourFindings(layout, candidate, findings) {
  const grid = formulaGrid(candidate.cells);
  const original = formulaGrid(layout.cells);
  const empty = new Map();
  const added = [];
  for (const f of findings) {
    if (f.kind !== "formula_added" && f.kind !== "formula_changed") continue;
    const bang = f.location.lastIndexOf("!");
    const sheet = f.location.slice(0, bang);
    const ref = f.location.slice(bang + 1);
    const position = splitCellId(ref);
    const cell = candidate.cells[f.location];
    if (position === null || !cell.normalized_formula) continue;
    const mismatch = inconsistency(grid.get(sheet) || empty, sheet, position, cell);
    if (mismatch === null) continue;
    const old = layout.cells[f.location];
    if (old !== undefined && old.normalized_formula && inconsistency(original.get(sheet) || empty, sheet, position, old)) continue;
    const neighbours = mismatch[1];
    const distance = (pos) => Math.abs(pos[0] - position[0]) + Math.abs(pos[1] - position[1]);
    const nearest = neighbours.reduce((best, pos) => (distance(pos) < distance(best) ? pos : best));
    const origin = `${columnLetter(nearest[0])}${nearest[1]}`;
    let expected;
    try { expected = translateFormula(candidate.cells[`${sheet}!${origin}`].formula, origin, ref); } catch (error) {
      // As audit._formula_findings: no expected formula (translate() gives None).
      if (error instanceof TokenizerError || error instanceof TranslatorError) continue;
      throw error;
    }
    if (samePatternInputs(normalizeFormula(expected), cell.normalized_formula, sheet, candidate.cells)) continue;
    const [dropped, numbers] = replacedReferences(normalizeFormula(expected), cell.normalized_formula);
    const data = {before: f.before, after: f.after, moved_from: f.moved_from, expected, range: cellsText(neighbours)};
    if (dropped.length) data.references = asWritten(dropped, expected);
    if (numbers.length) data.constants = numbers;
    added.push(finding("inconsistent_with_neighbours", f.location, dropped.length ? BLOCKING : REVIEW, data));
  }
  return added;
}

function errors(layout, candidate) {
  const out = [];
  for (const [location, cell] of Object.entries(candidate.cells)) {
    if (cell.value_type !== "error") continue;
    const old = layout ? layout.cells[location] : undefined;
    // Already an error, even if a different one (as #VALUE! to #NAME?).
    const existing = old !== undefined && old.value_type === "error";
    const data = {after: state(cell)};
    if (old) data.before = state(old);
    out.push(finding(existing ? "existing_error" : "new_error", location, existing ? INFO : BLOCKING, data));
  }
  return out;
}

// Port of attestory.core.audit._missing_sheets.
// Port of attestory.core.subtotals.
const SUBTOTAL_SUMS = new Set(["9", "109"]);
const ROUNDING = new Set(["ROUND(", "ROUNDUP(", "ROUNDDOWN("]);
const COLUMN_SCAN = 64;

function summedArea(operand, ownSheet) {
  const split = splitOperand(operand);
  if (split === null) return null;
  const [sheet, reference] = split;
  const parsed = parseReference(reference);
  if (parsed === null) return null;
  const area = box(parsed.length === 2 ? parsed : [parsed[0], parsed[0]]);
  return area === null ? null : [(sheet ?? ownSheet).toUpperCase(), area];
}

function plainTokens(formula) {
  try { return tokenize(formula).filter((t) => t.type !== T.WSPACE); } catch (error) {
    if (error instanceof TokenizerError) return null;
    throw error;
  }
}

const functionName = (token) => {
  const name = token.value.toUpperCase();
  return name.startsWith("_XLFN.") ? name.slice(6) : name;
};

const addsUp = (formula) => { const text = formula.toUpperCase(); return text.includes("SUM(") || text.includes("SUBTOTAL("); };

// Index of the token that closes the function or parenthesis opened at start.
function closing(tokens, start) {
  let depth = 0;
  for (let index = start; index < tokens.length; index++) {
    const token = tokens[index];
    if (token.type === T.FUNC || token.type === T.PAREN) {
      depth += token.subtype === T.OPEN ? 1 : -1;
      if (depth === 0) return index;
    }
  }
  return null;
}

// Port of attestory.core.subtotals._unrounded: the call inside ROUND(call,
// digits) (or ROUNDUP, ROUNDDOWN), or null.
function unrounded(tokens) {
  if (!ROUNDING.has(functionName(tokens[0])) || closing(tokens, 0) !== tokens.length - 1) return null;
  const body = tokens.slice(1, -1);
  if (!body.length || body[0].type !== T.FUNC || body[0].subtype !== T.OPEN) return null;
  const end = closing(body, 0);
  if (end === null) return null;
  const rest = body.slice(end + 1);
  if (rest.length && rest[0].type === T.SEP && rest[0].subtype === T.ARG) {
    let digits = rest.slice(1);
    if (digits.length && digits[0].type === T.OP_PRE && digits[0].value === "-") digits = digits.slice(1);
    if (digits.length === 1 && digits[0].type === T.OPERAND && digits[0].subtype === T.NUMBER) return body.slice(0, end + 1);
  }
  return null;
}

function sumTokens(formula) {
  const tokens = plainTokens(formula);
  if (!tokens?.some((t) => t.type === T.PAREN)) return tokens;
  const result = [];
  for (const token of tokens) {
    const open = result.at(-2);
    const operand = result.at(-1);
    if (token.type === T.PAREN && token.subtype === T.CLOSE &&
        open?.type === T.PAREN && open.subtype === T.OPEN &&
        operand?.type === T.OPERAND && operand.subtype === T.RANGE) {
      result.pop();
      result[result.length - 1] = operand;
    } else result.push(token);
  }
  return result;
}

function ungroupSum(tokens) {
  while (tokens?.[0]?.type === T.PAREN && closing(tokens, 0) === tokens.length - 1) tokens = tokens.slice(1, -1);
  return tokens;
}

function singleCellTerm(tokens) {
  if (tokens?.length !== 1 || tokens[0].subtype !== T.RANGE) return false;
  const part = splitOperand(tokens[0].value);
  return !!(part && splitCellId(part[1].replaceAll("$", "")));
}

function singleSum(tokens) {
  if (!tokens?.length) return false;
  if (tokens[0].value === "+") tokens = tokens.slice(1);
  return tokens.length === 3 && functionName(tokens[0]) === "SUM(" &&
    tokens[2].subtype === T.CLOSE && singleCellTerm(tokens.slice(1, 2));
}

function subtotalOf(formula, ownSheet, tokens = addsUp(formula) ? sumTokens(formula) : null) {
  tokens = ungroupSum(tokens);
  if (tokens?.[0]?.value === "+" && singleSum(tokens)) tokens = tokens.slice(1);
  if (!tokens || !tokens.length || tokens[0].type !== T.FUNC || tokens[tokens.length - 1].type !== T.FUNC) return null;
  let rounded = false;
  const inner = unrounded(tokens);
  if (inner !== null) { tokens = inner; rounded = true; }
  const name = functionName(tokens[0]);
  const body = tokens.slice(1, -1);
  let kind;
  let operand;
  if (name === "SUM(" && body.length === 1) { kind = "sum"; operand = body[0]; }
  else if (name === "SUBTOTAL(" && body.length === 3 && body[0].type === T.OPERAND
    && SUBTOTAL_SUMS.has(body[0].value) && body[1].type === T.SEP) { kind = "subtotal"; operand = body[2]; }
  else return null;
  if (operand.type !== T.OPERAND || operand.subtype !== T.RANGE) return null;
  const area = summedArea(operand.value, ownSheet);
  return area === null ? null : [kind, area[0], area[1], rounded];
}

// Port of subtotals.additive_subtotal: cells and SUM(range) joined by "+"
// alone, an unbroken run along one column or row of the formula's own sheet.
function termBoxes(term, ownSheet) {
  const areas = [];
  const summed = term[0].type === T.FUNC && functionName(term[0]) === "SUM(" && closing(term, 0) === term.length - 1;
  const args = summed ? splitRuns(term.slice(1, -1), ARGUMENTS) : [[null, term]];
  if (!args) return null;
  for (const [, arg] of args) {
    if (arg.length !== 1 || arg[0].type !== T.OPERAND || arg[0].subtype !== T.RANGE) return null;
    const area = summedArea(arg[0].value, ownSheet);
    if (!area || area[0] !== ownSheet.toUpperCase()) return null;
    const box = area[1];
    if (!summed && (box[0] !== box[2] || box[1] !== box[3])) return null;
    areas.push(box);
  }
  return areas;
}

const ADDITIVE_TEXT = /^=[A-Za-z0-9$:()_. ]*[+,][A-Za-z0-9$:()+,_. ]*$/;

function additiveSubtotal(formula, ownSheet, point) {
  if (!ADDITIVE_TEXT.test(formula) || point === null) return null;
  let tokens = sumTokens(formula);
  if (!tokens || !tokens.length) return null;
  if (tokens[0].type === T.OP_PRE && tokens[0].value === "+") tokens = tokens.slice(1);
  const terms = splitRuns(tokens, (t) => t.type === T.OP_IN && t.value === "+");
  if (!terms) return null;
  const boxes = [];
  const sheet = ownSheet.toUpperCase();
  for (const [, term] of terms) {
    if (typedNumber(term) === 0) continue;
    const spans = termBoxes(term, ownSheet);
    if (!spans) return null;
    boxes.push(...spans);
  }
  for (const axis of [0, 1]) {
    const fixed = 1 - axis;
    if (!boxes.length || boxes.some(b => b[fixed] !== boxes[0][fixed] || b[fixed + 2] !== boxes[0][fixed])) continue;
    const spans = boxes.map(b => [b[axis], b[axis + 2]]).sort((a, b) => a[0] - b[0]);
    if (spans.some(([start], i) => i && spans[i - 1][1] + 1 !== start)) return null;
    const start = spans[0][0], end = spans.at(-1)[1];
    if (start === end || (point[fixed] === boxes[0][fixed] && start <= point[axis] && point[axis] <= end)) return null;
    const [x, y] = boxes[0];
    return ["sum", sheet, axis === 0 ? [start, y, end, y] : [x, start, x, end], false];
  }
  return null;
}

function summedRanges(formula, ownSheet, tokens = addsUp(formula) ? sumTokens(formula) : null) {
  if (!tokens || !tokens.length) return [];
  const found = [];
  const stack = [];
  tokens.forEach((token, index) => {
    if (token.type === T.FUNC && token.subtype === T.OPEN) {
      const name = functionName(token);
      stack.push([name === "SUM(" ? "sum" : name === "SUBTOTAL(" ? "subtotal?" : null, 0]);
      return;
    }
    if (token.type === T.PAREN && token.subtype === T.OPEN) { stack.push([null, 0]); return; }
    if ((token.type === T.FUNC || token.type === T.PAREN) && token.subtype === T.CLOSE) { stack.pop(); return; }
    if (!stack.length) return;
    const frame = stack[stack.length - 1];
    if (token.type === T.SEP && token.subtype === T.ARG) { frame[1] += 1; return; }
    if (frame[0] === "subtotal?" && frame[1] === 0) {
      const following = tokens[index + 1];
      const whole = following !== undefined && following.type === T.SEP;
      frame[0] = token.type === T.OPERAND && SUBTOTAL_SUMS.has(token.value) && whole ? "subtotal" : null;
      return;
    }
    if (!["sum", "subtotal"].includes(frame[0]) || token.type !== T.OPERAND || token.subtype !== T.RANGE) return;
    // Only a range that is a whole argument on its own.
    const previous = tokens[index - 1];
    const following = tokens[index + 1];
    const alone = (previous.type === T.FUNC || previous.type === T.SEP)
      && following !== undefined && [T.FUNC, T.SEP].includes(following.type);
    if (!alone) return;
    const area = summedArea(token.value, ownSheet);
    if (area !== null) found.push([frame[0], area[0], area[1], token.value]);
  });
  return found;
}

const holds = ([sheet, [c1, r1, c2, r2]], [pSheet, col, row]) =>
  sheet === pSheet && c1 <= col && col <= c2 && r1 <= row && row <= r2;

// Port of attestory.core.subtotals._split: the token runs between top-level
// separators that match, as [[separator or null, run]]; null if a run is empty.
function splitRuns(tokens, matches) {
  const runs = [];
  let current = [];
  let depth = 0;
  let before = null;
  for (const token of tokens) {
    if (token.type === T.FUNC || token.type === T.PAREN) {
      depth += token.subtype === T.OPEN ? 1 : -1;
    } else if (depth === 0 && matches(token)) {
      if (!current.length) return null;
      runs.push([before, current]);
      before = token;
      current = [];
      continue;
    }
    current.push(token);
  }
  if (!current.length) return null;
  runs.push([before, current]);
  return runs;
}

const ADDITIVE = (token) => token.type === T.OP_IN && (token.value === "+" || token.value === "-");
const SCALING = (token) => token.type === T.OP_IN && (token.value === "*" || token.value === "/");
const ARGUMENTS = (token) => token.type === T.SEP && token.subtype === T.ARG;

// Port of attestory.core.subtotals._number.
function typedNumber(tokens) {
  let sign = 1;
  while (tokens.length && tokens[0].type === T.OP_PRE) {
    if (tokens[0].value === "-") sign = -sign;
    tokens = tokens.slice(1);
  }
  while (tokens.length > 2 && tokens[0].type === T.PAREN && closing(tokens, 0) === tokens.length - 1) tokens = tokens.slice(1, -1);
  if (tokens.length === 1 && tokens[0].type === T.OPERAND && tokens[0].subtype === T.NUMBER) {
    const value = Number(tokens[0].value);
    return Number.isNaN(value) ? null : sign * value;
  }
  return null;
}

// Port of attestory.core.subtotals._times: how many times, net, the
// expression adds up the subtotal at point, when its structure proves it;
// null when it doesn't.
function subtotalTimes(tokens, ownSheet, point, subKind) {
  const mentions = (run) => run.some((token) => {
    if (token.type !== T.OPERAND || token.subtype !== T.RANGE) return false;
    const area = summedArea(token.value, ownSheet);
    return area !== null && holds(area, point);
  });
  const isCell = (area) => area !== null && area[0] === point[0]
    && area[1][0] === point[1] && area[1][2] === point[1] && area[1][1] === point[2] && area[1][3] === point[2];
  const times = (run) => {
    if (!mentions(run)) return 0;
    const terms = splitRuns(run, ADDITIVE);
    if (terms === null) return null;
    if (terms.length > 1) {
      let total = 0;
      for (const [before, term] of terms) {
        const count = times(term);
        if (count === null) return null;
        total += before !== null && before.value === "-" ? -count : count;
      }
      return total;
    }
    const factors = splitRuns(run, SCALING);
    if (factors === null) return null;
    if (factors.length > 1) {
      // Only scale a proven cancellation. A cell divisor could be zero.
      for (const [before, factor] of factors) {
        const divides = before !== null && before.value === "/";
        if (mentions(factor)) {
          if (divides || times(factor) !== 0) return null;
        } else {
          if (!divides && singleCellTerm(ungroupSum(factor))) continue;
          const value = typedNumber(factor);
          if (value === null || (divides && value === 0)) return null;
        }
      }
      return 0;
    }
    const first = run[0];
    if (first.type === T.OP_PRE) {
      const count = times(run.slice(1));
      return count === null ? null : first.value === "-" ? -count : count;
    }
    if (first.type === T.PAREN && closing(run, 0) === run.length - 1) return times(run.slice(1, -1));
    if (run.length === 1 && first.type === T.OPERAND && first.subtype === T.RANGE) {
      return isCell(summedArea(first.value, ownSheet)) ? 1 : null;
    }
    if (first.type !== T.FUNC || closing(run, 0) !== run.length - 1) return null;
    const name = functionName(first);
    const split = splitRuns(run.slice(1, -1), ARGUMENTS);
    if (split === null) return null;
    let args = split.map(([, argument]) => argument);
    if (name === "SUM(" || name === "SUBTOTAL(") {
      if (name === "SUBTOTAL(") {
        const number = args[0];
        if (number.length !== 1 || number[0].type !== T.OPERAND || !SUBTOTAL_SUMS.has(number[0].value)) return null;
        args = args.slice(1);
      }
      let total = 0;
      for (const argument of args) {
        if (argument.length === 1 && argument[0].type === T.OPERAND && argument[0].subtype === T.RANGE) {
          // A range adds the subtotal once; SUBTOTAL skips another SUBTOTAL.
          if (mentions(argument) && !(name === "SUBTOTAL(" && subKind === "subtotal")) total += 1;
        } else if (name === "SUBTOTAL(") {
          if (mentions(argument)) return null;
        } else {
          const count = times(argument);
          if (count === null) return null;
          total += count;
        }
      }
      return total;
    }
    if (ROUNDING.has(name)) {
      return args.length === 2 && !mentions(args[1]) && times(args[0]) === 0 ? 0 : null;
    }
    if (name === "IF(") {
      return (args.length === 2 || args.length === 3) && !mentions(args[0])
        && args.slice(1).every((branch) => times(branch) === 0) ? 0 : null;
    }
    if (name === "MAX(" || name === "MIN(") {
      // The result is one of the arguments: nothing when each nets nothing.
      return args.length && args.every((arg) => times(arg) === 0) ? 0 : null;
    }
    return null;
  };
  return times([...tokens]);
}

// Port of attestory.core.subtotals._cancelled: whether the formula takes the
// subtotal at point ([upper-case sheet, column, row]) back out exactly as
// often as it adds it up.
function cancelled(tokens, ownSheet, point, subKind = "sum") {
  return subtotalTimes(tokens, ownSheet, point, subKind) === 0;
}

// Port of attestory.core.subtotals._overlap_text.
function overlapText(text, [c1, r1, c2, r2]) {
  const prefix = text.includes("!") ? text.slice(0, text.lastIndexOf("!") + 1) : "";
  const start = `${columnLetter(c1)}${r1}`;
  const end = `${columnLetter(c2)}${r2}`;
  return prefix + (start === end ? start : `${start}:${end}`);
}

// Port of attestory.core.subtotals.double_count_data.
function doubleCountData(pairs, formulas) {
  const first = new Map();
  for (const [, subtotal, overlap, rounded] of pairs) if (!first.has(subtotal)) first.set(subtotal, [overlap, rounded]);
  const data = {subtotal_locations: [...first.keys()], references: [...first.values()].map(([overlap]) => overlap)};
  if ([...first.keys()].every(loc => singleSum(sumTokens(formulas[loc])))) data.detail = "single_input";
  if ([...first.values()].some(([, rounded]) => rounded)) data.detail = "rounded";
  return data;
}

// Port of _add_box and _block_weights. Track changes at rectangle corners
// instead of visiting every cell in the ranges.
function addBox(weights, [left, top, right, bottom], sign) {
  for (const [x, dx] of [[left, 1], [right + 1, -1]]) {
    for (const [y, dy] of [[top, 1], [bottom + 1, -1]]) {
      const key = x + "," + y;
      const value = (weights.get(key) ?? 0) + sign * dx * dy;
      if (value) weights.set(key, value);
      else weights.delete(key);
    }
  }
}

function blockWeights(tokens, ownSheet, additionOnly = false) {
  tokens = ungroupSum(tokens);
  let terms = splitRuns(tokens, ADDITIVE);
  if (!terms) return null;
  let divisor = 1;
  if (!additionOnly && terms.length === 1) {
    const factors = splitRuns(tokens, SCALING);
    if (factors && factors.length === 2) {
      let [[, left], [operator, right]] = factors;
      if (operator.value === "*" && typedNumber(left) === 0.5) [left, right] = [right, left];
      if (typedNumber(right) !== (operator.value === "/" ? 2 : 0.5)) return null;
      terms = [[null, left]];
      divisor = 2;
    }
  }
  const weights = new Map(), areas = [];
  for (const [operator, run] of terms) {
    const term = ungroupSum(run);
    if (!term.length) return null;
    const sign = operator?.value === "-" ? -1 : 1;
    if (additionOnly && sign < 0) return null;
    const boxes = termBoxes(term, ownSheet);
    if (!boxes) return null;
    for (const box of boxes) {
      areas.push(box);
      addBox(weights, box, sign);
    }
  }
  return !additionOnly && areas.length === 1 && divisor === 1 ? null : [weights, divisor, areas];
}

function sameAddition(left, right, sheet, cells) {
  const a = blockWeights(left, sheet, true);
  const b = blockWeights(right, sheet, true);
  if (!a || !b || !sameContents(a[0], b[0])) return false;
  let remaining = 512;
  for (const [x, y, endX, endY] of a[2]) {
    remaining -= (endX - x + 1) * (endY - y + 1);
    if (remaining < 0) return false;
    for (let col = x; col <= endX; col++) {
      tick();
      const prefix = sheet + "!" + columnLetter(col);
      for (let row = y; row <= endY; row++) {
        const cell = cells[prefix + row];
        if (cell && (cell.value_type !== "number" || cell.value == null)) return false;
      }
    }
  }
  return true;
}

// Port of _block_total. Fall back to the overlap check for partial coverage.
function blockTotal(proof, sheet, subtotals) {
  if (!proof) return null;
  const [weights, divisor, areas] = proof;
  if (weights.size > 8) return null;
  const matches = expected => weights.size === expected.size &&
    [...expected].every(([key, value]) => weights.get(key) === value);
  for (const area of areas) {
    for (const [x, y] of [area.slice(0, 2), area.slice(2)]) {
      const candidate = subtotals.get(sheet.toUpperCase() + "!" + x + "," + y);
      if (!candidate) continue;
      const [location, details] = candidate;
      const cell = [x, y, x, y], expected = new Map();
      addBox(expected, cell, 1);
      if (matches(expected)) return [];
      addBox(expected, details, 1);
      if (matches(expected) && divisor === 2) return [];
      if (divisor !== 1 || area[0] !== area[2] || area[1] !== area[3]) continue;
      if (!matches(expected)) {
        addBox(expected, cell, -1);
        addBox(expected, details, 1);
        if (!matches(expected)) continue;
      }
      const text = overlapText("", details);
      return [[null, location, text, false]];
    }
  }
  return null;
}

// Walk the overlaps in sheet order. A plain SUM must close each block.
function separateBlocks([x, y, right, bottom], sheet, pairs, tokens, cells) {
  if (x !== right && y !== bottom) return false;
  const vertical = x === right;
  const end = vertical ? bottom : right;
  let cursor = vertical ? y : x, gapBudget = 4096;
  const address = i => sheet + "!" + (vertical ? columnLetter(x) + i : columnLetter(i) + y);
  // Cells start..stop-1 along the line are all absent.
  const blank = (start, stop) => {
    if (start === stop) return true;
    gapBudget -= stop - start;
    if (!cells || gapBudget < 0) return false;
    for (let i = start; i < stop; i++) {
      tick();
      if (Object.hasOwn(cells, address(i))) return false;
    }
    return true;
  };
  for (const [, location] of pairs) {
    tick();
    const source = tokens.get(location);
    const subtotal = source && subtotalOf("", sheet, source);
    if (!subtotal || subtotal[0] !== "sum" || subtotal[1] !== sheet.toUpperCase() || subtotal[3]) return false;
    const [left, top, last, low] = subtotal[2];
    if (vertical ? left !== x || last !== x : top !== y || low !== y) return false;
    const [start, stop] = vertical ? [top, low] : [left, last];
    if (start < cursor || stop >= end || stop < start || !blank(cursor, start)) return false;
    if (location !== address(stop + 1)) return false;
    cursor = stop + 2;
  }
  // A total's range often runs on to the blank row above it.
  return blank(cursor, end + 1);
}

function doubleCounted(formulas, cells = null) {
  const simple = new Map();
  // Subtotals by sheet and column, then by the sheet and columns they add up.
  const byColumn = new Map();
  const columns = new Map();
  // Only formulas that add something up, each read once.
  const tokens = new Map(Object.entries(formulas).filter(([, f]) => addsUp(f)).map(([l, f]) => [l, sumTokens(f)]));
  for (const [location, formula] of Object.entries(formulas)) {
    tick();
    const at = location.lastIndexOf("!");
    const sheet = location.slice(0, at);
    const point = splitCellId(location.slice(at + 1));
    const formulaTokens = tokens.get(location);
    let found = tokens.has(location) && point && formulaTokens ? subtotalOf("", sheet, formulaTokens) : null;
    if (found === null) found = additiveSubtotal(formula, sheet, point);
    if (found === null) continue;
    const [kind, targetSheet, area, rounded] = found;
    if (kind === "sum" && !rounded && targetSheet === sheet.toUpperCase()) {
      simple.set(targetSheet + "!" + point.join(","), [location, area]);
    }
    const key = `${sheet.toUpperCase()}!${point[0]}`;
    if (!byColumn.has(key)) byColumn.set(key, new Map());
    const groups = byColumn.get(key);
    const group = `${targetSheet}!${area[0]}:${area[2]}`;
    if (!groups.has(group)) groups.set(group, {sheet: targetSheet, c1: area[0], c2: area[2], entries: []});
    groups.get(group).entries.push([point[1], location, kind, area, rounded]);
    if (!columns.has(sheet.toUpperCase())) columns.set(sheet.toUpperCase(), new Set());
    columns.get(sheet.toUpperCase()).add(point[0]);
  }
  const result = new Map();
  if (!byColumn.size) return result;
  for (const groups of byColumn.values()) {
    for (const group of groups.values()) {
      group.entries.sort((a, b) => a[0] - b[0]);
      group.rows = group.entries.map((entry) => entry[0]);
    }
  }
  const firstAtLeast = (rows, value) => {
    let lo = 0;
    let hi = rows.length;
    while (lo < hi) { const mid = (lo + hi) >> 1; if (rows[mid] < value) lo = mid + 1; else hi = mid; }
    return lo;
  };
  for (const [location, formulaTokens] of tokens) {
    tick();
    if (!formulaTokens) continue;
    const sheet = location.slice(0, location.lastIndexOf("!"));
    const proof = simple.size && formulaTokens.length > 3 ? blockWeights(formulaTokens, sheet) : null;
    const block = blockTotal(proof, sheet, simple);
    const half = proof && proof[1] === 2 && proof[2].length === 1 ? proof[2][0] : null;
    if (block && !block.length && !half) continue;
    const pairs = [];
    for (const [kind, rangeSheet, [c1, r1, c2, r2], text] of summedRanges("", sheet, formulaTokens)) {
      const cols = c2 - c1 < COLUMN_SCAN
        ? Array.from({length: c2 - c1 + 1}, (_, i) => c1 + i)
        : [...(columns.get(rangeSheet) ?? [])].filter((col) => c1 <= col && col <= c2).sort((a, b) => a - b);
      const found = [];
      for (const col of cols) {
        const groups = byColumn.get(`${rangeSheet}!${col}`);
        if (!groups) continue;
        for (const group of groups.values()) {
          // The subtotal adds up some of the range's columns...
          if (group.sheet !== rangeSheet || group.c2 < c1 || group.c1 > c2) continue;
          for (let i = firstAtLeast(group.rows, r1); i < group.entries.length && group.rows[i] <= r2; i++) {
            const [row, subtotal, subKind, subBox, rounded] = group.entries[i];
            if (subtotal === location || (kind === "subtotal" && subKind === "subtotal")) continue;
            // ...and some of its rows.
            if (subBox[3] < r1 || subBox[1] > r2) continue;
            if (cancelled(formulaTokens, sheet, [rangeSheet, col, row], subKind)) continue;
            const overlap = [Math.max(c1, subBox[0]), Math.max(r1, subBox[1]), Math.min(c2, subBox[2]), Math.min(r2, subBox[3])];
            found.push([row, col, subtotal, overlapText(text, overlap), rounded]);
          }
        }
      }
      // Row by row, as the cells are stored.
      found.sort((a, b) => a[0] - b[0] || a[1] - b[1]);
      for (const [, , subtotal, overlap, rounded] of found) pairs.push([text, subtotal, overlap, rounded]);
    }
    if (half) {
      if (pairs.length <= 1 && block && !block.length) continue;
      if (pairs.length > 1 && separateBlocks(half, sheet, pairs, tokens, cells)) continue;
    }
    if (pairs.length || block) result.set(location, pairs.length ? pairs : block);
  }
  return result;
}

// Port of attestory.core.audit._double_counts.
function doubleCountsOf(layout, candidate) {
  const formulas = {};
  for (const [location, cell] of Object.entries(candidate.cells)) if (cell.formula) formulas[location] = cell.formula;
  const current = doubleCounted(formulas, candidate.cells);
  const old = {};
  if (layout) {
    for (const [location, cell] of Object.entries(layout.cells)) {
      if (isFormula(cell) && cell.normalized_formula) old[location] = `=${cell.normalized_formula}`;
    }
  }
  const earlier = layout && current.size ? doubleCounted(old, layout.cells) : new Map();
  const out = [];
  for (const [location, pairs] of current) {
    const before = new Set((earlier.get(location) ?? []).map(([, subtotal]) => subtotal));
    const groups = [
      ["subtotal_counted_twice", BLOCKING, pairs.filter(([, subtotal]) => !before.has(subtotal))],
      ["existing_subtotal_counted_twice", INFO, pairs.filter(([, subtotal]) => before.has(subtotal))],
    ];
    for (const [kind, severity, items] of groups) {
      if (!items.length) continue;
      const data = doubleCountData(items, formulas);
      const level = severity === BLOCKING && data.detail === "single_input" ? REVIEW : severity;
      out.push(finding(kind, location, level,
        {after: state(candidate.cells[location]), range: items[0][0], ...data}));
    }
  }
  // Port of the cell_counted_twice part of audit._double_counts: sums the edit
  // made add some cells twice; ones the original already had are left to lint.
  const twiceNow = addedTwice(formulas, new Set(current.keys()));
  if (!twiceNow.size) return out;
  const twiceBefore = layout ? addedTwice(old, new Set(doubleCounted(old, layout.cells).keys())) : new Map();
  const sheets = new Map(candidate.sheets.map((name) => [name.toUpperCase(), name]));
  for (const [location, [subtotal, twice]] of twiceNow) {
    if (!twice.some(([sheet, box]) => holdsANumber(candidate, sheets.get(sheet), box))) continue;
    const before = new Set((twiceBefore.get(location)?.[1] ?? []).map(([, , text]) => text));
    if (twice.every(([, , text]) => before.has(text))) continue;
    out.push(finding("cell_counted_twice", location, BLOCKING, {
      after: state(candidate.cells[location]),
      subtotal_locations: subtotal ? [subtotal] : null, references: twice.map(([, , text]) => text),
    }));
  }
  return out;
}

function missingSheetsOf(layout, baseline, candidate) {
  const present = new Set(candidate.sheets.map((name) => name.toLowerCase()));
  const original = new Set(baseline ? baseline.sheets.map((name) => name.toLowerCase()) : []);
  const renamed = new Map([...(layout ? layout.renames : new Map())].map(([old, now]) => [old.toLowerCase(), now]));
  const out = [];
  for (const [location, cell] of Object.entries(candidate.cells)) {
    if (!cell.formula) continue;
    const missing = sheetReferences(cell.formula).filter((name) => !present.has(name.toLowerCase()));
    if (!missing.length) continue;
    const old = layout ? layout.cells[location] : undefined;
    // Normalized formulas have no "=" and use the edited sheet names.
    const oldFormula = old && old.normalized_formula ? `=${old.normalized_formula}` : null;
    const oldSheets = new Set(sheetReferences(oldFormula).map((name) => name.toLowerCase()));
    for (const name of missing) {
      const key = name.toLowerCase();
      const existing = oldSheets.has(key) && !original.has(key);
      out.push(finding(existing ? "existing_missing_sheet" : "missing_sheet", location, existing ? INFO : BLOCKING,
        {after: state(cell), sheet: name, renamed_to: renamed.get(key), deleted: original.has(key) && !renamed.has(key)}));
    }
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


// ---------------------------------------------------------------- change list

// Port of attestory.core.changelist (docs/CHANGE_LIST.md).
const CL_MARKER = /^\s*change-list\s+v(\d+)\s*$/i;
const CL_COLUMNS = {
  "id": "id", "batch": "batch", "request": "request", "covers": "covers", "check": "check",
  "check cell": "check_cell", "expected": "expected", "status": "status", "note": "note",
};
const CL_CHECKS = new Set(["equals", "is formula", "formula contains", "range covers"]);
const MAX_CHECK_CELLS = 10000;
const CL_MAX_ROWS = 5000;
const CL_MAX_COLUMNS = 50;
const CL_TOLERANCE = /^(.*?)\s*(?:±|\+\/-)\s*(.+)$/;
const CL_NUMBER = /^[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?$/;

export class ChangeListError extends Error {
  constructor(message) { super(message); this.name = "ChangeListError"; }
}

function clText(value, valueType = null) {
  if (value === null || value === undefined || valueType === "empty") return "";
  if (value === true) return "TRUE";
  if (value === false) return "FALSE";
  if (typeof value === "number") return pyStr(value);
  return String(value).trim();
}

function markedSheets(snapshot) {
  const found = [];
  for (const sheet of snapshot.sheets) {
    const cell = snapshot.cells[`${sheet}!A1`];
    if (!cell || cell.value_type !== "text") continue;
    const m = CL_MARKER.exec(String(cell.value));
    if (m) found.push([sheet, Number(m[1])]);
  }
  return found;
}

function readChangeList(snapshot) {
  const marked = markedSheets(snapshot);
  if (!marked.length) return null;
  if (marked.length > 1) {
    throw new ChangeListError(`Several sheets are marked as change lists (${marked.map(([s]) => s).join(", ")}); keep only one.`);
  }
  const [sheet, version] = marked[0];
  if (version !== 1) {
    throw new ChangeListError(`The change list on the ${sheet} sheet is version ${version}; this version of Attestory reads version 1.`);
  }
  const cell = (column, row) => snapshot.cells[`${sheet}!${columnLetter(column)}${row}`] ?? NO_CELL;
  const headers = new Map();
  for (let column = 1; column <= CL_MAX_COLUMNS; column++) {
    const c = cell(column, 2);
    const name = clText(c.value, c.value_type).toLowerCase();
    if (Object.hasOwn(CL_COLUMNS, name) && !headers.has(CL_COLUMNS[name])) headers.set(CL_COLUMNS[name], column);
  }
  const missing = ["id", "request"].filter((name) => !headers.has(name));
  if (missing.length) {
    throw new ChangeListError(`The change list on the ${sheet} sheet has no ${missing.map(upperFirst).join(" or ")} column in row 2.`);
  }
  const rows = [];
  for (let row = 3; row < CL_MAX_ROWS + 3; row++) {
    const values = new Map([...headers].map(([name, column]) => [name, cell(column, row)]));
    if ([...values.values()].every((c) => c.value_type === "empty")) break;
    rows.push(values);
  }
  return {sheet, requests: clRequests(rows)};
}

function clRequests(rows) {
  const requests = new Map();
  for (const values of rows) {
    const text = (name) => { const c = values.get(name) ?? NO_CELL; return clText(c.value, c.value_type); };
    const key = JSON.stringify([text("id"), text("batch")]);
    let request = requests.get(key);
    if (!request) {
      request = {id: text("id"), batch: text("batch"), request: text("request"), covers: splitCovers(text("covers")),
        checks: [], status: text("status"), note: text("note")};
      requests.set(key, request);
    }
    const check = text("check").toLowerCase();
    if (check) {
      const expected = values.get("expected") ?? NO_CELL;
      request.checks.push({check, cell: text("check_cell"), expected: expected.value, expected_type: expected.value_type});
    }
  }
  return [...requests.values()];
}

const splitCovers = (text) => text.split(",").map((part) => part.trim()).filter(Boolean);

const clValueType = (value) => value === null || value === undefined ? "empty"
  : typeof value === "boolean" ? "bool" : typeof value === "number" ? "number" : "text";

export function changeListFromMapping(data) {
  if (data === null || typeof data !== "object" || Array.isArray(data)) {
    throw new ChangeListError("The change list must be a mapping with a requests list.");
  }
  const version = data.version ?? 1;
  if (version !== 1) throw new ChangeListError(`The change list is version ${pyStr(version)}; this version of Attestory reads version 1.`);
  if (!Array.isArray(data.requests)) throw new ChangeListError("The change list has no requests list.");
  const requests = data.requests.map((item, i) => {
    const index = i + 1;
    if (item === null || typeof item !== "object" || Array.isArray(item) || !("request" in item)) {
      throw new ChangeListError(`Request ${index} needs at least a request text.`);
    }
    let covers = item.covers || [];
    if (typeof covers === "string") covers = splitCovers(covers);
    const checks = (item.checks || []).map((entry) => {
      if (entry === null || typeof entry !== "object" || Array.isArray(entry)) {
        throw new ChangeListError(`Request ${index} has a check that isn't a mapping.`);
      }
      const expected = entry.expected ?? null;
      return {check: clText(entry.check).toLowerCase(), cell: clText(entry.check_cell), expected, expected_type: clValueType(expected)};
    });
    return {id: clText(item.id ?? index), batch: clText(item.batch), request: clText(item.request),
      covers: covers.map((part) => clText(part)), checks, status: clText(item.status), note: clText(item.note)};
  });
  return {sheet: null, requests};
}

const signature = (r) => JSON.stringify([r.id, r.batch, r.request, r.covers,
  r.checks.map((c) => [c.check, c.cell, clText(c.expected, c.expected_type)])]);

function clBox(parsed) {
  if (parsed === null) return null;
  const kind = parsed[0][0];
  if (kind === "col") {
    const cols = parsed.map(([, m]) => columnIndex(m[2]));
    return [Math.min(...cols), 1, Math.max(...cols), MAX_ROW];
  }
  if (kind === "row") {
    const rows = parsed.map(([, m]) => Number(m[2]));
    return [1, Math.min(...rows), MAX_COLUMN, Math.max(...rows)];
  }
  const cols = parsed.map(([, m]) => columnIndex(m[2]));
  const rows = parsed.map(([, m]) => Number(m[4]));
  if (Math.min(...rows) < 1) return null;
  return [Math.min(...cols), Math.min(...rows), Math.max(...cols), Math.max(...rows)];
}

function parseArea(reference, defaultSheet = null) {
  const split = splitOperand(reference.trim());
  if (split === null) return null;
  const sheet = split[0] ?? (defaultSheet ? defaultSheet.toUpperCase() : null);
  let box;
  try { box = clBox(parseReference(split[1].trim().toUpperCase())); } catch (error) {
    if (error instanceof RangeError) return null;
    throw error;
  }
  if (sheet === null || box === null) return null;
  return {sheet, box};
}

const areaContains = (a, b) => a.sheet === b.sheet && a.box[0] <= b.box[0] && a.box[1] <= b.box[1]
  && b.box[2] <= a.box[2] && b.box[3] <= a.box[3];
const areaSize = (a) => (a.box[2] - a.box[0] + 1) * (a.box[3] - a.box[1] + 1);

function locationArea(location) {
  if (location.endsWith(DELETED_SUFFIX)) location = location.slice(0, -DELETED_SUFFIX.length);
  const at = location.lastIndexOf("!");
  const sheet = at < 0 ? "" : location.slice(0, at);
  const ref = at < 0 ? location : location.slice(at + 1);
  const position = CELL_ID.test(ref) ? splitCellId(ref) : null;
  if (!sheet || position === null) return null;
  return {sheet: sheet.toUpperCase(), box: [position[0], position[1], position[0], position[1]]};
}

const sheetNames = (snapshot) => new Map(snapshot.sheets.map((name) => [name.toUpperCase(), name]));

function areaLocations(area, snapshot) {
  const sheet = sheetNames(snapshot).get(area.sheet) ?? area.sheet;
  const [c1, r1, c2, r2] = area.box;
  const out = [];
  for (let row = r1; row <= r2; row++) for (let col = c1; col <= c2; col++) out.push(`${sheet}!${columnLetter(col)}${row}`);
  return out;
}

function expectedNumber(check) {
  if (check.expected_type === "number" && typeof check.expected === "number") {
    return [check.expected, 1e-9 * Math.max(1, Math.abs(check.expected))];
  }
  if (check.expected_type !== "text") return null;
  const text = String(check.expected).trim();
  const m = CL_TOLERANCE.exec(text);
  let base = m ? m[1] : text;
  let tolerance = m ? m[2] : null;
  base = base.trim().replaceAll(",", "");
  tolerance = tolerance === null ? null : tolerance.trim().replaceAll(",", "");
  if (!CL_NUMBER.test(base) || (tolerance !== null && !CL_NUMBER.test(tolerance))) return null;
  const number = Number(base);
  return [number, tolerance !== null ? Math.abs(Number(tolerance)) : 1e-9 * Math.max(1, Math.abs(number))];
}

function formulaAreas(cell, sheet) {
  const [tokens] = formulaTokens(cell.normalized_formula || cell.formula.replace(/^=+/, ""));
  if (tokens === null) return [];
  const areas = [];
  for (const t of tokens) {
    if (t.type === T.OPERAND && t.subtype === T.RANGE) {
      const area = parseArea(t.value, sheet);
      if (area !== null) areas.push(area);
    }
  }
  return areas;
}

// Port of attestory.core.changelist._shifted.
function shifted(text, origin, dest) {
  if (origin === dest) return text;
  try { return translateFormula(`=${text}`, origin, dest).slice(1); } catch (error) {
    if (error instanceof TranslatorError || error instanceof TokenizerError || error instanceof RangeError) return text;
    throw error;
  }
}

function runCheck(check, snapshot) {
  const expected = clText(check.expected, check.expected_type);
  const outcome = {check: check.check, cell: check.cell, expected};
  const unknown = (detail) => ({...outcome, result: "unknown", detail});
  if (!CL_CHECKS.has(check.check)) return unknown(`"${check.check}" isn't a check Attestory knows.`);
  const area = check.cell ? parseArea(check.cell) : null;
  if (area === null) return unknown(`"${check.cell}" isn't a cell or range with its sheet name.`);
  const names = sheetNames(snapshot);
  if (!names.has(area.sheet)) return unknown(`There is no sheet called "${splitSheet(check.cell)[0]}".`);
  if (areaSize(area) > MAX_CHECK_CELLS) return unknown(`${check.cell} has more than ${numberComma(MAX_CHECK_CELLS)} cells to check.`);
  const sheetName = names.get(area.sheet);
  const failures = [];
  const shown = (cell) => show(cell.value, cell.value_type);
  const all = areaLocations(area, snapshot);
  const origin = all[0].slice(all[0].lastIndexOf("!") + 1);
  for (const location of all) {
    const cell = snapshot.cells[location] ?? NO_CELL;
    const ref = location.slice(location.lastIndexOf("!") + 1);
    // References in the expected text are relative to the first cell.
    const wanted = expected ? shifted(expected, origin, ref) : expected;
    if (check.check === "is formula") {
      if (!isFormula(cell)) failures.push(`${ref} holds ${shown(cell)}, not a formula`);
    } else if (check.check === "formula contains") {
      if (!expected) return unknown("The check has no expected text.");
      if (!isFormula(cell)) failures.push(`${ref} holds ${shown(cell)}, not a formula`);
      else if (!cell.formula.toUpperCase().replaceAll("$", "").includes(wanted.toUpperCase().replaceAll("$", ""))) {
        failures.push(`${ref} is ${cell.formula}, without ${wanted}`);
      }
    } else if (check.check === "range covers") {
      const target = expected ? parseArea(wanted, sheetName) : null;
      if (target === null) return unknown(`"${expected}" isn't a cell or range.`);
      if (!isFormula(cell)) failures.push(`${ref} holds ${shown(cell)}, not a formula`);
      else if (!formulaAreas(cell, sheetName).some((a) => areaContains(a, target))) {
        failures.push(`${ref} is ${cell.formula}, with no range covering ${wanted}`);
      }
    } else {
      const number = expectedNumber(check);
      if (number !== null) {
        const [value, tolerance] = number;
        if (cell.value_type !== "number" || typeof cell.value !== "number" || Math.abs(cell.value - value) > tolerance) {
          failures.push(`${ref} is ${shown(cell)}, not ${expected}`);
        }
      } else if (clText(cell.value, cell.value_type) !== expected) {
        failures.push(`${ref} is ${shown(cell)}, not ${expected || "empty"}`);
      }
    }
  }
  if (failures.length) {
    const more = failures.length > 3 ? `; and ${failures.length - 3} more` : "";
    return {...outcome, result: "failed", detail: `${failures.slice(0, 3).join("; ")}${more}.`};
  }
  return {...outcome, result: "passed", detail: ""};
}

function evaluateRequests(changeList, previous, candidate, directEdits) {
  const earlier = new Set(previous ? previous.requests.map(signature) : []);
  const edited = directEdits.map((location) => [location, locationArea(location)]);
  const covered = new Set();
  const results = [];
  for (const request of changeList.requests) {
    const current = !earlier.has(signature(request));
    let areas = request.covers.map((text) => parseArea(text)).filter((a) => a !== null);
    if (!request.covers.length) areas = request.checks.map((c) => parseArea(c.cell)).filter((a) => a !== null);
    const touched = edited.filter(([, area]) => area !== null && areas.some((a) => areaContains(a, area))).map(([l]) => l);
    const checks = request.checks.map((check) => runCheck(check, candidate));
    const entry = {id: request.id, batch: request.batch, request: request.request, covers: request.covers,
      status: request.status, note: request.note, current, edited: touched, checks};
    if (current) {
      for (const l of touched) covered.add(l);
      const known = checks.filter((c) => c.result !== "unknown");
      if (known.length && known.every((c) => c.result === "passed")) entry.result = "done";
      else if (known.length && touched.length) entry.result = "done_wrong";
      else if (!touched.length) entry.result = "not_done";
      else entry.result = "unverified";
    } else {
      entry.result = "earlier";
    }
    results.push(entry);
  }
  const unrequested = results.some((e) => e.current) ? directEdits.filter((l) => !covered.has(l)) : [];
  return {requests: results, unrequested};
}

function requestSummary(requests, unrequested) {
  const current = requests.filter((r) => r.current);
  if (!current.length) return "No new requests in the change list.";
  const done = current.filter((r) => r.result === "done").length;
  const parts = [`${done} of ${current.length} request${current.length !== 1 ? "s" : ""} done`];
  for (const [result, words] of [["done_wrong", "done wrong"], ["not_done", "not done"], ["unverified", "unverified"]]) {
    const n = current.filter((r) => r.result === result).length;
    if (n) parts.push(`${n} ${words}`);
  }
  let text = parts.join(", ");
  if (unrequested.length) text += `; ${unrequested.length} ${unrequested.length === 1 ? "edit" : "edits"} nobody asked for`;
  return `${text}.`;
}

// Port of attestory.core.audit._mark_requested.
function markRequested(comparison, changeList) {
  if (!changeList || changeList.status !== "found") return;
  const requested = new Map();
  for (const entry of changeList.requests || []) {
    if (entry.result === "done") for (const location of entry.edited) requested.set(location, entry.id);
  }
  const candidates = new Map();
  comparison.forEach((f, i) => {
    if (f.kind === "formula_changed" && f.severity === REVIEW) {
      const key = f.group || `#${i}`;
      if (!candidates.has(key)) candidates.set(key, []);
      candidates.get(key).push(f);
    }
  });
  for (const members of candidates.values()) {
    if (!members.every((f) => requested.has(f.location))) continue;
    for (const f of members) {
      const request = requested.get(f.location);
      f.severity = INFO;
      f.request = request;
      f.explanation += ` Request ${request} in the change list asked for this change, and its check passes.`;
    }
  }
}

const REQUEST_KINDS = new Set(["request_done_wrong", "request_not_done", "edit_not_requested",
  "change_list_removed", "change_list_unreadable"]);

// Port of attestory.core.audit._RequestState.
function requestState(baseline, candidate, provided) {
  const sheets = new Set();
  for (const snapshot of [baseline, candidate]) {
    if (snapshot) for (const [sheet] of markedSheets(snapshot)) sheets.add(sheet.toUpperCase());
  }
  let previous = null;
  if (baseline) {
    try { previous = readChangeList(baseline); } catch (error) {
      if (!(error instanceof ChangeListError)) throw error;
    }
  }
  if (provided !== null && provided !== undefined) {
    return {current: changeListFromMapping(provided), previous: null, source: "provided", error: null, sheets};
  }
  let current = null;
  let error = null;
  try { current = readChangeList(candidate); } catch (e) {
    if (!(e instanceof ChangeListError)) throw e;
    error = e.message;
  }
  return {current, previous, source: "workbook", error, sheets};
}

function onList(state, location) {
  const at = location.lastIndexOf("!");
  return at >= 0 && state.sheets.has(location.slice(0, at).toUpperCase());
}

function requestResults(state, candidate, direct) {
  if (state.error !== null) {
    const f = finding("change_list_unreadable", "change list", REVIEW, {reason: state.error});
    return [[], [f], {source: state.source, status: "unreadable", reason: state.error}];
  }
  if (state.current === null) {
    if (state.previous === null) return [[], [], null];
    const f = finding("change_list_removed", state.previous.sheet || "change list", REVIEW, {count: state.previous.requests.length});
    return [[], [f], {source: state.source, status: "removed", sheet: state.previous.sheet, reason: f.explanation}];
  }
  if (direct === null) {
    return [[], [], {source: state.source, status: "found", sheet: state.current.sheet,
      reason: "No original was provided, so the requests weren't checked.", requests: [], unrequested: [], summary: ""}];
  }
  const {requests: entries, unrequested} = evaluateRequests(state.current, state.previous, candidate, direct);
  const findings = [];
  for (const entry of entries) {
    if (entry.result === "done_wrong") {
      const failed = entry.checks.find((c) => c.result === "failed");
      findings.push(finding("request_done_wrong", failed.cell, BLOCKING,
        {request: entry.id, request_text: entry.request, reason: failed.detail}));
    } else if (entry.result === "not_done") {
      findings.push(finding("request_not_done", entry.covers.join(", ") || "change list", REVIEW,
        {request: entry.id, request_text: entry.request, note: entry.note}));
    }
  }
  if (unrequested.length) {
    findings.push(finding("edit_not_requested", unrequested[0], REVIEW, {count: unrequested.length, locations: unrequested}));
  }
  const checks = [];
  const current = entries.filter((e) => e.current);
  if (current.length) {
    const wrong = current.filter((e) => e.result === "done_wrong").length;
    checks.push({id: "requests", label: "Requested changes done as asked", status: wrong ? "failed" : "passed",
      required: true, detail: wrong ? `${count(wrong, "request was", "requests were")} done wrong.` : ""});
  }
  return [checks, findings, {source: state.source, status: "found", sheet: state.current.sheet, reason: "",
    requests: entries, unrequested, summary: requestSummary(entries, unrequested)}];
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
  const reviews = findings.filter((f) => f.severity === REVIEW);
  const items = new Set(reviews.map((f, i) => f.group || `#${i}`)).size;
  if (reviews.some((f) => REQUEST_KINDS.has(f.kind))) {
    return `No finding reached the failure threshold; ${count(items, "item needs", "items need")} a look before you share this workbook; warnings or advisories may still appear.`;
  }
  if (items) {
    const cells = reviews.length !== items ? ` in ${reviews.length} cells` : "";
    if (items === 1) return `No finding reached the failure threshold; 1 formula change${cells} needs a look before you share this workbook; warnings or advisories may still appear.`;
    return `No finding reached the failure threshold; ${items} formula changes${cells} need a look before you share this workbook; warnings or advisories may still appear.`;
  }
  return "No finding reached the failure threshold; warnings or advisories may still appear.";
}

/** Port of attestory.core.audit: returns the same dict as AuditReport.to_dict(). */
// ``save``, when given, is the hook analyzeSave passes (lint, early), and
// it receives save.origin (see auditSnapshots). It never changes the report.
export function audit(baseline, candidate, rules = null, options = {}, save = null) {
  try { return auditSnapshots(baseline, candidate, rules, options, save); } finally { forgetTokens(); }
}

// Run both passes under one bounded token cache. Only reuse lint findings
// when the comparison sees exactly the saved (not recalculated) snapshot.
// The desktop worker can reuse formula syntax between saves of one workbook.
// Only pure, text-keyed operations are retained. Every rule, comparison and
// dependency check still runs against the current workbook.
let activeSyntax = null;
export function createSaveAnalyzer() {
  const syntax = {
    relative: new TextCache(400_000),
    tokens: new TextCache(200_000),
    parsed: new Parsed(150_000),
  };
  return (...args) => {
    const previous = activeSyntax;
    activeSyntax = syntax;
    try { return analyzeSave(...args); }
    finally { activeSyntax = previous; }
  };
}

export function analyzeSave(before, after, options, limit, timings, early) {
  const started = performance.now();
  let linted;
  const check = () => {
    const t = performance.now();
    linted = lintSnapshot(after, null, null, limit, "error", timings.rules);
    timings.lintMs = performance.now() - t;
    return linted;
  };
  try {
    const save = {early, lint: candidate => candidate === after ? check() : null};
    const compared = before ? auditSnapshots(before, after, null, options, save) : null;
    timings.compareMs = performance.now() - started - (timings.lintMs || 0);
    return {compared, linted: linted ?? check(), alignment: save.alignment};
  } finally {
    forgetTokens();
  }
}

function auditSnapshots(baseline, candidate, rules = null, {artifact = null, changeList = null} = {}, save = null) {
  const findings = [];
  const checks = [];
  const state = requestState(baseline, candidate, changeList);
  // Files saved by scripts carry no formula results; fill in the ones that
  // can be calculated, in both workbooks so they compare like for like.
  if (baseline) [baseline] = calculateMissing(baseline);
  let calculated;
  [candidate, calculated] = calculateMissing(candidate);
  let layout = null;
  let sortedBlocks = [];
  let groups = [];
  let direct = [];
  let knockOn = [];
  let reachable = null;
  let requestOutcome;
  if (!baseline) {
    checks.push({id: "baseline", label: "Original available for comparison", status: "incomplete", required: true,
      detail: "No original workbook was provided."});
    checks.push({id: "formulas_kept", label: "No formulas replaced or deleted", status: "incomplete", required: true,
      detail: "Needs the original workbook."});
    findings.push(finding("no_baseline", "workbook", BLOCKING));
    requestOutcome = requestResults(state, candidate, null);
  } else {
    checks.push({id: "baseline", label: "Original available for comparison", status: "passed", required: true, detail: ""});
    layout = layoutOf(baseline, candidate);
    // Reuse the comparison's alignment for open-workbook lint identities.
    // This transient map never becomes part of a receipt or saved snapshot.
    if (save && (layout.alignments.size || layout.renames.size)) {
      const {alignments, renames} = layout;
      save.alignment = (location) => {
        const [name, pos] = positionOf(location);
        if (!pos) return location;
        const sheet = renames.get(name) ?? name;
        const alignment = alignments.get(sheet.toUpperCase());
        const mapped = alignment ? mapCell(alignment, ...pos) : pos;
        return mapped ? sheet + "!" + columnLetter(mapped[0]) + mapped[1] : null;
      };
    }
    // Where an edited cell was in the original, for desktop alerts that must
    // not repeat when a line is inserted above a problem: [the original cell,
    // or the one an inserted column and line sit before, columns before,
    // lines above]. Transient like save.alignment.
    if (save) {
      const {alignments, renames} = layout;
      const back = new Map([...renames].map(([was, now]) => [now, was]));
      save.origin = (location) => {
        const [name, pos] = positionOf(location);
        if (!pos) return null;
        const alignment = alignments.get(name.toUpperCase());
        const [col, left] = alignment ? alignment.cols.originOf(pos[0]) : [pos[0], 0];
        const [row, above] = alignment ? alignment.rows.originOf(pos[1]) : [pos[1], 0];
        return [(back.get(name) ?? name) + "!" + columnLetter(col) + row, left, above];
      };
    }
    // Rows a sort reordered: one finding for the block, not each moved cell.
    sortedBlocks = reorderedRows(layout.cells, candidate.cells);
    const comparison = compare(layout, candidate).filter((f) => !onList(state, f.location) && !inBlocks(f.location, sortedBlocks));
    for (const [sheet, first, last] of sortedBlocks) comparison.push(finding("rows_reordered", `${sheet}!${first}:${last}`, INFO));
    const broken = comparison.filter((f) => (f.kind === "formula_replaced" || f.kind === "formula_removed") && f.severity === BLOCKING);
    const critical = broken[0] ?? comparison.find(f => f.kind === "range_narrowed" && f.severity === BLOCKING);
    if (critical) save?.early?.(critical.kind);
    checks.push({id: "formulas_kept", label: "No formulas replaced or deleted", status: broken.length ? "failed" : "passed",
      required: true, detail: broken.length ? `${count(broken.length, "formula was", "formulas were")} replaced or deleted.` : ""});
    const retyped = comparison.filter((f) => f.kind === "number_stored_as_text");
    checks.push({id: "numbers_kept", label: "No numbers turned into text", status: retyped.length ? "failed" : "passed",
      required: true, detail: retyped.length ? `${count(retyped.length, "number was", "numbers were")} replaced by text.` : ""});
    const rescaled = comparison.filter((f) => f.kind === "input_rescaled" && f.severity === BLOCKING);
    checks.push({id: "units_kept", label: "Typed numbers keep their units", status: rescaled.length ? "failed" : "passed",
      required: true, detail: rescaled.length ? `${count(rescaled.length, "typed number was", "typed numbers were")} scaled by 1,000 or 100.` : ""});
    const altered = comparison.filter(alters);
    checks.push({id: "formula_inputs_kept", label: "Formulas still use the cells they did", status: altered.length ? "failed" : "passed",
      required: true, detail: altered.length
        ? `${count(altered.length, "change makes", "changes make")} formulas calculate from different cells or typed values.` : ""});
    const missed = comparison.filter((f) => f.kind === "total_misses_inserted");
    checks.push({id: "totals_include_new_lines", label: "Totals include the lines inserted into them",
      status: missed.length ? "failed" : "passed", required: true, detail: missed.length
        ? `${count(missed.length, "total leaves", "totals leave")} out lines inserted between its range and itself.` : ""});
    const masked = comparison.filter((f) => f.kind === "error_hidden" || f.kind === "lookup_made_approximate");
    checks.push({id: "errors_and_lookups_kept", label: "Errors aren't hidden and lookups stay exact",
      status: masked.length ? "failed" : "passed", required: true, detail: masked.length
        ? `${count(masked.length, "formula hides", "formulas hide")} errors or match lookups approximately.` : ""});
    pushAll(findings, comparison);
    const allEdits = edits(layout, candidate);
    // An uncalculated formula the edit can't reach gives the result it gave
    // before, so it can't hold a new error.
    if (Object.values(candidate.cells).some(uncalculated)) {
      reachable = reached(baseline, candidate, [...allEdits[0], ...allEdits[1]]);
    }
    [direct, knockOn] = allEdits.map((list) => list.filter((l) => !onList(state, l) && !inBlocks(l, sortedBlocks)));
    requestOutcome = requestResults(state, candidate, direct);
    markRequested(comparison, requestOutcome[2]);
    groups = groupsOf(comparison);
  }
  const errorFindings = errors(layout, candidate);
  pushAll(findings, errorFindings);
  const newErrors = errorFindings.filter((f) => f.kind === "new_error");
  const missing = [];
  const untouched = [];
  for (const [key, cell] of Object.entries(candidate.cells)) {
    if (!uncalculated(cell)) continue;
    if (reachable === null || reachable.has(key)) missing.push(key);
    else untouched.push(key);
  }
  let status = "passed";
  let detail = "";
  if (newErrors.length) { status = "failed"; detail = `${count(newErrors.length, "new error", "new errors")}.`; }
  else if (missing.length) { status = "incomplete"; detail = `${count(missing.length, "formula has", "formulas have")} no result.`; }
  checks.push({id: "no_new_errors", label: "No new Excel errors", status, required: true, detail});
  const dangling = missingSheetsOf(layout, baseline, candidate);
  pushAll(findings, dangling);
  const brokenReferences = new Set(dangling.filter((f) => f.kind === "missing_sheet").map((f) => f.location)).size;
  checks.push({id: "sheets_exist", label: "Formulas refer to sheets that exist", status: brokenReferences ? "failed" : "passed",
    required: true, detail: brokenReferences
      ? `${count(brokenReferences, "formula refers", "formulas refer")} to a sheet that doesn't exist.` : ""});
  const doubled = doubleCountsOf(layout, candidate);
  pushAll(findings, doubled);
  const countedTwice = doubled.filter((f) => f.kind === "subtotal_counted_twice" && f.severity === BLOCKING).length;
  const cellsTwice = doubled.filter((f) => f.kind === "cell_counted_twice").length;
  const twiceParts = [];
  if (countedTwice) twiceParts.push(`${count(countedTwice, "total adds", "totals add")} up a subtotal and the cells it already adds up.`);
  if (cellsTwice) twiceParts.push(`${count(cellsTwice, "sum adds", "sums add")} some cells twice.`);
  checks.push({id: "totals_count_once", label: "Totals don't count subtotals twice", status: twiceParts.length ? "failed" : "passed",
    required: true, detail: twiceParts.join(" ")});
  if (brokenReferences || newErrors.some(f => candidate.cells[f.location]?.value === "#REF!")) {
    save?.early?.("reference_error");
  }
  const mistakes = lintFindings(layout, candidate, findings, save?.lint(candidate));
  pushAll(findings, mistakes);
  const newMistakes = mistakes.filter((f) => f.severity === BLOCKING).length;
  checks.push({id: "no_new_formula_mistakes",
    label: "No new formula mistakes (ranges that don't line up, lookups on unsorted data)",
    status: newMistakes ? "failed" : "passed", required: true,
    detail: newMistakes ? `${count(newMistakes, "formula has", "formulas have")} a mistake the original didn't.` : ""});
  const stale = staleResults(candidate);
  checks.push({id: "results_current", label: "Check for stale results in supported simple formulas", status: stale.length ? "failed" : "passed",
    required: true, detail: stale.length ? `${count(stale.length, "formula has", "formulas have")} an out-of-date saved result.` : ""});
  for (const item of stale) {
    findings.push(finding("result_out_of_date", item.location, BLOCKING,
      {after: {formula: item.formula, value: item.saved, value_type: "number"}, calculated: item.calculated}));
  }
  if (missing.length) findings.push(finding("not_calculated", missing[0], BLOCKING, {count: missing.length, locations: missing}));
  if (untouched.length) findings.push(finding("not_calculated_untouched", untouched[0], INFO, {count: untouched.length, locations: untouched}));

  const [ruleChecks, ruleFindings] = evaluateRules(rules || {}, candidate, artifact);
  pushAll(checks, ruleChecks);
  pushAll(findings, ruleFindings);
  const [requestChecks, requestFindings, changeListReport] = requestOutcome;
  pushAll(checks, requestChecks);
  pushAll(findings, requestFindings);

  const required = checks.filter((c) => c.required);
  const outcome = required.some((c) => c.status === "failed") ? "FAIL"
    : required.some((c) => c.status === "incomplete") ? "INCOMPLETE" : "PASS";
  const notInspected = [...candidate.uninspected];
  if (Object.values(candidate.cells).some(cell => cell.formula)) {
    notInspected.push("full workbook recalculation. Attestory can recompute only supported simple formulas.");
  }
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
    groups,
    direct_edits: direct,
    knock_on_changes: knockOn,
    edit_summary: baseline
      ? editSummary(direct.length, knockOn.length, sortedBlocks.reduce((n, [, first, last]) => n + last - first + 1, 0)) : "",
    change_list: changeListReport,
    calculated_results: calculated,
  };
}

/** Read and audit two workbooks; original may be null. */
export async function auditFiles(original, edited, rules = null, options = {}) {
  const baseline = original && original.byteLength ? await readWorkbook(original) : null;
  return audit(baseline, await readWorkbook(edited), rules, options);
}

// ---------------------------------------------------------------- lint
// Port of attestory.core.lint: rules that check one workbook on its own.

// Port of attestory.core.lint.RULES: each rule's metadata (default, maturity,
// severities its findings can have, whether its check decides the outcome).
// tests/test_rule_metadata.py checks it matches the Python list exactly.
export const LINT_RULES = [
  {code: "ERR001", label: "Ranges in conditional sums and lookups line up", category: "correctness", severities: ["blocking"], required: true, default: true, maturity: "stable"},
  {code: "ERR002", label: "Totals don't count a subtotal twice", category: "correctness", severities: ["blocking", "review"], required: true, default: true, maturity: "stable"},
  {code: "ERR003", label: "No typed numbers next to cell references in formulas", category: "correctness", severities: ["info"], required: true, default: false, maturity: "stable"},
  {code: "ERR004", label: "Dynamic arrays aren't blocked (#SPILL!)", category: "correctness", severities: ["blocking"], required: true, default: true, maturity: "stable"},
  {code: "ERR005", label: "Approximate lookups use sorted data", category: "correctness", severities: ["blocking", "review"], required: true, default: true, maturity: "stable"},
  {code: "ERR006", label: "No cells show Excel errors", category: "correctness", severities: ["blocking", "review"], required: true, default: true, maturity: "stable"},
  {code: "ERR007", label: "No circular references", category: "correctness", severities: ["blocking", "review"], required: true, default: true, maturity: "stable"},
  {code: "ERR008", label: "No formulas refer to deleted cells behind a result", category: "correctness", severities: ["blocking"], required: true, default: false, maturity: "experimental"},
  {code: "ERR009", label: "Dates in formulas aren't typed as text", category: "correctness", severities: ["review"], required: true, default: true, maturity: "stable"},
  {code: "STR001", label: "Formulas follow the pattern of their row or column", category: "structure", severities: ["review"], required: false, default: true, maturity: "stable"},
  {code: "STR002", label: "Columns of numbers hold no numbers stored as text", category: "structure", severities: ["review"], required: false, default: false, maturity: "experimental"},
  {code: "STR003", label: "Column totals include the numbers right above them", category: "structure", severities: ["review", "info"], required: false, default: false, maturity: "experimental"},
  {code: "STR004", label: "Assumptions aren't typed into many formulas", category: "structure", severities: ["info"], required: false, default: false, maturity: "experimental"},
  {code: "PERF001", label: "No volatile functions", category: "performance", severities: ["info"], required: false, default: false, maturity: "stable"},
  {code: "PERF002", label: "Array calculations don't run over whole columns", category: "performance", severities: ["info"], required: false, default: false, maturity: "stable"},
  {code: "REF001", label: "Sheet names aren't typed as text in INDIRECT", category: "references", severities: ["review"], required: false, default: true, maturity: "stable"},
  {code: "CALC001", label: "Formulas have saved results", category: "coverage", severities: ["info"], required: false, default: true, maturity: "stable"},
  {code: "COMP001", label: "Functions work in Excel 2019 and earlier", category: "compatibility", severities: ["info"], required: false, default: false, maturity: "stable"},
];
const LINT_CODES = LINT_RULES.map((rule) => rule.code);
const LINT_RULE_BY_CODE = new Map(LINT_RULES.map((rule) => [rule.code, rule]));
const ORDINARY_NUMBERS = new Set(["0", "1", "-1", "2", "12", "100", "365", "1000", "1000000"]);
const VOLATILE = ["INDIRECT", "OFFSET", "NOW", "TODAY", "RAND", "RANDBETWEEN"];
// Port of attestory.core.lint._CALLED: every function a rule finds through
// Parsed.calls. A rule that looks for another function must add it here.
// Port of attestory.core.lint.RECENT_FUNCTIONS: functions older Excel versions
// don't have (they show #NAME?), by the first version that has them.
const RECENT_FUNCTIONS = new Map([
  ...["XLOOKUP", "XMATCH", "FILTER", "SORT", "SORTBY", "UNIQUE", "SEQUENCE", "RANDARRAY", "LET"]
    .map((name) => [name, "Excel 2021"]),
  ...["LAMBDA", "MAP", "REDUCE", "SCAN", "MAKEARRAY", "BYROW", "BYCOL", "ISOMITTED", "TEXTSPLIT",
    "TEXTBEFORE", "TEXTAFTER", "VSTACK", "HSTACK", "TAKE", "DROP", "CHOOSECOLS", "CHOOSEROWS",
    "TOCOL", "TOROW", "WRAPROWS", "WRAPCOLS", "EXPAND", "ARRAYTOTEXT", "VALUETOTEXT", "IMAGE"]
    .map((name) => [name, "Excel 2024"]),
  ...["GROUPBY", "PIVOTBY", "PERCENTOF", "REGEXTEST", "REGEXEXTRACT", "REGEXREPLACE", "TRIMRANGE"]
    .map((name) => [name, "Microsoft 365"]),
]);
const VERSIONS = ["Excel 2021", "Excel 2024", "Microsoft 365"];
const LINT_CALLED = ["SUMIFS", "AVERAGEIFS", "MAXIFS", "MINIFS", "COUNTIFS", "SUMIF", "AVERAGEIF", "INDEX",
  "MATCH", "VLOOKUP", "HLOOKUP", "LOOKUP", "SUMPRODUCT", ...VOLATILE, ...RECENT_FUNCTIONS.keys()];

export class UnknownRuleError extends Error {
  constructor(message) { super(message); this.name = "UnknownRuleError"; }
}

const ruleMatches = (code, pattern) => pattern === "ALL" || code.startsWith(pattern);

/** Rule codes to run: the default rules, or those select names, minus ignore. */
export function selectedRules(select = null, ignore = null) {
  const clean = (list) => (list || []).map((p) => p.trim().toUpperCase()).filter((p) => p);
  for (const pattern of [...clean(select), ...clean(ignore)]) {
    if (!LINT_CODES.some((code) => ruleMatches(code, pattern))) {
      throw new UnknownRuleError(`No rule matches '${pattern}'. Rules: ${LINT_CODES.join(", ")}.`);
    }
  }
  const chosen = select && select.length
    ? LINT_CODES.filter((code) => clean(select).some((p) => ruleMatches(code, p)))
    : LINT_RULES.filter((rule) => rule.default).map((rule) => rule.code);
  return chosen.filter((code) => !clean(ignore).some((p) => ruleMatches(code, p)));
}

function lintArea(operand, ownSheet, snapshot) {
  const split = splitOperand(operand);
  if (split === null) return null;
  const [sheet, reference] = split;
  const parsed = parseReference(reference);
  if (parsed === null) return null;
  const b = box(parsed.length === 2 ? parsed : [...parsed, ...parsed]);
  if (b === null) return null;
  let name = ownSheet;
  if (sheet !== null) {
    name = snapshot.sheets.find((s) => s.toUpperCase() === sheet);
    if (name === undefined) return null;
  }
  return [name, b];
}

function sheetCells(snapshot) {
  const grid = new Map();
  for (const [location, cell] of Object.entries(snapshot.cells)) {
    const bang = location.lastIndexOf("!");
    const position = splitCellId(location.slice(bang + 1));
    if (!position) continue;
    const sheet = location.slice(0, bang);
    if (!grid.has(sheet)) grid.set(sheet, new Map());
    grid.get(sheet).set(at(...position), [position, cell]);
  }
  return grid;
}

const cellLocation = (sheet, [col, row]) => `${sheet}!${columnLetter(col)}${row}`;

// Port of attestory.core.deadline: a time limit for one lint rule. The main
// loops call tick(); past the limit it throws OutOfTime. The clock is read
// every TICK_EVERY ticks, the first one included.
const TICK_EVERY = 256;
class OutOfTime extends Error {}
const clock = {deadline: null, count: 0};
const now = () => (globalThis.performance ? globalThis.performance.now() : Date.now()) / 1000;

function tick() {
  if (clock.deadline === null) return;
  const count = clock.count++;
  if (count % TICK_EVERY === 0 && now() >= clock.deadline) throw new OutOfTime();
}

function withLimit(seconds, body) {
  const saved = {...clock};
  clock.deadline = seconds === null || seconds === undefined ? null : now() + seconds;
  clock.count = 0;
  try { return body(); } finally { Object.assign(clock, saved); }
}

function* formulaCells(snapshot) {
  for (const [location, cell] of Object.entries(snapshot.cells)) {
    if (cell.formula) {
      tick();
      yield [location, location.slice(0, location.lastIndexOf("!")), cell];
    }
  }
}

function lintCalls(text) {
  const upper = text.toUpperCase();
  return LINT_CALLED.some((name) => upper.includes(`${name}(`)) ? callsOf(text) || [] : [];
}

// Port of attestory.core.lint._as_read: the normalized formula, a LET's
// variables written out as what they hold.
function asRead(cell) {
  if (cell.formula && cell.formula.toUpperCase().includes(LOCAL_NAME)) return normalizeFormula(inlineLet(cell.formula));
  return cell.normalized_formula;
}

class Parsed {
  // Bounded by formula text, not formulas: a long formula's calls and tokens
  // take hundreds of KB (see TextCache).
  constructor(budget) {
    this.callCache = new TextCache(budget);
    this.writtenCache = new TextCache(budget);
    this.tokenCache = new TextCache(budget);
  }
  // The formula's function calls, or [] when it calls none of the functions
  // the rules look at (LINT_CALLED): those needn't be tokenized. A LET's
  // variables are written out as what they hold (inlineLet).
  calls(formula) {
    return this.callCache.get(formula, (text) => lintCalls(inlineLet(text)));
  }
  // The function calls as the formula spells them, LET included.
  callsAsWritten(formula) {
    return this.writtenCache.get(formula, lintCalls);
  }
  tokens(formula) {
    return this.tokenCache.get(formula, (text) => plainTokens(text) || []);
  }
}

// ERR001
function pairedRanges(name, args) {
  if (["SUMIFS", "AVERAGEIFS", "MAXIFS", "MINIFS"].includes(name)) {
    return args.length ? [args[0], ...args.filter((_, i) => i >= 1 && (i - 1) % 2 === 0)] : [];
  }
  if (name === "COUNTIFS") return args.filter((_, i) => i % 2 === 0);
  if ((name === "SUMIF" || name === "AVERAGEIF") && args.length >= 3 && args[2]) return [args[0], args[2]];
  return [];
}

// Port of attestory.core.lint._CELL_BY_CELL: functions that work on each cell
// of a range on their own, by argument (null: any).
const CELL_BY_CELL = new Map([
  ...["ISNUMBER", "ISTEXT", "ISNONTEXT", "ISBLANK", "ISERROR", "ISERR", "ISNA", "ISLOGICAL", "ISEVEN",
    "ISODD", "NOT", "LEFT", "RIGHT", "MID", "LEN", "UPPER", "LOWER", "PROPER", "TRIM", "CLEAN", "YEAR",
    "MONTH", "DAY", "WEEKDAY", "WEEKNUM", "ISOWEEKNUM", "HOUR", "MINUTE", "ABS", "ROUND", "ROUNDUP",
    "ROUNDDOWN", "INT", "TRUNC", "VALUE", "TEXT", "N", "EXACT", "SIGN", "MOD", "DATEVALUE", "IF",
    "IFERROR", "IFNA"].map((name) => [name, null]),
  ["SEARCH", new Set([1])], ["FIND", new Set([1])],  // the text searched, not the text looked for
]);

// Port of attestory.core.lint._tested_ranges: the ranges a FILTER's test
// reads row by row with its array, in parentheses or functions that work
// cell by cell; a range given to another function may be a list to look in.
function testedRanges(test) {
  let tokens;
  try { tokens = tokenize(`=${test}`); } catch (error) {
    if (error instanceof TokenizerError) return [];
    throw error;
  }
  const found = [];
  const stack = [];  // [function name or null for a parenthesis, argument index]
  for (const t of tokens) {
    if (t.subtype === T.OPEN && (t.type === T.FUNC || t.type === T.PAREN)) {
      let name = null;
      if (t.type === T.FUNC) {
        name = t.value.slice(0, -1).toUpperCase();
        if (name.startsWith("_XLFN.")) name = name.slice(6);
      }
      stack.push([name, 0]);
    } else if (t.subtype === T.CLOSE && (t.type === T.FUNC || t.type === T.PAREN)) {
      stack.pop();
    } else if (t.type === T.SEP && t.subtype === T.ARG && stack.length) {
      stack[stack.length - 1][1] += 1;
    } else if (t.type === T.OPERAND && t.subtype === T.RANGE && stack.every(([name, arg]) =>
      name === null || (CELL_BY_CELL.has(name) && (CELL_BY_CELL.get(name) === null || CELL_BY_CELL.get(name).has(arg))))) {
      found.push(t.value);
    }
  }
  return found;
}

function rangeOperands(formula) {
  try {
    return tokenize(formula).filter((t) => t.type === T.OPERAND && t.subtype === T.RANGE).map((t) => t.value);
  } catch (error) {
    if (error instanceof TokenizerError) return [];
    throw error;
  }
}

// Port of attestory.core.lint._fixed: how many of a range's ends have their
// row fixed with $ (their column, across), and how many ends it has.
function fixedEnds(text, across) {
  const ends = text.slice(text.lastIndexOf("!") + 1).split(":");
  const pattern = across ? /\$[A-Za-z]/ : /\$\d/;
  return `${ends.filter((end) => pattern.test(end)).length}/${ends.length}`;
}

// Port of attestory.core.lint._neighbour_reading: a range out of line that
// is the neighbour of cells the formula also reads in line, fixed alike.
function neighbourReading(ranges, first, [otherText, [otherSheet, [c1, r1, c2, r2]]], direction) {
  const [sheet, box] = first;
  const across = direction === "left" || direction === "right";
  const fixed = fixedEnds(otherText, across);
  return ranges.some(([text, [on, [d1, s1, d2, s2]]]) => {
    if (on !== otherSheet || on !== sheet || fixedEnds(text, across) !== fixed) return false;
    if (across) return d1 === box[0] && d2 === box[2] && s1 <= r1 && r2 <= s2;
    return s1 === box[1] && s2 === box[3] && d1 <= c1 && c2 <= d2;
  });
}

// Port of attestory.core.lint._aligned_arguments: XLOOKUP's lookup and
// return ranges, a FILTER's array and the ranges its test reads.
function alignedArguments(name, args) {
  if (name === "XLOOKUP" && args.length >= 3) return [args[1], args[2]];
  if (name === "FILTER" && args.length >= 2) return [args[0], ...testedRanges(args[1])];
  return [];
}

// Port of attestory.core.lint._unwrapped: the argument without parentheses
// around all of it.
function unwrapped(argument) {
  let text = argument.trim();
  while (text.startsWith("(") && closesAtEnd(text)) text = text.slice(1, -1).trim();
  return text;
}

function closesAtEnd(text) {
  let depth = 0;
  let quote = null;
  for (let index = 0; index < text.length; index++) {
    const char = text[index];
    if (quote) {
      if (char === quote) quote = null; // a doubled quote closes and reopens
    } else if (char === "'" || char === '"') {
      quote = char;
    } else if (char === "(") {
      depth += 1;
    } else if (char === ")") {
      depth -= 1;
      if (depth === 0) return index === text.length - 1;
    }
  }
  return false;
}

// Port of attestory.core.lint._sum_range_as_read: SUMIF and AVERAGEIF read
// their sum range from its top-left cell, as many cells as the criteria range.
function sumRangeAsRead(criteria, sumRange) {
  const [c1, r1, c2, r2] = criteria[1];
  const [sheet, [col, row]] = sumRange;
  return [sheet, [col, row, col + c2 - c1, row + r2 - r1]];
}

function orientation(b) {
  const width = b[2] - b[0] + 1;
  const height = b[3] - b[1] + 1;
  if (width === 1 && height > 1) return "column";
  if (height === 1 && width > 1) return "row";
  if (width > 1 && height > 1) return "block";
  return null;
}

// Port of attestory.core.lint._laid_out_apart: as read, the ranges cover no
// row in common (no column, for ranges across a row), and as written
// ([first, other]) they're the same size, or the other is SUMIF's single cell.
function laidOutApart(first, box, written, shape) {
  const [low, high] = shape === "row" ? [0, 2] : [1, 3];
  if (Math.max(first[low], box[low]) <= Math.min(first[high], box[high])) return false;
  const [w, h] = [written[1][2] - written[1][0], written[1][3] - written[1][1]];
  return (w === written[0][2] - written[0][0] && h === written[0][3] - written[0][1]) || (w === 0 && h === 0);
}

// Port of attestory.core.lint._as_long: as long as each other along the
// axis (rows, unless "row"): XLOOKUP and FILTER show #VALUE! otherwise.
function asLong(first, box, axis) {
  const [low, high] = axis === "row" ? [0, 2] : [1, 3];
  return first[high] - first[low] === box[high] - box[low];
}

// Port of attestory.core.lint._apart_along: a column and a table (a row and
// a table, along "row") as long as each other, with no row (column) in common.
function apartAlong(first, box, axis) {
  const [low, high] = axis === "row" ? [0, 2] : [1, 3];
  if (Math.max(first[low], box[low]) <= Math.min(first[high], box[high])) return false;
  return first[high] - first[low] === box[high] - box[low];
}

// Port of attestory.core.lint._misalignments: each range out of line with the
// first, as [first, other, how, count, direction, other's area]. Ranges the
// same size on separate rows (or columns), a table laid out apart, aren't
// compared. written: each range's box as written (default: as read). With
// wide, a column also lines up with a table several columns wide.
function misalignments(areas, written = null, wide = false) {
  const [firstText, [, first]] = areas[0];
  const shape = orientation(first);
  if (shape === null) return [];
  const asWritten = written || areas.map(([, area]) => area[1]);
  const found = [];
  for (const [index, [text, area]] of areas.slice(1).entries()) {
    const b = area[1];
    const other = orientation(b);
    let axis;
    if (other === shape) {
      if (laidOutApart(first, b, [asWritten[0], asWritten[index + 1]], shape)) continue;
      axis = shape;
      if (wide && !asLong(first, b, axis)) continue;
    } else if (wide && other !== null && (shape === "block") !== (other === "block")) {
      // A column paired with a table several columns wide: rows line up.
      axis = shape === "row" || other === "row" ? "row" : "column";
      if (!asLong(first, b, axis) || apartAlong(first, b, axis)) continue;
    } else {
      continue;
    }
    if ((axis === "column" || axis === "block") && b[1] !== first[1]) {
      const offset = b[1] - first[1];
      const rows = Math.abs(offset);
      found.push([firstText, text, `start ${rows} row${rows !== 1 ? "s" : ""} apart`, rows, offset > 0 ? "below" : "above", area]);
    } else if (axis === "row" && b[0] !== first[0]) {
      const offset = b[0] - first[0];
      const cols = Math.abs(offset);
      found.push([firstText, text, `start ${cols} column${cols !== 1 ? "s" : ""} apart`, cols, offset > 0 ? "right" : "left", area]);
    }
  }
  return found;
}

const LABEL_LENGTH = 40;
const LABEL_WALK = 10000;
const LABEL_CHECKED = 50;

// Port of attestory.core.lint._range_label: the text label at the head of a
// range, or null.
function rangeLabel(snapshot, area, across) {
  const [sheet, box] = area;
  const [stepCol, stepRow] = across ? [-1, 0] : [0, -1];
  let col = box[0] + stepCol;
  let row = box[1] + stepRow;
  let label = null;
  for (let i = 0; i < LABEL_WALK; i++) {
    if (col < 1 || row < 1) break;
    const cell = snapshot.cells[`${sheet}!${columnLetter(col)}${row}`];
    if (cell === undefined || cell.value_type === "empty") break;
    label = cell;
    col += stepCol;
    row += stepRow;
  }
  if (label === null || label.value_type !== "text") return null;
  const text = String(label.value).trim();
  if (!text || text.length > LABEL_LENGTH) return null;
  for (let index = 0; index < LABEL_CHECKED; index++) {
    const [c, r] = across ? [box[0] + index, box[1]] : [box[0], box[1] + index];
    if (c > box[2] || r > box[3]) break;
    const cell = snapshot.cells[`${sheet}!${columnLetter(c)}${r}`];
    if (cell !== undefined && cell.value_type === "text" && String(cell.value).trim().toLowerCase() === text.toLowerCase()) return null;
  }
  return text;
}

function matchInside(argument, parsed) {
  let text = plainSpelling(argument.trim());
  if (text.slice(0, 6).toUpperCase() === "_XLFN.") text = text.slice(6);
  if (text.slice(0, 6).toUpperCase() !== "MATCH(") return null;
  const end = closingParen(text.slice(5));
  if (end < 0) return null;
  const tail = text.slice(end + 6);
  if (tail && (!"+-".includes(tail[0]) || unwrapped(tail.slice(1)) !== "0")) return null;
  const calls = parsed.calls(`=${text.slice(0, end + 6)}`);
  // Calls are listed as they close, so the outermost comes last.
  return calls.length && calls.at(-1)[0] === "MATCH" ? calls.at(-1)[1] : null;
}

// Formulas on one sheet with the same shape and misalignment are one finding
// (lint._misaligned_ranges).
function misalignedRanges(snapshot, parsed) {
  const found = new Map();
  for (const [location, sheet, cell] of formulaCells(snapshot)) {
    let known = null;
    // The ranges the formula reads, worked out once and only if needed.
    const readRanges = () => {
      if (known === null) {
        known = rangeOperands(inlineLet(cell.formula))
          .map((t) => [t, lintArea(t, sheet, snapshot)]).filter(([, area]) => area !== null);
      }
      return known;
    };
    for (const [name, args] of parsed.calls(cell.formula)) {
      const groups = [];
      const ranges = pairedRanges(name, args);
      if (ranges.length) groups.push([name, ranges]);
      const modern = alignedArguments(name, args);
      if (modern.length >= 2) groups.push([name, modern]);
      if (name === "INDEX" && args.length >= 2) {
        for (const index of [1, 2]) {
          const match = index < args.length ? matchInside(args[index], parsed) : null;
          if (match && match.length >= 2) groups.push(["INDEX/MATCH", [args[0], match[1]]]);
        }
      }
      for (const [fn, texts] of groups) {
        const pairs = texts.map((t) => [t, lintArea(unwrapped(t), sheet, snapshot)]);
        if (pairs[0][1] === null) continue;
        const areas = pairs.filter(([, area]) => area !== null);
        if (areas.length < 2) continue;
        const written = areas.map(([, area]) => area[1]);
        if (fn === "SUMIF" || fn === "AVERAGEIF") areas[1] = [areas[1][0], sumRangeAsRead(areas[0][1], areas[1][1])];
        if (fn === "INDEX/MATCH" && orientation(areas[0][1][1]) === "block") continue;
        const wide = fn === "XLOOKUP" || fn === "FILTER";
        for (const [first, other, how, count, direction, otherArea] of misalignments(areas, written, wide)) {
          const across = direction === "left" || direction === "right";
          // Both fixed alike: a layout read on purpose a row out as often as a
          // slip. Only a range that moved with a copy while the other kept its
          // place is reported (lint._misaligned_ranges).
          if (wide && (fixedEnds(first, across) === fixedEnds(other, across)
              || neighbourReading(readRanges(), areas[0][1], [other, otherArea], direction))) continue;
          const at = splitCellId(location.slice(location.lastIndexOf("!") + 1));
          const shape = at ? relativeForm(cell.normalized_formula || "", at[0], at[1], true) : location;
          const id = JSON.stringify([sheet, shape, fn, how, count, direction]);
          if (!found.has(id)) found.set(id, []);
          const copies = found.get(id);
          // The same offset again in this formula: the cell is already listed.
          if (copies.length && copies[copies.length - 1][0] === location) continue;
          const header = rangeLabel(snapshot, otherArea, direction === "left" || direction === "right");
          copies.push([location, cell, first, other, header, fn, how, count, direction, otherArea]);
        }
      }
    }
  }
  // By cell, then offset, function and the other range: not the order the
  // formula is written in (lint._misaligned_ranges).
  const sheets = new Map(snapshot.sheets.map((name, index) => [name, index]));
  const sheetIndex = (name) => (sheets.has(name) ? sheets.get(name) : sheets.size);
  const place = (copies) => {
    const [location, , , , , fn, , count, direction, [otherSheet, box]] = copies[0];
    const bang = location.lastIndexOf("!");
    const [col, row] = splitCellId(location.slice(bang + 1)) || [0, 0];
    return [sheetIndex(location.slice(0, bang)), row, col, count, direction, fn, sheetIndex(otherSheet), ...box];
  };
  const compare = (a, b) => {
    for (let i = 0; i < a.length; i++) if (a[i] !== b[i]) return a[i] < b[i] ? -1 : 1;
    return 0;
  };
  const groups = [...found.values()].map((copies) => [place(copies), copies]);
  return groups.sort((a, b) => compare(a[0], b[0])).map(([, copies]) => {
    const [location, cell, first, other, header, fn, how, count, direction] = copies[0];
    const f = finding("ranges_misaligned", location, BLOCKING,
      {after: state(cell), range: first, references: [other], function: fn, detail: how,
       count, direction, header, locations: copies.length > 1 ? copies.map((c) => c[0]) : null});
    // How far out of line, and which way: further apart is another mistake.
    EVIDENCE.set(f, evidence([fn, count, direction]));
    return f;
  });
}

// Port of subtotals._added_terms: the references a formula adds, as
// [text, upper-case sheet, box], when it does nothing else, or null.
const PLAIN_ADDITION = /^=[+-]?[^*/^&<>=%"{}]*[+,:][^*/^&<>=%"{}]*$/;

function addedTerms(formula, ownSheet) {
  if (!PLAIN_ADDITION.test(formula)) return null;
  const tokens = plainTokens(formula);
  if (!tokens || !tokens.length) return null;
  const terms = [];
  let depth = 0;
  for (const [index, token] of tokens.entries()) {
    if (token.type === T.OPERAND && token.subtype === T.RANGE) {
      const area = summedArea(token.value, ownSheet);
      if (area === null) return null;
      terms.push([token.value, area[0], area[1]]);
    } else if (token.type === T.FUNC && token.subtype === T.OPEN) {
      if (functionName(token) !== "SUM(") return null;
      depth += 1;
    } else if (token.type === T.FUNC && token.subtype === T.CLOSE) {
      depth -= 1;
    } else if (token.type === T.SEP && token.subtype === T.ARG) {
      if (depth === 0) return null;
    } else if (token.type === T.OP_IN) {
      if (token.value !== "+") return null;
    } else if (token.type === T.OP_PRE) {
      if (index !== 0) return null;
    } else if (token.type !== T.PAREN) {
      return null;
    }
  }
  return terms;
}

function intersection(a, b) {
  const box = [Math.max(a[0], b[0]), Math.max(a[1], b[1]), Math.min(a[2], b[2]), Math.min(a[3], b[3])];
  return box[0] <= box[2] && box[1] <= box[3] ? box : null;
}

const sameBox = (a, b) => a[0] === b[0] && a[1] === b[1] && a[2] === b[2] && a[3] === b[3];

// Port of subtotals.added_twice: location -> [subtotal location or null,
// [[upper-case sheet, box, text], ...] of the cells counted twice].
function addedTwice(formulas, skip = new Set()) {
  let located = null;
  const result = new Map();
  for (const [location, formula] of Object.entries(formulas)) {
    tick();
    if (skip.has(location)) continue;
    const sheet = location.slice(0, location.lastIndexOf("!"));
    const terms = addedTerms(formula, sheet);
    if (!terms || terms.length < 2) continue;
    const single = (box) => box[0] === box[2] && box[1] === box[3];
    if (terms.every(([, s, b]) => s === terms[0][1] && sameBox(b, terms[0][2])) && single(terms[0][2])) continue;
    const twice = [];
    for (let i = 0; i < terms.length; i++) {
      const [text, s1, b1] = terms[i];
      for (const [, s2, b2] of terms.slice(i + 1)) {
        const box = s1 === s2 ? intersection(b1, b2) : null;
        if (box) twice.push([s1, box, overlapText(text, box)]);
      }
    }
    if (twice.length) { result.set(location, [null, twice]); continue; }
    for (let i = 0; i < terms.length; i++) {
      const [, termSheet, box] = terms[i];
      if (!single(box)) continue;
      if (located === null) {
        located = new Map();
        for (const loc of Object.keys(formulas)) {
          const at = loc.lastIndexOf("!");
          const point = splitCellId(loc.slice(at + 1));
          if (point) located.set(`${loc.slice(0, at).toUpperCase()}\u0000${point[0]}\u0000${point[1]}`, loc);
        }
      }
      const inner = located.get(`${termSheet}\u0000${box[0]}\u0000${box[1]}`);
      if (inner === undefined) continue;
      const at = inner.lastIndexOf("!");
      const innerSheet = inner.slice(0, at);
      const found = subtotalOf(formulas[inner], innerSheet)
        ?? additiveSubtotal(formulas[inner], innerSheet, splitCellId(inner.slice(at + 1)));
      if (found === null) continue;
      const [, detailsSheet, details] = found;
      for (let j = 0; j < terms.length; j++) {
        const [otherText, otherSheet, other] = terms[j];
        const overlap = j !== i && otherSheet === detailsSheet ? intersection(details, other) : null;
        if (overlap) twice.push([otherSheet, overlap, overlapText(otherText, overlap)]);
      }
      if (twice.length) { result.set(location, [inner, twice]); break; }
    }
  }
  return result;
}

// ERR002
function subtotalsCountedTwice(snapshot) {
  const formulas = {};
  for (const [location, , cell] of formulaCells(snapshot)) formulas[location] = inlineLet(cell.formula);
  const counted = doubleCounted(formulas, snapshot.cells);
  const findings = [...counted].map(([location, pairs]) => {
    const data = doubleCountData(pairs, formulas);
    return finding("subtotal_counted_twice", location, data.detail === "single_input" ? REVIEW : BLOCKING, {
      after: state(snapshot.cells[location]), range: pairs[0][0], ...data,
    });
  });
  // Sums that only add, and add some cells twice: a warning, since one
  // such cell may be meant to count double.
  const sheets = new Map(snapshot.sheets.map((name) => [name.toUpperCase(), name]));
  for (const [location, [subtotal, twice]] of addedTwice(formulas, new Set(counted.keys()))) {
    if (!twice.some(([sheet, box]) => holdsANumber(snapshot, sheets.get(sheet), box))) continue;
    findings.push(finding("cell_counted_twice", location, REVIEW, {
      after: state(snapshot.cells[location]),
      subtotal_locations: subtotal ? [subtotal] : null, references: twice.map(([, , text]) => text),
    }));
  }
  return findings;
}

// Whether a cell of the box holds a number other than 0 (looking at 1000 cells at most).
function holdsANumber(snapshot, sheet, [c1, r1, c2, r2]) {
  if (sheet === undefined) return false;
  for (let col = c1; col <= c2; col++) {
    for (let row = r1; row <= r2; row++) {
      if ((col - c1) * (r2 - r1 + 1) + row - r1 >= 1000) return true;
      const cell = snapshot.cells[`${sheet}!${columnLetter(col)}${row}`];
      if (cell !== undefined && cell.value_type === "number" && cell.value !== 0 && cell.value !== null) return true;
    }
  }
  return false;
}

// ERR003
function typedNumbers(snapshot, parsed) {
  const out = [];
  for (const [location, , cell] of formulaCells(snapshot)) {
    const tokens = parsed.tokens(cell.formula);
    if (!tokens.length) continue;
    if (!tokens.some((t) => t.type === T.OPERAND && t.subtype === T.RANGE)) continue;
    const numbers = [];
    tokens.forEach((token, i) => {
      if (token.type !== T.OPERAND || token.subtype !== T.NUMBER) return;
      const near = [tokens[i - 1], tokens[i + 1]].filter((t) => t !== undefined);
      if (!near.some((t) => t.type === T.OP_IN && ["+", "-", "*", "/", "^"].includes(t.value))) return;
      let value = token.value;
      if (i > 0 && tokens[i - 1].type === T.OP_PRE && tokens[i - 1].value === "-") value = `-${value}`;
      if (!ORDINARY_NUMBERS.has(value.replace(/^\++/, ""))) numbers.push(value);
    });
    if (numbers.length) out.push(finding("number_in_formula", location, INFO, {after: state(cell), constants: numbers}));
  }
  return out;
}

// ERR004, ERR006
function spills(snapshot) {
  return Object.entries(snapshot.cells)
    .filter(([, cell]) => cell.value_type === "error" && cell.value === "#SPILL!")
    .map(([location, cell]) => finding("spill_blocked", location, BLOCKING, {after: state(cell)}));
}

// ERR006 (port of attestory.core.lint._errors): one finding per sheet and
// error, pointing at the first cell that doesn't only carry an error.
const EXCEL_ERRORS = new Set([
  "#NULL!", "#DIV/0!", "#VALUE!", "#REF!", "#NAME?", "#NUM!", "#N/A", "#GETTING_DATA", "#SPILL!",
  "#CALC!", "#FIELD!", "#BLOCKED!", "#UNKNOWN!", "#CONNECT!", "#BUSY!", "#PYTHON!", "#TIMEOUT!",
  "#EXTERNAL!", "#DATA!", "#WATERMARK!",
]);

function errorCells(snapshot) {
  const byError = new Map(), unknown = [];
  for (const [location, cell] of Object.entries(snapshot.cells)) {
    if (cell.value_type !== "error" || cell.value === "#SPILL!") continue;
    const sheet = location.slice(0, location.lastIndexOf("!"));
    if (!EXCEL_ERRORS.has(String(cell.value).toUpperCase())) {
      unknown.push(location);
      continue;
    }
    const key = JSON.stringify([sheet, String(cell.value)]);
    if (!byError.has(key)) byError.set(key, [sheet, String(cell.value), []]);
    byError.get(key)[2].push(location);
  }
  const causes = errorCauses(snapshot, [...byError.values()].flatMap(([, , locations]) => locations));
  const findings = [...byError.values()].map(([sheet, error, locations]) => {
    const counts = {};
    for (const location of locations) {
      const cause = causes.get(location);
      if (cause) counts[cause] = (counts[cause] || 0) + 1;
    }
    const start = locations.find((location) => causes.get(location) !== "carried") ?? locations[0];
    const sorted = Object.fromEntries(Object.keys(counts).sort().map((k) => [k, counts[k]]));
    const data = {after: state(snapshot.cells[start]), locations, sheet};
    if (Object.keys(sorted).length) data.causes = sorted;
    return finding("error_shown", start, error === "#N/A" ? REVIEW : BLOCKING, data);
  });
  if (unknown.length) findings.push(finding("error_shown", unknown[0], REVIEW, {
    locations: unknown, detail: "non_excel_error",
  }));
  return findings;
}

// For each error cell: "pasted", "lost_reference", "carried" or null (the
// error arises in the cell, or where it comes from can't be told).
function errorCauses(snapshot, locations, parents = null) {
  const addresses = new Map();
  const rowsByColumn = new Map();
  const columns = new Map();
  for (const location of locations) {
    const point = splitLocation(location);
    if (point === null) continue;
    const key = `${point[0]}\u0000${point[1]}`;
    if (parents) addresses.set(key + ":" + point[2], location);
    if (!rowsByColumn.has(key)) {
      rowsByColumn.set(key, []);
      if (!columns.has(point[0])) columns.set(point[0], []);
      columns.get(point[0]).push(point[1]);
    }
    rowsByColumn.get(key).push(point[2]);
  }
  for (const rows of rowsByColumn.values()) rows.sort((a, b) => a - b);
  for (const cols of columns.values()) cols.sort((a, b) => a - b);
  function* errorInputs(sheet, [c1, r1, c2, r2], own) {
    const present = columns.get(sheet) || [];
    for (let i = bisectLeft(present, c1); i < present.length && present[i] <= c2; i++) {
      const col = present[i], key = sheet + "\u0000" + col;
      const rows = rowsByColumn.get(key);
      for (let j = bisectLeft(rows, r1); j < rows.length && rows[j] <= r2; j++) {
        if (own && sheet === own[0] && col === own[1] && rows[j] === own[2]) continue;
        yield parents ? addresses.get(key + ":" + rows[j]) : true;
      }
    }
  }
  const sheets = new Set(snapshot.sheets.map((name) => name.toUpperCase()));
  const names = upperNames(snapshot);
  const boxes = new Map();
  const causes = new Map();
  // No tick(): ERR006 finishes even when other rules run out of time.
  for (const location of locations) {
    const cell = snapshot.cells[location];
    if (!cell.formula) {
      causes.set(location, "pasted");
      continue;
    }
    let tokens;
    try { tokens = tokenize(cell.formula); } catch (error) {
      if (!(error instanceof TokenizerError)) throw error;
      causes.set(location, null);
      continue;
    }
    if (tokens.some(deletedReference)) {
      causes.set(location, "lost_reference");
      continue;
    }
    const point = splitLocation(location);
    const inputs = point === null ? null : formulaInputs(point[0], cell.formula, sheets, names, new Set(), boxes, POSITION_ONLY);
    // Trace only unambiguous arithmetic chains. Lookups, conditional
    // branches and error handlers can refer to an error without using it.
    const trace = parents && !tokens.some(t => t.type === T.FUNC && t.subtype === T.OPEN && t.value.toUpperCase() !== "SUM(");
    let first = null, ambiguous = false;
    scan: for (const [sheet, box] of inputs || []) {
      for (const input of errorInputs(sheet, box, point)) {
        if (first && first !== input) { ambiguous = true; break scan; }
        first = input;
        if (!trace) break scan;
      }
    }
    if (trace && first && !ambiguous && snapshot.cells[first].value === cell.value) parents.set(location, first);
    causes.set(location, first ? "carried" : null);
  }
  return causes;
}

// Additional evidence for interactive review. Keep the public lint report intact.
export function traceErrors(snapshot, locations) {
  const parents = new Map();
  try {
    return {parents, causes: errorCauses(snapshot, locations, parents)};
  } finally {
    forgetTokens();
  }
}

// ERR007
// Port of attestory.core.cycles: functions that use a range's position or
// size, not its values (ROWS($A$2:A2) in A2 isn't a loop, to Excel either).
const POSITION_ONLY = new Set(["ROW", "ROWS", "COLUMN", "COLUMNS", "AREAS", "ISREF", "CELL", "FORMULATEXT",
  "ISFORMULA", "SHEET", "SHEETS"].map((name) => `${name}(`));

/** Port of attestory.core.cycles.circular: groups of formula cells that depend on each other. */
// Port of cycles.without_if_branches: the formula with each IF's two results
// replaced by 0, keeping its condition.
export function withoutIfBranches(formula) {
  if (!formula.toUpperCase().includes("IF(")) return formula;
  let tokens;
  try { tokens = tokenize(formula); } catch (error) {
    if (error instanceof TokenizerError) return formula;
    throw error;
  }
  const out = [];
  const stack = [];
  const inside = (frames) => frames.some(([name, arg]) => name === "IF(" && (arg === 1 || arg === 2));
  for (const t of tokens) {
    if ((t.type === T.FUNC || t.type === T.PAREN) && t.subtype === T.OPEN) {
      if (!inside(stack)) out.push(t.value);
      let name = t.type === T.FUNC ? t.value.toUpperCase() : null;
      if (name && name.startsWith("_XLFN.")) name = name.slice(6);
      stack.push([name, 0]);
    } else if ((t.type === T.FUNC || t.type === T.PAREN) && t.subtype === T.CLOSE) {
      stack.pop();
      if (!inside(stack)) out.push(t.value);
    } else if (t.type === T.SEP && t.subtype === T.ARG && stack.length) {
      const top = stack[stack.length - 1];
      if (!inside(stack.slice(0, -1))) {
        out.push(t.value);
        top[1] += 1;
        if (top[0] === "IF(" && (top[1] === 1 || top[1] === 2)) out.push("0");
      } else {
        top[1] += 1;
      }
    } else if (!inside(stack)) {
      out.push(t.value);
    }
  }
  return `=${out.join("")}`;
}

export function circular(snapshot, throughIf = true) {
  const names = upperNames(snapshot);
  const sheets = new Set(snapshot.sheets.map((name) => name.toUpperCase()));
  const cells = Object.entries(snapshot.cells).filter(([, cell]) => cell.formula)
    .map(([location, cell]) => [location, throughIf ? cell.formula : withoutIfBranches(cell.formula)]);
  const count = cells.length;
  const points = cells.map(([location]) => splitLocation(location));
  const byColumn = new Map();
  points.forEach((point, node) => {
    if (point === null) return;
    const key = `${point[0]}\u0000${point[1]}`;
    if (!byColumn.has(key)) byColumn.set(key, {sheet: point[0], col: point[1], entries: []});
    byColumn.get(key).entries.push([point[2], node]);
  });
  const edges = cells.map(() => []);
  // One segment tree per column: tree[1] is the root, tree[size + i] the i-th
  // formula cell from the top; inner nodes become graph nodes.
  const trees = new Map();
  for (const [key, {entries}] of byColumn) {
    entries.sort((a, b) => a[0] - b[0] || a[1] - b[1]);
    let size = 1;
    while (size < entries.length) size *= 2;
    const tree = new Array(2 * size).fill(-1);
    entries.forEach(([, node], i) => { tree[size + i] = node; });
    for (let position = size - 1; position > 0; position--) {
      const children = [tree[2 * position], tree[2 * position + 1]].filter((c) => c >= 0);
      if (children.length) { tree[position] = edges.length; edges.push(children); }
    }
    trees.set(key, {rows: entries.map(([row]) => row), tree, size});
  }
  const columns = new Map();
  for (const {sheet, col} of [...byColumn.values()].sort((a, b) => compareCodePoints(a.sheet, b.sheet) || a.col - b.col)) {
    if (!columns.has(sheet)) columns.set(sheet, []);
    columns.get(sheet).push(col);
  }
  const boxes = new Map();
  cells.forEach(([, formula], node) => {
    tick();
    const point = points[node];
    const inputs = point === null ? null : formulaInputs(point[0], formula, sheets, names, new Set(), boxes, POSITION_ONLY);
    for (const [sheet, [c1, r1, c2, r2]] of inputs || []) {
      const present = columns.get(sheet) || [];
      for (const col of present.slice(bisectLeft(present, c1), bisectRight(present, c2))) {
        const {rows, tree, size} = trees.get(`${sheet}\u0000${col}`);
        let low = bisectLeft(rows, r1) + size;
        let high = bisectRight(rows, r2) + size;
        const found = [];
        while (low < high) {
          if (low & 1) { found.push(tree[low]); low += 1; }
          if (high & 1) { high -= 1; found.push(tree[high]); }
          low = Math.floor(low / 2);
          high = Math.floor(high / 2);
        }
        for (const target of found) if (target >= 0) edges[node].push(target);
      }
    }
  });
  const groups = [];
  for (const group of stronglyConnected(edges)) {
    const members = group.filter((n) => n < count).sort((a, b) => a - b);
    if (!members.length) continue;
    if (group.length > 1 || edges[members[0]].includes(members[0])) groups.push(members);
  }
  groups.sort((a, b) => {
    for (let i = 0; i < Math.min(a.length, b.length); i++) if (a[i] !== b[i]) return a[i] - b[i];
    return a.length - b.length;
  });
  return groups.map((members) => members.map((n) => cells[n][0]));
}

function bisectLeft(list, value) {
  let low = 0;
  let high = list.length;
  while (low < high) { const mid = (low + high) >> 1; if (list[mid] < value) low = mid + 1; else high = mid; }
  return low;
}

function bisectRight(list, value) {
  let low = 0;
  let high = list.length;
  while (low < high) { const mid = (low + high) >> 1; if (value < list[mid]) high = mid; else low = mid + 1; }
  return low;
}

// Port of attestory.core.cycles._strongly_connected: Tarjan, without recursion.
function stronglyConnected(edges) {
  const index = new Array(edges.length).fill(-1);
  const low = new Array(edges.length).fill(0);
  const onStack = new Array(edges.length).fill(false);
  const stack = [];
  const groups = [];
  let counter = 0;
  for (let start = 0; start < edges.length; start++) {
    if (index[start] >= 0) continue;
    const work = [[start, 0]];
    while (work.length) {
      tick();
      const [node, nextEdge] = work.pop();
      if (nextEdge === 0) {
        index[node] = low[node] = counter++;
        stack.push(node);
        onStack[node] = true;
      }
      let descended = false;
      for (let position = nextEdge; position < edges[node].length; position++) {
        const target = edges[node][position];
        if (index[target] < 0) {
          work.push([node, position + 1], [target, 0]);
          descended = true;
          break;
        }
        if (onStack[target]) low[node] = Math.min(low[node], index[target]);
      }
      if (descended) continue;
      if (low[node] === index[node]) {
        const group = [];
        for (;;) {
          const member = stack.pop();
          onStack[member] = false;
          group.push(member);
          if (member === node) break;
        }
        groups.push(group);
      }
      if (work.length) {
        const parent = work[work.length - 1][0];
        low[parent] = Math.min(low[parent], low[node]);
      }
    }
  }
  return groups;
}

function lintPlace(snapshot, location) {
  const bang = location.lastIndexOf("!");
  const sheet = location.slice(0, bang);
  const [col, row] = splitCellId(location.slice(bang + 1)) || [0, 0];
  const index = snapshot.sheets.indexOf(sheet);
  return [index === -1 ? snapshot.sheets.length : index, row, col];
}

// ERR008 (port of attestory.core.lint._hidden_deleted_references): formulas that
// still refer to #REF! (deleted cells) but show a result, because IFERROR, an
// ISERROR/ISNUMBER test or an IF branch not taken keeps the error out of it.
// Copies of one formula on a sheet are one finding.
function deletedReference(token) {
  if (token.type !== T.OPERAND) return false;
  const value = token.value.toUpperCase();
  return (token.subtype === T.ERROR && value === "#REF!") || (token.subtype === T.RANGE && value.endsWith("!#REF!"));
}

function hiddenDeletedReferences(snapshot, parsed) {
  const found = new Map();
  for (const [location, sheet, cell] of formulaCells(snapshot)) {
    if (cell.value_type === "error" || cell.value_type === "empty" || !cell.formula.toUpperCase().includes("#REF!")) continue;
    if (!parsed.tokens(cell.formula).some(deletedReference)) continue;
    const at = splitCellId(location.slice(location.lastIndexOf("!") + 1));
    const shape = at ? relativeForm(cell.normalized_formula || "", at[0], at[1], true) : location;
    const key = JSON.stringify([sheet, shape]);
    if (!found.has(key)) found.set(key, []);
    found.get(key).push(location);
  }
  return [...found.values()].map((locations) => finding("deleted_reference_hidden", locations[0], BLOCKING, {
    after: state(snapshot.cells[locations[0]]), locations: locations.length > 1 ? locations : null,
  }));
}

// Port of attestory.core.lint._circular: one finding per loop; formulas that
// each use their own result, one per sheet. With iterative calculation on,
// loops are usually deliberate: worth a look.
function circularFindings(snapshot) {
  const iterative = Boolean(snapshot.iterative_calculation);
  const severity = iterative ? REVIEW : BLOCKING;
  const loops = circular(snapshot);
  // Cells in a loop that exists whichever way IF conditions go (lint._circular).
  const firm = new Set(loops.length ? circular(snapshot, false).flat() : []);
  // Each loop is classed on its own before grouping, and only loops of the
  // same class are grouped: another formula's loop never changes a loop's class.
  const onlyThroughIf = (cells) => !cells.some((cell) => firm.has(cell));
  const own = new Map();
  for (const cells of loops) {
    if (cells.length !== 1) continue;
    const throughIf = onlyThroughIf(cells);
    const key = JSON.stringify([cells[0].slice(0, cells[0].lastIndexOf("!")), throughIf]);
    if (!own.has(key)) own.set(key, [[], throughIf]);
    own.get(key)[0].push(cells[0]);
  }
  // The same loop copied down (or across): one finding, with every copy.
  const copies = new Map();
  for (const cells of loops) {
    if (cells.length < 2) continue;
    const throughIf = onlyThroughIf(cells);
    const key = JSON.stringify([loopShape(snapshot, cells), throughIf]);
    if (!copies.has(key)) copies.set(key, [[], throughIf]);
    copies.get(key)[0].push(cells);
  }
  const groups = [...[...copies.values()].map(([same, throughIf]) => [same.flat(), false, same.length, throughIf]),
    ...[...own.values()].map(([cells, throughIf]) => [cells, true, 1, throughIf])];
  const keyed = groups.map((group, i) => [lintPlace(snapshot, group[0][0]), i, group]);
  keyed.sort((a, b) => {
    for (let k = 0; k < 3; k++) if (a[0][k] !== b[0][k]) return a[0][k] - b[0][k];
    return a[1] - b[1];
  });
  // A loop only through IF branches: worth a look rather than an error.
  return keyed.map(([, , [cells, ownResult, repeats, throughIf]]) => finding(
    "circular_reference", cells[0], throughIf ? REVIEW : severity, {
      after: state(snapshot.cells[cells[0]]), locations: cells,
      sheet: ownResult || repeats > 1 ? cells[0].slice(0, cells[0].lastIndexOf("!")) : null,
      iterative, own_result: ownResult, repeats, through_if: throughIf,
    }));
}

// Port of lint._loop_shape: a loop's sheet and each cell's offset from the
// first with its formula's position-independent form, as a key.
function loopShape(snapshot, cells) {
  const sheetOf = (cell) => cell.slice(0, cell.lastIndexOf("!"));
  const sheet = sheetOf(cells[0]);
  const first = splitCellId(cells[0].slice(cells[0].lastIndexOf("!") + 1));
  if (first === null || cells.some((cell) => sheetOf(cell) !== sheet)) return JSON.stringify(["cells", ...cells]);
  const shape = [sheet];
  for (const cell of cells) {
    const pos = splitCellId(cell.slice(cell.lastIndexOf("!") + 1));
    if (pos === null) return JSON.stringify(["cells", ...cells]);
    const form = relativeForm(snapshot.cells[cell].normalized_formula || "", pos[0], pos[1], true);
    shape.push([pos[0] - first[0], pos[1] - first[1], form]);
  }
  return JSON.stringify(shape);
}

// REF001 (port of attestory.core.lint._sheets_in_text): INDIRECT reading a
// sheet named in text; renaming the sheet updates ordinary references but
// not text. One finding per sheet.
const LINT_TEXT = /"((?:[^"]|"")*)"/g;
const SHEET_IN_TEXT = /'((?:[^']|'')+)'!|([A-Za-z_\u00C0-\uFFFF][A-Za-z0-9_.\u00C0-\uFFFF]*)!/g;

function namedSheets(argument, sheets) {
  const named = [];
  for (const [, raw] of argument.matchAll(LINT_TEXT)) {
    const literal = raw.replaceAll('""', '"');
    if (literal.includes("[")) continue; // another workbook
    for (const [, quoted, plain] of literal.matchAll(SHEET_IN_TEXT)) {
      const sheet = sheets.get((quoted !== undefined ? quoted.replaceAll("''", "'") : plain).toUpperCase());
      if (sheet !== undefined && !named.includes(sheet)) named.push(sheet);
    }
  }
  return named;
}

function sheetsInText(snapshot, parsed) {
  const sheets = new Map(snapshot.sheets.map((name) => [name.toUpperCase(), name]));
  const bySheet = new Map();
  for (const [location, sheet, cell] of formulaCells(snapshot)) {
    const named = [];
    for (const [name, args] of parsed.calls(cell.formula)) {
      if (name !== "INDIRECT" || !args.length) continue;
      for (const n of namedSheets(args[0], sheets)) if (!named.includes(n)) named.push(n);
    }
    if (!named.length) continue;
    if (!bySheet.has(sheet)) bySheet.set(sheet, [[], []]);
    const [locations, allNamed] = bySheet.get(sheet);
    locations.push(location);
    for (const n of named) if (!allNamed.includes(n)) allNamed.push(n);
  }
  return [...bySheet].map(([sheet, [locations, named]]) => finding("sheet_name_in_text", locations[0], REVIEW,
    {after: state(snapshot.cells[locations[0]]), locations, references: named, sheet}));
}

// ERR009 (port of attestory.core.lint._dates_as_text): dates typed as text
// inside formulas, read by the computer's regional settings. One finding per sheet.
const DATE_TEXT = /^[ \t]*((\d{1,2})([/.-])(\d{1,2})\3(\d{4}|\d{2}))[ \t]*$/;
const DATE_COMPARISON = /^(<=|>=|<>|<|>|=)/;

function ambiguousDate(text) {
  const match = DATE_TEXT.exec(text.replace(DATE_COMPARISON, ""));
  if (match === null) return null;
  const first = Number(match[2]);
  const second = Number(match[4]);
  if (!(first >= 1 && first <= 12 && second >= 1 && second <= 12) || first === second) return null;
  return match[1];
}

function datesAsText(snapshot, parsed) {
  const bySheet = new Map();
  for (const [location, sheet, cell] of formulaCells(snapshot)) {
    if (!cell.formula.includes('"')) continue;
    const tokens = parsed.tokens(cell.formula);
    if (tokens.length === 1) continue;
    const dates = [];
    for (const token of tokens) {
      if (token.type !== T.OPERAND || token.subtype !== T.TEXT) continue;
      const date = ambiguousDate(token.value.slice(1, -1).replaceAll('""', '"'));
      if (date !== null && !dates.includes(date)) dates.push(date);
    }
    if (!dates.length) continue;
    if (!bySheet.has(sheet)) bySheet.set(sheet, [[], []]);
    const [locations, found] = bySheet.get(sheet);
    locations.push(location);
    for (const d of dates) if (!found.includes(d)) found.push(d);
  }
  return [...bySheet].map(([sheet, [locations, dates]]) => finding("date_typed_as_text", locations[0], REVIEW,
    {after: state(snapshot.cells[locations[0]]), locations, references: dates, sheet}));
}

// PERF002 (port of attestory.core.lint._whole_lines): SUMPRODUCT and array
// formulas over whole columns or rows, one finding per sheet.
// Port of attestory.core.lint._WHOLE_LINES_FINE: functions that handle a
// whole column given to them as an argument without working through every row.
const WHOLE_LINES_FINE = new Set([...["INDEX", "MATCH", "XMATCH", "VLOOKUP", "HLOOKUP", "LOOKUP", "XLOOKUP",
  "SUMIF", "SUMIFS", "COUNTIF", "COUNTIFS", "AVERAGEIF", "AVERAGEIFS", "MAXIFS", "MINIFS", "SUM", "COUNT",
  "COUNTA", "MIN", "MAX", "AVERAGE"].map((name) => `${name}(`), ...POSITION_ONLY]);

function wholeLineOperands(text) {
  let tokens;
  try { tokens = tokenize(`=${text.startsWith("=") ? text.slice(1) : text}`).filter((t) => t.type !== T.WSPACE); } catch (error) {
    if (error instanceof TokenizerError) return [];
    throw error;
  }
  const found = [];
  const calls = []; // the enclosing functions, innermost last
  tokens.forEach((token, index) => {
    if (token.subtype === T.OPEN && (token.type === T.FUNC || token.type === T.PAREN)) {
      let name = null;
      if (token.type === T.FUNC) {
        name = token.value.toUpperCase();
        if (name.startsWith("_XLFN.")) name = name.slice(6);
        if (name.startsWith("_XLWS.")) name = name.slice(6);
      }
      calls.push(name);
      return;
    }
    if (token.subtype === T.CLOSE && (token.type === T.FUNC || token.type === T.PAREN)) { calls.pop(); return; }
    if (token.type !== T.OPERAND || token.subtype !== T.RANGE) return;
    const split = splitOperand(token.value);
    const parsed = split ? parseReference(split[1]) : null;
    if (!parsed || (parsed[0][0] !== "col" && parsed[0][0] !== "row") || found.includes(token.value)) return;
    const before = tokens[index - 1];
    const after = tokens[index + 1];
    const whole = before !== undefined && ((before.subtype === T.OPEN && before.type === T.FUNC) || before.type === T.SEP)
      && after !== undefined && ((after.subtype === T.CLOSE && after.type === T.FUNC) || after.type === T.SEP);
    if (whole && calls.length && WHOLE_LINES_FINE.has(calls[calls.length - 1])) return;
    found.push(token.value);
  });
  return found;
}

function wholeLines(snapshot, parsed) {
  const bySheet = new Map();
  for (const [location, sheet, cell] of formulaCells(snapshot)) {
    const texts = cell.formula_kind === "array" ? [cell.formula]
      : parsed.calls(cell.formula).filter(([name]) => name === "SUMPRODUCT").flatMap(([, args]) => args);
    const found = texts.flatMap((text) => wholeLineOperands(text));
    if (!found.length) continue;
    if (!bySheet.has(sheet)) bySheet.set(sheet, [[], []]);
    const [locations, ranges] = bySheet.get(sheet);
    locations.push(location);
    for (const r of found) if (!ranges.includes(r)) ranges.push(r);
  }
  return [...bySheet].map(([sheet, [locations, ranges]]) => finding("whole_line_in_array", locations[0], INFO,
    {after: state(snapshot.cells[locations[0]]), locations, references: ranges, sheet}));
}

// COMP001 (port of attestory.core.lint._recent_functions): one finding per sheet.
function recentFunctions(snapshot, parsed) {
  const bySheet = new Map();
  for (const [location, sheet, cell] of formulaCells(snapshot)) {
    const used = parsed.callsAsWritten(cell.formula).map(([name]) => name).filter((name) => RECENT_FUNCTIONS.has(name));
    if (!used.length) continue;
    if (!bySheet.has(sheet)) bySheet.set(sheet, [[], []]);
    const [locations, functions] = bySheet.get(sheet);
    locations.push(location);
    for (const name of used) if (!functions.includes(name)) functions.push(name);
  }
  return [...bySheet].map(([sheet, [locations, functions]]) => {
    const version = functions.map((name) => RECENT_FUNCTIONS.get(name))
      .reduce((a, b) => (VERSIONS.indexOf(b) > VERSIONS.indexOf(a) ? b : a));
    return finding("recent_function", locations[0], INFO,
      {after: state(snapshot.cells[locations[0]]), locations, references: functions, sheet, version});
  });
}

// CALC001 (port of attestory.core.lint._not_saved): one finding per sheet.
function notSaved(snapshot) {
  const bySheet = new Map();
  for (const [location, cell] of Object.entries(snapshot.cells)) {
    if (!isUncalculated(cell)) continue;
    const sheet = location.slice(0, location.lastIndexOf("!"));
    if (!bySheet.has(sheet)) bySheet.set(sheet, []);
    bySheet.get(sheet).push(location);
  }
  return [...bySheet].map(([sheet, locations]) => finding("result_not_saved", locations[0], INFO,
    {after: state(snapshot.cells[locations[0]]), locations, sheet}));
}

// ERR005
const APPROXIMATE = new Map([
  ["VLOOKUP", [1, 3, new Set(["", "TRUE", "1"]), new Set()]],
  ["HLOOKUP", [1, 3, new Set(["", "TRUE", "1"]), new Set()]],
  ["MATCH", [1, 2, new Set(["", "1", "TRUE"]), new Set(["-1"])]],  // TRUE is read as 1
  ["LOOKUP", [1, null, new Set([""]), new Set()]],
]);
const ISO_MOMENT = /^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2})(?::(\d{2})(?:\.(\d+))?)?)?$/;
const ISO_CLOCK = /^(\d{2}):(\d{2})(?::(\d{2})(?:\.(\d+))?)?$/;

// Port of attestory.core.lint._serial: the number Excel stores for a
// date-formatted cell, in the workbook's date system (the inverse of fromExcel).
function excelSerial(iso, date1904 = false) {
  const fraction = (digits) => (digits ? Number(`0.${digits}`) : 0);
  let m = ISO_MOMENT.exec(iso);
  if (m) {
    const ms = Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]), Number(m[4] || 0), Number(m[5] || 0), Number(m[6] || 0));
    const epoch = date1904 ? Date.UTC(1904, 0, 1) : Date.UTC(1899, 11, 30);
    const days = (ms - epoch) / 86400000 + fraction(m[7]) / 86400;
    // fromExcel reads 1900-system serials below 60 a day later: take it back.
    return !date1904 && days < 61 ? days - 1 : days;
  }
  m = ISO_CLOCK.exec(iso);
  if (m) return (Number(m[1]) * 3600 + Number(m[2]) * 60 + Number(m[3] || 0) + fraction(m[4])) / 86400;
  return null;
}

function orderKey(cell, date1904 = false) {
  if (cell.value_type === "number") return [0, cell.value];
  if (cell.value_type === "date") {
    const serial = excelSerial(String(cell.value), date1904);
    return serial === null ? null : [0, serial];
  }
  if (cell.value_type === "text") return [1, String(cell.value).toLowerCase()];
  if (cell.value_type === "bool") return [2, Boolean(cell.value)];
  return null;
}

const keyCompare = (a, b) => (a[0] !== b[0] ? a[0] - b[0] : a[1] < b[1] ? -1 : a[1] > b[1] ? 1 : 0);

function lookupLine(cells, axis, fixed, start, end, date1904 = false) {
  const found = [];
  for (const [position, cell] of cells.values()) {
    const [col, row] = position;
    if (axis === "column" ? col === fixed && start <= row && row <= end : row === fixed && start <= col && col <= end) {
      found.push([position, cell]);
    }
  }
  found.sort(([a], [b]) => (axis === "column" ? a[1] - b[1] : a[0] - b[0] || a[1] - b[1]));
  return found.map(([position, cell]) => [position, orderKey(cell, date1904)]).filter(([, key]) => key !== null);
}

function outOfOrder(keys, descending) {
  for (let i = 1; i < keys.length; i++) {
    const c = keyCompare(keys[i], keys[i - 1]);
    if (descending ? c > 0 : c < 0) return i;
  }
  return null;
}

// Lookups on one sheet into the same table with the same function and order
// are one finding (lint._approximate_lookups). Every lookup in a formula is
// checked; the findings come out in the same order however it's written.
function approximateLookupsOf(snapshot, grid, parsed) {
  const found = new Map();
  const lines = new Map();
  for (const [location, sheet, cell] of formulaCells(snapshot)) {
    for (const [name, args] of parsed.calls(cell.formula)) {
      if (!APPROXIMATE.has(name)) continue;
      const [data, modeAt, ascending, descending] = APPROXIMATE.get(name);
      if (modeAt !== null && modeAt < args.length && !args[modeAt].trim()) continue;
      const mode = modeAt !== null ? argumentAt(args, modeAt) : "";
      if (!(ascending.has(mode) || descending.has(mode)) || data >= args.length) continue;
      const area = lintArea(unwrapped(args[data]), sheet, snapshot);
      if (area === null) continue;
      const [dataSheet, [c1, r1, c2, r2]] = area;
      let key;
      if (name === "VLOOKUP" || ((name === "MATCH" || name === "LOOKUP") && c1 === c2)) key = [dataSheet, "column", c1, r1, r2];
      else if (name === "HLOOKUP" || ((name === "MATCH" || name === "LOOKUP") && r1 === r2)) key = [dataSheet, "row", r1, c1, c2];
      else continue;
      const id = JSON.stringify(key);
      if (!lines.has(id)) lines.set(id, lookupLine(grid.get(dataSheet) || new Map(), ...key.slice(1), Boolean(snapshot.date1904)));
      const keyed = lines.get(id);
      const descend = descending.has(mode);
      if (outOfOrder(keyed.map(([, k]) => k), descend) === null) continue;
      const order = descend ? "descending" : "ascending";
      const wanted = lookupType(args.length ? args[0] : "", sheet, snapshot);
      const [kind, keyType, [before, after], otherAt] = lookupClass(keyed, descend, wanted);
      const pair = [cellLocation(dataSheet, before), cellLocation(dataSheet, after)];
      const others = otherAt.map((pos) => cellLocation(dataSheet, pos));
      const header = kind === "heading" ? String(grid.get(dataSheet).get(at(...keyed[0][0]))[1].value) : null;
      const breaks = keyBreaks(dataSheet, keyed, descend);
      const group = JSON.stringify([sheet, key, name, order, kind, keyType]);
      if (!found.has(group)) found.set(group, {key, kind, keyType, copies: []});
      const copies = found.get(group).copies;
      // The same lookup again in this formula: already listed.
      if (!copies.length || copies[copies.length - 1][0] !== location) {
        copies.push([location, cell, args[data], pair, name, order, header, breaks, others]);
      }
    }
  }
  const sheets = new Map(snapshot.sheets.map((name, index) => [name, index]));
  const where = (location) => {
    const bang = location.lastIndexOf("!");
    const [col, row] = splitCellId(location.slice(bang + 1)) || [0, 0];
    const sheet = location.slice(0, bang);
    return [sheets.has(sheet) ? sheets.get(sheet) : sheets.size, row, col];
  };
  const kinds = {unsorted: 0, heading: 1, mixed: 2};
  const place = ({key: [dataSheet, ...line], kind, keyType, copies}) => [
    ...where(copies[0][0]), sheets.has(dataSheet) ? sheets.get(dataSheet) : sheets.size, ...line, copies[0][4], copies[0][5],
    kinds[kind], keyType === null ? "" : String(keyType),
  ];
  const compare = (a, b) => {
    for (let i = 0; i < a.length; i++) if (a[i] !== b[i]) return a[i] < b[i] ? -1 : 1;
    return 0;
  };
  const groups = [...found.values()].map((group) => [place(group), group]);
  return groups.sort((a, b) => compare(a[0], b[0])).map(([, {kind, keyType, copies}]) => {
    const [location, cell, range, pair, name, order, header, breaks, others] = copies[0];
    // Keys of the lookup's type out of order: an error. Only other types out of
    // Excel's order: worth a look (lint._approximate_lookups).
    const f = finding("lookup_on_unsorted_data", location, kind === "unsorted" ? BLOCKING : REVIEW, {
      after: state(cell), range, references: pair, function: name, detail: order, header,
      locations: copies.length > 1 ? copies.map((c) => c[0]) : null,
      key_type: keyType === null ? null : KEY_TYPES[keyType], others, lookup_class: kind,
      other_types: [...new Set(others.map((loc) => KEY_TYPES[orderKey(snapshot.cells[loc], Boolean(snapshot.date1904))[0]]))].sort(),
      numbers_as_text: others.length > 0 && others.every((loc) => looksNumeric(snapshot.cells[loc].value)),
    });
    // Every place the keys go out of order, not only the first.
    EVIDENCE.set(f, evidence([name, order], breaks));
    return f;
  });
}

// Port of lint._breaks: each pair of neighbouring keys out of order.
function keyBreaks(sheet, keyed, descending) {
  const found = [];
  for (let i = 1; i < keyed.length; i++) {
    const c = keyCompare(keyed[i][1], keyed[i - 1][1]);
    if (descending ? c > 0 : c < 0) {
      found.push(JSON.stringify([cellLocation(sheet, keyed[i - 1][0]), cellLocation(sheet, keyed[i][0])]));
    }
  }
  return found;
}

const KEY_TYPES = {0: "number", 1: "text", 2: "boolean"};
const NUMBER_LITERAL = /^[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?$/;

// Port of lint._lookup_type: the type of the value a lookup looks up (0 number
// or date, 1 text, 2 TRUE/FALSE) when the formula shows it; null otherwise.
function lookupType(argument, sheet, snapshot) {
  const text = argument.trim();
  const logical = logicalLiteral(text);
  if (logical === "TRUE" || logical === "FALSE") return 2;
  if (text.length >= 2 && text[0] === '"' && text[text.length - 1] === '"') return 1;
  if (NUMBER_LITERAL.test(text)) return 0;
  const area = text ? lintArea(text, sheet, snapshot) : null;
  if (area === null || area[1][0] !== area[1][2] || area[1][1] !== area[1][3]) return null;
  const cell = snapshot.cells[cellLocation(area[0], area[1].slice(0, 2))];
  const key = cell === undefined ? null : orderKey(cell, Boolean(snapshot.date1904));
  return key === null ? null : key[0];
}

// Port of lint._lookup_class: [kind, key type, pair of positions, positions of
// keys of other types]. The order that counts is among the keys of the lookup
// value's type (or the keys' main type when it can't be told).
function lookupClass(keyed, descending, wanted) {
  const keys = keyed.map(([, k]) => k);
  let wrong = outOfOrder(keys, descending);
  const first = [keyed[wrong - 1][0], keyed[wrong][0]];
  if (wanted === null) {
    const counts = new Map();
    for (const k of keys) counts.set(k[0], (counts.get(k[0]) || 0) + 1);
    const most = Math.max(...counts.values());
    const leaders = [...counts].filter(([, count]) => count === most).map(([kind]) => kind);
    wanted = leaders.length === 1 ? leaders[0] : null;
  }
  if (wanted === null) return ["mixed", null, first, []];
  const same = keyed.filter(([, k]) => k[0] === wanted);
  wrong = outOfOrder(same.map(([, k]) => k), descending);
  if (wrong !== null) return ["unsorted", wanted, [same[wrong - 1][0], same[wrong][0]], []];
  const others = [];
  keyed.forEach(([, k], index) => { if (k[0] !== wanted) others.push(index); });
  const onTop = others.every((index, i) => index === i);
  const text = others.every((index) => keyed[index][1][0] === 1 && !looksNumeric(keyed[index][1][1]));
  return [onTop && text ? "heading" : "mixed", wanted, first, others.map((index) => keyed[index][0])];
}

// STR001
// Whether a normalized formula reads no cell or name: no range operand
// (lint's not range_operands(...)).
function readsNothing(normFormula) {
  const [tokens] = formulaTokens(normFormula);
  return !(tokens || []).some((t) => t.type === T.OPERAND && t.subtype === T.RANGE);
}

// Port of lint._starts_a_run: the cell starts (or ends) a run of its own
// formula that the neighbours' pattern doesn't come back after.
function startsARun(cells, cache, position, neighbours, own, pattern) {
  const axis = neighbours[0][1] === position[1] ? 0 : 1;
  const sides = new Set(neighbours.map((pos) => Math.sign(pos[axis] - position[axis])));
  if (sides.size !== 1) return false;
  const step = [0, 0];
  step[axis] = -[...sides][0];
  let pos = [position[0] + step[0], position[1] + step[1]];
  if (!cells.has(at(...pos)) || formAt(cells, pos, cache) !== own) return false;
  while (cells.has(at(...pos)) && formAt(cells, pos, cache) === own) pos = [pos[0] + step[0], pos[1] + step[1]];
  return !(cells.has(at(...pos)) && plainSpelling(formAt(cells, pos, cache)) === plainSpelling(pattern));
}

// Port of lint._alternates: the line alternates two formulas (the cell two
// or four away has the cell's form, the one just before it a different form).
function alternates(cells, cache, position, neighbours, own) {
  const axis = neighbours[0][1] === position[1] ? 0 : 1;
  const plain = plainSpelling(own);
  return [-1, 1].some((side) => [2, 4].some((distance) => {
    const near = [...position];
    const far = [...position];
    near[axis] += side * (distance - 1);
    far[axis] += side * distance;
    if (!(cells.has(at(...near)) && cells.has(at(...far))
      && plainSpelling(formAt(cells, far, cache)) === plain
      && plainSpelling(formAt(cells, near, cache)) !== plain)) return false;
    if (distance !== 4) return true;
    // Four away: the cells one and two away must differ, or the three between
    // are one run of another formula (an exception every fourth row).
    const one = [...position];
    const two = [...position];
    one[axis] += side;
    two[axis] += 2 * side;
    return cells.has(at(...one)) && cells.has(at(...two))
      && plainSpelling(formAt(cells, one, cache)) !== plainSpelling(formAt(cells, two, cache));
  }));
}

// The unit step along the line the neighbours set the pattern on.
function axisStep(position, neighbours) {
  return neighbours[0][0] === position[0] ? [0, 1] : [1, 0];
}

// Whether pos comes after position along step.
function ahead(position, pos, step) {
  return (pos[0] - position[0]) * step[0] + (pos[1] - position[1]) * step[1] > 0;
}

// Port of lint._reads_previous: the form reads the cell just before it on
// the line, on its own sheet and on its own, not as a corner of a range.
function readsPrevious(form, step) {
  const previous = `R[${-step[1]}]C[${-step[0]}]`.replace(/[[\]-]/g, "\\$&");
  return new RegExp(`(?:^|[^!\\]\\w:])${previous}(?![\\w:])`).test(form);
}

// Port of lint._seeds_a_series: the cell starts a series whose formulas
// read the cell before them; the neighbours all follow it, and the cell
// before it is not part of the series.
function seedsASeries(cells, cache, position, neighbours, pattern) {
  const step = axisStep(position, neighbours);
  if (!neighbours.every((pos) => ahead(position, pos, step)) || !readsPrevious(pattern, step)) return false;
  const before = [position[0] - step[0], position[1] - step[1]];
  return !(cells.has(at(...before)) && plainSpelling(formAt(cells, before, cache)) === plainSpelling(pattern));
}

// Preserve the prefix instead of using lookbehind (older macOS WebKit).
// A typed number in a position-independent form: not part of R[-1]C[0] or R3C2.
const SERIES_NUMBER = /(^|[^\w[.-])\d+(?:\.\d+)?(?![\w\].])/g;

// Port of lint._date_step: a date in a series of dates (each reads the date
// before it) that steps by another number of days; the formulas differ only
// in their typed numbers.
function dateStep(cell, own, pattern, position, neighbours) {
  if (cell.value_type !== "date") return false;
  const step = axisStep(position, neighbours);
  if (!(readsPrevious(own, step) && readsPrevious(pattern, step))) return false;
  return plainSpelling(own).replace(SERIES_NUMBER, "$1#") === plainSpelling(pattern).replace(SERIES_NUMBER, "$1#");
}

// Port of lint._follows_past_gap: on the side away from the neighbours, the
// next formula past one blank cell has the cell's form.
function followsPastGap(snapshot, sheet, cells, cache, position, neighbours, own) {
  const step = axisStep(position, neighbours);
  const sides = new Set(neighbours.map((pos) => ahead(position, pos, step)));
  if (sides.size !== 1) return false;
  const away = [...sides][0] ? -1 : 1;
  const gap = [position[0] + away * step[0], position[1] + away * step[1]];
  if (cells.has(at(...gap)) || Math.min(...gap) < 1
    || Object.hasOwn(snapshot.cells, `${sheet}!${columnLetter(gap[0])}${gap[1]}`)) return false;
  const pos = [gap[0] + away * step[0], gap[1] + away * step[1]];
  return cells.has(at(...pos)) && formAt(cells, pos, cache) === own;
}

// Port of lint._line_breaks_too: the next formula across (past one blank
// spacer) breaks the pattern of the cells across from the cell's own
// neighbours, and isn't excused there: the whole line differs.
function lineBreaksToo(snapshot, sheet, cells, cache, position, [dc, dr], neighbours) {
  let pos = [position[0] + dc, position[1] + dr];
  if (!cells.has(at(...pos))) {
    if (Math.min(...pos) < 1 || Object.hasOwn(snapshot.cells, `${sheet}!${columnLetter(pos[0])}${pos[1]}`)) return false;
    pos = [pos[0] + dc, pos[1] + dr];
  }
  if (!cells.has(at(...pos))) return false;
  const theirs = inconsistency(cells, sheet, pos, cells.get(at(...pos)), cache);
  if (theirs === null) return false;
  const other = formAt(cells, pos, cache);
  if (startsARun(cells, cache, pos, theirs[1], other, theirs[0]) || alternates(cells, cache, pos, theirs[1], other)) {
    return false;
  }
  const shift = [pos[0] - position[0], pos[1] - position[1]];
  const order = (a, b) => a[0] - b[0] || a[1] - b[1];
  const mine = neighbours.map((n) => [n[0] + shift[0], n[1] + shift[1]]).sort(order);
  const theirsSorted = [...theirs[1]].sort(order);
  return mine.length === theirsSorted.length && mine.every((n, i) => n[0] === theirsSorted[i][0] && n[1] === theirsSorted[i][1]);
}

function closeEdit(expected, actual) {
  if (Math.max(expected.length, actual.length) > 64) return true;
  const scores = new Array(actual.length + 1).fill(0);
  for (const left of expected) {
    let previous = 0;
    for (let i = 1; i <= actual.length; i++) {
      const right = actual[i - 1], old = scores[i];
      const match = left.type === right.type && left.subtype === right.subtype && left.value === right.value;
      scores[i] = match ? previous + 1 : Math.max(old, scores[i - 1]);
      previous = old;
    }
  }
  return 10 * scores[actual.length] >= 3 * (expected.length + actual.length);
}

function loneSlip(left, right) {
  const ref = t => t.value.replaceAll("$", "").toUpperCase();
  const mine = new Set(right.filter(t => t.subtype === T.RANGE).map(ref));
  const theirs = new Set(left.filter(t => t.subtype === T.RANGE).map(ref));
  if (mine.size && mine.size < theirs.size && [...mine].every(r => theirs.has(r))) return true;
  if (right.some(t => t.subtype === T.NUMBER && Number(t.value) >= 1000 && left.every(u => u.value !== t.value))) return true;
  if (left.length === 1 && right.length === 1 && left[0].subtype === T.RANGE && right[0].subtype === T.RANGE) {
    const split = t => { const r = ref(t), i = r.lastIndexOf("!"); return [r.slice(0, Math.max(i, 0)), splitCellId(r.slice(i + 1))]; };
    const [sheet, a] = split(left[0]), [otherSheet, b] = split(right[0]);
    return sheet === otherSheet && a !== null && b !== null && Math.abs(a[0] - b[0]) + Math.abs(a[1] - b[1]) === 1;
  }
  return false;
}

function shortPattern(expected, actual, cells, cache, [x, y], neighbours, pattern) {
  const left = plainTokens(expected), right = plainTokens(actual);
  if (!left?.length || !right?.length) return true;
  if (!right.some(t => t.subtype === T.RANGE)) {
    return !["0", "NA()", "TRUE()", "FALSE()", "TRUE", "FALSE"].includes(plainSpelling(actual.slice(1).toUpperCase()));
  }
  if (loneSlip(left, right)) return true;
  function link(t) {
    if (t.subtype !== T.RANGE) return false;
    const parsed = parseReference(t.value.slice(t.value.lastIndexOf("!") + 1));
    return parsed?.length === 1 && parsed[0][0] === "cell";
  }
  const longRun = neighbours.some(([col, row]) => {
    const dx = col - x, dy = row - y;
    if (Math.abs(dx) + Math.abs(dy) !== 1) return false;
    const third = [x + 3 * dx, y + 3 * dy];
    return neighbours.some(([c, r]) => c === x + 2 * dx && r === y + 2 * dy) &&
      cells.has(at(...third)) && formAt(cells, third, cache) === pattern;
  });
  if (left.length !== 1 || !link(left[0])) {
    if (longRun && (right.length > 1 || left.some(t => t.value === right[0].value))) return true;
    if (closeEdit(left, right)) return true;
    const [a, b] = neighbours.map(([c, r]) => [2 * c - x, 2 * r - y]);
    return a[0] + b[0] === 2 * x && a[1] + b[1] === 2 * y && cells.has(at(...a)) && cells.has(at(...b)) &&
      formAt(cells, a, cache) === formAt(cells, b, cache);
  }
  if (left[0].value.includes("$") && right.some(t => t.value === "*")) return true;
  if (!link(right[0]) || !(right.length === 1 ||
      (right.length === 3 && ["+", "-"].includes(right[1].value) && right[2].subtype === T.NUMBER))) return false;
  return longRun;
}

function brokenPatterns(snapshot) {
  const grid = formulaGrid(snapshot.cells);
  const forms = new Map();
  const empty = new Map();
  const breaks = new Map();
  for (const [location, sheet, cell] of formulaCells(snapshot)) {
    const ref = location.slice(location.lastIndexOf("!") + 1);
    const position = splitCellId(ref);
    if (position === null || !cell.normalized_formula) continue;
    const cells = grid.get(sheet) || empty;
    if (!forms.has(sheet)) forms.set(sheet, new Map());
    const cache = forms.get(sheet);
    const mismatch = inconsistency(cells, sheet, position, cell, cache);
    if (mismatch === null) continue;
    const [pattern, neighbours] = mismatch;
    const across = neighbours[0][1] === position[1] ? [[0, -1], [0, 1]] : [[-1, 0], [1, 0]];
    const own = cache.get(at(...position));
    // The next formula cell across: the adjacent one, or the one after it
    // past a blank spacer row or column.
    if (across.some(([dc, dr]) => {
      let pos = [position[0] + dc, position[1] + dr];
      if (!cells.has(at(...pos))) {
        if (Math.min(...pos) < 1 || Object.hasOwn(snapshot.cells, `${sheet}!${columnLetter(pos[0])}${pos[1]}`)) return false;
        pos = [pos[0] + dc, pos[1] + dr];
      }
      return cells.has(at(...pos)) && formAt(cells, pos, cache) === own;
    })) continue;
    if (startsARun(cells, cache, position, neighbours, own, pattern)) continue;
    if (alternates(cells, cache, position, neighbours, own)) continue;
    if (seedsASeries(cells, cache, position, neighbours, pattern)) continue;
    if (dateStep(cell, own, pattern, position, neighbours)) continue;
    if (followsPastGap(snapshot, sheet, cells, cache, position, neighbours, own)) continue;
    if (across.some((step) => lineBreaksToo(snapshot, sheet, cells, cache, position, step, neighbours))) continue;
    const distance = (pos) => Math.abs(pos[0] - position[0]) + Math.abs(pos[1] - position[1]);
    const nearest = neighbours.reduce((best, pos) => (distance(pos) < distance(best) ? pos : best));
    const origin = `${columnLetter(nearest[0])}${nearest[1]}`;
    let expected;
    try { expected = translateFormula(snapshot.cells[`${sheet}!${origin}`].formula, origin, ref); } catch (error) {
      if (error instanceof TokenizerError || error instanceof TranslatorError) continue;
      throw error;
    }
    if (expected.toUpperCase().includes("#REF!") || samePatternInputs(normalizeFormula(expected), cell.normalized_formula, sheet, snapshot.cells)) continue;
    // Typed values written as formulas (=24000/4 beside =0/4): no pattern to copy.
    if (readsNothing(cell.normalized_formula) && readsNothing(normalizeFormula(expected))) continue;
    if (neighbours.length === 2 && !shortPattern(expected, cell.formula, cells, cache, position, neighbours, pattern)) continue;
    const [dropped, numbers] = replacedReferences(normalizeFormula(expected), cell.normalized_formula);
    const key = JSON.stringify([sheet, dropped.length > 0, own,
      relativeForm(normalizeFormula(expected), ...position, true), dropped, numbers]);
    if (!breaks.has(key)) breaks.set(key, {sheet, cells: []});
    breaks.get(key).cells.push({location, cell, expected, neighbours, dropped, numbers});
  }
  // Port of attestory.core.lint._broken_patterns: cells that break their
  // pattern the same way are one finding; a workbook can have hundreds.
  const out = [];
  for (const {sheet, cells: group} of breaks.values()) {
    const {location, cell, expected, neighbours, dropped, numbers} = group[0];
    const data = {after: state(cell), expected, range: cellsText(neighbours)};
    if (dropped.length) data.references = asWritten(dropped, expected);
    if (numbers.length) data.constants = numbers;
    if (group.length > 1) {
      data.locations = group.map((item) => item.location);
      data.sheet = sheet;
    }
    // Always to review on its own: a typed number may be a deliberate
    // exception. Compare blocks it only when an edit made the swap.
    out.push(finding("inconsistent_with_neighbours", location, REVIEW, data));
  }
  return out;
}

// STR002
function textNumbers(snapshot, grid) {
  const out = [];
  for (const [sheet, cells] of grid) {
    const columns = new Map();
    for (const [position, cell] of cells.values()) {
      tick();
      if (!columns.has(position[0])) columns.set(position[0], []);
      columns.get(position[0]).push([position, cell]);
    }
    for (const [, column] of [...columns].sort((a, b) => a[0] - b[0])) {
      const numbers = column.filter(([, c]) => c.value_type === "number").length;
      let texts = column.filter(([, c]) => {
        if (c.formula || c.value_type !== "text" || !looksNumeric(c.value)) return false;
        const text = String(c.value).trim();
        return !(text.startsWith("0") && text.length > 1 && /^\p{Nd}$/u.test(text.slice(1, 2)));
      }).map(([position]) => position);
      // Whether the column is mostly numbers counts every such text cell;
      // those set apart from the numbers are then not reported.
      if (texts.length && numbers >= 3 && numbers >= 2 * texts.length) {
        const blocks = blocksWithNumbers(column);
        texts = texts.filter((p) => blocks.get(p[1]));
      }
      if (texts.length && numbers >= 3 && numbers >= 2 * texts.length) {
        texts.sort((a, b) => a[1] - b[1]);
        out.push(finding("numbers_stored_as_text", cellLocation(sheet, texts[0]), REVIEW, {
          after: state(snapshot.cells[cellLocation(sheet, texts[0])]),
          locations: texts.map((p) => cellLocation(sheet, p)),
        }));
      }
    }
  }
  return out;
}

// Port of lint._blocks_with_numbers: for each row of a column's cells,
// whether its unbroken run of cells holds a number.
function blocksWithNumbers(column) {
  const rows = column.map(([p, c]) => [p[1], c.value_type === "number"]).sort((a, b) => a[0] - b[0]);
  const out = new Map();
  let run = [];
  let hasNumber = false;
  rows.forEach(([row, isNumber], index) => {
    if (run.length && row !== run[run.length - 1] + 1) {
      for (const r of run) out.set(r, hasNumber);
      run = [];
      hasNumber = false;
    }
    run.push(row);
    hasNumber = hasNumber || isNumber;
    if (index === rows.length - 1) for (const r of run) out.set(r, hasNumber);
  });
  return out;
}

// STR003 (port of attestory.core.lint._totals_short): column totals
// =SUM(Xa:Xb) that stop one or two rows short of the total, where the rows
// between hold typed numbers, or formulas built like the last row it adds up.
// Not: a neighbour total with the same formula (the layout), other formulas
// between (a subtotal or another kind of line), cells another formula adds up,
// a cell between holding the sum of the numbers above it, ranges under three rows.
const COLUMN_SUM = /^SUM\(\$?([A-Z]{1,3})\$?(\d+):\$?([A-Z]{1,3})\$?(\d+)\)$/;
const numberText = (value) => String(Number(value));  // 480, not 480.0 (lint._number_text)

// Port of lint._holds_total_above: whether the cell holds the sum of the
// unbroken run of two or more numbers right above it (a total pasted as a value).
function holdsTotalAbove(cells, col, row) {
  const cellAt = (c, r) => (cells.get(at(c, r)) || [null, null])[1];
  const cell = cellAt(col, row);
  if (!cell || cell.value_type !== "number" || Number(cell.value) === 0) return false;
  const above = [];
  for (let r = row - 1; cellAt(col, r) && cellAt(col, r).value_type === "number"; r--) above.push(Number(cellAt(col, r).value));
  if (above.length < 2) return false;
  // Port of math.isclose(value, total, rel_tol=1e-9, abs_tol=0.005).
  const value = Number(cell.value);
  const total = above.reduce((sum, v) => sum + v, 0);
  return Math.abs(value - total) <= Math.max(1e-9 * Math.max(Math.abs(value), Math.abs(total)), 0.005);
}

function totalsShort(snapshot, grid) {
  const summed = new Map();  // sheet -> [[location, box]] other formulas add up
  for (const [location, sheet, cell] of formulaCells(snapshot)) {
    if (!cell.formula.toUpperCase().includes("SUM")) continue;
    for (const [, rangeSheet, box] of summedRanges(inlineLet(cell.formula), sheet)) {
      if (!summed.has(rangeSheet)) summed.set(rangeSheet, []);
      summed.get(rangeSheet).push([location, box]);
    }
  }
  const out = [];
  for (const [location, sheet, cell] of formulaCells(snapshot)) {
    const read = asRead(cell);
    const match = COLUMN_SUM.exec(read || "");
    if (!match || match[1] !== match[3]) continue;
    const [col, row] = splitCellId(location.slice(location.lastIndexOf("!") + 1));
    const first = Number(match[2]);
    const last = Number(match[4]);
    if (columnIndex(match[1]) !== col || !(row - 1 - last >= 1 && row - 1 - last <= 2) || last - first < 2) continue;
    const cells = grid.get(sheet) || new Map();
    const cellAt = (c, r) => (cells.get(at(c, r)) || [null, null])[1];
    const gap = [];
    for (let r = last + 1; r < row; r++) gap.push([col, r]);
    if (![...gap, [col, last]].every(([c, r]) => cellAt(c, r) && cellAt(c, r).value_type === "number")) continue;
    // Port of lint._lines_like: formulas between count when built like the last row summed.
    const formOf = (c, r) => {
      const found = cellAt(c, r);
      return found && found.formula && found.normalized_formula ? relativeForm(found.normalized_formula, c, r, true) : null;
    };
    const lastForm = formOf(col, last);
    const likeLast = lastForm !== null && gap.every(([c, r]) => formOf(c, r) === lastForm);
    if (gap.some(([c, r]) => cellAt(c, r).formula) && !likeLast) continue;  // a subtotal or another kind of line
    const own = relativeForm(read, col, row, true);
    if ([-1, 1].some((step) => {
      const neighbour = cellAt(col + step, row);
      return neighbour && neighbour.normalized_formula && relativeForm(asRead(neighbour), col + step, row, true) === own;
    })) continue;
    const boxes = summed.get(sheet.toUpperCase()) || [];
    if (gap.some(([c, r]) => boxes.some(([other, [c1, r1, c2, r2]]) => other !== location && c1 <= c && c <= c2 && r1 <= r && r <= r2))) continue;
    if (gap.some(([c, r]) => holdsTotalAbove(cells, c, r))) continue;  // a total of the rows above
    const values = gap.map(([c, r]) => cellAt(c, r).value);
    out.push(finding("total_leaves_out_above", location, values.some((v) => Number(v) !== 0) ? REVIEW : INFO, {
      after: state(cell), range: `${match[1]}${first}:${match[1]}${last}`,
      references: gap.map((p) => cellLocation(sheet, p)), constants: values.map(numberText),
    }));
  }
  const keyed = out.map((f, i) => [lintPlace(snapshot, f.location), i, f]);
  keyed.sort((a, b) => {
    for (let k = 0; k < 3; k++) if (a[0][k] !== b[0][k]) return a[0][k] - b[0][k];
    return a[1] - b[1];
  });
  return keyed.map(([, , f]) => f);
}

// STR004 (port of attestory.core.lint._repeated_numbers): the same number
// typed into formulas built three or more different ways on one sheet. One
// finding per sheet and number, worth a look: it may be a fixed constant.
const UNIT_NUMBERS = new Set([
  "3", "4", "5", "6", "7", "8", "9", "10", "0.5",
  "365.25", "366", "360", "52", "24", "60", "3600", "28", "29", "30", "31", "90", "91", "92", "180",
  "181", "182", "183", "10000", "100000", "1000000000", "0.01", "0.001", "0.0001", "0.00001",
]);
const POSITIONAL = new Set([
  "VLOOKUP|2", "VLOOKUP|3", "HLOOKUP|2", "HLOOKUP|3", "INDEX|1", "INDEX|2", "MATCH|2", "ROUND|1",
  "ROUNDUP|1", "ROUNDDOWN|1", "OFFSET|1", "OFFSET|2", "OFFSET|3", "OFFSET|4", "CHOOSE|0", "LEFT|1",
  "RIGHT|1", "MID|1", "MID|2", "DATE|0", "DATE|1", "DATE|2", "WEEKDAY|1", "TEXT|1", "FIXED|1", "LARGE|1",
  "SMALL|1", "EDATE|1", "EOMONTH|1", "SUBTOTAL|0", "REPT|1", "PERCENTILE|1",
]);
const DATE_PARTS = ["MONTH(", "DAY(", "WEEKDAY(", "YEAR(", "HOUR(", "MINUTE(", "QUARTER("];

// Port of lint._quantities: numbers typed as quantities next to cell references.
function quantities(tokens, upper) {
  if (!tokens.some((t) => t.type === T.OPERAND && t.subtype === T.RANGE)) return [];
  const dateParts = DATE_PARTS.some((part) => upper.includes(part));
  const found = [];
  const stack = [];
  tokens.forEach((token, index) => {
    if (token.type === T.FUNC && token.subtype === T.OPEN) {
      let name = token.value.slice(0, -1).toUpperCase();
      if (name.startsWith("_XLFN.")) name = name.slice(6);
      stack.push([name, 0]);
    } else if ((token.type === T.FUNC || token.type === T.PAREN) && token.subtype === T.CLOSE) {
      stack.pop();
    } else if (token.type === T.PAREN && token.subtype === T.OPEN) {
      stack.push([null, 0]);
    } else if (token.type === T.SEP && token.subtype === T.ARG) {
      if (stack.length) stack[stack.length - 1][1] += 1;
    } else if (token.type === T.OPERAND && token.subtype === T.NUMBER) {
      const value = token.value;
      if (ORDINARY_NUMBERS.has(value) || UNIT_NUMBERS.has(value)) return;
      if (/^\d+$/.test(value) && ((Number(value) >= 1900 && Number(value) <= 2100) || (dateParts && Number(value) <= 31))) return;
      const before = index ? tokens[index - 1] : null;
      const after = index + 1 < tokens.length ? tokens[index + 1] : null;
      const whole = before !== null && ((before.type === T.FUNC && before.subtype === T.OPEN) || before.type === T.SEP)
        && after !== null && ((after.type === T.FUNC && after.subtype === T.CLOSE) || after.type === T.SEP);
      if (whole && stack.length && POSITIONAL.has(`${stack[stack.length - 1][0]}|${stack[stack.length - 1][1]}`)) return;
      found.push(value);
    }
  });
  return found;
}

function repeatedNumbers(snapshot, parsed) {
  const seen = new Map();
  for (const [location, sheet, cell] of formulaCells(snapshot)) {
    if (!cell.normalized_formula) continue;
    const numbers = quantities(parsed.tokens(cell.formula), cell.formula.toUpperCase());
    if (!numbers.length) continue;
    const at = splitCellId(location.slice(location.lastIndexOf("!") + 1));
    const shape = at ? relativeForm(cell.normalized_formula, at[0], at[1], true) : location;
    for (const value of new Set(numbers)) {
      const key = JSON.stringify([sheet, value]);
      if (!seen.has(key)) seen.set(key, {sheet, value, cells: [], shapes: new Set()});
      const entry = seen.get(key);
      entry.cells.push(location);
      entry.shapes.add(shape);
    }
  }
  const out = [...seen.values()].filter((e) => e.shapes.size >= 3).map((e) => finding(
    "number_typed_in_many_formulas", e.cells[0], INFO, {
      after: state(snapshot.cells[e.cells[0]]), locations: e.cells, constants: [e.value], sheet: e.sheet,
      shapes: e.shapes.size,
    }));
  const keyed = out.map((f, i) => [lintPlace(snapshot, f.location), i, f]);
  keyed.sort((a, b) => {
    for (let k = 0; k < 3; k++) if (a[0][k] !== b[0][k]) return a[0][k] - b[0][k];
    return a[1] - b[1];
  });
  return keyed.map(([, , f]) => f);
}

// PERF001
function volatileFunctions(snapshot, parsed) {
  const byFunction = new Map();
  for (const [location, sheet, cell] of formulaCells(snapshot)) {
    const names = new Set(parsed.calls(cell.formula).map(([name]) => name));
    for (const name of VOLATILE) {
      if (!names.has(name)) continue;
      const key = JSON.stringify([sheet, name]);
      if (!byFunction.has(key)) byFunction.set(key, [sheet, name, []]);
      byFunction.get(key)[2].push(location);
    }
  }
  return [...byFunction.values()].map(([sheet, name, locations]) => finding("volatile_function", locations[0],
    INFO,
    {after: state(snapshot.cells[locations[0]]), locations, function: name, sheet}));
}

// Python's f"{seconds:g}" for the limits people set (10, 2.5, 0).
const formatSeconds = (seconds) => String(Number(Number(seconds).toPrecision(6)));

function lintHeadline(findings, rules, stopped = 0, failOn = "error") {
  const blocking = findings.filter((f) => f.severity === BLOCKING).length;
  const review = findings.filter((f) => f.severity === REVIEW).length;
  const unfinished = stopped ? ` ${stopped} rule${stopped !== 1 ? "s" : ""} stopped at the time limit.` : "";
  const failing = findings.filter((f) => FAIL_ON[failOn].includes(f.severity) && f.severity !== BLOCKING).length;
  if (failing && !blocking) {
    return `${failing} ${failing === 1 ? "finding" : "findings"} at the ${failOn} level or above, which fail the check with --fail-on ${failOn}.${unfinished}`;
  }
  if (blocking) return `${blocking} problem${blocking !== 1 ? "s" : ""} found. Review ${blocking !== 1 ? "them" : "it"} before sharing this workbook.${unfinished}`;
  if (stopped) {
    const worth = review ? `; ${review} thing${review !== 1 ? "s" : ""} worth a look` : "";
    return `No finding reached the failure threshold by the rules that finished${worth}; warnings or advisories may still appear.${unfinished}`;
  }
  if (review) return `No finding reached the failure threshold; ${review} thing${review !== 1 ? "s" : ""} worth a look; warnings or advisories may still appear.`;
  return `No finding reached the failure threshold across the ${rules} rules that ran; warnings or advisories may still appear.`;
}

/** Check one workbook with the selected rules; the same report shape as audit(). */
// timeLimit: the seconds each rule may take (null: no limit). A rule that
// runs past it stops; its findings so far are dropped and its check is
// incomplete. Nothing failed and a required rule stopped: INCOMPLETE.
// Port of attestory.core.lint.FAIL_ON: the lowest level that fails a check,
// and the severities it covers.
export const FAIL_ON = {error: [BLOCKING], warning: [BLOCKING, REVIEW], advisory: [BLOCKING, REVIEW, INFO]};

export function lint(snapshot, select = null, ignore = null, timeLimit = null, failOn = "error") {
  if (!(failOn in FAIL_ON)) throw new Error(`fail_on must be one of ${Object.keys(FAIL_ON).join(", ")}, not '${failOn}'.`);
  try { return lintSnapshot(snapshot, select, ignore, timeLimit, failOn); } finally { forgetTokens(); }
}

function lintSnapshot(snapshot, select = null, ignore = null, timeLimit = null, failOn = "error", times = null) {
  const failing = new Set(FAIL_ON[failOn]);
  // A check counts toward the outcome when its rule is required or can produce findings that fail.
  // Coverage rules (what couldn't be checked) never count and never fail.
  const counts = (code) => LINT_RULE_BY_CODE.get(code).category !== "coverage"
    && (LINT_RULE_BY_CODE.get(code).required || LINT_RULE_BY_CODE.get(code).severities.some((x) => failing.has(x)));
  const codes = selectedRules(select, ignore);
  const grid = ["ERR005", "STR002", "STR003"].some((code) => codes.includes(code)) ? sheetCells(snapshot) : new Map();
  const parsed = activeSyntax?.parsed ?? new Parsed();
  const runners = {
    ERR001: () => misalignedRanges(snapshot, parsed),
    ERR002: () => subtotalsCountedTwice(snapshot),
    ERR003: () => typedNumbers(snapshot, parsed),
    ERR004: () => spills(snapshot),
    ERR005: () => approximateLookupsOf(snapshot, grid, parsed),
    ERR006: () => errorCells(snapshot),
    STR001: () => brokenPatterns(snapshot),
    STR002: () => textNumbers(snapshot, grid),
    STR003: () => totalsShort(snapshot, grid),
    STR004: () => repeatedNumbers(snapshot, parsed),
    PERF001: () => volatileFunctions(snapshot, parsed),
    ERR007: () => circularFindings(snapshot),
    ERR008: () => hiddenDeletedReferences(snapshot, parsed),
    ERR009: () => datesAsText(snapshot, parsed),
    REF001: () => sheetsInText(snapshot, parsed),
    CALC001: () => notSaved(snapshot),
    PERF002: () => wholeLines(snapshot, parsed),
    COMP001: () => recentFunctions(snapshot, parsed),
  };
  const labels = Object.fromEntries(LINT_RULES.map((rule) => [rule.code, rule.label]));
  const findings = [];
  const checks = [];
  const stopped = [];
  for (const code of codes) {
    let found;
    const start = times && performance.now();
    try {
      found = withLimit(timeLimit, runners[code]);
    } catch (error) {
      if (!(error instanceof OutOfTime)) throw error;
      stopped.push(code);
      checks.push({id: code, label: labels[code], status: "incomplete", required: counts(code),
        detail: `Stopped after ${formatSeconds(timeLimit)} s: the workbook is too large to finish this rule in time.`});
      continue;
    } finally {
      if (times) times[code] = performance.now() - start;
    }
    for (const f of found) f.code = code;
    pushAll(findings, found);
    const failed = counts(code) && found.some((f) => failing.has(f.severity));
    checks.push({id: code, label: labels[code], status: failed ? "failed" : "passed", required: counts(code),
      detail: found.length ? `${found.length} finding${found.length !== 1 ? "s" : ""}` : ""});
  }
  const rank = {[BLOCKING]: 0, [REVIEW]: 1, [INFO]: 2};
  const where = (location) => {
    const bang = location.lastIndexOf("!");
    const sheet = location.slice(0, bang);
    const [col, row] = splitCellId(location.slice(bang + 1)) || [0, 0];
    const index = snapshot.sheets.indexOf(sheet);
    return [index === -1 ? snapshot.sheets.length : index, row, col];
  };
  const sortKey = (f) => [rank[f.severity], LINT_CODES.indexOf(f.code), ...where(f.location)];
  findings.sort((a, b) => {
    const [x, y] = [sortKey(a), sortKey(b)];
    for (let i = 0; i < x.length; i++) if (x[i] !== y[i]) return x[i] - y[i];
    return 0;
  });
  const coverage = lintCoverage(snapshot, codes, stopped);
  const notInspected = [...snapshot.uninspected];
  if (coverage.formulas) notInspected.push("formula recalculation. Lint reads saved results and cannot check missing values for errors.");
  if (snapshot.external_references.length) notInspected.push("values that come from other workbooks");
  if (stopped.length) notInspected.push(`rules that stopped at the time limit: ${stopped.join(", ")}`);
  notInspected.push("whether formulas are financially correct; only the rules listed ran");
  const outcome = checks.some((c) => c.status === "failed" && c.required) ? "FAIL"
    : checks.some((c) => c.status === "incomplete" && c.required) ? "INCOMPLETE" : "PASS";
  return {
    outcome, passed: outcome === "PASS", headline: lintHeadline(findings, codes.length, stopped.length, failOn),
    baseline_sha256: null, candidate_sha256: snapshot.sha256, findings, checks, not_inspected: notInspected,
    groups: [], direct_edits: [], knock_on_changes: [], edit_summary: "", change_list: null, calculated_results: [],
    coverage,
  };
}

// Port of attestory.core.lint._coverage: what the report covered, counted from
// the workbook, independent of the findings.
function lintCoverage(snapshot, codes, stopped) {
  const formulas = Object.values(snapshot.cells).filter((cell) => cell.formula);
  return {
    sheets: snapshot.sheets.length,
    formulas: formulas.length,
    formulas_without_saved_result: formulas.filter((cell) => cell.value_type === "empty").length,
    rules_run: codes.filter((code) => !stopped.includes(code)),
    rules_stopped: [...stopped],
  };
}

// Port of attestory.core.audit.SEVERITY_NAMES: what each severity is called
// wherever findings are shown (the JSON keeps the severity values).
export const SEVERITY_NAMES = {blocking: "error", review: "warning", info: "advisory"};

/** Read one workbook and lint it. */
export async function lintFile(bytes, select = null, ignore = null, failOn = "error") {
  return lint(await readWorkbook(bytes), select, ignore, null, failOn);
}

// Port of attestory.core.audit._lint_findings: the lint rules the audit's own
// checks don't cover, run on the edited workbook; findings the original (as
// aligned with the edit) already had become information.
// Not STR002, off by default (see audit.AUDIT_LINT_RULES).
const AUDIT_LINT_RULES = ["ERR001", "ERR005"];

function lintFindings(layout, candidate, reported, linted) {
  const asText = new Set(reported.filter((f) => f.kind === "number_stored_as_text").map((f) => f.location));
  const found = [];
  const complete = linted && AUDIT_LINT_RULES.every(code =>
    linted.checks.some(c => c.id === code && c.status !== "incomplete"));
  const results = complete ? linted.findings.filter(f => AUDIT_LINT_RULES.includes(f.code))
    : lintSnapshot(candidate, AUDIT_LINT_RULES).findings;
  for (let f of results) {
    if (f.kind === "numbers_stored_as_text" && (f.locations || []).some((l) => asText.has(l))) {
      const kept = f.locations.filter((l) => !asText.has(l));
      if (!kept.length) continue;
      const code = f.code;
      f = finding("numbers_stored_as_text", kept[0], f.severity, {after: state(candidate.cells[kept[0]]), locations: kept});
      f.code = code;
    }
    found.push(f);
  }
  if (layout === null || !found.length) return found;
  const aligned = {};
  for (const [location, cell] of Object.entries(layout.cells)) {
    if (location.endsWith(DELETED_SUFFIX)) continue;
    aligned[location] = isFormula(cell) && cell.normalized_formula ? {...cell, formula: `=${cell.normalized_formula}`} : cell;
  }
  const earlier = new Map();
  for (const f of lintSnapshot({...candidate, cells: aligned}, AUDIT_LINT_RULES).findings) {
    for (const location of f.locations || [f.location]) {
      const key = JSON.stringify([f.code, location]);
      if (!earlier.has(key)) earlier.set(key, []);
      earlier.get(key).push(f);
    }
  }
  // Never downgrade the standalone lint result shared with desktop review.
  return found.map(f => alreadyThere(f, earlier)
    ? {...f, severity: INFO, explanation: f.explanation + " The original workbook already had this."} : f);
}

const SEVERITY_RANK = {[INFO]: 0, [REVIEW]: 1, [BLOCKING]: 2};

// Port of audit._already_there: the original had the same rule at each of the
// finding's places, at the same severity or higher, showing nothing it didn't.
// A cell can have several findings of one rule: one of them must cover it.
function alreadyThere(f, earlier) {
  const shows = EVIDENCE.get(f);
  const covers = (before) => SEVERITY_RANK[f.severity] <= SEVERITY_RANK[before.severity]
    && (shows === undefined || evidenceWithin(shows, EVIDENCE.get(before)));
  return (f.locations || [f.location]).every(
    (location) => (earlier.get(JSON.stringify([f.code, location])) || []).some(covers),
  );
}

// ---------------------------------------------------------------- receipt
// The one report every check produces (attestory compare and lint, the
// browser checker, the desktop app): static HTML that loads nothing. Users
// see it as a "report"; the names keep "receipt", which the desktop app uses.
// attestory.core.receipt is a port kept identical by tests/test_js_receipt_parity.py.
//
// meta: {name, path, checked_at, compared_with, formulas, duration_ms, details}
// (all optional but name); details is a list of [label, value] pairs shown
// under "Audit details".

const RECEIPT_MARK = {done: "✓", done_wrong: "✗", not_done: "✗", unverified: "–",
  passed: "✓", failed: "✗", incomplete: "–", not_applicable: "–"};
const RECEIPT_RESULT = {done: "Done", done_wrong: "Done wrong", not_done: "Not done", unverified: "Unverified"};
const RECEIPT_LABEL = {passed: "Passed", failed: "Failed", incomplete: "Not checked", not_applicable: "Not applicable"};
const RECEIPT_LIMIT = 100;

export const RECEIPT_CSS = `
.receipt{--ink:#121410;--muted:#54574e;--line:#cecec6;--pass:#12804a;--fail:#ae310d;--warn:#8a5a00;--card:#fff;color:var(--ink)}
.receipt .lead{font-size:17px;font-weight:600;margin:0 0 6px}
.receipt .pill{display:inline-block;font-size:14px;font-weight:700;padding:4px 12px;border-radius:999px;color:#fff;white-space:nowrap}
.receipt .pill.PASS{background:var(--pass)}.receipt .pill.FAIL{background:var(--fail)}.receipt .pill.INCOMPLETE{background:#b07800}
.receipt .where{color:var(--muted);font-size:13px}
.receipt .stats{display:flex;flex-wrap:wrap;margin:14px 0;background:var(--card);border:1px solid var(--line);border-radius:8px}
.receipt .stat{flex:1 1 160px;display:flex;gap:8px;align-items:center;padding:10px 14px;border-right:1px solid var(--line)}
.receipt .stat:last-child{border-right:0}
.receipt .stat .icon{display:inline-grid;place-items:center;width:26px;height:26px;border-radius:6px;background:#fbf3c4;font-size:13px;font-weight:700}
.receipt .card{background:var(--card);border:1px solid var(--line);border-left:4px solid var(--warn);border-radius:8px;padding:12px 16px;margin:12px 0}
.receipt .card.blocking{border-left-color:var(--fail)}
.receipt .level{display:inline-block;font-size:11px;font-weight:700;padding:1px 6px;border-radius:4px;margin-right:8px;color:#fff;background:var(--warn);vertical-align:1px}
.receipt .level.blocking{background:var(--fail)}.receipt .level.info{background:var(--muted)}
.receipt .card h4{margin:0 0 8px;font-size:14px;text-transform:uppercase;letter-spacing:.02em}
.receipt .card h4 .where{text-transform:none;letter-spacing:0;font-size:14px;color:var(--ink)}
.receipt .card p{margin:8px 0 0}.receipt .card .next{color:var(--muted)}
.receipt .compare{display:grid;grid-template-columns:1fr auto 1fr;border:1px solid var(--line);border-radius:6px;overflow:hidden}
.receipt .compare>div{padding:8px 12px;overflow-wrap:anywhere}
.receipt .compare span{display:block;font-size:13px;color:var(--muted)}
.receipt .compare .before{background:#effaf2}.receipt .compare .before code{color:var(--pass)}
.receipt .compare .after{background:#fdf0ec}.receipt .compare .after code{color:var(--fail)}
.receipt .compare .vs{align-self:center;color:var(--muted);background:#fff;padding:0 4px}
.receipt code{font:600 14px/1.4 ui-monospace,SFMono-Regular,Consolas,monospace}
.receipt .empty{color:var(--muted);font-style:italic}
.receipt .panel{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:10px 16px;margin:12px 0}
.receipt .panel summary{font-weight:700;cursor:pointer}
.receipt ul.rows{list-style:none;padding:0;margin:8px 0 0}
.receipt ul.rows li{display:flex;gap:10px;padding:6px 0;border-top:1px solid var(--line)}
.receipt ul.rows li .grow{flex:1;overflow-wrap:anywhere}
.receipt .mark{width:1.2em;font-weight:800;text-align:center;color:var(--muted)}
.receipt .mark.done,.receipt .mark.passed{color:var(--pass)}
.receipt .mark.done_wrong,.receipt .mark.not_done,.receipt .mark.failed{color:var(--fail)}
.receipt .st{font-size:12px;font-weight:600;color:var(--muted)}
.receipt .st.done,.receipt .st.passed{color:var(--pass)}.receipt .st.failed,.receipt .st.done_wrong{color:var(--fail)}
.receipt .st.not_done,.receipt .st.incomplete{color:var(--warn)}
.receipt dl{display:grid;grid-template-columns:max-content 1fr;gap:4px 16px;margin:8px 0 0}
.receipt dt{color:var(--muted)}.receipt dd{margin:0;overflow-wrap:anywhere}
`;

const RECEIPT_PAGE_CSS = `
body{margin:0;font:15px/1.5 Arial,Helvetica,sans-serif;color:#121410;background:#f6f6ef}
.top{background:#e5fa39;padding:0 24px}
.top>div{max-width:940px;margin:auto;display:flex;flex-wrap:wrap;align-items:center;gap:10px 18px;padding:16px 0}
.top .mast{justify-content:space-between;padding:20px 0;border-bottom:1px solid #1115}
.wordmark{display:block;width:204px;height:auto}
.top h1{margin:0;font-size:22px;line-height:1.1;letter-spacing:-.04em}
.top .file{font-weight:600;overflow-wrap:anywhere}
.top .hash{font:12px ui-monospace,Consolas,monospace;color:#fff;background:#121410;padding:4px 10px;border-radius:999px}
.top .local{margin-left:auto;color:#54574e;font-size:14px}
@media(max-width:600px){.wordmark{width:166px}.top .local{margin-left:0}}
main .lead .pill{display:none}
main{max-width:940px;margin:0 auto;padding:18px 24px 40px}
.meta{color:#54574e;font-size:13px;margin:0 0 12px;overflow-wrap:anywhere}
footer{padding:16px;text-align:center;font-size:13px;color:#54574e;border-top:1px solid #cecec6;background:#fff}
@media print{.receipt details{display:block}}
`;

const receiptEsc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) =>
  ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const receiptPlural = (n, one, many) => `${n} ${n === 1 ? one : many}`;

function receiptIssues(report) {
  const n = report.findings.filter((f) => f.severity === BLOCKING || f.severity === REVIEW).length;
  return report.outcome === "FAIL" ? Math.max(1, n) : n;
}

function noFormulas(report) {
  return report.outcome === "PASS" && report.coverage?.formulas === 0 &&
    !report.findings.length && !report.coverage.rules_stopped?.length;
}

function receiptPill(report) {
  if (noFormulas(report)) return "No formulas to check";
  const n = receiptIssues(report);
  // A pass with things to review isn't a pass with issues.
  if (report.outcome === "PASS") return n ? `PASS • ${n} to review` : "PASS";
  if (report.outcome === "FAIL") return `FAIL • ${receiptPlural(n, "issue", "issues")} found`;
  return "NOT FULLY CHECKED";
}

function receiptSide(side) {
  if (!side) return '<span class="empty">empty</span>';
  if (side.formula) return `<code>${receiptEsc(side.formula)}</code>`;
  if (side.refers_to) return `<code>${receiptEsc(side.refers_to)}</code>`;
  if (side.value_type === "number") return `<code>${receiptEsc(show(side.value, "number"))}</code> (typed number)`;
  if (side.value_type === "text") return `<code>${receiptEsc(side.value)}</code> (text)`;
  if (side.value_type === "empty") return '<span class="empty">empty</span>';
  return `<code>${receiptEsc(show(side.value, side.value_type))}</code>`;
}

function receiptCompare(f) {
  // Findings about one version (lint, errors) show the cell as it is.
  if (!f.before) return f.after && f.after.formula ? `<p><code>${receiptEsc(f.after.formula)}</code></p>` : "";
  return `<div class="compare"><div class="before"><span>Before</span>${receiptSide(f.before)}</div>`
    + `<div class="vs">vs</div><div class="after"><span>After</span>${receiptSide(f.after)}</div></div>`;
}

function receiptCard(f, levels = null) {
  const moved = f.moved_from ? ` (was ${splitSheet(f.moved_from)[1]})` : "";
  const where = (f.code ? `${f.code} • ` : "") + (f.count ? `${f.count} cells from ${f.location}` : f.location + moved);
  return `<article class="card ${receiptEsc(f.severity)}"${f.code ? ` data-code="${receiptEsc(f.code)}"` : ""}><h4>${receiptLevel(f.severity, levels)}${receiptEsc(f.title)} <span class="where">• ${receiptEsc(where)}</span></h4>`
    + (f.count ? "" : receiptCompare(f)) + `<p>${receiptEsc(f.explanation)}</p>`
    + (f.next_step ? `<p class="next">What to do: ${receiptEsc(f.next_step)}</p>` : "") + "</article>";
}

function receiptLine(f) {
  return `<li><span class="grow"><b>${receiptEsc(f.title)}</b> <span class="where">${receiptEsc(f.code ? `${f.code} • ${f.location}` : f.location)}</span>`
    + `<br>${receiptEsc(f.explanation)}</span></li>`;
}

// Findings of a group of identical changes are shown once, as the group.
function receiptCollapse(items, groups) {
  const byId = new Map((groups || []).map((g) => [g.id, g]));
  const seen = new Set();
  const out = [];
  for (const f of items) {
    const g = f.group && f.severity !== BLOCKING ? byId.get(f.group) : undefined;
    if (g === undefined) out.push(f);
    else if (!seen.has(g.id)) { seen.add(g.id); out.push(g); }
  }
  return out;
}

// Port of attestory.core.receipt._swap / _relinked.
const RECEIPT_WORKBOOK = /\[([^\]]+)\]/g;
const RECEIPT_NAMES_SHOWN = 20;

function receiptSwap(f) {
  const before = (f.before && f.before.refers_to) || "";
  const after = (f.after && f.after.refers_to) || "";
  const old = new Set([...before.matchAll(RECEIPT_WORKBOOK)].map((m) => m[1]));
  const neu = new Set([...after.matchAll(RECEIPT_WORKBOOK)].map((m) => m[1]));
  if (f.kind !== "name_redirected" || old.size !== 1 || neu.size !== 1) return null;
  const swap = [[...old][0], [...neu][0]];
  if (swap[0] === swap[1]) return null;
  return before.replaceAll(`[${swap[0]}]`, `[${swap[1]}]`) === after ? swap : null;
}

// Names moved together from one linked workbook to another: one card for them all.
function receiptRelinked(items) {
  const swaps = new Map();
  for (const f of items) {
    const swap = receiptSwap(f);
    if (swap) {
      const key = JSON.stringify(swap);
      if (!swaps.has(key)) swaps.set(key, []);
      swaps.get(key).push(f.location);
    }
  }
  const seen = new Set();
  const out = [];
  for (const f of items) {
    const swap = receiptSwap(f);
    const key = swap && JSON.stringify(swap);
    if (!swap || swaps.get(key).length < 2) out.push(f);
    else if (!seen.has(key)) {
      seen.add(key);
      const names = swaps.get(key);
      const shown = names.slice(0, RECEIPT_NAMES_SHOWN).join(", ")
        + (names.length > RECEIPT_NAMES_SHOWN ? ` and ${names.length - RECEIPT_NAMES_SHOWN} more` : "");
      const [old, neu] = swap;
      out.push({
        severity: f.severity,
        title: "Names point to another workbook",
        location: `${names.length} names`,
        explanation: `${names.length} names referred to cells in the linked workbook ${old} and now `
          + `refer to the same cells in ${neu}: ${shown}. Anything that uses them, `
          + `such as formulas, charts or data validation, now reads ${neu}.`,
        next_step: `Point them back to ${old}, or confirm the change is intended.`,
      });
    }
  }
  return out;
}

function receiptMore(items, render) {
  return items.slice(0, RECEIPT_LIMIT).map(render).join("")
    + (items.length > RECEIPT_LIMIT ? `<p class="where">And ${items.length - RECEIPT_LIMIT} more.</p>` : "");
}

function receiptPanel(title, inner, open = false) {
  return `<details class="panel"${open ? " open" : ""}><summary>${receiptEsc(title)}</summary>${inner}</details>`;
}

function receiptStats(report, meta) {
  const tiles = [];
  const tile = (icon, n, one, many) => tiles.push(
    `<div class="stat"><span class="icon">${icon}</span><span><b>${n}</b> ${receiptEsc(n === 1 ? one : many)}</span></div>`);
  if (report.baseline_sha256) {
    tile("✎", (report.direct_edits || []).length, "direct edit", "direct edits");
    tile("↳", (report.knock_on_changes || []).length, "knock-on change", "knock-on changes");
  } else {
    tile("!", report.findings.filter((f) => f.severity === BLOCKING).length, "error", "errors");
    tile("?", report.findings.filter((f) => f.severity === REVIEW).length, "warning", "warnings");
    tile("i", report.findings.filter((f) => f.severity === INFO).length, "advisory", "advisories");
  }
  if (meta.formulas !== undefined && meta.formulas !== null) tile("ƒx", meta.formulas, "formula in the workbook", "formulas in the workbook");
  const list = report.change_list;
  const current = list && list.status === "found" ? (list.requests || []).filter((r) => r.current) : [];
  if (current.length) {
    const done = current.filter((r) => r.result === "done").length;
    tiles.push(`<div class="stat"><span class="icon">✓</span><span><b>${done}</b> of <b>${current.length}</b> requests done</span></div>`);
  }
  return `<div class="stats">${tiles.join("")}</div>`;
}

function receiptChangeList(list) {
  if (!list) return "";
  if (list.status !== "found") return receiptPanel("Requested changes", `<p>${receiptEsc(list.reason)}</p>`);
  const rows = (list.requests || []).filter((r) => r.current).map((r) => {
    const detail = r.checks.filter((c) => c.result !== "passed" && c.detail).map((c) => c.detail).join(" ");
    return `<li><span class="mark ${receiptEsc(r.result)}">${RECEIPT_MARK[r.result] || "–"}</span>`
      + `<span class="grow">${receiptEsc(r.id)}. ${receiptEsc(r.request)} <span class="st ${receiptEsc(r.result)}">${receiptEsc(RECEIPT_RESULT[r.result] || r.result)}</span>`
      + (detail ? `<br><span class="where">${receiptEsc(detail)}</span>` : "") + "</span></li>";
  }).join("");
  const unrequested = list.unrequested && list.unrequested.length
    ? `<p><b>Edited without a request:</b> ${receiptEsc(list.unrequested.slice(0, 20).join(", "))}</p>` : "";
  return receiptPanel("Requested changes (AI change list)",
    `<p>${receiptEsc(list.summary || list.reason)}</p><ul class="rows">${rows}</ul>${unrequested}`, true);
}

// Port of receipt._level: the finding's level in words, not only colour.
function receiptLevel(severity, levels = null) {
  return `<span class="level ${receiptEsc(severity)}">${receiptEsc(levels?.[severity] || SEVERITY_NAMES[severity] || severity)}</span>`;
}

// Port of receipt._coverage: what a lint report covered, in one line.
function receiptCoverage(coverage) {
  if (!coverage) return "";
  const rules = coverage.rules_run.length + coverage.rules_stopped.length;
  let text = `${receiptPlural(coverage.sheets, "sheet", "sheets")}, ${receiptPlural(coverage.formulas, "formula", "formulas")}, `
    + `${receiptPlural(rules, "rule", "rules")}.`;
  if (coverage.formulas_without_saved_result) {
    text += ` ${receiptPlural(coverage.formulas_without_saved_result, "formula has", "formulas have")} no saved result.`;
  }
  if (coverage.rules_stopped.length) text += ` Stopped at the time limit: ${coverage.rules_stopped.join(", ")}.`;
  return `<p class="where">Checked: ${receiptEsc(text)}</p>`;
}

/** The receipt's body, for a page or a window: everything inside <div class="receipt">. */
export function receiptBody(report, meta = {}) {
  const f = report.findings;
  const knockOn = new Set(report.knock_on_changes || []);
  const result = (x) => x.kind === "value_changed" && knockOn.has(x.location);
  const info = f.filter((x) => x.severity === INFO);
  const blocking = receiptRelinked(f.filter((x) => x.severity === BLOCKING));
  const review = receiptRelinked(receiptCollapse(f.filter((x) => x.severity === REVIEW), report.groups));
  // JavaScript only, for the desktop folder report: meta.levels names the
  // levels, meta.afterBlocking (HTML, escaped by the caller) follows the
  // blocking findings, and meta.omitOther leaves cells it lists elsewhere out
  // of "Other changes". Without them the receipt is the Python port's.
  const omitted = new Set(meta.omitOther || []);
  const card = (x) => receiptCard(x, meta.levels || null);
  const other = receiptCollapse(info.filter((x) => !result(x) && !omitted.has(x.location)), report.groups);
  const results = info.filter(result);
  const checks = report.checks.map((c) => `<li><span class="mark ${receiptEsc(c.status)}">${RECEIPT_MARK[c.status] || "–"}</span>`
    + `<span class="grow">${receiptEsc(c.label)} <span class="st ${receiptEsc(c.status)}">${receiptEsc(RECEIPT_LABEL[c.status] || c.status)}</span>`
    + (c.detail ? `<br><span class="where">${receiptEsc(c.detail)}</span>` : "") + "</span></li>").join("");
  const calculated = report.calculated_results || [];
  const details = (meta.details || []).map(([label, value]) => `<dt>${receiptEsc(label)}</dt><dd>${receiptEsc(value)}</dd>`).join("");
  return '<div class="receipt">'
    + (meta.reviewHeading ? `<p class="lead">${receiptEsc(meta.reviewHeading)}</p>`
      : `<p class="lead"><span class="pill ${receiptEsc(report.outcome)}">${receiptEsc(receiptPill(report))}</span> ${noFormulas(report) ? "" : receiptEsc(report.headline)}</p>`)
    + (report.edit_summary ? `<p class="where">${receiptEsc(report.edit_summary)}</p>` : "")
    + receiptStats(report, meta)
    + receiptMore(blocking, card)
    + (meta.afterBlocking || "")
    + receiptMore(review, card)
    + receiptChangeList(report.change_list)
    + (other.length ? receiptPanel(`${report.baseline_sha256 ? "Other changes" : "Advisories"} (${other.length})`, `<ul class="rows">${receiptMore(other, receiptLine)}</ul>`) : "")
    + (results.length ? receiptPanel(`Values changed as a result (${results.length})`, `<ul class="rows">${receiptMore(results, receiptLine)}</ul>`) : "")
    + receiptPanel(`What was checked (${report.checks.length})`, receiptCoverage(report.coverage) + `<ul class="rows">${checks}</ul>`)
    + (calculated.length ? receiptPanel(`Calculated by Attestory (${calculated.length})`,
      `<p class="where">${receiptPlural(calculated.length, "formula result wasn't", "formula results weren't")} saved in the file, so Attestory calculated ${calculated.length === 1 ? "it" : "them"} from the saved values.</p>`
      + `<ul>${calculated.slice(0, RECEIPT_LIMIT).map((l) => `<li>${receiptEsc(l)}</li>`).join("")}</ul>`) : "")
    + receiptPanel("Not checked", `<ul>${report.not_inspected.map((t) => `<li>${receiptEsc(t)}</li>`).join("")}</ul>`)
    + (details ? receiptPanel("Audit details", `<dl>${details}</dl>`) : "")
    + "</div>";
}

/** The standalone receipt page. It loads nothing. */
// Feedback by email, for the browser checker and the desktop app. The email
// carries the rule, the version and the platform, never a workbook, sheet,
// cell or formula name: a sheet's name alone can be confidential. The person
// sees the email before it is sent and adds what they choose.
export const FEEDBACK_ADDRESS = "hello@getattestory.com";
const FEEDBACK = {
  false_alarm: ["False alarm", ["What happened?", "What did you expect?"]],
  general: [null, ["Your feedback:"]],
};

export function feedbackEmail(kind, {rule = null, version = "", platform = ""} = {}) {
  const [topic, questions] = FEEDBACK[kind] ?? FEEDBACK.general;
  const code = /^[A-Z]{3}[0-9]{3}$/.test(rule ?? "") ? rule : null;
  const subject = "Attestory feedback" + (topic ? ` — ${topic}${code ? ` (${code})` : ""}` : "");
  const body = [
    ...(code ? [`Rule: ${code}`] : []),
    `Version: ${version}`,
    `Platform: ${platform}`,
    "",
    ...questions.flatMap((q) => [q, "", "", ""]),
    "Please use invented examples and avoid sharing confidential workbook information.",
  ].join("\n");
  return `mailto:${FEEDBACK_ADDRESS}?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(body)}`;
}

export function receiptPage(report, meta = {}) {
  const sha = report.candidate_sha256 || "";
  const lines = [meta.path, meta.checked_at ? `Checked ${meta.checked_at}` : null,
    meta.compared_with ? `Compared with ${meta.compared_with}` : null, sha ? `SHA-256 of the checked file: ${sha}` : null]
    .filter((x) => x);
  return '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
    + `<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">`
    + '<meta name="viewport" content="width=device-width, initial-scale=1">'
    + `<title>${noFormulas(report) ? "No formulas to check" : receiptEsc(report.outcome)}: ${receiptEsc(meta.name)} (Attestory report)</title><style>${RECEIPT_PAGE_CSS}${RECEIPT_CSS}</style></head><body>`
    + `<header class="top"><div class="mast"><span class="brand"><svg class="wordmark" role="img" viewBox="0 0 204 36" fill="#121410"><title>Attestory</title><g id="mark"><rect transform="rotate(-11 15 17)" x="4" y="3" width="22" height="29" rx="3" fill="#f6f6ef" stroke="#121410" stroke-width="2.5"/><path transform="rotate(-11 15 17)" d="M8 9H18" stroke="#121410" stroke-width="2.8"/><path transform="rotate(-11 15 17)" d="M8 14H22V26H8ZM8 20H22M15 14V26" fill="none" stroke="#121410" stroke-width="1.8"/><circle cx="25" cy="24" r="9.4" stroke="#121410" stroke-width="2.4" fill="#f6f6ef"/><path d="M20 24L24 27.5L30 20.5" fill="none" stroke="#121410" stroke-width="3" stroke-linejoin="round"/></g><path transform="translate(2 0) scale(.98 1)" d="M61.4 19.1L58.5 19.1Q56.8 19.1 55.9 19.7Q55.0 20.3 55.0 21.5L55.0 21.5Q55.0 22.5 55.7 23.1Q56.4 23.7 57.7 23.7L57.7 23.7Q59.3 23.7 60.4 22.6Q61.4 21.5 61.4 19.8L61.4 19.8L61.4 19.1ZM67.1 17.0L67.1 17.0L67.1 27L61.4 27L61.4 24.4Q60.3 26 58.9 26.7Q57.5 27.5 55.5 27.5L55.5 27.5Q52.8 27.5 51.1 25.9Q49.4 24.3 49.4 21.8L49.4 21.8Q49.4 18.7 51.5 17.2Q53.6 15.8 58.1 15.8L58.1 15.8L61.4 15.8L61.4 15.4Q61.4 14.0 60.4 13.4Q59.3 12.8 57.1 12.8L57.1 12.8Q55.3 12.8 53.8 13.2Q52.2 13.5 50.9 14.2L50.9 14.2L50.9 10.0Q52.7 9.5 54.5 9.3Q56.3 9.1 58.1 9.1L58.1 9.1Q62.9 9.1 65.0 10.9Q67.1 12.8 67.1 17.0ZM70.8 4.5L76.4 4.5L76.4 9.5L82.2 9.5L82.2 13.5L76.4 13.5L76.4 20.9Q76.4 22.1 76.9 22.6Q77.4 23 78.8 23L78.8 23L81.7 23L81.7 27L76.9 27Q73.6 27 72.2 25.6Q70.8 24.2 70.8 20.9L70.8 20.9L70.8 13.5L68.0 13.5L68.0 9.5L70.8 9.5L70.8 4.5ZM84.1 4.5L89.7 4.5L89.7 9.5L95.5 9.5L95.5 13.5L89.7 13.5L89.7 20.9Q89.7 22.1 90.2 22.6Q90.7 23 92.1 23L92.1 23L95.0 23L95.0 27L90.2 27Q86.9 27 85.5 25.6Q84.1 24.2 84.1 20.9L84.1 20.9L84.1 13.5L81.3 13.5L81.3 9.5L84.1 9.5L84.1 4.5ZM114.3 18.2L114.3 18.2L114.3 19.8L101.3 19.8Q101.5 21.8 102.7 22.8Q103.9 23.7 106.1 23.7L106.1 23.7Q107.9 23.7 109.7 23.2Q111.6 22.7 113.5 21.6L113.5 21.6L113.5 25.9Q111.5 26.7 109.5 27.1Q107.6 27.5 105.6 27.5L105.6 27.5Q100.8 27.5 98.2 25.0Q95.6 22.6 95.6 18.3L95.6 18.3Q95.6 14.0 98.1 11.5Q100.7 9.1 105.3 9.1L105.3 9.1Q109.4 9.1 111.9 11.6Q114.3 14.0 114.3 18.2ZM101.3 16.3L108.6 16.3Q108.6 14.8 107.7 13.8Q106.7 12.8 105.2 12.8L105.2 12.8Q103.6 12.8 102.6 13.7Q101.6 14.6 101.3 16.3L101.3 16.3ZM130.3 10.0L130.3 10.0L130.3 14.3Q128.5 13.5 126.8 13.2Q125.1 12.8 123.6 12.8L123.6 12.8Q122.0 12.8 121.3 13.2Q120.5 13.6 120.5 14.4L120.5 14.4Q120.5 15.1 121.1 15.5Q121.7 15.8 123.2 16.0L123.2 16.0L124.2 16.1Q128.5 16.7 129.9 17.9Q131.4 19.2 131.4 21.8L131.4 21.8Q131.4 24.6 129.4 26.0Q127.3 27.5 123.2 27.5L123.2 27.5Q121.5 27.5 119.6 27.2Q117.8 26.9 115.8 26.4L115.8 26.4L115.8 22.1Q117.5 22.9 119.2 23.3Q121 23.7 122.8 23.7L122.8 23.7Q124.5 23.7 125.3 23.3Q126.1 22.8 126.1 21.9L126.1 21.9Q126.1 21.2 125.5 20.8Q125.0 20.5 123.3 20.3L123.3 20.3L122.3 20.1Q118.5 19.7 117.0 18.4Q115.5 17.1 115.5 14.5L115.5 14.5Q115.5 11.8 117.5 10.4Q119.4 9.1 123.3 9.1L123.3 9.1Q124.8 9.1 126.5 9.3Q128.3 9.5 130.3 10.0ZM134.1 4.5L139.7 4.5L139.7 9.5L145.5 9.5L145.5 13.5L139.7 13.5L139.7 20.9Q139.7 22.1 140.2 22.6Q140.7 23 142.1 23L142.1 23L145.0 23L145.0 27L140.2 27Q136.9 27 135.5 25.6Q134.1 24.2 134.1 20.9L134.1 20.9L134.1 13.5L131.4 13.5L131.4 9.5L134.1 9.5L134.1 4.5ZM155.3 13.1L155.3 13.1Q153.4 13.1 152.4 14.4Q151.4 15.8 151.4 18.3L151.4 18.3Q151.4 20.8 152.4 22.1Q153.4 23.5 155.3 23.5L155.3 23.5Q157.1 23.5 158.0 22.1Q159.0 20.8 159.0 18.3L159.0 18.3Q159.0 15.8 158.0 14.4Q157.1 13.1 155.3 13.1ZM155.3 9.1L155.3 9.1Q159.8 9.1 162.3 11.5Q164.8 14.0 164.8 18.3L164.8 18.3Q164.8 22.6 162.3 25.0Q159.8 27.5 155.3 27.5L155.3 27.5Q150.7 27.5 148.2 25.0Q145.6 22.6 145.6 18.3L145.6 18.3Q145.6 14.0 148.2 11.5Q150.7 9.1 155.3 9.1ZM179.9 9.2L179.9 14.3Q179.2 13.9 178.4 13.8Q177.7 13.6 177.0 13.6L177.0 13.6Q174.8 13.6 173.7 15.0Q172.5 16.4 172.5 18.9L172.5 18.9L172.5 27L166.9 27L166.9 9.5L172.5 9.5L172.5 12.4Q173.6 10.7 175.0 9.9Q176.4 9.1 178.3 9.1L178.3 9.1Q178.6 9.1 178.9 9.1Q179.3 9.1 179.9 9.2L179.9 9.2ZM188.6 27.7L180.8 9.5L186.4 9.5L191.1 21.4L195.1 9.5L200.7 9.5L193.3 28.7Q192.2 31.6 190.7 32.7Q189.3 33.9 186.8 33.9L186.8 33.9L183.6 33.9L183.6 30.2L185.4 30.2Q186.8 30.2 187.4 29.8Q188.1 29.3 188.4 28.2L188.4 28.2L188.6 27.7Z"/></svg></span><h1>Workbook check report</h1></div><div>`
    + `<span class="receipt"><span class="pill ${receiptEsc(report.outcome)}">${receiptEsc(receiptPill(report))}</span></span>`
    + `<span class="file">${receiptEsc(meta.name)}</span>`
    + (sha ? `<span class="hash" title="SHA-256: ${receiptEsc(sha)}">sha256 ${receiptEsc(sha.slice(0, 4))}…${receiptEsc(sha.slice(-4))}</span>` : "")
    + `<span class="local">Checked on this computer${meta.duration_ms ? ` in ${meta.duration_ms} ms` : ""}</span></div></header>`
    + `<main>${lines.length ? `<p class="meta">${lines.map(receiptEsc).join("<br>")}</p>` : ""}${receiptBody(report, meta)}</main>`
    + '<footer>Checked locally with Attestory · getattestory.com<br>'
    + "No workbook data was uploaded by Attestory. Keep this report with the exact file whose SHA-256 is shown above.</footer>"
    + "</body></html>";
}
