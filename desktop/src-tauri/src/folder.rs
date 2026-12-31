//! The selected folder is independent of the transient open-workbook sessions.
//! Paths never come from JavaScript. Only the native picker grants a root.
use crate::{store::write_atomic, stream, watch};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::{
    collections::{BTreeMap, BTreeSet},
    fs,
    io::{Cursor, Read},
    path::{Path, PathBuf},
    time::{SystemTime, UNIX_EPOCH},
};

#[cfg(test)]
mod tests;

// Folder writes may arrive in bursts: a save is compared 15 s after the last
// one. A spreadsheet open in Excel is Excel's to check while it is open: the
// folder compares it once it closes (closed_in_excel).
const QUIET: u64 = 15_000;
const ALERT_MEMORY: u64 = 20 * 60_000;
/// A save the folder sees this soon after the spreadsheet closed in Excel was
/// its final save (the folder rescans at least every 90 s).
const CLOSED: u64 = 120_000;
const MAX_FILES: usize = 500;
const MAX_BYTES: u64 = 2 * 1024 * 1024 * 1024;
// Too large to read in full. A file is "changed" only once it did change.
const LARGE: &str = "Too large to compare";
const TOO_LARGE: &str = "Too large to check";
const LARGE_CHANGED: &str = "Changed, but too large to compare";
const ONLINE: &str = "Online only, not checked";
const MISSING: &str = "Deleted or moved";
const PROTECTED: &str = "Password-protected, can’t be checked";
const UNREADABLE: &str = "Couldn’t read this spreadsheet";
const LIMIT: &str = "Not watched. Folder storage limit reached";
// More files than Attestory watches, or than its copies may take. They can
// be read: the window says so once, never on each file's row.
const UNWATCHED: &str = "Not watched: more than 500 spreadsheets";
const FULL: &str = "Not watched: the saved copies are full";
const STALE: &str = "This file changed again. Review its latest version.";
const GONE: &str = "This spreadsheet is no longer in the watched folder.";
const STORAGE: &str = "Couldn’t save the local copy";
type Result<T> = std::result::Result<T, String>;
fn clock() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_millis() as u64
}
fn digest(bytes: &[u8]) -> String {
    {
        use std::fmt::Write;
        let mut hash = String::with_capacity(64);
        for b in Sha256::digest(bytes) {
            write!(&mut hash, "{b:02x}").unwrap();
        }
        hash
    }
}

#[derive(Serialize, Deserialize, Clone, Default)]
struct Book {
    relative: PathBuf,
    seen: String,
    size: u64,
    current: String,
    changed: u64,
    due: u64,
    sheets: Vec<String>,
    seen_sheets: Vec<String>,
    known: BTreeSet<String>,
    new_file: bool,
    /// The saved copy taken from another file the person chose, until that
    /// copy is replaced: "Not the same file" can undo the choice.
    #[serde(default)]
    chosen: String,
    /// Possible mistakes set aside with "It’s intentional" in Excel, by rule
    /// and cell. Kept after the workbook closes, until Excel's check lists one
    /// again without the mark, or a comparison here no longer finds it.
    #[serde(default)]
    aside: BTreeSet<String>,
    /// The fingerprint of a file too large to check when it was first seen,
    /// to tell whether it changed since.
    #[serde(default)]
    large: Option<(u64, u64)>,
    /// When the version marked as reviewed was checked: it stays the
    /// spreadsheet's last check, in Recent activity and the window's clock,
    /// across restarts, until a later version is checked. 0: none known.
    #[serde(default)]
    reviewed_ms: u64,
    #[serde(skip)]
    stamp: Option<(u64, u64)>,
    #[serde(skip)]
    issue: String,
    #[serde(skip)]
    result: Option<Summary>,
    #[serde(skip)]
    checked_ms: u64,
    // Manual reviews update the list without consuming the scheduled check.
    #[serde(skip)]
    preview: Option<(Job, Summary)>,
    #[serde(skip)]
    pending: Option<Alert>,
}

#[derive(Serialize, Deserialize, Clone, Debug, PartialEq)]
pub struct Job {
    id: String,
    hash: String,
    base: String,
}
impl Book {
    // A file whose saved copy came from another file, by choice, and wasn't
    // marked as reviewed since. Checking it doesn't end the choice.
    fn paired(&self) -> bool {
        !self.seen.is_empty() && self.chosen == self.seen && self.current != self.seen
    }
    fn job(&self, id: &str) -> Job {
        Job {
            id: id.into(),
            hash: self.current.clone(),
            base: self.seen.clone(),
        }
    }
    // Bind a suggestion to the exact earlier copy shown in the picker.
    fn choice(&self, id: &str) -> String {
        format!("{id}.{}", self.seen)
    }
    fn ready(&self) -> bool {
        self.issue.is_empty() && !self.current.is_empty() && self.current != self.seen
    }
    fn displayed(&self) -> Option<&Summary> {
        self.result.as_ref().or_else(|| {
            let (job, summary) = self.preview.as_ref()?;
            (self.ready() && job.hash == self.current && job.base == self.seen).then_some(summary)
        })
    }
    fn unchanged(&self) -> bool {
        self.displayed().is_some_and(|s| s.complete && s.unchanged)
    }
    fn needs(&self) -> bool {
        self.displayed().is_some_and(|s| s.blocking && !self.set_aside(s))
    }
    // Every possible mistake of this comparison was set aside in Excel.
    fn set_aside(&self, s: &Summary) -> bool {
        !s.mistakes.is_empty() && s.mistakes.iter().all(|k| self.aside.contains(k))
    }
    // Changed since its saved copy, and that change has a possible mistake:
    // its own row, in the window and the tray.
    fn flagged(&self) -> bool {
        self.ready() && !self.unchanged() && self.needs()
    }
}

#[derive(Deserialize, Clone, Debug)]
pub struct Alert {
    key: String,
    /// The open-workbook check's key for the same problem, which open_alert
    /// saves. Absent from summaries of the earlier version.
    #[serde(default)]
    open_key: Option<String>,
    /// The cell's row label and column heading with its address, for the
    /// notification. Hidden with the other details in private alerts.
    #[serde(default)]
    place: Option<String>,
    title: String,
    location: String,
}
impl Alert {
    fn keys(&self) -> impl Iterator<Item = &String> {
        std::iter::once(&self.key).chain(self.open_key.as_ref())
    }
    fn known(&self, known: &BTreeSet<String>) -> bool {
        self.keys().any(|k| known.contains(k))
    }
}
#[derive(Deserialize, Clone)]
pub struct Summary {
    #[serde(default)]
    pattern: Option<String>,
    #[serde(default)]
    unchanged: bool,
    text: String,
    complete: bool,
    blocking: bool,
    alerts: Vec<Alert>,
    /// Every possible mistake by rule and cell, as the open-workbook check
    /// names them, to tell when all were set aside there.
    #[serde(default)]
    mistakes: Vec<String>,
}
fn reviewable(r: &Summary) -> bool {
    r.complete && !r.blocking
}
#[derive(Serialize)]
pub struct Row {
    pattern: Option<String>,
    job: Job,
    name: String,
    parent: String,
    /// Where it is, to tell it's the same file as a workbook open in Excel.
    path: String,
    changed: u64,
    waiting_until: Option<u64>,
    checked_ms: Option<u64>,
    message: String,
    needs: bool,
    incomplete: bool,
    comparable: bool,
    new_file: bool,
    suggested: Option<String>,
    /// Earlier files most likely to be this one's earlier version, best first.
    likely: Vec<String>,
    missing: bool,
    bulk: bool,
    /// Compared with an earlier file the person chose: "Not the same file"
    /// undoes it.
    paired: bool,
    /// Too large to check: counted with the files that aren't checked.
    large: bool,
}
#[derive(Serialize)]
pub struct View {
    switched: bool,
    coverage: Option<Coverage>,
    supported: bool,
    name: Option<String>,
    rows: Vec<Row>,
    // Relative name, completed check time, and whether only file metadata changed.
    watched: Vec<(String, u64, bool)>,
    choices: Vec<(String, String)>,
    notice: String,
    next: Option<Job>,
    count: usize,
    bytes: u64,
    first: Option<FirstLook>,
}

/// What the first scan found: pairs that aren't the same file, the lint
/// result of each starting copy and the background comparison of each pair.
/// Only Attestory's own copies are read for it. After "Done" its summary is
/// gone, but what it found stays listed, quietly, until each file changes.
#[derive(Serialize, Deserialize, Clone, Default)]
struct First {
    #[serde(default)]
    not_same: BTreeSet<String>,
    #[serde(default)]
    found: BTreeMap<String, Found>,
    #[serde(default)]
    compared: BTreeMap<String, String>,
    /// Comparisons that failed: not tried again by themselves, and counted
    /// as checks that couldn't finish until the first look is done.
    #[serde(default)]
    failed: BTreeSet<String>,
    #[serde(default)]
    seq: u64,
    /// "Done" (or "Hide"): no summary, no tray rows, nothing counted as to
    /// check. The checks still left finish gently in the background.
    #[serde(default)]
    done: bool,
    /// After "Hide": the files still to check then, and only those.
    #[serde(default)]
    pending: BTreeSet<String>,
}
impl First {
    // Still to be checked by the first look: each file once. A version the
    // person has since reviewed isn't listed again; after "Done", nothing it
    // wasn't waiting for then, such as a new file.
    fn waits(&self, id: &str, b: &Book) -> bool {
        b.issue.is_empty() && !b.seen.is_empty() && !self.found.contains_key(id)
            && (!self.done || self.pending.contains(id))
    }
}
/// The lint of one starting copy: how many possible mistakes, and one short
/// sentence about them. Warnings aren't counted.
#[derive(Serialize, Deserialize, Clone, Default, Debug)]
pub struct Found {
    #[serde(default)]
    checked_ms: u64,
    #[serde(default)]
    copy: String,
    complete: bool,
    blocking: usize,
    text: String,
    /// The first cell with a possible mistake, for "Show in Excel".
    #[serde(default)]
    location: Option<String>,
    #[serde(default)]
    seq: u64,
    /// Every possible mistake shows on opening the file (error cells): such
    /// files come after those with a mistake nobody sees.
    #[serde(default)]
    visible: bool,
}
#[derive(Serialize)]
pub struct Earlier {
    key: String,
    newer: String,
    older: String,
    name: String,
    older_name: String,
    parent: String,
    text: Option<String>,
}
#[derive(Serialize)]
pub struct Mistake {
    checked_ms: u64,
    name: String,
    parent: String,
    text: String,
    /// "Show in Excel" names the spreadsheet by its ID and the starting
    /// copy that was checked; Rust alone knows the path.
    id: String,
    hash: String,
    location: Option<String>,
    /// Its path as the folder compares paths, to tell it's a spreadsheet
    /// open in Excel: Excel's own check then speaks for it.
    key: String,
}
/// The next background check: the lint of a copy, or with `older` the
/// comparison of a pair.
#[derive(Serialize, Clone, Debug, PartialEq)]
pub struct FirstJob {
    token: String,
    older: Option<String>,
}
#[derive(Serialize)]
pub struct FirstLook {
    /// After "Done": only the possible mistakes, listed on the home screen.
    done: bool,
    earlier: Vec<Earlier>,
    mistakes: Vec<Mistake>,
    unchecked: usize,
    waiting: usize,
    next: Option<FirstJob>,
}

fn file_name(relative: &Path) -> String {
    relative
        .file_name()
        .unwrap_or_default()
        .to_string_lossy()
        .into_owned()
}
fn parent_name(relative: &Path) -> String {
    relative
        .parent()
        .unwrap_or(Path::new(""))
        .display()
        .to_string()
}

#[derive(Serialize, Deserialize)]
struct Folder {
    #[serde(skip)]
    dir: PathBuf,
    root: PathBuf,
    #[serde(default)]
    scoped_ids: bool,
    books: BTreeMap<String, Book>,
    initialized: bool,
    /// Absent from indexes of the earlier version: those folders had their
    /// first scan already, so they get no summary.
    #[serde(default)]
    first: Option<First>,
    #[serde(skip)]
    notice: String,
    #[serde(skip)]
    offline: bool,
    #[serde(skip)]
    last_alert: u64,
    #[serde(skip)]
    checked: u64,
    #[serde(skip)]
    interrupted: bool,
    /// A scan took a file's place away: its saved copy is deleted once the
    /// index no longer names it.
    #[serde(skip)]
    evicted: bool,
    /// Spreadsheets closed in Excel whose last save the folder hadn't seen
    /// yet, by key, and when.
    #[serde(skip)]
    closed: BTreeMap<String, u64>,
    /// Spreadsheets open in Excel now, by key: their saves wait until they
    /// close, as Excel checks each one meanwhile.
    #[serde(skip)]
    open: BTreeSet<String>,
}

