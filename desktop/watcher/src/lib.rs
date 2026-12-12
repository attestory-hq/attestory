//! Deciding when a saved workbook is ready to check (#120).
//!
//! Excel, OneDrive and SharePoint write a workbook in several steps, and with
//! AutoSave they save every few seconds while someone is still editing. A
//! workbook is checked only once its saves have stopped for the quiet period,
//! or straight away when Excel closes it, and only when the file on disk is a
//! complete workbook. Everything here is plain logic with no app or window, so
//! it is tested on its own, and the probe (`src/bin/probe.rs`) runs exactly
//! this pipeline on a folder for tests/test_desktop_excel_saves.py.

use std::collections::{HashMap, HashSet};
use std::fs;
use std::path::{Component, Path, PathBuf};
use std::time::{Duration, Instant, UNIX_EPOCH};

use notify::event::{AccessKind, AccessMode, ModifyKind, RenameMode};
use notify::{Event, EventKind, RecursiveMode, Watcher};

pub mod excel;
pub mod pins;
pub mod requests;
pub mod sources;

/// How long to wait before reading a file again when it was still being written.
pub const RETRY_DELAY: Duration = Duration::from_secs(2);
/// After this many incomplete reads in a row, a file is skipped until it changes again.
pub const MAX_ATTEMPTS: u32 = 15;

#[derive(Debug, Clone)]
struct Entry {
    last_event: Instant,
    due_now: bool,
    attempts: u32,
}

/// Collects file events and says which workbooks have gone quiet.
#[derive(Debug, Default)]
pub struct Debouncer {
    entries: HashMap<PathBuf, Entry>,
}

impl Debouncer {
    pub fn new() -> Self {
        Self::default()
    }

    /// A workbook was written to: start (or restart) its quiet period.
    pub fn record(&mut self, path: &Path, now: Instant) {
        let entry = self.entries.entry(path.to_path_buf()).or_insert(Entry {
            last_event: now,
            due_now: false,
            attempts: 0,
        });
        entry.last_event = now;
        entry.attempts = 0;
    }

    /// Check this workbook at the next tick without waiting for the quiet period:
    /// when Excel closed it, or when the app found it changed at start-up.
    pub fn force(&mut self, path: &Path, now: Instant) {
        self.record(path, now);
        if let Some(entry) = self.entries.get_mut(path) {
            entry.due_now = true;
        }
    }

    /// Excel removed its lock file `~$<name>`: the workbook it belongs to was
    /// closed, so a pending check need not wait. Excel shortens the lock file
    /// name of long workbook names by up to two characters, so the workbook's
    /// name only has to end with what follows `~$`.
    pub fn lock_removed(&mut self, lock: &Path, now: Instant) {
        let Some(rest) = lock
            .file_name()
            .and_then(|n| n.to_str())
            .and_then(|n| n.strip_prefix("~$"))
        else {
            return;
        };
        if rest.is_empty() {
            return;
        }
        let dir = lock.parent();
        for (path, entry) in self.entries.iter_mut() {
            let name = path.file_name().and_then(|n| n.to_str()).unwrap_or("");
            if path.parent() == dir && name.ends_with(rest) && name.len() - rest.len() <= 2 {
                entry.due_now = true;
                entry.last_event = entry.last_event.min(now);
            }
        }
    }

    /// The file was still being written: look again shortly, unless it has
    /// been incomplete too many times. Returns whether it will be retried.
    pub fn retry(&mut self, path: &Path, now: Instant, quiet: Duration, attempts: u32) -> bool {
        if attempts >= MAX_ATTEMPTS {
            return false;
        }
        // Due again RETRY_DELAY from now.
        let last_event = now.checked_sub(quiet.saturating_sub(RETRY_DELAY)).unwrap_or(now);
        self.entries.insert(
            path.to_path_buf(),
            Entry { last_event, due_now: false, attempts },
        );
        true
    }

