//! Resource-limited checks for OOXML files too large for the full JS engine.
//! Never extract ZIP members to disk. Cache only locations, flags and hashes.
use quick_xml::{
    events::{BytesStart, Event},
    Reader, XmlVersion,
};
use serde::Serialize;
use sha2::{Digest, Sha256};
use std::{
    collections::{BTreeMap, HashMap},
    fs::File,
    hash::{DefaultHasher, Hasher},
    io::{self, BufReader, Read, Seek, SeekFrom},
    path::Path,
    sync::Arc,
};
use zip::ZipArchive;

const MIB: u64 = 1024 * 1024;
pub(crate) const FULL_FILE: u64 = 10 * MIB;
pub(crate) const FULL_XML: u64 = 20 * MIB;
const MAX_XML: u64 = 512 * MIB;
const MAX_CELLS: usize = 1_000_000;
pub(crate) const MAX_PARTS: usize = 4096;
const MAX_DETAILS: usize = 80;
// Cancellation is checked on compressed reads during XML parsing.
// Buffer the underlying file so this does not lock the session on every byte.
struct Guarded<'a> {
    file: File,
    live: &'a dyn Fn() -> bool,
}

impl Read for Guarded<'_> {
    fn read(&mut self, buf: &mut [u8]) -> io::Result<usize> {
        if !(self.live)() {
            return Err(io::Error::other("Check cancelled"));
        }
        self.file.read(buf)
    }
}
impl Seek for Guarded<'_> {
    fn seek(&mut self, pos: SeekFrom) -> io::Result<u64> {
        self.file.seek(pos)
    }
}

type Archive<'a> = ZipArchive<BufReader<Guarded<'a>>>;
type Result<T> = std::result::Result<T, String>;
fn err(e: impl std::fmt::Display) -> String {
    e.to_string()
}

#[derive(Default)]
pub struct Snapshot {
    sheets: BTreeMap<String, Arc<Sheet>>,
    pub cells: usize,
}

#[derive(Default)]
struct Sheet {
    digest: [u8; 32],
    entries: Vec<Cell>,
}

#[derive(Clone, Copy)]
struct Cell {
    key: u64,
    hash: u64,
}
const FORMULA: u64 = 1 << 63;
const ERROR: u64 = 1 << 62;
impl Cell {
    fn address(self) -> u64 {
        self.key & !(FORMULA | ERROR)
    }
    fn formula(self) -> bool {
        self.key & FORMULA != 0
    }
    fn error(self) -> bool {
        self.key & ERROR != 0
    }
}

#[derive(Serialize, Default)]
pub struct Summary {
    sheets: usize,
    reused: usize,
    cells: usize,
    formulas: usize,
    errors: usize,
    changes: Option<usize>,
    overwritten: usize,
    deleted: usize,
    details: Vec<(String, String)>,
}

impl Summary {
    fn detail(&mut self, sheet: &str, address: u64, reason: &str) {
        if self.details.len() >= MAX_DETAILS {
            return;
        }
        let mut col = address & 0x7fff;
        let mut letters = String::new();
        while col != 0 {
            col -= 1;
            letters.insert(0, (b'A' + (col % 26) as u8) as char);
            col /= 26;
        }
        self.details
            .push((format!("{sheet}!{letters}{}", address >> 15), reason.into()));
    }
    fn compare(&mut self, name: &str, current: &Sheet, old: Option<&Sheet>) {
        let mut prior = old.into_iter().flat_map(|s| s.entries.iter()).peekable();
        for &cell in &current.entries {
            self.cells += 1;
            self.formulas += usize::from(cell.formula());
            if cell.error() {
                self.errors += 1;
                self.detail(name, cell.address(), "Saved Excel error");
            }
            if self.changes.is_none() {
                continue;
            }
            while prior.peek().is_some_and(|p| p.address() < cell.address()) {
                self.removed(name, *prior.next().unwrap());
            }
            let previous = prior.next_if(|p| p.address() == cell.address());
            if previous.is_some_and(|p| p.hash == cell.hash && p.formula() == cell.formula()) {
                continue;
            }
            *self.changes.as_mut().unwrap() += 1;
            if previous.is_some_and(|p| p.formula()) && !cell.formula() {
                self.overwritten += 1;
                self.detail(name, cell.address(), "Formula replaced with a value");
            }
        }
        for &cell in prior {
            self.removed(name, cell);
        }
    }
    fn removed(&mut self, name: &str, cell: Cell) {
        if let Some(n) = &mut self.changes {
            *n += 1;
        }
        if cell.formula() {
            self.deleted += 1;
            self.detail(name, cell.address(), "Formula removed or moved");
        }
    }
}