#[cfg(any(windows, test))]
fn online(attributes: u32) -> bool {
    // OFFLINE, RECALL_ON_OPEN, RECALL_ON_DATA_ACCESS. Never probe contents.
    attributes & (0x1000 | 0x40000 | 0x400000) != 0
}
fn local(meta: &fs::Metadata) -> Result<()> {
    #[cfg(windows)]
    {
        use std::os::windows::fs::MetadataExt;
        if online(meta.file_attributes()) {
            return Err(ONLINE.into());
        }
    }
    #[cfg(target_os = "macos")]
    {
        use std::os::macos::fs::MetadataExt;
        // sys/stat.h SF_DATALESS: opening a cloud placeholder can download it.
        if meta.st_flags() & 0x4000_0000 != 0 {
            return Err(ONLINE.into());
        }
    }
    if meta.file_type().is_symlink() {
        return Err("Link, not checked".into());
    }
    Ok(())
}

fn safe(root: &Path, path: &Path) -> Result<()> {
    if !watch::is_inside(root, path) {
        return Err(UNREADABLE.into());
    }
    for parent in path.ancestors() {
        let m = fs::symlink_metadata(parent).map_err(|_| UNREADABLE)?;
        local(&m)?;
        if parent == root {
            break;
        }
    }
    let actual = path.canonicalize().map_err(|_| UNREADABLE)?;
    if !actual.starts_with(root) || actual != path {
        return Err(UNREADABLE.into());
    }
    Ok(())
}

fn collect(root: &Path) -> Result<(Vec<PathBuf>, Vec<String>)> {
    let meta = fs::symlink_metadata(root)
        .map_err(|_| "Folder unavailable. Checking will resume when it returns.")?;
    local(&meta)?;
    if root.canonicalize().ok().as_deref() != Some(root) {
        return Err("Folder moved. Checking paused.".into());
    }
    let mut todo = vec![root.to_owned()];
    let mut found = vec![];
    let mut skipped = vec![];
    while let Some(dir) = todo.pop() {
        let label = dir.strip_prefix(root).unwrap_or(&dir).to_string_lossy();
        let entries = match fs::read_dir(&dir) {
            Ok(entries) => entries,
            Err(_) if dir == root => {
                return Err("Folder unavailable. Checking will resume when it returns.".into())
            }
            Err(_) => {
                skipped.push(label.into_owned());
                continue;
            }
        };
        for item in entries {
            let Ok(entry) = item else {
                skipped.push("Unreadable entry".into());
                continue;
            };
            let path = entry.path();
            if !watch::is_inside(root, &path) {
                continue;
            }
            let Ok(meta) = fs::symlink_metadata(&path) else {
                skipped.push(entry.file_name().to_string_lossy().into_owned());
                continue;
            };
            if meta.file_type().is_symlink() {
                skipped.push(path.strip_prefix(root).unwrap().display().to_string());
            } else if meta.is_dir() {
                if safe(root, &path).is_ok() {
                    todo.push(path)
                } else {
                    skipped.push(path.strip_prefix(root).unwrap().display().to_string())
                }
            } else if watch::is_workbook(&path) {
                found.push(path)
            }
        }
    }
    found.sort();
    Ok((found, skipped))
}

// Read one immutable ZIP image. Check both compressed and expanded limits
// before giving it to the portable engine. The scan never extracts parts.
fn read(root: &Path, path: &Path) -> Result<Vec<u8>> {
    safe(root, path)?;
    let mut options = fs::OpenOptions::new();
    options.read(true);
    #[cfg(windows)]
    {
        use std::os::windows::fs::OpenOptionsExt;
        options.custom_flags(0x00100000); // FILE_FLAG_OPEN_NO_RECALL
    }
    let file = options.open(path).map_err(|_| UNREADABLE)?;
    let meta = file.metadata().map_err(|_| UNREADABLE)?;
    local(&meta)?;
    if meta.len() > stream::FULL_FILE {
        return Err(LARGE.into());
    }
    let mut buf = Vec::new();
    file.take(stream::FULL_FILE + 1)
        .read_to_end(&mut buf)
        .map_err(|_| UNREADABLE)?;
    if buf.len() as u64 != meta.len() {
        return Err(UNREADABLE.into());
    }
    if !watch::is_complete_zip(&buf) {
        return Err(if encrypted(&buf) {
            PROTECTED
        } else {
            UNREADABLE
        }
        .into());
    }
    Ok(buf)
}

// Excel saves a password-protected workbook as an OLE compound file holding
// an EncryptedPackage stream instead of a ZIP. Recognize the file signature
// and the stream's name (UTF-16) in the bytes already read. Nothing is
// decrypted or parsed, and no password is ever asked for.
fn encrypted(bytes: &[u8]) -> bool {
    const SIGNATURE: [u8; 8] = [0xD0, 0xCF, 0x11, 0xE0, 0xA1, 0xB1, 0x1A, 0xE1];
    let name: Vec<u8> = "EncryptedPackage"
        .encode_utf16()
        .flat_map(u16::to_le_bytes)
        .collect();
    bytes.starts_with(&SIGNATURE) && bytes.windows(name.len()).any(|w| w == name.as_slice())
}

fn sheets(bytes: &[u8]) -> Result<Vec<String>> {
    use quick_xml::{events::Event, Reader};
    let mut zip = zip::ZipArchive::new(Cursor::new(bytes)).map_err(|_| UNREADABLE)?;
    if zip.len() > stream::MAX_PARTS {
        return Err(LARGE.into());
    }
    let mut total = 0u64;
    let mut names = BTreeSet::new();
    for i in 0..zip.len() {
        let part = zip.by_index_raw(i).map_err(|_| UNREADABLE)?;
        if part.name().ends_with(".xml") || part.name().ends_with(".rels") {
            total = total.saturating_add(part.size());
            if total > stream::FULL_XML {
                return Err(LARGE.into());
            }
            if part.name().len() > 1024 || !names.insert(part.name().to_string()) {
                return Err(UNREADABLE.into());
            }
        }
    }
    let mut xml = Vec::new();
    zip.by_name("xl/workbook.xml")
        .map_err(|_| UNREADABLE)?
        .take(stream::FULL_XML + 1)
        .read_to_end(&mut xml)
        .map_err(|_| UNREADABLE)?;
    if xml.len() as u64 > stream::FULL_XML {
        return Err(LARGE.into());
    }
    let mut reader = Reader::from_reader(xml.as_slice());
    let mut list = vec![];
    loop {
        match reader.read_event().map_err(|_| UNREADABLE)? {
            Event::Start(tag) | Event::Empty(tag) if tag.local_name().as_ref() == "sheet" => {
                list.push(
                    stream::attr(&tag, "name")
                        .map_err(|_| UNREADABLE)?
                        .to_lowercase(),
                );
            }
            Event::Eof => break,
            _ => {}
        }
    }
    if list.is_empty() {
        return Err(UNREADABLE.into());
    }
    list.sort();
    Ok(list)
}

const MONTHS: &[&str] = &[
    "jan",
    "january",
    "feb",
    "february",
    "mar",
    "march",
    "apr",
    "april",
    "may",
    "jun",
    "june",
    "jul",
    "july",
    "aug",
    "august",
    "sep",
    "sept",
    "september",
    "oct",
    "october",
    "nov",
    "november",
    "dec",
    "december",
];

// A name without what changes from one version to the next: copy numbers in
// parentheses, "copy", version suffixes and dates in common forms (2026-12-28,
// 12.28.26, 12-28-2026, 28 Dec 2026, Dec 2026, Dec). A date is only removed,
// never read, so day and month order doesn't matter. A year standing alone
// stays: "Budget 2026" and "Budget 2027" are different files. A shared stem
// only suggests a pair: the person still confirms it.
fn stem(path: &Path) -> String {
    let name = path
        .file_stem()
        .unwrap_or_default()
        .to_string_lossy()
        .to_lowercase();
    let mut words: Vec<&str> = name
        .split(|c: char| !c.is_alphanumeric())
        .filter(|w| !w.is_empty())
        .collect();
    let digits = |s: &str| !s.is_empty() && s.chars().all(|c| c.is_ascii_digit());
    let number = |s: &str, most: usize, top: u32| {
        digits(s) && s.len() <= most && s.parse::<u32>().is_ok_and(|n| (1..=top).contains(&n))
    };
    let year = |s: &str| s.len() == 4 && (s.starts_with("19") || s.starts_with("20")) && digits(s);
    let month = |s: &str| !s.is_empty() && MONTHS.contains(&s);
    let day = |s: &str| number(s, 2, 31);
    let mut kept = vec![];
    let mut i = 0;
    while i < words.len() {
        let at = |k: usize| words.get(i + k).copied().unwrap_or("");
        let skip = if year(at(0)) && number(at(1), 2, 12) && day(at(2)) {
            3 // 2026-12-28
        } else if day(at(0))
            && day(at(1))
            && (year(at(2)) || number(at(2), 2, 99) && at(2).len() == 2)
        {
            3 // 12.28.26, 12-28-2026, 28.12.2026
        } else if at(0).len() == 8
            && digits(at(0))
            && (at(0).starts_with("20") || at(0).starts_with("19"))
        {
            1 // 20261228
        } else if day(at(0)) && month(at(1)) {
            2 + usize::from(year(at(2))) // 28 Dec 2026, 28 Dec
        } else if month(at(0)) {
            // Dec, Dec 2026, Dec 28 2026, Dec 28
            let mut n = 1;
            if day(at(n)) && !year(at(n)) {
                n += 1;
            }
            if year(at(n)) {
                n += 1;
            }
            n
        } else if year(at(0)) && month(at(1)) {
            // 2026 Dec: the year belongs to the date
            2
        } else {
            0
        };
        if skip == 0 {
            kept.push(words[i]);
            i += 1;
        } else {
            i += skip;
        }
    }
    words = kept;
    if words.len() > 2 && words[0] == "copy" && words[1] == "of" {
        words.drain(..2);
    }
    while let Some(&last) = words.last() {
        let n = words.len();
        if matches!(last, "final" | "revised" | "copy" | "draft")
            || ["v", "rev", "version"]
                .iter()
                .any(|p| last.strip_prefix(p).is_some_and(digits))
        {
            words.pop();
        } else if n >= 2 && digits(last) && matches!(words[n - 2], "v" | "version" | "rev" | "copy")
        {
            words.truncate(n - 2);
        } else if n >= 2 && digits(last) && last.len() <= 3 && copy_number(&name, last) {
            words.pop(); // Budget (1)
        } else {
            break;
        }
    }
    words.join(" ")
}

// At least half of the sheet names in the larger workbook are in both.
fn shared_sheets(a: &[String], b: &[String]) -> bool {
    let shared = a.iter().filter(|name| b.contains(name)).count();
    shared > 0 && shared * 2 >= a.len().max(b.len())
}

// Whether the name ends with this number in parentheses: "Budget (1)".
fn copy_number(name: &str, number: &str) -> bool {
    name.trim_end().ends_with(&format!("({number})"))
}

impl Folder {
    fn create(dir: PathBuf, root: PathBuf) -> Result<Self> {
        if dir.exists() {
            return Err("Stop watching the previous folder first".into());
        }
        let f = Self::prepare(dir, root)?;
        f.save()?;
        Ok(f)
    }