    /// Workbooks ready to read, with how many reads each has had. They are
    /// removed: a later event adds them again.
    pub fn take_due(&mut self, now: Instant, quiet: Duration) -> Vec<(PathBuf, u32)> {
        let mut due: Vec<(PathBuf, u32)> = self
            .entries
            .iter()
            .filter(|(_, e)| e.due_now || now.saturating_duration_since(e.last_event) >= quiet)
            .map(|(p, e)| (p.clone(), e.attempts))
            .collect();
        due.sort();
        for (path, _) in &due {
            self.entries.remove(path);
        }
        due
    }

    pub fn forget(&mut self, path: &Path) {
        self.entries.remove(path);
    }

    /// Whether a save of this workbook is waiting to settle or to be read again.
    pub fn contains(&self, path: &Path) -> bool {
        self.entries.contains_key(path)
    }

    pub fn clear(&mut self) {
        self.entries.clear();
    }

    pub fn is_empty(&self) -> bool {
        self.entries.is_empty()
    }
}

/// Size and modification time, to tell whether a file changed between two looks.
pub fn fingerprint(path: &Path) -> Option<(u64, u64)> {
    let meta = fs::metadata(path).ok()?;
    let modified = meta
        .modified()
        .ok()
        .and_then(|t| t.duration_since(UNIX_EPOCH).ok())
        .map(|d| d.as_millis() as u64)
        .unwrap_or(0);
    Some((meta.len(), modified))
}

/// Whether the bytes end with a complete zip directory, as a fully written
/// `.xlsx` does. A file caught halfway through a save fails this.
pub fn is_complete_zip(bytes: &[u8]) -> bool {
    const EOCD: [u8; 4] = [0x50, 0x4b, 0x05, 0x06];
    const EOCD_LEN: usize = 22;
    if bytes.len() < EOCD_LEN || !bytes.starts_with(&[0x50, 0x4b, 0x03, 0x04]) {
        return false;
    }
    // The end record is the last 22 bytes plus a comment of at most 64 KiB.
    let start = bytes.len().saturating_sub(EOCD_LEN + 0xFFFF);
    let Some(at) = (start..=bytes.len() - EOCD_LEN)
        .rev()
        .find(|&i| bytes[i..i + 4] == EOCD)
    else {
        return false;
    };
    let u16_at = |i: usize| u16::from_le_bytes([bytes[i], bytes[i + 1]]) as usize;
    let u32_at = |i: usize| u32::from_le_bytes([bytes[i], bytes[i + 1], bytes[i + 2], bytes[i + 3]]) as u64;
    let comment = u16_at(at + 20);
    if at + EOCD_LEN + comment != bytes.len() {
        return false;
    }
    let size = u32_at(at + 12);
    let offset = u32_at(at + 16);
    if size == 0xFFFF_FFFF || offset == 0xFFFF_FFFF {
        return true; // zip64: the real values are in another record; the end record is there.
    }
    offset + size == at as u64
}

/// The workbook's bytes if it is completely written and didn't change while
/// being read; `None` if it should be read again shortly.
pub fn read_complete(path: &Path, max_bytes: u64) -> Result<Option<Vec<u8>>, String> {
    let Some(before) = fingerprint(path) else {
        return match fs::metadata(path) {
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => Err("The workbook is gone.".into()),
            // Mid-swap or locked (Windows can refuse even to describe a file
            // that is being replaced): try again.
            _ => Ok(None),
        };
    };
    if before.0 > max_bytes {
        return Err("This workbook is too large to check.".into());
    }
    let bytes = match fs::read(path) {
        Ok(bytes) => bytes,
        // Locked or mid-rename on Windows: try again.
        Err(_) => return Ok(None),
    };
    if fingerprint(path) != Some(before) || bytes.len() as u64 != before.0 || !is_complete_zip(&bytes) {
        return Ok(None);
    }
    Ok(Some(bytes))
}

/// FNV-1a: a stable 64-bit hash of a file's bytes, to notice a save that
/// didn't change anything. Not used for anything security-related.
pub fn content_hash(bytes: &[u8]) -> u64 {
    let mut hash: u64 = 0xcbf2_9ce4_8422_2325;
    for byte in bytes {
        hash ^= u64::from(*byte);
        hash = hash.wrapping_mul(0x0100_0000_01b3);
    }
    hash
}