#[cfg(any(test, windows, target_os = "macos"))]
pub fn valid_cell(text: &str) -> bool {
    let letters = text.bytes().take_while(u8::is_ascii_uppercase).count();
    (1..=3).contains(&letters)
        && text.len() <= 10
        && text[letters..].starts_with(|c: char| matches!(c, '1'..='9'))
        && address(text).is_ok()
}

fn address(text: &str) -> Result<u64> {
    let mut col = 0u64;
    let mut row = 0u64;
    for c in text.bytes() {
        match c {
            b'A'..=b'Z' if row == 0 => col = col * 26 + u64::from(c - b'A' + 1),
            b'0'..=b'9' => row = row * 10 + u64::from(c - b'0'),
            _ => return Err("Invalid cell address".into()),
        }
        if col > 16384 || row > 1048576 {
            return Err("Cell outside Excel limits".into());
        }
    }
    if col == 0 || row == 0 {
        return Err("Missing cell address".into());
    }
    Ok(row << 15 | col)
}

pub(crate) fn attr(tag: &BytesStart<'_>, name: &str) -> Result<String> {
    for pair in tag.attributes() {
        let a = pair.map_err(err)?;
        if a.key.local_name().as_ref() == name {
            return Ok(a
                .normalized_value(XmlVersion::Implicit1_0)
                .map_err(err)?
                .into_owned());
        }
    }
    Ok(String::new())
}