    fn prepare(dir: PathBuf, root: PathBuf) -> Result<Self> {
        local(&fs::symlink_metadata(&root).map_err(|_| UNREADABLE)?)?;
        let root = root.canonicalize().map_err(|_| UNREADABLE)?;
        if !root.is_dir() || root.file_name().is_none() {
            return Err("Choose a folder on this computer".into());
        }
        #[cfg(windows)]
        if root
            .to_string_lossy()
            .to_uppercase()
            .starts_with(r"\\?\UNC\")
        {
            return Err("Choose a folder saved on this computer".into());
        }
        local(&fs::symlink_metadata(&root).map_err(|_| UNREADABLE)?)?;
        let parent = dir.parent().ok_or(STORAGE)?;
        fs::create_dir_all(parent).map_err(|_| STORAGE)?;
        let parent = parent.canonicalize().map_err(|_| STORAGE)?;
        #[cfg(windows)]
        for env in ["OneDrive", "OneDriveConsumer", "OneDriveCommercial"] {
            if std::env::var_os(env)
                .and_then(|p| PathBuf::from(p).canonicalize().ok())
                .is_some_and(|sync| parent.starts_with(sync))
            {
                return Err("Private storage must be outside OneDrive".into());
            }
        }
        if parent.starts_with(&root) || root.starts_with(parent.join("watched")) {
            return Err("Choose a folder separate from Attestory’s private storage".into());
        }
        Ok(Self {
            dir,
            root,
            scoped_ids: true,
            books: BTreeMap::new(),
            initialized: false,
            first: Some(First::default()),
            offline: false,
            notice: "Preparing the first copies…".into(),
            last_alert: 0,
            checked: 0,
            interrupted: false,
            evicted: false,
            closed: BTreeMap::new(),
            open: BTreeSet::new(),
        })
    }

    // Keep the current index authoritative until the replacement is fully
    // prepared. New copies have distinct IDs, even for identical relative paths.
    fn switch_to(&mut self, mut next: Self, progress: impl FnMut(usize, usize)) -> Result<()> {
        if self.root == next.root {
            return Err("You’re already watching this folder.".into());
        }
        let staged = next
            .scan_contents(clock(), true, progress)
            .and_then(|_| next.commit_replacement());
        if let Err(error) = staged {
            self.cleanup();
            return Err(error);
        }
        *self = next;
        self.cleanup();
        Ok(())
    }
    fn commit_replacement(&self) -> Result<()> {
        if self.books.values().any(|b| b.issue == STORAGE) {
            return Err(STORAGE.into());
        }
        if self.total() == 0 && (!self.books.is_empty() || !self.notice.is_empty()) {
            return Err(
                "No spreadsheets could be read. Check access or save the files on this computer."
                    .into(),
            );
        }
        self.save()
    }
    fn load(dir: PathBuf) -> Result<Self> {
        let mut f: Self =
            serde_json::from_slice(&fs::read(dir.join("index.json")).map_err(|_| STORAGE)?)
                .map_err(|_| STORAGE)?;
        f.dir = dir;
        f.offline = true;
        f.notice = "Checking folder…".into();
        // Bound deadlines persisted by older versions with a longer wait.
        let deadline = clock().saturating_add(QUIET);
        for book in f.books.values_mut() {
            book.due = book.due.min(deadline);
        }
        for (id, b) in &f.books {
            if *id != f.id(&b.relative)
                || !watch::is_inside(&f.root, &f.root.join(&b.relative))
                || (!b.seen.is_empty()
                    && (b.seen.len() != 64 || !b.seen.bytes().all(|c| c.is_ascii_hexdigit())))
            {
                return Err(STORAGE.into());
            }
        }
        f.cleanup();
        Ok(f)
    }
    fn id(&self, relative: &Path) -> String {
        // Existing installations still need their original relative-path IDs.
        if self.scoped_ids {
            let scoped = format!("{}\0{}", self.root.display(), relative.display());
            return digest(scoped.as_bytes());
        }
        digest(relative.to_string_lossy().as_bytes())
    }
    fn copy(&self, id: &str, hash: &str) -> PathBuf {
        self.dir.join(format!("{id}-{hash}.copy"))
    }
    fn save(&self) -> Result<()> {
        write_atomic(
            &self.dir.join("index.json"),
            &serde_json::to_vec(self).map_err(|_| STORAGE)?,
        )
        .map_err(|_| STORAGE.into())
    }
    fn cleanup(&self) {
        let wanted: BTreeSet<_> = self
            .books
            .iter()
            .filter(|(_, b)| !b.seen.is_empty())
            .map(|(id, b)| self.copy(id, &b.seen))
            .collect();
        if let Ok(list) = fs::read_dir(&self.dir) {
            for e in list.flatten() {
                let p = e.path();
                if matches!(
                    p.extension().and_then(|s| s.to_str()),
                    Some("copy" | "partial")
                ) && !wanted.contains(&p)
                {
                    let _ = fs::remove_file(p);
                }
            }
        }
    }
    fn stop(&self) -> Result<()> {
        if self.dir.exists() {
            fs::remove_dir_all(&self.dir)
                .map_err(|_| "Local copies could not be deleted. Try again.")?
        }
        Ok(())
    }
    fn total(&self) -> u64 {
        self.books.values().map(|b| b.size).sum()
    }
    fn scan(&mut self, now: u64, force: bool) -> Result<()> {
        self.scan_with_progress(now, force, |_, _| {})
    }
    fn scan_with_progress(
        &mut self,
        now: u64,
        force: bool,
        progress: impl FnMut(usize, usize),
    ) -> Result<()> {
        if self.scan_contents(now, force, progress)? {
            self.save()?;
        }
        if std::mem::take(&mut self.evicted) {
            self.cleanup();
        }
        Ok(())
    }
    fn scan_contents(
        &mut self,
        now: u64,
        force: bool,
        mut progress: impl FnMut(usize, usize),
    ) -> Result<bool> {
        let (paths, skipped) = collect(&self.root)?;
        let total = paths.len();
        if total == 0 {
            progress(0, 0);
        }
        self.notice = if skipped.is_empty() {
            String::new()
        } else {
            format!("Not checked: {}", skipped.join(", "))
        };
        let mut present = BTreeSet::new();
        let mut used = self.total();
        let mut dirty = !self.initialized || self.offline;
        // At most MAX_FILES are watched: the most recently changed. A file
        // with an unreviewed change or a possible mistake keeps its place
        // whatever its age. Files only online or links take no place: they
        // keep their own reason. Storage goes to the newest first too.
        let mut files: Vec<_> = paths
            .into_iter()
            .map(|path| {
                let relative = path.strip_prefix(&self.root).unwrap().to_owned();
                let id = self.id(&relative);
                let available = fs::symlink_metadata(&path)
                    .map_err(|_| UNREADABLE.to_owned())
                    .and_then(|m| local(&m));
                let stamp = available
                    .is_ok()
                    .then(|| watch::fingerprint(&path))
                    .flatten();
                let kept = self.books.get(&id).is_some_and(|b| b.ready() || b.needs());
                (path, relative, id, available, stamp, kept)
            })
            .collect();
        files.sort_by(|a, b| {
            let rank = |f: &(
                PathBuf,
                PathBuf,
                String,
                Result<()>,
                Option<(u64, u64)>,
                bool,
            )| { (f.4.is_some(), f.5, f.4.map(|s| s.1)) };
            rank(b).cmp(&rank(a)).then_with(|| a.0.cmp(&b.0))
        });
        let places = MAX_FILES.max(files.iter().filter(|f| f.5).count());
        let mut placed = 0;
        for (done, (path, relative, id, available, stamp, _)) in files.into_iter().enumerate() {
            progress(done, total);
            present.insert(id.clone());
            if stamp.is_some() {
                placed += 1;
            }
            if stamp.is_some() && placed > places {
                // No place: a quiet file loses its saved copy. If it changes
                // later, its first version is a quiet starting point.
                let old = self.books.remove(&id);
                let had_copy = old.as_ref().is_some_and(|b| !b.seen.is_empty());
                if old.as_ref().map(|b| b.issue.as_str()) != Some(UNWATCHED) {
                    dirty = true;
                }
                if had_copy {
                    used -= old.as_ref().unwrap().size;
                    self.evicted = true;
                }
                let new_file = !had_copy && old.as_ref().map_or(self.initialized, |b| b.new_file);
                self.books.insert(
                    id,
                    Book {
                        relative,
                        new_file,
                        issue: UNWATCHED.into(),
                        ..Default::default()
                    },
                );
                continue;
            }
            if let Some(b) = self.books.get(&id) {
                if !force && b.stamp == stamp && b.issue.is_empty() && stamp.is_some() {
                    continue;
                }
            }
            let mut b = self.books.remove(&id).unwrap_or_else(|| Book {
                relative,
                new_file: self.initialized,
                ..Default::default()
            });
            let old_issue = b.issue.clone();
            // A file that was only online or password-protected had no copy
            // yet: its first readable version is a starting point, as on the
            // first scan, with no question and no alert.
            if (old_issue == ONLINE || old_issue == PROTECTED) && b.seen.is_empty() {
                b.new_file = false;
            }
            let closed = self
                .closed
                .get(&key(&path))
                .is_some_and(|ms| now.saturating_sub(*ms) < CLOSED);
            let mut settled = false;
            let outcome = (|| -> Result<()> {
                available?;
                let len = stamp.ok_or(UNREADABLE)?.0;
                safe(&self.root, &path)?;
                if len > stream::FULL_FILE {
                    return Err(LARGE.into());
                }
                if used - b.size + len > MAX_BYTES {
                    return Err(FULL.into());
                }
                let bytes = read(&self.root, &path)?;
                if stamp != watch::fingerprint(&path) {
                    return Err(UNREADABLE.into());
                }
                let hash = digest(&bytes);
                if b.current != hash {
                    b.sheets = sheets(&bytes)?;
                    if b.seen.is_empty() && !b.new_file {
                        write_atomic(&self.copy(&id, &hash), &bytes).map_err(|_| STORAGE)?;
                        b.seen = hash.clone();
                        b.size = len;
                        b.seen_sheets = b.sheets.clone();
                        used += len;
                    }
                    b.current = hash;
                    b.changed = stamp.unwrap().1.min(now);
                    // Closed in Excel: the edits are done, no need to wait.
                    settled = closed;
                    b.due = if closed { now } else { now.saturating_add(QUIET) };
                    b.result = None;
                    b.pending = None;
                    if b.current == b.seen {
                        b.known.clear()
                    }
                    dirty = true;
                }
                b.stamp = stamp;
                Ok(())
            })();
            if settled {
                self.closed.remove(&key(&path));
            }
            let mut issue = outcome.err().unwrap_or_default();
            if issue == LARGE {
                // Only a file that changed since Attestory first saw it is
                // "changed": one with a saved copy did, as copies are small.
                let changed =
                    !b.seen.is_empty() || b.large.is_some_and(|first| Some(first) != stamp);
                if b.large.is_none() && b.seen.is_empty() {
                    b.large = stamp;
                }
                issue = if changed { LARGE_CHANGED } else { TOO_LARGE }.into();
            } else if issue.is_empty() {
                b.large = None;
            }
            b.issue = issue;
            if !b.issue.is_empty() {
                b.stamp = None;
                b.pending = None;
                b.result = None;
            }
            if b.issue != old_issue {
                dirty = true
            }
            self.books.insert(id, b);
        }
        for (id, b) in &mut self.books {
            if !present.contains(id) {
                b.issue = if skipped.is_empty() {
                    MISSING
                } else {
                    UNREADABLE
                }
                .into();
                b.pending = None;
                b.result = None;
            }
        }
        if self.carry_renamed() {
            dirty = true;
        }
        if total > 0 {
            progress(total, total);
        }
        self.initialized = true;
        self.offline = false;
        self.checked = now.max(1);
        self.interrupted = false;
        Ok(dirty)
    }

    // A file that disappeared while exactly one new file has its contents was
    // renamed or moved: the new file takes over its saved copy and state,
    // quietly. Only the private copy is renamed, never a workbook.
    fn carry_renamed(&mut self) -> bool {
        let mut gone: BTreeMap<String, Vec<String>> = BTreeMap::new();
        let mut fresh: BTreeMap<String, Vec<String>> = BTreeMap::new();
        for (id, b) in &self.books {
            if b.issue == MISSING && !b.seen.is_empty() && !b.current.is_empty() {
                gone.entry(b.current.clone()).or_default().push(id.clone());
            } else if b.issue.is_empty() && b.seen.is_empty() && b.new_file && !b.current.is_empty()
            {
                fresh.entry(b.current.clone()).or_default().push(id.clone());
            }
        }
        let mut carried = false;
        for (hash, old) in gone {
            let (Some([new]), [old]) = (fresh.get(&hash).map(Vec::as_slice), old.as_slice()) else {
                continue;
            };
            let previous = &self.books[old];
            if fs::rename(
                self.copy(old, &previous.seen),
                self.copy(new, &previous.seen),
            )
            .is_err()
            {
                continue;
            }
            let previous = self.books.remove(old).unwrap();
            let b = self.books.get_mut(new).unwrap();
            b.seen = previous.seen;
            b.seen_sheets = previous.seen_sheets;
            b.size = previous.size;
            b.known = previous.known;
            b.new_file = false;
            b.result = None;
            b.pending = None;
            carried = true;
        }
        carried
    }

    // "Remove from list" for a deleted or moved file: its saved copy and its
    // entry go. If it comes back, it is a new file.
    // "Not the same file": the chosen earlier file was wrong. The file is new
    // again, with its choices, and the copy taken from the other file goes.
    fn unpair(&mut self, job: &Job) -> Result<()> {
        let old = self.valid(job)?.clone();
        if !old.paired() {
            return Err(STALE.into());
        }
        let b = self.books.get_mut(&job.id).unwrap();
        b.seen.clear();
        b.chosen.clear();
        b.size = 0;
        b.seen_sheets.clear();
        b.known.clear();
        b.result = None;
        b.pending = None;
        b.preview = None;
        if let Err(e) = self.save() {
            self.books.insert(job.id.clone(), old);
            return Err(e);
        }
        let _ = fs::remove_file(self.copy(&job.id, &old.seen));
        Ok(())
    }
    fn remove(&mut self, job: &Job) -> Result<()> {
        let b = self
            .books
            .get(&job.id)
            .filter(|b| b.issue == MISSING && b.job(&job.id) == *job)
            .ok_or(STALE)?
            .clone();
        self.books.remove(&job.id);
        if let Err(e) = self.save() {
            self.books.insert(job.id.clone(), b);
            return Err(e);
        }
        if !b.seen.is_empty() {
            let _ = fs::remove_file(self.copy(&job.id, &b.seen));
        }
        Ok(())
    }

    fn rows(&self) -> Vec<Row> {
        let mut rows = vec![];
        // Earlier versions a new file can be compared with, by name.
        let earlier: Vec<_> = self
            .books
            .iter()
            .filter(|(_, b)| !b.seen.is_empty())
            .map(|(id, b)| (id, b, stem(&b.relative)))
            .collect();
        for (id, b) in &self.books {
            // Files only online, password-protected or over the limits are
            // one line each in the window, from the coverage counts.
            if [ONLINE, PROTECTED, UNWATCHED, FULL].contains(&b.issue.as_str()) {
                continue;
            }
            if b.issue.is_empty()
                && (!b.ready() || b.unchanged())
            {
                continue;
            }
            let new_file = !self.offline && b.ready() && b.seen.is_empty();
            let comparable = !self.offline && b.ready() && !new_file;
            let (suggested, likely) = if new_file {
                let base = stem(&b.relative);
                // Same name once dates, copy and version marks are left out,
                // most shared sheets first, then the most recently changed.
                let mut matches: Vec<_> = earlier
                    .iter()
                    .filter(|(_, other, name)| {
                        !base.is_empty() && *name == base && other.seen_sheets.len() > 0
                    })
                    .map(|(id, other, _)| {
                        (shared_sheets(&b.sheets, &other.seen_sheets), *id, *other)
                    })
                    .collect();
                matches.sort_by_key(|(fits, id, other)| {
                    (std::cmp::Reverse((*fits, other.changed)), *id)
                });
                let suggested = matches
                    .iter()
                    .find(|(fits, _, other)| {
                        *fits && b.relative.parent() == other.relative.parent()
                    })
                    .map(|(_, id, other)| other.choice(id));
                let likely = matches
                    .iter()
                    .take(5)
                    .map(|(_, id, other)| other.choice(id))
                    .collect();
                (suggested, likely)
            } else {
                (None, vec![])
            };
            let message = if !b.issue.is_empty() {
                b.issue.clone()
            } else if new_file {
                "New spreadsheet".into()
            } else if let Some(r) = b.displayed() {
                if r.blocking && b.set_aside(r) {
                    "Changed. Marked intentional in Excel.".into()
                } else {
                    r.text.clone()
                }
            } else {
                "Saved. Waiting to be checked.".into()
            };
            rows.push(Row {
                job: b.job(id),
                name: b
                    .relative
                    .file_name()
                    .unwrap_or_default()
                    .to_string_lossy()
                    .into_owned(),
                parent: b
                    .relative
                    .parent()
                    .unwrap_or(Path::new(""))
                    .display()
                    .to_string(),
                path: self.root.join(&b.relative).to_string_lossy().into_owned(),
                changed: b.changed,
                waiting_until: (comparable && b.displayed().is_none()).then_some(b.due),
                checked_ms: b.displayed().filter(|r| r.complete).map(|_| b.checked_ms),
                message,
                pattern: b.displayed().and_then(|s| s.pattern.as_ref()).map(|s| digest(s.as_bytes())),
                needs: b.needs(),
                incomplete: b.displayed().is_some_and(|s| !s.complete),
                new_file,
                comparable,
                suggested,
                likely,
                missing: b.issue == MISSING,
                bulk: comparable && b.result.as_ref().is_some_and(reviewable),
                paired: b.paired(),
                large: b.issue == TOO_LARGE || b.issue == LARGE_CHANGED,
            });
        }
        rows.sort_by_key(|r| (!r.needs, std::cmp::Reverse(r.changed)));
        rows
    }
    /// A spreadsheet of this folder closed in Excel: its edits are done.
    /// A change the folder has seen is due now; otherwise the next one it
    /// sees soon is (the final save may reach the folder after the close).
    fn closed_in_excel(&mut self, path: &Path, now: u64) {
        let k = key(&path.canonicalize().unwrap_or_else(|_| path.into()));
        self.closed.retain(|_, ms| now.saturating_sub(*ms) < CLOSED);
        let root = &self.root;
        let waiting = self.books.values_mut().find(|b| {
            key(&root.join(&b.relative)) == k && !b.seen.is_empty() && b.current != b.seen && b.result.is_none()
        });
        match waiting {
            Some(b) => b.due = b.due.min(now),
            None => {
                self.closed.insert(k, now);
            }
        }
    }
    // Only accelerate the exact saves the user saw, never a newer version.
    fn check_now(&mut self, jobs: &[Job], now: u64) -> Result<()> {
        for job in jobs {
            self.valid(job)?;
        }
        for job in jobs {
            let b = self.books.get_mut(&job.id).unwrap();
            if !b.seen.is_empty() && b.displayed().is_none() {
                b.due = b.due.min(now);
            }
        }
        Ok(())
    }

    // Open in Excel: Excel checks each save while it is open.
    fn in_excel(&self, b: &Book) -> bool {
        !self.open.is_empty() && self.open.contains(&key(&self.root.join(&b.relative)))
    }
    fn next(&self, now: u64) -> Option<Job> {
        if self.offline {
            return None;
        }
        self.books
            .iter()
            .find(|(_, b)| {
                b.ready() && !b.seen.is_empty() && b.result.is_none() && now >= b.due && !self.in_excel(b)
            })
            .map(|(id, b)| b.job(id))
    }
    fn bytes(&self, id: &str, prior: bool) -> Result<Vec<u8>> {
        let b = self.books.get(id).ok_or(STALE)?;
        let (buf, hash) = if prior {
            if b.seen.is_empty() {
                return Err(STALE.into());
            }
            let bytes = fs::read(self.copy(id, &b.seen)).map_err(|_| "Earlier copy unavailable")?;
            (bytes, &b.seen)
        } else {
            if self.offline || !b.ready() {
                return Err(STALE.into());
            }
            (read(&self.root, &self.root.join(&b.relative))?, &b.current)
        };
        if digest(&buf) != *hash {
            return Err(STALE.into());
        }
        Ok(buf)
    }
    // A starting copy by its token, "id.hash", as Attestory saved it. The
    // workbook itself is never read for it, so nothing is downloaded.
    fn saved(&self, token: &str) -> Result<Vec<u8>> {
        let (id, hash) = token.split_once('.').ok_or(STALE)?;
        let b = self.books.get(id).ok_or(STALE)?;
        if b.seen.is_empty() || b.seen != hash {
            return Err(STALE.into());
        }
        let bytes = fs::read(self.copy(id, hash)).map_err(|_| "Earlier copy unavailable")?;
        if digest(&bytes) != hash {
            return Err(STALE.into());
        }
        Ok(bytes)
    }
    fn valid(&self, job: &Job) -> Result<&Book> {
        self.books
            .get(&job.id)
            .filter(|b| b.ready() && b.job(&job.id) == *job && !self.offline)
            .ok_or_else(|| STALE.into())
    }
    /// The file to show in Excel, and whether it changed since the version
    /// compared (`hash`). Only a spreadsheet of this folder, by its ID.
    fn source(&self, id: &str, hash: Option<&str>) -> Result<(PathBuf, bool)> {
        let book = self.books.get(id).ok_or(GONE)?;
        let path = self.root.join(&book.relative);
        if !watch::is_inside(&self.root, &path) || !watch::is_workbook(&path) || !path.is_file() {
            return Err(GONE.into());
        }
        Ok((path, hash.is_some_and(|h| h != book.current)))
    }
    fn pair(&mut self, job: &Job, earlier: Option<&str>) -> Result<()> {
        if !self.valid(job)?.seen.is_empty() {
            return Err(STALE.into());
        }
        let source = earlier
            .map(|token| {
                let (id, hash) = token.split_once('.').ok_or(STALE)?;
                let book = self.books.get(id).ok_or(STALE)?;
                if book.seen.is_empty() || book.seen != hash {
                    return Err(STALE);
                }
                Ok(id)
            })
            .transpose()?;
        self.replace(job, source)
    }
    // Only possible mistakes need "Mark as intentional…" and its
    // confirmation. Changes worth reviewing are one click, so the
    // confirmation keeps its meaning. Either check, the window's or the
    // background one, can name a possible mistake.
    fn acknowledge(&mut self, job: &Job, summary: &Summary, intentional: bool) -> Result<()> {
        let book = self.valid(job)?;
        let mistake = |s: &Summary| s.blocking;
        if !summary.complete
            || (!intentional && (mistake(summary) || book.displayed().is_some_and(mistake)))
        {
            return Err("Review these changes before accepting this version.".into());
        }
        self.mark(job)
    }
    // "Mark all as reviewed": complete checks with no possible mistake.
    // Incomplete checks and files waiting for comparison have no result yet.
    fn mark_all(&mut self, batch: &[Job]) -> Result<()> {
        for item in batch {
            if self
                .valid(item)
                .is_ok_and(|b| b.result.as_ref().is_some_and(reviewable))
            {
                self.mark(item)?;
            }
        }
        Ok(())
    }
    fn mark(&mut self, job: &Job) -> Result<()> {
        self.replace(job, None)
    }
    fn replace(&mut self, job: &Job, earlier: Option<&str>) -> Result<()> {
        let old = self.valid(job)?.clone();
        let current = self.bytes(&job.id, false)?;
        let buf = if let Some(id) = earlier {
            self.bytes(id, true)?
        } else {
            current
        };
        if self.total() - old.size + buf.len() as u64 > MAX_BYTES {
            return Err(LIMIT.into());
        }
        let mut next = old.clone();
        next.seen = digest(&buf);
        next.size = buf.len() as u64;
        next.seen_sheets = sheets(&buf)?;
        // Marked as reviewed: a possible mistake that stays in this version
        // was said, or seen on its screen. While later saves keep it, it
        // stays quiet; once a save is checked without it, it may alert again.
        if earlier.is_none() {
            let said: Vec<String> = old
                .displayed()
                .map(|s| s.alerts.iter().flat_map(Alert::keys).cloned().collect())
                .unwrap_or_default();
            next.known.extend(said);
        } else {
            next.known.clear();
        }
        // Marked as reviewed: this version was checked, and when stays known.
        // An earlier copy chosen instead: this version wasn't compared with it.
        next.reviewed_ms = match earlier {
            None => old.displayed().filter(|s| s.complete).map_or(0, |_| old.checked_ms),
            Some(_) => 0,
        };
        next.pending = None;
        next.result = None;
        // A confirmed version is available immediately. Its first comparison
        // is explicitly requested, not a reason to interrupt the user.
        next.new_file = earlier.is_some() && next.current != next.seen;
        next.chosen = if earlier.is_some() { next.seen.clone() } else { String::new() };
        next.due = 0;
        let copy = self.copy(&job.id, &next.seen);
        write_atomic(&copy, &buf).map_err(|_| STORAGE)?;
        self.books.insert(job.id.clone(), next);
        if let Err(e) = self.save() {
            self.books.insert(job.id.clone(), old);
            let _ = fs::remove_file(copy);
            return Err(e);
        }
        if !old.seen.is_empty() {
            fs::remove_file(self.copy(&job.id, &old.seen))
                .map_err(|_| "Couldn’t remove the earlier copy")?
        }
        Ok(())
    }

    fn finish(&mut self, job: &Job, summary: Summary, now: u64, silent: bool) -> Result<()> {
        self.valid(job)?;
        self.bytes(&job.id, false)?;
        let b = self.books.get_mut(&job.id).unwrap();
        // A possible mistake no longer found: its mark from Excel ends, so
        // one that comes back counts again.
        if summary.complete {
            b.aside.retain(|k| summary.mistakes.contains(k));
        }
        if summary.complete && now >= b.due {
            let fresh = summary
                .alerts
                .iter()
                .find(|a| !a.known(&b.known) && !a.keys().any(|k| b.aside.contains(k)));
            if !silent && !b.new_file && summary.blocking && !summary.unchanged {
                if let Some(alert) = fresh {
                    b.pending = Some(alert.clone());
                    self.last_alert = now;
                }
            }
            b.known = summary
                .alerts
                .iter()
                .flat_map(Alert::keys)
                .cloned()
                .collect();
            // Until dispatch, a restart must re-evaluate the pending finding.
            if let Some(alert) = &b.pending {
                for k in alert.keys() {
                    b.known.remove(k);
                }
            }
            b.new_file = false;
        }
        b.checked_ms = now;
        b.result = Some(summary);
        self.save()
    }
}

use std::sync::{
    atomic::{AtomicBool, Ordering},
    Arc, Mutex,
};
use std::time::{Duration, Instant};
use tauri::{AppHandle, Emitter, Manager, WebviewWindow};
use tauri_plugin_dialog::DialogExt;
use tauri_plugin_notification::NotificationExt;

// Only flagged files need a destination in the popover. Never request a
// full folder view (or wait for a scanner) just to redraw the tray.
#[derive(Clone, Serialize, PartialEq)]
pub(crate) struct TrayFinding {
    place: String,
    pub(crate) path: String,
    job: Job,
    message: String,
    pub(crate) first: bool,
    checked_ms: u64,
}

// A separate snapshot keeps the tray responsive while the scanner owns the index.
#[derive(Clone, Serialize, Default, PartialEq)]
pub(crate) struct Coverage {
    #[serde(skip)]
    pub(crate) findings: Vec<TrayFinding>,
    name: String,
    covered: usize,
    unavailable: usize,
    pending: usize,
    pub(crate) needs: usize,
    /// The files counted in `needs`, by key: one open in Excel is counted
    /// once, by its own check, when it has one.
    #[serde(skip)]
    pub(crate) flagged: BTreeSet<String>,
    /// The files the first look lists with a possible mistake, by key.
    #[serde(skip)]
    pub(crate) first_flagged: BTreeSet<String>,
    changed: usize,
    pub(crate) awaiting_comparison: usize,
    /// Neither is a failed check: deleted or moved files, files only online
    /// and password-protected files are counted on their own.
    missing: usize,
    online: usize,
    protected: usize,
    /// Too large to check, and over the limits: not checked, but not
    /// unreadable either.
    large: usize,
    unwatched: usize,
    full: usize,
    total: usize,
    mac: bool,
    pub(crate) scanning: bool,
    offline: bool,
    gaps: bool,
    index_unavailable: bool,
    /// Checks of the first look that failed or stopped halfway.
    stopped: usize,
    checked: u64,
    latest_check_ms: u64,
    settling: bool,
    settling_count: usize,
    next_check_ms: Option<u64>,
    progress: Option<(usize, usize)>,
    /// The first look, until it is done: "Checking 500 spreadsheets".
    first: Option<FirstProgress>,
    /// The watched folder, for [`watches`]. Not sent to the window.
    #[serde(skip)]
    root: PathBuf,
}

/// How far the first look is: the spreadsheets with a starting copy, those
/// not checked yet, and the comparisons of earlier versions still to run.
#[derive(Clone, Serialize, Default, PartialEq, Debug)]
pub(crate) struct FirstProgress {
    total: usize,
    left: usize,
    compares: usize,
    /// Spreadsheets with a possible mistake so far.
    mistakes: usize,
    /// About how long the rest takes, at this run's pace per byte.
    eta_ms: Option<u64>,
}

/// When this run of the app started: a pace measured across a restart
/// would count the time the app wasn't running.
static STARTED: std::sync::OnceLock<u64> = std::sync::OnceLock::new();

/// The time the rest takes at this run's pace per byte: a check takes about
/// as long as the file is large, rests included, so counting files is far
/// off when the large ones come first. From the first check to the latest,
/// over the bytes checked after the first; from at least 10 checks and 15 s.
/// `checks`: (when, bytes) of each check; `left`: the bytes still to check.
fn eta(mut checks: Vec<(u64, u64)>, started: u64, left: u64) -> Option<u64> {
    checks.retain(|(t, _)| *t >= started);
    checks.sort_unstable();
    let (first, last) = (checks.first()?.0, checks.last()?.0);
    let bytes: u64 = checks[1..].iter().map(|(_, b)| b).sum();
    if checks.len() < 10 || last - first < 15_000 || bytes == 0 || left == 0 {
        return None;
    }
    Some(((last - first) as u128 * left as u128 / bytes as u128) as u64)
}

/// The time left as the window says it: between the pace per byte and the
/// pace per file, their geometric mean. Per byte alone ran short on a real
/// folder of 134 workbooks (a median of 0.69 of the time it took), per file
/// alone long (1.78), the mean 1.12, never more than an eighth short. Large
/// files first, per file is far off: the mean still halves the gap.
fn time_left(checks: Vec<(u64, u64)>, started: u64, left_bytes: u64, left_files: usize) -> Option<u64> {
    let mut run: Vec<u64> = checks.iter().map(|(t, _)| *t).filter(|t| *t >= started).collect();
    run.sort_unstable();
    let per_byte = eta(checks, started, left_bytes)?;
    let per_file = (run[run.len() - 1] - run[0]) as f64 / (run.len() - 1) as f64 * left_files as f64;
    Some((per_byte as f64 * per_file).sqrt() as u64)
}

impl Coverage {
    /// Reading the folder or running the first look: not done yet.
    pub(crate) fn checking(&self) -> bool {
        self.scanning || self.first.is_some()
    }
    pub(crate) fn no_coverage(&self) -> bool {
        self.covered == 0 && self.total > 0 && !self.scanning && !self.offline
    }
    pub(crate) fn limited(&self) -> bool {
        self.offline || self.gaps || self.unavailable > 0 || self.stopped > 0
    }
    /// The window's heading for `limited`: the folder out of reach, else a
    /// check that failed or stopped halfway.
    pub(crate) fn limited_words(&self) -> String {
        if self.offline { format!("Can’t reach {}", self.name) } else { "Some checks couldn’t finish".into() }
    }
    pub(crate) fn interrupted(&self) -> bool {
        self.offline || self.index_unavailable
    }