/// An Excel workbook, by its name: `.xlsx` or `.xlsm`, and not one of Excel's
/// lock files (`~$Model.xlsx`) or a hidden file (`._Model.xlsx`).
pub fn is_workbook(path: &Path) -> bool {
    let name = path.file_name().and_then(|n| n.to_str()).unwrap_or("");
    let lower = name.to_ascii_lowercase();
    !name.starts_with("~$")
        && !name.starts_with('.')
        && (lower.ends_with(".xlsx") || lower.ends_with(".xlsm"))
}

/// Whether a path is inside this folder and not under a hidden folder (such
/// as the `.sb-…` and `.TemporaryItems` folders Excel for Mac saves through).
pub fn is_inside(folder: &Path, path: &Path) -> bool {
    path.strip_prefix(folder).is_ok_and(|rest| {
        rest.components().all(|c| match c {
            Component::Normal(part) => !part.to_string_lossy().starts_with('.'),
            _ => false,
        })
    })
}

/// Whether the watcher may have missed changes: it reported an error, or the
/// system said its queue overflowed and the folders must be looked at again
/// (Windows does this when many files change at once, as when OneDrive syncs).
pub fn lost_events(result: &notify::Result<Event>) -> bool {
    match result {
        Err(_) => true,
        Ok(event) => event.need_rescan(),
    }
}

/// The workbooks in a folder and the folders under it that aren't hidden,
/// as the app lists them: for looking again after lost events.
pub fn workbooks_in(folder: &Path) -> Vec<PathBuf> {
    let mut found = Vec::new();
    let mut stack = vec![folder.to_path_buf()];
    while let Some(dir) = stack.pop() {
        let Ok(entries) = fs::read_dir(&dir) else { continue };
        for entry in entries.flatten() {
            let path = entry.path();
            let hidden = entry.file_name().to_string_lossy().starts_with('.');
            match entry.file_type() {
                Ok(kind) if kind.is_dir() && !hidden => stack.push(path),
                Ok(kind) if kind.is_file() && is_workbook(&path) => found.push(path),
                _ => {}
            }
        }
    }
    found.sort();
    found
}

/// The folders to watch, kept watched when one disappears and comes back:
/// a drive unplugged and plugged in again, a network share reconnected, a
/// sync folder moved back. A watch on a folder that went away is dead, so it
/// is set up again when the folder is there again.
#[derive(Debug)]
pub struct Folders {
    wanted: Vec<PathBuf>,
    active: HashSet<PathBuf>,
    mode: RecursiveMode,
}

impl Default for Folders {
    fn default() -> Self {
        Self::new()
    }
}

impl Folders {
    /// Folders watched with everything inside them.
    pub fn new() -> Self {
        Folders { wanted: Vec::new(), active: HashSet::new(), mode: RecursiveMode::Recursive }
    }

    /// Folders watched for the files directly in them only (a pinned
    /// workbook's folder).
    pub fn non_recursive() -> Self {
        Folders { mode: RecursiveMode::NonRecursive, ..Self::new() }
    }

    /// Watch these folders from now on. Returns the folders newly watched,
    /// which should be looked at for changes made while they weren't.
    pub fn set(&mut self, watcher: &mut impl Watcher, wanted: Vec<PathBuf>) -> Vec<PathBuf> {
        for path in self.active.iter().filter(|p| !wanted.contains(p)) {
            let _ = watcher.unwatch(path);
        }
        self.active.retain(|p| wanted.contains(p));
        self.wanted = wanted;
        self.refresh(watcher)
    }

    /// Stop watching folders that are gone and watch those that are back.
    /// Returns the folders newly watched.
    pub fn refresh(&mut self, watcher: &mut impl Watcher) -> Vec<PathBuf> {
        let mut added = Vec::new();
        for path in &self.wanted {
            let there = path.is_dir();
            if self.active.contains(path) && !there {
                let _ = watcher.unwatch(path);
                self.active.remove(path);
            } else if !self.active.contains(path)
                && there
                && watcher.watch(path, self.mode).is_ok()
            {
                self.active.insert(path.clone());
                added.push(path.clone());
            }
        }
        added
    }