fn events(
    zip: &mut Archive,
    part: &str,
    mut visit: impl FnMut(Event<'_>) -> Result<()>,
) -> Result<()> {
    let file = zip.by_name(part).map_err(err)?;
    let size = file.size();
    let mut reader = Reader::from_reader(BufReader::new(file.take(size + 1)));
    reader.config_mut().expand_empty_elements = true;
    let mut buffer = Vec::new();
    loop {
        let event = reader.read_event_into(&mut buffer).map_err(err)?;
        if reader.buffer_position() > size {
            return Err("Expanded data exceeds declared size".into());
        }
        if matches!(event, Event::Eof) {
            break;
        }
        visit(event)?;
        buffer.clear();
    }
    if reader.buffer_position() != size {
        return Err("Incomplete XML entry".into());
    }
    Ok(())
}

fn paths(zip: &mut Archive) -> Result<BTreeMap<String, String>> {
    let mut rels = HashMap::new();
    events(zip, "xl/_rels/workbook.xml.rels", |event| {
        if let Event::Start(tag) = event {
            if tag.local_name().as_ref() == "Relationship"
                && attr(&tag, "Type")?.ends_with("/worksheet")
            {
                let target = attr(&tag, "Target")?;
                let path = if target.starts_with('/') {
                    target[1..].into()
                } else {
                    format!("xl/{target}")
                };
                rels.insert(attr(&tag, "Id")?, path);
            }
        }
        Ok(())
    })?;
    let mut paths = BTreeMap::new();
    events(zip, "xl/workbook.xml", |event| {
        if let Event::Start(tag) = event {
            if tag.local_name().as_ref() == "sheet" {
                if let Some(path) = rels.get(&attr(&tag, "id")?) {
                    let name = attr(&tag, "name")?;
                    if name.len() > 256 || paths.len() >= 512 {
                        return Err("Sheet metadata limit reached".into());
                    }
                    paths.insert(name, path.clone());
                }
            }
        }
        Ok(())
    })?;
    if paths.is_empty() {
        return Err("No readable worksheets".into());
    }
    Ok(paths)
}

fn strings(zip: &mut Archive) -> Result<Vec<u64>> {
    let mut result = Vec::new();
    let mut hash = DefaultHasher::new();
    events(zip, "xl/sharedStrings.xml", |e| {
        match e {
            Event::Start(tag) if tag.local_name().as_ref() == "si" => hash = DefaultHasher::new(),
            Event::End(tag) if tag.local_name().as_ref() == "si" => {
                if result.len() >= MAX_CELLS {
                    return Err("Shared string limit reached".into());
                }
                result.push(hash.finish());
            }
            Event::Text(t) => hash.write(t.as_bytes()),
            Event::GeneralRef(t) => hash.write(t.as_bytes()),
            _ => {}
        }
        Ok(())
    })?;
    Ok(result)
}

fn worksheet(
    zip: &mut Archive,
    part: &str,
    strings: &[u64],
    remaining: usize,
) -> Result<Vec<Cell>> {
    let mut entries = Vec::new();
    let mut key = 0;
    let mut shared = false;
    let mut has_content = false;
    let mut field = false;
    let mut hash = DefaultHasher::new();
    events(zip, part, |event| {
        match event {
            Event::Start(tag) => match tag.local_name().as_ref() {
                "c" => {
                    key = address(&attr(&tag, "r")?)?;
                    let kind = attr(&tag, "t")?;
                    if kind == "e" {
                        key |= ERROR;
                    }
                    shared = kind == "s";
                    hash = DefaultHasher::new();
                    hash.write(kind.as_bytes());
                    has_content = false;
                }
                "f" if key != 0 => {
                    key |= FORMULA;
                    hash = DefaultHasher::new();
                    hash.write(tag.as_bytes());
                    field = true;
                    has_content = true;
                }
                "v" | "t" if key != 0 && key & FORMULA == 0 => field = true,
                _ => {}
            },
            Event::Text(t) if field => {
                has_content = true;
                if shared && key & FORMULA == 0 {
                    let i = t.parse::<usize>().map_err(err)?;
                    hash.write_u64(*strings.get(i).ok_or("Unknown shared string")?);
                } else {
                    hash.write(t.as_bytes());
                }
            }
            Event::GeneralRef(t) if field => hash.write(t.as_bytes()),
            Event::End(tag) => match tag.local_name().as_ref() {
                "c" => {
                    if has_content {
                        if entries.len() >= remaining {
                            return Err("One million cell limit reached".into());
                        }
                        entries.push(Cell {
                            key,
                            hash: hash.finish(),
                        });
                    }
                    key = 0;
                }
                "v" | "f" | "t" => field = false,
                _ => {}
            },
            _ => {}
        }
        Ok(())
    })?;
    entries.sort_unstable_by_key(|c| c.address());
    entries.shrink_to_fit();
    Ok(entries)
}

pub enum Input {
    Full(Vec<u8>),
    Limited(Snapshot, Summary),
}

#[cfg(test)]
fn read(path: &Path, old: Option<&Snapshot>) -> Result<Input> {
    read_with_limit(path, old, FULL_FILE, &|| true)
}
pub fn scan(path: &Path, old: Option<&Snapshot>, live: &dyn Fn() -> bool) -> Result<Input> {
    read_with_limit(path, old, FULL_FILE, live)
}

fn read_with_limit(
    path: &Path,
    old: Option<&Snapshot>,
    limit: u64,
    live: &dyn Fn() -> bool,
) -> Result<Input> {
    let file = File::open(path).map_err(err)?;
    let len = file.metadata().map_err(err)?.len();
    let mut zip =
        ZipArchive::new(BufReader::with_capacity(65536, Guarded { file, live })).map_err(err)?;
    if zip.len() > MAX_PARTS {
        return Err("Too many workbook parts".into());
    }
    let mut total = 0u64;
    let mut parts = HashMap::new();
    for i in 0..zip.len() {
        let entry = zip.by_index_raw(i).map_err(err)?;
        if entry.name().ends_with(".xml") || entry.name().ends_with(".rels") {
            total = total.saturating_add(entry.size());
            if total > MAX_XML {
                return Err("Expanded XML exceeds 512 MiB".into());
            }
            if entry.name().len() > 1024 || parts.insert(entry.name().to_owned(), i).is_some() {
                return Err("Invalid or duplicate XML part".into());
            }
        }
    }
    if len <= limit && total <= FULL_XML {
        return crate::watch::read_complete(path, FULL_FILE)?
            .map(Input::Full)
            .ok_or_else(|| "File is still being saved".into());
    }
    let paths = paths(&mut zip)?;
    let shared = "xl/sharedStrings.xml";
    let strings = if parts.contains_key(shared) {
        strings(&mut zip)?
    } else {
        Vec::new()
    };
    let mut table = Sha256::new();
    table.update((strings.len() as u64).to_le_bytes());
    for n in &strings {
        table.update(n.to_le_bytes());
    }
    let mut result = Snapshot::default();
    let mut summary = Summary {
        sheets: paths.len(),
        changes: old.map(|_| 0),
        ..Default::default()
    };
    for (name, path) in paths {
        let mut sha = table.clone();
        {
            let mut raw = zip
                .by_index_raw(*parts.get(&path).ok_or("Missing worksheet")?)
                .map_err(err)?;
            let mut buffer = [0; 65536];
            loop {
                let n = raw.read(&mut buffer).map_err(err)?;
                if n == 0 {
                    break;
                }
                sha.update(&buffer[..n]);
            }
        }
        let digest: [u8; 32] = sha.finalize().into();
        let previous = old.and_then(|s| s.sheets.get(&name));
        let sheet = if let Some(s) = previous.filter(|s| s.digest == digest) {
            summary.reused += 1;
            s.clone()
        } else {
            Arc::new(Sheet {
                digest,
                entries: worksheet(&mut zip, &path, &strings, MAX_CELLS - result.cells)?,
            })
        };
        result.cells += sheet.entries.len();
        if result.cells > MAX_CELLS {
            return Err("One million cell limit reached".into());
        }
        summary.compare(&name, &sheet, previous.map(Arc::as_ref));
        result.sheets.insert(name, sheet);
    }
    if let Some(old) = old {
        for (name, sheet) in &old.sheets {
            if !result.sheets.contains_key(name) {
                for &cell in &sheet.entries {
                    summary.removed(name, cell);
                }
            }
        }
    }
    Ok(Input::Limited(result, summary))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Write;

    #[test]
    fn navigation_only_accepts_single_cells_within_excel_limits() {
        assert!(valid_cell("A1"));
        assert!(valid_cell("XFD1048576"));
        for invalid in ["XFE1", "A1048577", "A0", "A01", "A1:B2", "A1!B2", "=A1", "Sheet!A1"] {
            assert!(!valid_cell(invalid));
        }
    }

    fn fixture(path: &Path, changed: bool) {
        let mut writer = zip::ZipWriter::new(File::create(path).unwrap());
        let mut add = |name: &str, body: &str| {
            writer
                .start_file(name, zip::write::FileOptions::default())
                .unwrap();
            writer.write_all(body.as_bytes()).unwrap();
        };
        add(
            "xl/workbook.xml",
            r#"<workbook><sheets><sheet name="Cash" r:id="s1"/><sheet name="Other" r:id="s2"/></sheets></workbook>"#,
        );
        add(
            "xl/_rels/workbook.xml.rels",
            r#"<Relationships><Relationship Id="s1" Type="x/worksheet" Target="worksheets/sheet1.xml"/><Relationship Id="s2" Type="x/worksheet" Target="/xl/worksheets/sheet2.xml"/></Relationships>"#,
        );
        let cells = if changed {
            r#"<c r="A1"><v>2</v></c><c r="B1" t="e"><v>#REF!</v></c>"#
        } else {
            r#"<c r="A1"><f>1+1</f><v>2</v></c><c r="XFD1048576"><f>A1</f></c>"#
        };
        add(
            "xl/worksheets/sheet1.xml",
            &format!("<worksheet><sheetData><row>{cells}</row></sheetData></worksheet>"),
        );
        add(
            "xl/worksheets/sheet2.xml",
            r#"<worksheet><sheetData><row><c r="C1"><v>10</v></c></row></sheetData></worksheet>"#,
        );
        writer.finish().unwrap();
    }

    #[test]
    fn stream_reuses_unchanged_sheets_and_distinguishes_overwrites() {
        let path =
            std::env::temp_dir().join(format!("attestory-stream-{}.xlsx", std::process::id()));
        fixture(&path, false);
        assert!(scan(&path, None, &|| false).is_err());
        assert!(matches!(read(&path, None).unwrap(), Input::Full(_)));
        let Input::Limited(snapshot, first) = read_with_limit(&path, None, 0, &|| true).unwrap()
        else {
            panic!()
        };
        assert_eq!((first.formulas, first.changes), (2, None));
        fixture(&path, true);
        let Input::Limited(_, next) = read_with_limit(&path, Some(&snapshot), 0, &|| true).unwrap()
        else {
            panic!()
        };
        assert_eq!(
            (
                next.reused,
                next.changes,
                next.overwritten,
                next.deleted,
                next.errors
            ),
            (1, Some(3), 1, 1, 1)
        );
        assert_eq!(next.details.last().unwrap().0, "Cash!XFD1048576");
        std::fs::remove_file(path).unwrap();
    }

    // Run explicitly with cargo test large_workbook_benchmark -- --ignored --nocapture
    #[test]
    #[ignore = "generates a 500,000-cell OOXML fixture"]
    fn large_workbook_benchmark() {
        let path =
            std::env::temp_dir().join(format!("attestory-bench-{}.xlsx", std::process::id()));
        let mut writer = zip::ZipWriter::new(File::create(&path).unwrap());
        let options =
            zip::write::FileOptions::default().compression_method(zip::CompressionMethod::Stored);
        writer.start_file("xl/workbook.xml", options).unwrap();
        writer
            .write_all(br#"<workbook><sheets><sheet name="Data" r:id="s1"/></sheets></workbook>"#)
            .unwrap();
        writer
            .start_file("xl/_rels/workbook.xml.rels", options)
            .unwrap();
        writer.write_all(br#"<Relationships><Relationship Id="s1" Type="x/worksheet" Target="worksheets/sheet1.xml"/></Relationships>"#).unwrap();
        writer
            .start_file("xl/worksheets/sheet1.xml", options)
            .unwrap();
        {
            let mut out = std::io::BufWriter::new(&mut writer);
            write!(out, "<worksheet><sheetData>").unwrap();
            for i in 1..=500_000 {
                write!(out, r#"<row r="{i}"><c r="A{i}"><v>{i}</v></c></row>"#).unwrap();
            }
            write!(out, "</sheetData></worksheet>").unwrap();
            out.flush().unwrap();
        }
        writer.finish().unwrap();
        let start = std::time::Instant::now();
        let Input::Limited(first, summary) = read(&path, None).unwrap() else {
            panic!()
        };
        let elapsed = start.elapsed();
        assert_eq!(summary.cells, 500_000);
        let Input::Limited(_, summary) = read(&path, Some(&first)).unwrap() else {
            panic!()
        };
        assert_eq!(summary.changes, Some(0));
        assert_eq!(summary.reused, 1);
        eprintln!(
            "First scan {elapsed:?}, repeat {:?}, allocated cell vector {} bytes",
            start.elapsed() - elapsed,
            first.sheets["Data"].entries.capacity() * std::mem::size_of::<Cell>()
        );
        std::fs::remove_file(path).unwrap();
    }
}