    pub(crate) fn fully_checked(&self) -> bool {
        self.latest_check_ms > 0 && self.total > 0 && self.covered == self.total
            && !self.settling && self.awaiting_comparison == 0 && self.missing == 0
            && self.pending == 0 && !self.limited() && !self.checking() && self.needs == 0
    }

    /// The window's heading when nothing needs a look, in its order
    /// (coverage.js, folderHeading): an empty folder, files that aren't
    /// checked, saves still settling, files gone, else up to date.
    pub(crate) fn quiet_words(&self) -> Option<String> {
        let excluded = self.online + self.protected + self.large + self.unwatched + self.full;
        if self.covered == 0 && self.total == 0 {
            Some("Waiting for spreadsheets".into())
        } else if self.covered > 0 && excluded > 0 {
            Some(format!("Watching {} spreadsheet{}", self.covered, if self.covered == 1 { "" } else { "s" }))
        } else if self.settling {
            Some(match self.settling_count {
                0 => "Checking saved spreadsheets soon".into(),
                1 => "1 spreadsheet saved".into(),
                n => format!("{n} spreadsheets saved"),
            })
        } else if self.missing > 0 {
            Some("Some spreadsheets are missing".into())
        } else if self.covered > 0 {
            Some("You’re up to date".into())
        } else {
            None
        }
    }
}

impl Folder {
    fn retry(&mut self) {
        // A failed comparison can have unchanged metadata. Allow the next
        // full scan to schedule it again without replaying completed work.
        for book in self.books.values_mut() {
            if book.result.as_ref().is_some_and(|s| !s.complete) {
                book.result = None;
            }
        }
    }
    fn coverage(&self) -> Coverage {
        let mut c = Coverage {
            name: crate::active::name_of(&self.root),
            scanning: self.checked == 0 && !self.interrupted,
            offline: self.interrupted,
            gaps: self.checked != 0 && !self.notice.is_empty(),
            checked: self.checked,
            mac: cfg!(target_os = "macos"),
            root: self.root.clone(),
            ..Default::default()
        };
        if c.scanning || c.offline {
            return c;
        }
        c.total = self.books.len();
        let now = clock();
        // The tray lists them as the window does: the folder's possible
        // mistakes, most recently changed first, then the first look's,
        // hidden ones first, in the order they were found.
        let (mut saved, mut looked) = (vec![], vec![]);
        for (id, b) in &self.books {
            if b.issue == MISSING {
                c.missing += 1;
                c.total -= 1;
            } else if b.issue == ONLINE {
                c.online += 1;
            } else if b.issue == PROTECTED {
                c.protected += 1;
            } else if b.issue == TOO_LARGE || b.issue == LARGE_CHANGED {
                c.large += 1;
            } else if b.issue == UNWATCHED {
                c.unwatched += 1;
            } else if b.issue == FULL {
                c.full += 1;
            } else if !b.issue.is_empty() {
                c.unavailable += 1;
            } else if b.seen.is_empty() {
                c.pending += 1;
            } else {
                c.covered += 1;
                c.latest_check_ms = c.latest_check_ms.max(self.completed_check(id, b));
                if b.ready() && !b.unchanged() {
                    c.changed += 1;
                    // Due: the quiet seconds after a save are over, or it
                    // was closed in Excel. Until then it's being edited.
                    // Open in Excel, Excel's own row says how it is.
                    if b.displayed().is_none() && !self.in_excel(b) {
                        if b.due <= now {
                            c.awaiting_comparison += 1;
                        } else {
                            c.settling = true;
                            c.settling_count += 1;
                            c.next_check_ms = Some(c.next_check_ms.unwrap_or(b.due).min(b.due));
                        }
                    }
                    if b.flagged() {
                        c.needs += 1;
                        let result = b.displayed().unwrap();
                        saved.push((std::cmp::Reverse(b.changed), TrayFinding {
                            place: parent_name(&b.relative),
                            path: self.root.join(&b.relative).to_string_lossy().into_owned(),
                            job: b.job(id),
                            message: result.text.clone(),
                            first: false,
                            checked_ms: if result.complete { b.checked_ms } else { 0 },
                        }));
                        c.flagged.insert(key(&self.root.join(&b.relative)));
                    }
                    if b.displayed().is_some_and(|r| !r.complete) {
                        c.gaps = true;
                    }
                }
            }
        }
        if let Some(first) = self.first.as_ref().filter(|f| !f.done) {
            for (id, b) in &self.books {
                if b.issue != MISSING && first.found.get(id).is_some_and(|f| f.copy == b.seen && f.blocking > 0) {
                    let path = self.root.join(&b.relative);
                    c.first_flagged.insert(key(&path));
                    if !c.flagged.contains(&key(&path)) {
                        let found = &first.found[id];
                        looked.push(((found.visible, found.seq), TrayFinding {
                            place: parent_name(&b.relative),
                            path: path.to_string_lossy().into_owned(),
                            job: b.job(id),
                            message: found.text.clone(),
                            first: true,
                            checked_ms: if found.complete { found.checked_ms } else { 0 },
                        }));
                    }
                }
            }
        }
        saved.sort_by_key(|(order, _)| *order);
        looked.sort_by_key(|(order, _)| *order);
        c.findings = saved.into_iter().map(|(_, f)| f).chain(looked.into_iter().map(|(_, f)| f)).collect();
        c.first = self.first_progress();
        c.stopped = self.first_stopped();
        c
    }
    // The first look's checks that failed or stopped halfway.
    fn first_stopped(&self) -> usize {
        let Some(first) = self.first.as_ref().filter(|f| !f.done) else {
            return 0;
        };
        let lints = self
            .books
            .iter()
            .filter(|(id, b)| {
                b.issue != MISSING
                    && !b.seen.is_empty()
                    && first
                        .found
                        .get(*id)
                        .is_some_and(|f| f.copy == b.seen && !f.complete)
            })
            .count();
        let compares = self
            .earlier_pairs()
            .iter()
            .filter(|(n, o)| {
                let (nb, ob) = (&self.books[n], &self.books[o]);
                !first.not_same.contains(&format!("{n} {o}"))
                    && first
                        .failed
                        .contains(&format!("{} {}", nb.choice(n), ob.choice(o)))
            })
            .count();
        lints + compares
    }
    // The same counts as the first look's summary, without building it.
    fn first_progress(&self) -> Option<FirstProgress> {
        let started = *STARTED.get_or_init(clock);
        let first = self.first.as_ref()?;
        let (mut total, mut left, mut left_bytes) = (0, 0, 0);
        for (id, b) in &self.books {
            if b.issue == MISSING || b.seen.is_empty() {
                continue;
            }
            total += 1;
            if first.waits(id, b) {
                left += 1;
                left_bytes += b.size;
            }
        }
        // After "Done" the earlier versions aren't summarized: not compared.
        let compares = self
            .earlier_pairs()
            .iter()
            .filter(|_| !first.done)
            .filter(|(n, o)| {
                let (nb, ob) = (&self.books[n], &self.books[o]);
                !first.not_same.contains(&format!("{n} {o}"))
                    && !first
                        .compared
                        .contains_key(&format!("{} {}", nb.choice(n), ob.choice(o)))
            })
            .count();
        let mistakes = self
            .books
            .iter()
            .filter(|(id, b)| b.issue != MISSING && first.found.get(*id).is_some_and(|f| f.copy == b.seen && f.blocking > 0))
            .count();
        let checks: Vec<(u64, u64)> = first.found.iter()
            .filter_map(|(id, f)| Some((f.checked_ms, self.books.get(id)?.size)))
            .collect();
        // A comparison reads two files: counted as two of the average size.
        let average = checks.iter().map(|(_, b)| b).sum::<u64>() / (checks.len() as u64).max(1);
        (left + compares > 0).then(|| FirstProgress {
            total,
            left,
            compares,
            mistakes,
            eta_ms: time_left(checks, started, left_bytes + 2 * average * compares as u64, left + 2 * compares),
        })
    }
}

pub(crate) fn tray_coverage(app: &AppHandle) -> Option<Coverage> {
    app.try_state::<Service>()?.coverage.lock().unwrap().clone()
}
/// Whether the folder flags this file as a possible mistake.
pub(crate) fn flags(coverage: Option<&Coverage>, path: &str) -> bool {
    coverage.is_some_and(|c| c.flagged.contains(&key(Path::new(path))))
}
#[cfg(test)]
pub(crate) fn first_finding(path: &str) -> TrayFinding {
    TrayFinding {
        place: String::new(),
        path: path.into(),
        job: Job { id: String::new(), hash: String::new(), base: String::new() },
        message: String::new(),
        first: true,
        checked_ms: 1,
    }
}
/// Whether two paths name the same spreadsheet, as the folder compares them.
pub(crate) fn same_file(a: &str, b: &str) -> bool {
    key(Path::new(a)) == key(Path::new(b))
}
/// Whether the first look lists this file with a possible mistake.
pub(crate) fn first_flags(coverage: Option<&Coverage>, path: &str) -> bool {
    coverage.is_some_and(|c| c.first_flagged.contains(&key(Path::new(path))))
}

/// Whether the watched folder holds this path, whether or not the folder
/// can be reached now: then the folder's own lines say what happened to it.
/// Reads the published coverage, never the folder lock held during scans.
pub(crate) fn watches(app: &AppHandle, path: &Path) -> bool {
    app.try_state::<Service>()
        .and_then(|s| s.coverage.lock().unwrap().as_ref().map(|c| c.root.clone()))
        .is_some_and(|root| inside(&root, path))
}
fn inside(root: &Path, path: &Path) -> bool {
    !root.as_os_str().is_empty() && Path::new(&key(path)).starts_with(key(root))
}

/// The subfolder of the watched folder a file is in, as the folder's own rows
/// show it ("2024", "Archive/Q3"); empty at the top. None outside the folder.
pub(crate) fn subfolder(app: &AppHandle, path: &Path) -> Option<String> {
    let root = app.try_state::<Service>()?.coverage.lock().unwrap().as_ref()?.root.clone();
    subfolder_of(&root, path)
}
fn subfolder_of(root: &Path, path: &Path) -> Option<String> {
    if !inside(root, path) {
        return None;
    }
    let parent: PathBuf = path.parent()?.components().skip(root.components().count()).collect();
    Some(parent.display().to_string())
}

struct Service {
    coverage: Mutex<Option<Coverage>>,
    dir: PathBuf,
    folder: Mutex<Option<Folder>>,
    rescan: AtomicBool,
    recent: Mutex<BTreeMap<String, u64>>,
    /// Workbooks closed in Excel, for the folder to apply.
    closed: Mutex<Vec<(PathBuf, u64)>>,
}

fn key(path: &Path) -> String {
    path.to_string_lossy()
        .trim_start_matches(r"\\?\")
        .to_lowercase()
}
pub(crate) fn open_alert(app: &AppHandle, path: &Path, problems: &[crate::active::Problem]) {
    if let Some(s) = app.try_state::<Service>() {
        s.recent.lock().unwrap().insert(key(path), clock());
        // Persist notification identities off the Excel completion path.
        // Otherwise a restart during the quiet period could repeat the alert.
        let keys: Vec<_> = problems.iter().map(|p| p.key.clone()).collect();
        let app = app.clone();
        let path = path.to_path_buf();
        tauri::async_runtime::spawn_blocking(move || {
            let service = app.state::<Service>();
            let mut guard = service.folder.lock().unwrap();
            if let Some(f) = guard.as_mut() {
                f.remember(&path, keys);
            }
        });
    }
}
/// What Excel's check of a workbook sets aside now. Applied off the Excel
/// path; the window and the tray are redrawn when it changes anything.
pub(crate) fn excel_aside(app: &AppHandle, path: &Path, keys: Vec<String>, flagged: Vec<String>) {
    let app = app.clone();
    let path = path.to_path_buf();
    tauri::async_runtime::spawn_blocking(move || {
        let service = app.state::<Service>();
        let mut guard = service.folder.lock().unwrap();
        let Some(f) = guard.as_mut() else { return };
        if !f.set_aside_in_excel(&path, keys.into_iter().collect(), &flagged.into_iter().collect()) {
            return;
        }
        *service.coverage.lock().unwrap() = Some(f.coverage());
        drop(guard);
        crate::checker::refresh(&app);
        let _ = app.emit_to("main", "folder-update", ());
    });
}
fn excel_busy(app: &AppHandle) -> bool {
    app.state::<crate::checker::Checker>()
        .active
        .lock()
        .unwrap()
        .busy()
        .is_some()
}
// Workbooks open in Excel, whose first-scan check goes first.
fn open_books(app: &AppHandle) -> BTreeSet<String> {
    app.state::<crate::checker::Checker>()
        .active
        .lock()
        .unwrap()
        .books
        .keys()
        .map(|p| key(p))
        .collect()
}
fn covered(app: &AppHandle, path: &Path) -> bool {
    let k = key(path);
    let s = app.state::<Service>();
    let mut recent = s.recent.lock().unwrap();
    recent.retain(|_, ms| clock().saturating_sub(*ms) < ALERT_MEMORY);
    let notified = recent.contains_key(&k);
    drop(recent);
    notified
        || app
            .state::<crate::checker::Checker>()
            .active
            .lock()
            .unwrap()
            .books
            .keys()
            .any(|p| key(p) == k)
}
fn preferences(app: &AppHandle) -> Result<crate::Settings> {
    Ok(crate::load_settings(&crate::settings_path(app)?))
}

fn notification(batch: &[(String, Alert)], private: bool) -> Option<(String, String)> {
    let (name, first) = batch.first()?;
    // The window's words: its heading for several, else the file's title
    // and the sentence its row shows.
    if batch.len() > 1 || private {
        return Some(("Attestory".into(), crate::active::to_check(batch.len()) + "."));
    }
    let place = first.place.as_deref().unwrap_or(&first.location);
    Some((
        crate::active::title_of(&crate::active::name_of(Path::new(name))),
        format!("{} at {place}.", first.title),
    ))
}

impl Folder {
    fn alerts(
        &mut self,
        now: u64,
        muted: bool,
        skip: impl Fn(&Path) -> bool,
    ) -> Vec<(String, Alert)> {
        let mut batch = vec![];
        if !muted
            && (self.offline || self.next(now + 3000).is_some() || now < self.last_alert + 3000)
        {
            return batch;
        }
        let mut dispatched = false;
        for b in self.books.values_mut() {
            if let Some(alert) = b.pending.take() {
                let path = self.root.join(&b.relative);
                // Metadata alone cannot distinguish a sync that preserved the timestamp.
                if !muted
                    && (!b.ready()
                        || !read(&self.root, &path).is_ok_and(|bytes| digest(&bytes) == b.current))
                {
                    b.stamp = None;
                    b.result = None;
                    continue;
                }
                dispatched = true;
                let fresh = !alert.known(&b.known);
                b.known.extend(alert.keys().cloned());
                if fresh && !muted && !skip(&path) {
                    batch.push((path.to_string_lossy().into_owned(), alert));
                }
            }
        }
        if dispatched {
            if let Err(message) = self.save() {
                self.notice = message;
                batch.clear();
            }
        }
        batch
    }
    // Keys of problems the open-workbook check alerted for this file. Folder
    // alerts carry the same key as open_key, so the folder comparison of the
    // same save stays quiet, also after a restart.
    // "It’s intentional" in Excel, or "Restore finding": Excel's check lists
    // `flagged` and sets `aside` of them aside. What it doesn't list, it says
    // nothing about: a fresh check after a restart sees no change. The
    // folder's comparison follows, and what is set aside doesn't alert.
    // True when it changed.
    fn set_aside_in_excel(&mut self, path: &Path, aside: BTreeSet<String>, flagged: &BTreeSet<String>) -> bool {
        let wanted = key(path);
        let root = self.root.clone();
        let Some(book) = self
            .books
            .values_mut()
            .find(|b| key(&root.join(&b.relative)) == wanted)
        else {
            return false;
        };
        let keys: BTreeSet<String> = book.aside.difference(flagged).cloned().chain(aside).collect();
        if book.aside == keys {
            return false;
        }
        book.known.extend(keys.iter().cloned());
        book.aside = keys;
        if let Err(message) = self.save() {
            self.notice = message;
        }
        true
    }
    fn remember(&mut self, path: &Path, keys: impl IntoIterator<Item = String>) {
        let wanted = key(path);
        let root = self.root.clone();
        if let Some(book) = self
            .books
            .values_mut()
            .find(|b| key(&root.join(&b.relative)) == wanted)
        {
            book.known.extend(keys);
            if let Err(message) = self.save() {
                self.notice = message;
            }
        }
    }
    // The newest file of each family, by the name matching of "Compare
    // with…?", with the one before it. Both need a starting copy and must
    // be readable now.
    fn earlier_pairs(&self) -> Vec<(String, String)> {
        let mut families: BTreeMap<(PathBuf, String), Vec<(&String, &Book)>> = BTreeMap::new();
        for (id, b) in &self.books {
            if b.issue.is_empty() && !b.seen.is_empty() && !b.seen_sheets.is_empty() {
                let base = stem(&b.relative);
                if !base.is_empty() {
                    let parent = b.relative.parent().unwrap_or(Path::new("")).to_owned();
                    families.entry((parent, base)).or_default().push((id, b));
                }
            }
        }
        let mut pairs = vec![];
        for mut family in families.into_values() {
            if family.len() < 2 {
                continue;
            }
            family
                .sort_by(|(_, a), (_, b)| (b.changed, &b.relative).cmp(&(a.changed, &a.relative)));
            let (newer, older) = (family[0], family[1]);
            if shared_sheets(&newer.1.seen_sheets, &older.1.seen_sheets) {
                pairs.push((newer.0.clone(), older.0.clone(), newer.1.changed));
            }
        }
        pairs.sort_by(|a, b| b.2.cmp(&a.2).then_with(|| a.0.cmp(&b.0)));
        pairs.into_iter().map(|(n, o, _)| (n, o)).collect()
    }
    // The summary after the first scan, until "Done". Nothing here changes a
    // starting copy, and nothing here alerts.
    fn first_look(&self, open: impl Fn(&Path) -> bool) -> Option<FirstLook> {
        let first = self.first.as_ref()?;
        if self.checked == 0 {
            return None;
        }
        // Out of reach after a scan, the results found so far stay: the
        // files didn't change. Nothing more is checked until it is back.
        let away = self.offline || self.interrupted;
        let mut earlier = vec![];
        let mut compare = None;
        let pairs = if first.done { vec![] } else { self.earlier_pairs() };
        for (newer, older) in pairs {
            let key = format!("{newer} {older}");
            if first.not_same.contains(&key) {
                continue;
            }
            let (n, o) = (&self.books[&newer], &self.books[&older]);
            let (nt, ot) = (n.choice(&newer), o.choice(&older));
            let text = first.compared.get(&format!("{nt} {ot}")).cloned();
            if text.is_none() && compare.is_none() {
                compare = Some(FirstJob {
                    token: nt.clone(),
                    older: Some(ot.clone()),
                });
            }
            earlier.push(Earlier {
                key,
                newer: nt,
                older: ot,
                name: file_name(&n.relative),
                older_name: file_name(&o.relative),
                parent: parent_name(&n.relative),
                text: text.filter(|t| !t.is_empty()),
            });
        }
        let mut mistakes = vec![];
        let mut unchecked = 0;
        let mut waiting = vec![];
        for (id, b) in &self.books {
            if b.issue == MISSING {
                continue;
            }
            if b.seen.is_empty() {
                // Only online, password-protected or unreadable at the
                // first scan: never read for this. Files too large or over
                // the limits have their own line in the list.
                if ![TOO_LARGE, LARGE_CHANGED, UNWATCHED, FULL].contains(&b.issue.as_str())
                    && !b.issue.is_empty()
                {
                    unchecked += 1;
                }
                continue;
            }
            match first.found.get(id).filter(|f| f.copy == b.seen) {
                Some(found) => {
                    // Changed since, with a possible mistake: its own row
                    // speaks for it, as in the tray. One row per spreadsheet.
                    if found.blocking > 0 && !b.flagged() {
                        mistakes.push((
                            (found.visible, found.seq),
                            Mistake {
                                checked_ms: if found.complete { found.checked_ms } else { 0 },
                                name: file_name(&b.relative),
                                parent: parent_name(&b.relative),
                                text: found.text.clone(),
                                id: id.clone(),
                                hash: b.seen.clone(),
                                location: found.location.clone(),
                                key: key(&self.root.join(&b.relative)),
                            },
                        ));
                    }
                    if !found.complete {
                        unchecked += 1;
                    }
                }
                None if first.waits(id, b) => waiting.push((
                    !open(&self.root.join(&b.relative)),
                    b.relative.clone(),
                    b.choice(id),
                )),
                // Reviewed since, or after "Done": nothing to say about it.
                None if first.done || first.found.contains_key(id) => {}
                None => unchecked += 1,
            }
        }
        // Mistakes nobody sees on opening the file first. Otherwise results
        // stay in the order they arrived: a row only ever moves down.
        mistakes.sort_by_key(|(order, _)| *order);
        waiting.sort();
        let lint = |t: &(bool, PathBuf, String)| FirstJob {
            token: t.2.clone(),
            older: None,
        };
        // Files open in Excel first, then the comparisons, then the rest.
        let next = waiting
            .first()
            .filter(|t| !t.0)
            .map(lint)
            .or(compare)
            .or_else(|| waiting.first().map(lint));
        if first.done && mistakes.is_empty() && waiting.is_empty() {
            return None;
        }
        Some(FirstLook {
            done: first.done,
            earlier,
            mistakes: mistakes.into_iter().map(|(_, m)| m).collect(),
            unchecked,
            waiting: if away { 0 } else { waiting.len() },
            next: next.filter(|_| !away),
        })
    }
    fn first_mut(&mut self) -> Result<&mut First> {
        self.first.as_mut().ok_or_else(|| STALE.into())
    }
    // Only records the result: no alert, no finding key, no copy changes.
    fn first_found(&mut self, token: &str, mut found: Found) -> Result<()> {
        self.saved_token(token)?;
        let (id, hash) = token.split_once('.').unwrap();
        let first = self.first_mut()?;
        first.seq += 1;
        found.checked_ms = clock();
        found.seq = first.seq;
        found.copy = hash.into();
        found.text = found.text.chars().take(200).collect();
        found.location = found.location.filter(|l| crate::show::valid_location(l));
        first.found.insert(id.into(), found);
        self.save()
    }
    fn first_compared(&mut self, newer: &str, older: &str, text: &str) -> Result<()> {
        self.saved_token(newer)?;
        self.saved_token(older)?;
        let text = text.chars().take(200).collect();
        let first = self.first_mut()?;
        let key = format!("{newer} {older}");
        first.failed.remove(&key);
        first.compared.insert(key, text);
        self.save()
    }
    fn first_compare_failed(&mut self, newer: &str, older: &str) -> Result<()> {
        self.saved_token(newer)?;
        self.saved_token(older)?;
        let first = self.first_mut()?;
        let key = format!("{newer} {older}");
        first.compared.insert(key.clone(), String::new());
        first.failed.insert(key);
        self.save()
    }
    fn not_same(&mut self, key: &str) -> Result<()> {
        let known = self
            .earlier_pairs()
            .iter()
            .any(|(n, o)| format!("{n} {o}") == key);
        if !known {
            return Err(STALE.into());
        }
        self.first_mut()?.not_same.insert(key.into());
        self.save()
    }
    // The summary ends; its possible mistakes stay listed, no longer counted.
    fn first_done(&mut self) -> Result<()> {
        let before = self.first.clone();
        let pending = match &self.first {
            Some(first) => self.books.iter().filter(|(id, b)| first.waits(id, b)).map(|(id, _)| id.clone()).collect(),
            None => return Ok(()),
        };
        let first = self.first.as_mut().unwrap();
        first.done = true;
        first.pending = pending;
        if let Err(e) = self.save() {
            self.first = before;
            return Err(e);
        }
        Ok(())
    }
    // A token names a book's current starting copy.
    fn saved_token(&self, token: &str) -> Result<()> {
        let (id, hash) = token.split_once('.').ok_or(STALE)?;
        self.books
            .get(id)
            .filter(|b| !b.seen.is_empty() && b.seen == hash)
            .map(|_| ())
            .ok_or_else(|| STALE.into())
    }
    // A scan only discovers files. Only a completed check of this version
    // can supply a workbook timestamp.
    fn completed_check(&self, id: &str, b: &Book) -> u64 {
        if b.ready() {
            return if b.displayed().is_some_and(|r| r.complete) { b.checked_ms } else { 0 };
        }
        // Marked as reviewed: its check is still the latest of this version.
        if b.reviewed_ms > 0 && b.current == b.seen {
            return b.reviewed_ms;
        }
        self.first.as_ref().and_then(|f| f.found.get(id))
            .filter(|f| f.complete && f.copy == b.seen)
            .map_or(0, |f| f.checked_ms)
    }

    fn view(&self, paused: bool) -> View {
        self.view_with(paused, |_| false)
    }
    fn view_with(&self, paused: bool, open: impl Fn(&Path) -> bool) -> View {
        View {
            switched: false,
            coverage: Some(self.coverage()),
            supported: true,
            name: Some(crate::active::name_of(&self.root)),
            rows: self.rows(),
            watched: self.books.iter()
                .filter(|(_, b)| b.issue.is_empty() && !b.seen.is_empty())
                .map(|(id, b)| (b.relative.display().to_string(), self.completed_check(id, b), b.unchanged()))
                .collect(),
            choices: self
                .books
                .iter()
                .filter(|(_, b)| b.size > 0)
                .map(|(id, b)| (b.choice(id), b.relative.display().to_string()))
                .collect(),
            notice: if paused {
                "Checking paused".into()
            } else {
                self.notice.clone()
            },
            next: if paused { None } else { self.next(clock()) },
            count: self.books.values().filter(|b| b.size > 0).count(),
            bytes: self.total(),
            first: self.first_look(open).map(|mut look| {
                if paused {
                    look.next = None;
                }
                look
            }),
        }
    }
}

pub(crate) fn start(app: &AppHandle) {
    if !cfg!(any(windows, target_os = "macos")) {
        return;
    }
    let Ok(dir) = app.path().app_local_data_dir().map(|d| d.join("watched")) else {
        return;
    };
    let folder = Folder::load(dir.clone()).ok();
    let coverage = folder.as_ref().map(Folder::coverage).or_else(|| {
        dir.exists().then(|| Coverage {
            offline: true,
            name: "Folder unavailable".into(),
            index_unavailable: true,
            ..Default::default()
        })
    });
    app.manage(Service {
        coverage: Mutex::new(coverage),
        dir,
        folder: Mutex::new(folder),
        rescan: AtomicBool::new(true),
        recent: Default::default(),
        closed: Default::default(),
    });
    let app = app.clone();
    std::thread::spawn(move || {
        let changed = Arc::new(AtomicBool::new(true));
        let signal = changed.clone();
        let lost = Arc::new(AtomicBool::new(false));
        let loss = lost.clone();
        let touched = Arc::new(Mutex::new(BTreeSet::new()));
        let writes = touched.clone();
        let mut watcher = notify::recommended_watcher(move |e: notify::Result<notify::Event>| {
            if watch::lost_events(&e) {
                loss.store(true, Ordering::Release);
            } else if let Ok(event) = e {
                if event.kind.is_access() {
                    return;
                }
                let mut paths = writes.lock().unwrap();
                for path in event.paths {
                    if paths.len() >= MAX_FILES {
                        loss.store(true, Ordering::Release);
                        break;
                    }
                    if watch::is_workbook(&path) {
                        paths.insert(key(&path));
                    }
                }
                signal.store(true, Ordering::Release);
            }
        })
        .ok();
        let mut tracking = watch::Folders::new();
        let service = app.state::<Service>();
        let mut last = Instant::now();
        let mut tick = clock();
        let mut previous = None;
        let mut retry_delay = 2;
        let mut wake = 0;
        let mut paused = false;
        loop {
            std::thread::sleep(Duration::from_secs(1));
            let mut guard = service.folder.lock().unwrap();
            let root = guard.as_ref().map(|f| f.root.clone());
            if previous != root {
                retry_delay = 2;
                if let Some(w) = watcher.as_mut() {
                    tracking.set(w, root.iter().cloned().collect());
                }
                previous = root;
                changed.store(true, Ordering::Release);
            }
            let Some(f) = guard.as_mut() else { continue };
            f.open = open_books(&app);
            for (path, ms) in std::mem::take(&mut *service.closed.lock().unwrap()) {
                f.closed_in_excel(&path, ms);
            }
            let Ok(prefs) = preferences(&app) else {
                continue;
            };
            if prefs.paused_all != paused {
                paused = prefs.paused_all;
                let _ = app.emit_to("main", "folder-update", ());
            }
            if prefs.paused_all {
                f.alerts(clock(), true, |_| true);
                service.rescan.store(true, Ordering::Release);
                continue;
            }
            if excel_busy(&app) {
                continue;
            }
            let now = clock();
            let resumed = now.saturating_sub(tick) > 90_000;
            tick = now;
            let force = resumed
                || lost.swap(false, Ordering::AcqRel)
                || service.rescan.swap(false, Ordering::AcqRel)
                || last.elapsed() > Duration::from_secs(90);
            let event = changed.swap(false, Ordering::AcqRel);
            let mut refresh = false;
            // The watcher can lose its registration when a folder moves.
            // Retry promptly after a transient loss, backing off on a long outage.
            let interval = if f.offline { retry_delay } else { 30 };
            if event || force || last.elapsed() >= Duration::from_secs(interval) {
                if let Some(w) = watcher.as_mut() {
                    tracking.refresh(w);
                }
                let paths = std::mem::take(&mut *touched.lock().unwrap());
                // A sync client may preserve both the file size and its timestamp.
                if !paths.is_empty() {
                    for b in f.books.values_mut() {
                        if paths.contains(&key(&f.root.join(&b.relative))) {
                            b.stamp = None;
                        }
                    }
                }
                let full = force || f.offline;
                let scan = if f.checked == 0 || f.interrupted {
                    let mut status = f.coverage();
                    status.scanning = true;
                    status.offline = false;
                    let mut sent = None::<Instant>;
                    f.scan_with_progress(now, full, |done, total| {
                        if done != total
                            && sent.is_some_and(|t| t.elapsed() < Duration::from_millis(120))
                        {
                            return;
                        }
                        sent = Some(Instant::now());
                        status.progress = Some((done, total));
                        *service.coverage.lock().unwrap() = Some(status.clone());
                        let _ = app.emit_to("main", "folder-progress", &status);
                        crate::checker::refresh(&app);
                    })
                } else {
                    f.scan(now, full)
                };
                if let Err(message) = scan {
                    f.interrupted = true;
                    f.offline = true;
                    f.notice = message;
                }
                retry_delay = if f.offline && !force && !event {
                    (retry_delay * 2).min(30)
                } else { 2 };
                last = Instant::now();
                refresh = true;
            }
            if f.next(now).is_some() && now >= wake {
                refresh = true;
                wake = now + 5000
            }
            let batch = f.alerts(now, prefs.alerts_muted, |path| covered(&app, path));
            if let Some((title, body)) = notification(&batch, prefs.private_alerts)
                .filter(|_| crate::checker::immediate_alert(&app, batch.iter().map(|(path, _)| PathBuf::from(path)))) {
                let _ = app.notification().builder().title(title).body(body).show();
            }
            if refresh {
                *service.coverage.lock().unwrap() = Some(f.coverage());
            }
            drop(guard);
            if refresh {
                crate::checker::refresh(&app);
                let _ = app.emit_to("main", "folder-update", ());
            }
        }
    });
}

/// A workbook closed in Excel: if it's in the watched folder, its review
/// needn't wait for the folder's quiet period.
pub fn closed_in_excel(app: &AppHandle, path: &Path) {
    let Some(s) = app.try_state::<Service>() else {
        return;
    };
    // The folder applies it: a scan may hold the folder for a while.
    s.closed.lock().unwrap().push((path.to_path_buf(), clock()));
}

/// For "Show in Excel": a spreadsheet of the watched folder, by its ID.
pub fn show_source(app: &AppHandle, id: &str, hash: Option<&str>) -> Result<(PathBuf, bool)> {
    let svc = app.try_state::<Service>().ok_or(GONE)?;
    let guard = svc.folder.lock().unwrap();
    guard.as_ref().ok_or(GONE)?.source(id, hash)
}

fn main_only(window: &WebviewWindow) -> Result<()> {
    if window.label() != "main" {
        return Err("Unavailable".into());
    }
    Ok(())
}

fn switch_message(previous: &Path, candidate: &Path) -> String {
    let mut old = crate::active::name_of(previous);
    let mut new = crate::active::name_of(candidate);
    // Only the native confirmation needs the full paths for duplicate names.
    if old.eq_ignore_ascii_case(&new) {
        old = previous.display().to_string();
        new = candidate.display().to_string();
    }
    // In the words of "Stop watching": what goes, what stays, and when
    // alerts start.
    format!("Watch “{new}” instead of “{old}”?\n\nThis deletes the saved copies of “{old}”. Your spreadsheets stay where they are. Alerts start with the next changes in “{new}”.")
}

// Wait for confirmation without holding the index lock. Recheck the selection
// after the dialog closes, since the old folder may have been stopped meanwhile.
fn change_folder(app: &AppHandle, service: &Service, root: &Path) -> Result<bool> {
    let previous = service
        .folder
        .lock()
        .unwrap()
        .as_ref()
        .ok_or(STALE)?
        .root
        .clone();
    let candidate = Folder::prepare(service.dir.clone(), root.to_owned())?;
    if previous == candidate.root {
        return Err("You’re already watching this folder.".into());
    }
    fs::read_dir(&candidate.root)
        .map_err(|_| "We can’t open this folder. Check your access and try again.")?;
    let confirmed = app
        .dialog()
        .message(switch_message(&previous, &candidate.root))
        .title("Change folder")
        .buttons(tauri_plugin_dialog::MessageDialogButtons::OkCancelCustom(
            "Change folder".into(),
            "Cancel".into(),
        ))
        .blocking_show();
    if !confirmed {
        return Ok(false);
    }
    let mut guard = service.folder.lock().unwrap();
    let f = guard.as_mut().filter(|f| f.root == previous).ok_or(STALE)?;
    let mut last = None::<Instant>;
    f.switch_to(candidate, |done, total| {
        if done == total || last.map_or(true, |t| t.elapsed() >= Duration::from_millis(120)) {
            last = Some(Instant::now());
            let _ = app.emit_to("main", "folder-switch-progress", (done, total));
        }
    })
    .map_err(|e| format!("{e} Your previous folder is still selected."))?;
    service.recent.lock().unwrap().clear();
    service.rescan.store(true, Ordering::Release);
    *service.coverage.lock().unwrap() = Some(f.coverage());
    crate::checker::refresh(app);
    Ok(true)
}

// All operations that touch disk or wait for the native dialog run off
// the UI thread. No filesystem permission is granted to the webview.
#[tauri::command]
pub async fn folder_action(
    window: WebviewWindow,
    app: AppHandle,
    action: String,
    job: Option<Job>,
    earlier: Option<String>,
    summary: Option<Summary>,
    batch: Option<Vec<Job>>,
    token: Option<String>,
    found: Option<Found>,
    text: Option<String>,
    key: Option<String>,
) -> Result<View> {
    main_only(&window)?;
    tauri::async_runtime::spawn_blocking(move || {
        let service = app
            .try_state::<Service>()
            .ok_or("Folder checking is unavailable")?;
        let selected = if matches!(action.as_str(), "choose" | "change") {
            app.dialog()
                .file()
                .blocking_pick_folder()
                .map(|file| {
                    file.into_path()
                        .map_err(|_| "Choose a folder on this computer")
                })
                .transpose()?
        } else {
            None
        };
        let switched = match (action.as_str(), selected.as_ref()) {
            ("change", Some(root)) => change_folder(&app, &service, root)?,
            _ => false,
        };
        let mut guard = service.folder.lock().unwrap();
        if let Some(root) = selected.filter(|_| action == "choose") {
            if guard.is_some() {
                return Err("Stop watching the previous folder first".into());
            }
            *guard = Some(Folder::create(service.dir.clone(), root)?);
            service.rescan.store(true, Ordering::Release);
        }
        if action == "stop" {
            if let Some(f) = guard.as_ref() {
                f.stop()?
            } else if service.dir.exists() {
                fs::remove_dir_all(&service.dir).map_err(|_| STORAGE)?
            }
            *guard = None;
            *service.coverage.lock().unwrap() = None;
            crate::checker::refresh(&app);
            service.recent.lock().unwrap().clear();
        }
        let Some(f) = guard.as_mut() else {
            let broken = service.dir.exists();
            return Ok(View {
                switched: false,
                coverage: service.coverage.lock().unwrap().clone(),
                supported: true,
                name: broken.then(|| "Unavailable".into()),
                rows: vec![],
                watched: vec![],
                choices: vec![],
                notice: if broken {
                    "Local index unavailable. Stop watching to remove its copies.".into()
                } else {
                    String::new()
                },
                next: None,
                count: 0,
                bytes: 0,
                first: None,
            });
        };
        let prefs = preferences(&app)?;
        match action.as_str() {
            "status" | "choose" | "change" => {}
            "retry" => {
                f.retry();
                service.rescan.store(true, Ordering::Release);
            }
            // Paused, nothing starts: the button isn't shown then.
            "check-now" => {
                if !prefs.paused_all {
                    f.check_now(&batch.ok_or(STALE)?, clock())?
                }
            }
            "all" => f.mark_all(&batch.unwrap_or_default())?,
            "remove" => f.remove(&job.ok_or(STALE)?)?,
            "unpair" => f.unpair(&job.ok_or(STALE)?)?,
            "first-found" => f.first_found(&token.ok_or(STALE)?, found.ok_or(STALE)?)?,
            // Without a text, the comparison failed.
            "first-compared" => match text {
                Some(text) => {
                    f.first_compared(&token.ok_or(STALE)?, &earlier.ok_or(STALE)?, &text)?
                }
                None => f.first_compare_failed(&token.ok_or(STALE)?, &earlier.ok_or(STALE)?)?,
            },
            "not-same" => f.not_same(&key.ok_or(STALE)?)?,
            "first-done" => f.first_done()?,
            _ => {
                let job = job.ok_or(STALE)?;
                let path = f.root.join(&f.valid(&job)?.relative);
                if matches!(action.as_str(), "finish" | "failed")
                    && (prefs.paused_all || excel_busy(&app))
                {
                    return Ok(f.view(true));
                }
                match action.as_str() {
                    "seen" | "intentional" => {
                        f.acknowledge(&job, &summary.ok_or(STALE)?, action == "intentional")?
                    }
                    "pair" => f.pair(&job, earlier.as_deref())?,
                    "preview" => {
                        let b = f.books.get_mut(&job.id).ok_or(STALE)?;
                        if b.result.is_none() && b.job(&job.id) == job {
                            b.checked_ms = clock();
                        }
                        b.preview = Some((job, summary.ok_or(STALE)?));
                    }
                    "finish" => {
                        let silent = prefs.alerts_muted || prefs.paused_all || covered(&app, &path);
                        f.finish(&job, summary.ok_or(STALE)?, clock(), silent)?;
                    }
                    "failed" => {
                        let b = f.books.get_mut(&job.id).unwrap();
                        b.result = Some(Summary {
                            pattern: None,
                            text: "Changed. Couldn’t complete the comparison.".into(),
                            complete: false,
                            unchanged: false,
                            blocking: false,
                            alerts: vec![],
                            mistakes: vec![],
                        });
                    }
                    _ => return Err(STALE.into()),
                }
            }
        }
        let open = open_books(&app);
        f.open = open.clone();
        let mut view = f.view_with(prefs.paused_all, |p| open.contains(&crate::folder::key(p)));
        view.switched = switched;
        if action != "status" {
            *service.coverage.lock().unwrap() = view.coverage.clone();
            crate::checker::refresh(&app);
        }
        // Checks of workbooks open in Excel come first, also before the
        // first scan's checks.
        if excel_busy(&app) {
            view.next = None;
            if let Some(look) = view.first.as_mut() {
                look.next = None;
            }
        }
        Ok(view)
    })
    .await
    .map_err(|_| "Folder check interrupted".to_string())?
}

#[tauri::command]
pub async fn folder_bytes(
    window: WebviewWindow,
    app: AppHandle,
    job: Job,
    prior: bool,
) -> Result<tauri::ipc::Response> {
    main_only(&window)?;
    tauri::async_runtime::spawn_blocking(move || {
        let svc = app.try_state::<Service>().ok_or(STALE)?;
        let guard = svc.folder.lock().unwrap();
        let f = guard.as_ref().ok_or(STALE)?;
        f.valid(&job)?;
        let bytes = f.bytes(&job.id, prior)?;
        Ok(tauri::ipc::Response::new(bytes))
    })
    .await
    .map_err(|_| "Folder read interrupted".to_string())?
}

// A starting copy for the first scan's summary, by its token. Only
// Attestory's own copies are served: never a workbook, never a path.
#[tauri::command]
pub async fn folder_copy(
    window: WebviewWindow,
    app: AppHandle,
    token: String,
) -> Result<tauri::ipc::Response> {
    main_only(&window)?;
    tauri::async_runtime::spawn_blocking(move || {
        let svc = app.try_state::<Service>().ok_or(STALE)?;
        let guard = svc.folder.lock().unwrap();
        let f = guard.as_ref().ok_or(STALE)?;
        f.first.as_ref().ok_or(STALE)?;
        Ok(tauri::ipc::Response::new(f.saved(&token)?))
    })
    .await
    .map_err(|_| "Folder read interrupted".to_string())?
}