    /// A watched folder itself was deleted or renamed: its watch is dead,
    /// even if a folder by that name comes back before the next refresh.
    pub fn on_event(&mut self, watcher: &mut impl Watcher, event: &Event) {
        if !matches!(event.kind, EventKind::Remove(_) | EventKind::Modify(ModifyKind::Name(_))) {
            return;
        }
        for path in &event.paths {
            if self.active.remove(path) {
                let _ = watcher.unwatch(path);
            }
        }
    }

    /// Folders to watch that aren't there now.
    pub fn missing(&self) -> Vec<PathBuf> {
        self.wanted.iter().filter(|p| !self.active.contains(*p)).cloned().collect()
    }
}

/// What became of a workbook that was due to be read.
#[derive(Debug, PartialEq, Eq)]
pub enum Read {
    /// Completely written: check these bytes.
    Ready { path: PathBuf, bytes: Vec<u8>, attempts: u32 },
    /// Still being written, locked or mid-rename: it will be read again.
    Retrying { path: PathBuf, attempts: u32 },
    /// It will not be read until it changes again.
    Skipped { path: PathBuf, reason: String },
}

/// File events in, workbooks ready to check out. The app and the probe both
/// run this; neither decides anything about files on its own.
#[derive(Debug, Default)]
pub struct Pipeline {
    pub debouncer: Debouncer,
}

impl Pipeline {
    pub fn new() -> Self {
        Self::default()
    }

    /// Take one file event. `tracked` says whether a path is in a watched
    /// folder. Returns a rename from one workbook to another (a move), for
    /// whoever needs to know; the new name's write is recorded either way.
    pub fn on_event(&mut self, event: &Event, tracked: impl Fn(&Path) -> bool, now: Instant) -> Option<(PathBuf, PathBuf)> {
        let mut moved = None;
        match event.kind {
            // Opening and reading files (ours included) isn't a save.
            EventKind::Access(AccessKind::Close(AccessMode::Write)) => {}
            EventKind::Access(_) => return None,
            // Timestamps, permissions, owners and extended attributes (macOS
            // sets some after every save: Finder tags, quarantine, last used
            // date) don't change the bytes. Taking them for saves checked the
            // workbook twice, and restarted the wait of one being retried.
            EventKind::Modify(ModifyKind::Metadata(_)) => return None,
            EventKind::Modify(ModifyKind::Name(RenameMode::Both)) if event.paths.len() == 2 => {
                let (from, to) = (&event.paths[0], &event.paths[1]);
                // Excel saves by renaming the workbook to a temporary name and back,
                // so only a rename from one workbook to another is a move.
                if is_workbook(from) && is_workbook(to) && tracked(from) && tracked(to) {
                    moved = Some((from.clone(), to.clone()));
                }
            }
            _ => {}
        }
        for path in &event.paths {
            let name = path.file_name().and_then(|n| n.to_str()).unwrap_or("");
            if name.starts_with("~$") {
                if matches!(event.kind, EventKind::Remove(_)) {
                    self.debouncer.lock_removed(path, now);
                }
            } else if is_workbook(path) && tracked(path) {
                self.debouncer.record(path, now);
            }
        }
        moved
    }

    /// Read the workbooks whose saves have stopped.
    pub fn take_ready(&mut self, now: Instant, quiet: Duration, tracked: impl Fn(&Path) -> bool, max_bytes: u64) -> Vec<Read> {
        let mut out = Vec::new();
        for (path, attempts) in self.debouncer.take_due(now, quiet) {
            if !path.is_file() || !tracked(&path) {
                continue; // deleted, or moved out of the watched folders
            }
            match read_complete(&path, max_bytes) {
                Ok(Some(bytes)) => out.push(Read::Ready { path, bytes, attempts }),
                Ok(None) => {
                    // Still being written: look again shortly.
                    let attempts = attempts + 1;
                    if self.debouncer.retry(&path, Instant::now(), quiet, attempts) {
                        out.push(Read::Retrying { path, attempts });
                    } else {
                        out.push(Read::Skipped { path, reason: "It was still being written after many tries.".into() });
                    }
                }
                // Renamed away between looking and reading (the backup swap):
                // the rename back is an event of its own.
                Err(_) if !path.exists() => {}
                Err(reason) => out.push(Read::Skipped { path, reason }),
            }
        }
        out
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const QUIET: Duration = Duration::from_secs(30);

    fn p(s: &str) -> PathBuf {
        PathBuf::from(s)
    }

    /// The smallest valid zip: one stored entry and its directory.
    pub fn tiny_zip() -> Vec<u8> {
        let name = b"a";
        let data = b"hi";
        let mut out = Vec::new();
        // local file header
        out.extend_from_slice(&[0x50, 0x4b, 0x03, 0x04, 20, 0, 0, 0, 0, 0, 0, 0, 0, 0]);
        out.extend_from_slice(&[0; 4]); // crc (not checked here)
        out.extend_from_slice(&(data.len() as u32).to_le_bytes());
        out.extend_from_slice(&(data.len() as u32).to_le_bytes());
        out.extend_from_slice(&(name.len() as u16).to_le_bytes());
        out.extend_from_slice(&0u16.to_le_bytes());
        out.extend_from_slice(name);
        out.extend_from_slice(data);
        let cd_start = out.len();
        out.extend_from_slice(&[0x50, 0x4b, 0x01, 0x02, 20, 0, 20, 0, 0, 0, 0, 0, 0, 0, 0, 0]);
        out.extend_from_slice(&[0; 4]);
        out.extend_from_slice(&(data.len() as u32).to_le_bytes());
        out.extend_from_slice(&(data.len() as u32).to_le_bytes());
        out.extend_from_slice(&(name.len() as u16).to_le_bytes());
        out.extend_from_slice(&[0; 12]);
        out.extend_from_slice(&0u32.to_le_bytes()); // local header offset
        out.extend_from_slice(name);
        let cd_size = out.len() - cd_start;
        out.extend_from_slice(&[0x50, 0x4b, 0x05, 0x06, 0, 0, 0, 0, 1, 0, 1, 0]);
        out.extend_from_slice(&(cd_size as u32).to_le_bytes());
        out.extend_from_slice(&(cd_start as u32).to_le_bytes());
        out.extend_from_slice(&0u16.to_le_bytes());
        out
    }

    #[test]
    fn rapid_saves_produce_one_check_after_the_quiet_period() {
        let t0 = Instant::now();
        let mut d = Debouncer::new();
        for i in 0..10 {
            d.record(&p("/f/Model.xlsx"), t0 + Duration::from_secs(i * 3));
        }
        let last = t0 + Duration::from_secs(27);
        assert!(d.take_due(last + Duration::from_secs(29), QUIET).is_empty());
        assert_eq!(d.take_due(last + QUIET, QUIET), vec![(p("/f/Model.xlsx"), 0)]);
        assert!(d.take_due(last + QUIET * 3, QUIET).is_empty());
        assert!(d.is_empty());
    }

    #[test]
    fn closing_the_workbook_checks_it_at_once() {
        let t0 = Instant::now();
        let mut d = Debouncer::new();
        d.record(&p("/f/Model.xlsx"), t0);
        d.record(&p("/f/Other.xlsx"), t0);
        d.record(&p("/g/Model.xlsx"), t0);
        d.lock_removed(&p("/f/~$Model.xlsx"), t0);
        assert_eq!(d.take_due(t0, QUIET), vec![(p("/f/Model.xlsx"), 0)]);
        // A shortened lock file name still matches.
        d.record(&p("/f/Quarterly.xlsx"), t0);
        d.lock_removed(&p("/f/~$arterly.xlsx"), t0);
        assert_eq!(d.take_due(t0, QUIET), vec![(p("/f/Quarterly.xlsx"), 0)]);
    }

    #[test]
    fn incomplete_files_are_retried_then_given_up() {
        let t0 = Instant::now();
        let mut d = Debouncer::new();
        assert!(d.retry(&p("/f/M.xlsx"), t0, QUIET, 1));
        assert!(d.take_due(t0 + Duration::from_secs(1), QUIET).is_empty());
        assert_eq!(d.take_due(t0 + RETRY_DELAY, QUIET), vec![(p("/f/M.xlsx"), 1)]);
        assert!(!d.retry(&p("/f/M.xlsx"), t0, QUIET, MAX_ATTEMPTS));
        assert!(d.is_empty());
    }

    #[test]
    fn force_skips_the_wait() {
        let t0 = Instant::now();
        let mut d = Debouncer::new();
        d.force(&p("/f/M.xlsx"), t0);
        assert!(d.contains(&p("/f/M.xlsx")));
        assert_eq!(d.take_due(t0, QUIET).len(), 1);
        assert!(!d.contains(&p("/f/M.xlsx")));
    }

    #[test]
    fn only_complete_zips_pass() {
        let zip = tiny_zip();
        assert!(is_complete_zip(&zip));
        for cut in [1, 5, 22, zip.len() - 10] {
            assert!(!is_complete_zip(&zip[..zip.len() - cut]), "cut {cut}");
        }
        let mut padded = zip.clone();
        padded.extend_from_slice(b"junk");
        assert!(!is_complete_zip(&padded));
        assert!(!is_complete_zip(b"not a zip at all, just text....."));
    }

    #[test]
    fn read_complete_reads_whole_workbooks_only() {
        let dir = std::env::temp_dir().join(format!("attestory-watch-{}", std::process::id()));
        fs::create_dir_all(&dir).unwrap();
        let good = dir.join("Good.xlsx");
        let half = dir.join("Half.xlsx");
        let zip = tiny_zip();
        fs::write(&good, &zip).unwrap();
        fs::write(&half, &zip[..zip.len() / 2]).unwrap();
        assert_eq!(read_complete(&good, 1 << 20).unwrap(), Some(zip.clone()));
        assert_eq!(read_complete(&half, 1 << 20).unwrap(), None);
        assert!(read_complete(&good, 4).is_err());
        assert!(read_complete(&dir.join("Missing.xlsx"), 1 << 20).is_err());
    }

    fn ev(kind: EventKind, paths: &[&str]) -> Event {
        paths.iter().fold(Event::new(kind), |e, path| e.add_path(p(path)))
    }

    fn in_f(path: &Path) -> bool {
        is_inside(Path::new("/f"), path)
    }

    fn pending(pipeline: &mut Pipeline, now: Instant) -> Vec<PathBuf> {
        pipeline.debouncer.take_due(now + QUIET, QUIET).into_iter().map(|(p, _)| p).collect()
    }

    #[test]
    fn a_windows_save_marks_only_the_workbook() {
        use notify::event::{CreateKind, DataChange, RemoveKind};
        let t0 = Instant::now();
        let mut pipe = Pipeline::new();
        let rename = |m| EventKind::Modify(ModifyKind::Name(m));
        let events = [
            ev(EventKind::Create(CreateKind::File), &["/f/~$Model.xlsx"]),
            ev(EventKind::Create(CreateKind::File), &["/f/~DF9A2B.tmp"]),
            ev(EventKind::Modify(ModifyKind::Data(DataChange::Any)), &["/f/~DF9A2B.tmp"]),
            ev(EventKind::Access(AccessKind::Close(AccessMode::Write)), &["/f/~DF9A2B.tmp"]),
            // Backup swap: the workbook to a backup name, the new file over it.
            ev(rename(RenameMode::Both), &["/f/Model.xlsx", "/f/~RF1234.TMP"]),
            ev(rename(RenameMode::From), &["/f/~DF9A2B.tmp"]),
            ev(rename(RenameMode::To), &["/f/Model.xlsx"]),
            ev(rename(RenameMode::Both), &["/f/~DF9A2B.tmp", "/f/Model.xlsx"]),
            ev(EventKind::Remove(RemoveKind::File), &["/f/~RF1234.TMP"]),
            // Windows reports a replaced file as modified, with no detail.
            ev(EventKind::Modify(ModifyKind::Any), &["/f/Model.xlsx"]),
        ];
        for e in &events {
            assert_eq!(pipe.on_event(e, in_f, t0), None, "no move in {e:?}");
        }
        assert_eq!(pending(&mut pipe, t0), vec![p("/f/Model.xlsx")]);
    }

    #[test]
    fn a_mac_save_through_a_hidden_folder_marks_only_the_workbook() {
        use notify::event::CreateKind;
        let t0 = Instant::now();
        let mut pipe = Pipeline::new();
        let events = [
            ev(EventKind::Create(CreateKind::Folder), &["/f/.sb-123456"]),
            ev(EventKind::Create(CreateKind::File), &["/f/.sb-123456/Model.xlsx"]),
            ev(EventKind::Modify(ModifyKind::Name(RenameMode::Both)), &["/f/.sb-123456/Model.xlsx", "/f/Model.xlsx"]),
            ev(EventKind::Modify(ModifyKind::Name(RenameMode::Any)), &["/f/Model.xlsx"]),
        ];
        for e in &events {
            // A rename from a hidden folder is a save, not a move to keep a baseline for.
            assert_eq!(pipe.on_event(e, in_f, t0), None);
        }
        assert_eq!(pending(&mut pipe, t0), vec![p("/f/Model.xlsx")]);
    }

    #[test]
    fn attribute_changes_and_reads_are_not_saves() {
        use notify::event::{AccessKind as A, MetadataKind};
        let t0 = Instant::now();
        let mut pipe = Pipeline::new();
        for kind in [
            MetadataKind::Any,
            MetadataKind::AccessTime,
            MetadataKind::WriteTime,
            MetadataKind::Permissions,
            MetadataKind::Ownership,
            MetadataKind::Extended,
        ] {
            pipe.on_event(&ev(EventKind::Modify(ModifyKind::Metadata(kind)), &["/f/Model.xlsx"]), in_f, t0);
        }
        pipe.on_event(&ev(EventKind::Access(A::Open(AccessMode::Read)), &["/f/Model.xlsx"]), in_f, t0);
        pipe.on_event(&ev(EventKind::Access(A::Close(AccessMode::Read)), &["/f/Model.xlsx"]), in_f, t0);
        assert!(pipe.debouncer.is_empty());
    }

    #[test]
    fn a_rename_between_workbooks_is_a_move() {
        let t0 = Instant::now();
        let mut pipe = Pipeline::new();
        let e = ev(EventKind::Modify(ModifyKind::Name(RenameMode::Both)), &["/f/Old.xlsx", "/f/New.xlsx"]);
        assert_eq!(pipe.on_event(&e, in_f, t0), Some((p("/f/Old.xlsx"), p("/f/New.xlsx"))));
    }

    #[test]
    fn closing_excel_makes_the_workbook_due() {
        use notify::event::RemoveKind;
        let t0 = Instant::now();
        let mut pipe = Pipeline::new();
        pipe.on_event(&ev(EventKind::Modify(ModifyKind::Any), &["/f/Model.xlsx"]), in_f, t0);
        pipe.on_event(&ev(EventKind::Remove(RemoveKind::File), &["/f/~$Model.xlsx"]), in_f, t0);
        assert_eq!(pipe.debouncer.take_due(t0, QUIET).len(), 1);
    }

    #[test]
    fn temporary_and_hidden_files_are_not_workbooks() {
        for name in ["~$Model.xlsx", "~DF9A2B.tmp", "~RF1234.TMP", "Model.xlsx.tmp", "._Model.xlsx", ".~lock.Model.xlsx#"] {
            assert!(!is_workbook(Path::new(name)), "{name}");
        }
        assert!(is_workbook(Path::new("Model.xlsx")) && is_workbook(Path::new("Macro.XLSM")));
        assert!(!is_inside(Path::new("/f"), Path::new("/f/.sb-123456/Model.xlsx")));
        assert!(!is_inside(Path::new("/f"), Path::new("/f/.TemporaryItems/folders.501/Model.xlsx")));
        assert!(is_inside(Path::new("/f"), Path::new("/f/sub/Model.xlsx")));
    }

    #[test]
    fn a_locked_workbook_is_retried_not_skipped() {
        let dir = std::env::temp_dir().join(format!("attestory-locked-{}", std::process::id()));
        fs::create_dir_all(&dir).unwrap();
        // A folder by the workbook's name can't be read as a file: an error
        // that isn't "not found", as a sharing violation isn't.
        let locked = dir.join("Locked.xlsx");
        fs::create_dir_all(&locked).unwrap();
        assert_eq!(read_complete(&locked, 1 << 20), Ok(None));
        assert!(read_complete(&dir.join("Gone.xlsx"), 1 << 20).is_err());
    }

    #[test]
    fn errors_and_rescan_requests_mean_lost_events() {
        use notify::event::Flag;
        assert!(lost_events(&Err(notify::Error::generic("queue overflow"))));
        assert!(lost_events(&Ok(Event::new(EventKind::Other).set_flag(Flag::Rescan))));
        assert!(!lost_events(&Ok(ev(EventKind::Modify(ModifyKind::Any), &["/f/Model.xlsx"]))));
    }

    #[test]
    fn workbooks_in_skips_hidden_folders_and_temporary_files() {
        let dir = std::env::temp_dir().join(format!("attestory-list-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(dir.join("sub")).unwrap();
        fs::create_dir_all(dir.join(".sb-1")).unwrap();
        for name in ["Model.xlsx", "~$Model.xlsx", "~DF1.tmp", "sub/Deep.xlsm", ".sb-1/Model.xlsx"] {
            fs::write(dir.join(name), b"x").unwrap();
        }
        assert_eq!(workbooks_in(&dir), vec![dir.join("Model.xlsx"), dir.join("sub").join("Deep.xlsm")]);
    }

    #[test]
    fn a_folder_that_goes_and_comes_back_is_watched_again() {
        let root = std::env::temp_dir().join(format!("attestory-folders-{}", std::process::id()));
        let folder = root.join("Work");
        let _ = fs::remove_dir_all(&root);
        fs::create_dir_all(&folder).unwrap();
        let mut watcher = notify::recommended_watcher(|_: notify::Result<Event>| {}).unwrap();
        let mut folders = Folders::new();
        let absent = root.join("Absent");
        assert_eq!(folders.set(&mut watcher, vec![folder.clone(), absent.clone()]), vec![folder.clone()]);
        assert_eq!(folders.missing(), vec![absent.clone()]);

        fs::remove_dir_all(&folder).unwrap();
        assert!(folders.refresh(&mut watcher).is_empty());
        assert_eq!(folders.missing(), vec![folder.clone(), absent.clone()]);

        fs::create_dir_all(&folder).unwrap();
        assert_eq!(folders.refresh(&mut watcher), vec![folder.clone()]);
        assert!(folders.refresh(&mut watcher).is_empty());

        // Deleted and made again between two refreshes: the event says the
        // old watch is dead, so the next refresh sets it up again.
        use notify::event::RemoveKind;
        folders.on_event(&mut watcher, &Event::new(EventKind::Remove(RemoveKind::Folder)).add_path(folder.clone()));
        assert_eq!(folders.refresh(&mut watcher), vec![folder.clone()]);

        assert!(folders.set(&mut watcher, vec![]).is_empty());
        assert!(folders.missing().is_empty());
    }

    #[test]
    fn content_hash_is_stable() {
        assert_eq!(content_hash(b""), 0xcbf2_9ce4_8422_2325);
        assert_eq!(content_hash(b"a"), 0xaf63_dc4c_8601_ec8c);
        assert_ne!(content_hash(b"ab"), content_hash(b"ba"));
    }
}
