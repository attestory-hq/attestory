//! What the app keeps on disk, all in its private data folder and never
//! next to a workbook:
//!
//! - `session/`: one copy of each workbook open in Excel, as it was opened,
//!   to compare its saves with. Deleted when the workbook is closed, and any
//!   left over (the app quit or crashed) at start-up.
//! - `reports/`: the newest [`KEEP_REPORTS`] reports, standalone HTML pages.
//! - `pinned/`: for each pinned workbook, its baseline: the last version
//!   whose check passed (at first, the version when it was pinned), and
//!   `index.json` saying which file is whose. Deleted when it's unpinned.
//!
//! Nothing else: no history and no list of workbooks. Results live in memory
//! while a workbook is in use. The preview's `watch/` folder (baselines, an
//! index, receipts) is migrated once: its receipts become reports, the rest
//! is deleted.

use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::Mutex;

use serde::{Deserialize, Serialize};

use crate::watch::content_hash;

/// Reports kept in `reports/`.
pub const KEEP_REPORTS: usize = 100;

pub struct Store {
    dir: PathBuf,
    /// The pinned index is read and written from the window's commands and
    /// the watching thread.
    pins: Mutex<()>,
}

/// A pinned workbook's baseline.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct PinEntry {
    /// The copy's file name in `pinned/`.
    pub file: String,
    /// Hash of its bytes.
    pub hash: u64,
    /// When it became the baseline, in milliseconds since 1970.
    pub set_ms: u64,
}

fn write_atomic(path: &Path, bytes: &[u8]) -> Result<(), String> {
    if let Some(dir) = path.parent() {
        fs::create_dir_all(dir).map_err(|e| e.to_string())?;
    }
    let partial = path.with_extension("partial");
    fs::write(&partial, bytes).map_err(|e| e.to_string())?;
    fs::rename(&partial, path).map_err(|e| e.to_string())
}

/// A file name safe for a report, from the workbook's name and the time.
pub fn report_name(path: &str, ms: u64) -> String {
    let stem = Path::new(path).file_stem().map(|s| s.to_string_lossy().into_owned()).unwrap_or_default();
    let safe: String = stem
        .chars()
        .map(|c| if c.is_alphanumeric() || c == '-' || c == '_' { c } else { '_' })
        .take(80)
        .collect();
    format!("{}-{ms}.html", if safe.is_empty() { "workbook" } else { &safe })
}

/// A report's file name is ours only if it has no folder in it.
fn plain_name(name: &str) -> bool {
    !name.is_empty() && !name.contains(['/', '\\']) && name != "." && name != ".."
}

/// What the start-up migration did, for the log and tests.
#[derive(Debug, Default, PartialEq)]
pub struct Migrated {
    pub reports: usize,
    pub removed_old_folder: bool,
}

impl Store {
    pub fn open(dir: &Path) -> Store {
        Store { dir: dir.to_path_buf(), pins: Mutex::new(()) }
    }

    pub fn session_dir(&self) -> PathBuf {
        self.dir.join("session")
    }

    pub fn reports_dir(&self) -> PathBuf {
        self.dir.join("reports")
    }

    // -------------------------------------------------------------- session copies

    /// Keep a copy of a workbook as it is now. One copy per workbook path:
    /// two workbooks with the same name in different folders get two.
    /// Keep a copy of a workbook as it is now. Each copy gets a name of its
    /// own: a copy replaced by another of the same workbook (an agent's
    /// second request, Excel letting go to a request) is deleted later by
    /// name, and with one name per workbook that deleted the new copy too.
    pub fn keep_copy(&self, workbook: &Path, bytes: &[u8]) -> Result<String, String> {
        static NEXT: AtomicU64 = AtomicU64::new(0);
        let _ = &NEXT;
        let name = format!("{:016x}.xlsx", content_hash(workbook.to_string_lossy().as_bytes()));
        write_atomic(&self.session_dir().join(&name), bytes)?;
        Ok(name)
    }

    pub fn copy_bytes(&self, name: &str) -> Option<Vec<u8>> {
        plain_name(name).then(|| fs::read(self.session_dir().join(name)).ok()).flatten()
    }

    pub fn drop_copy(&self, name: &str) {
        if plain_name(name) {
            let _ = fs::remove_file(self.session_dir().join(name));
        }
    }

    /// Delete every session copy: at start-up, none belongs to a workbook
    /// the app knows is open. Returns how many were deleted.
    pub fn clear_leftovers(&self) -> usize {
        let Ok(entries) = fs::read_dir(self.session_dir()) else { return 0 };
        entries
            .flatten()
            .filter(|e| e.file_type().is_ok_and(|k| k.is_file()))
            .filter(|e| fs::remove_file(e.path()).is_ok())
            .count()
    }

    // -------------------------------------------------------------- reports

    pub fn write_report(&self, workbook: &str, ms: u64, html: &str) -> Result<String, String> {
        let name = report_name(workbook, ms);
        write_atomic(&self.reports_dir().join(&name), html.as_bytes())?;
        Ok(name)
    }

    pub fn report_path(&self, name: &str) -> Option<PathBuf> {
        let path = self.reports_dir().join(name);
        (plain_name(name) && path.is_file()).then_some(path)
    }

    /// Keep the newest `keep` reports, and any still shown for a workbook in use.
    pub fn prune_reports(&self, keep: usize, still_used: &[String]) {
        let Ok(entries) = fs::read_dir(self.reports_dir()) else { return };
        let mut files: Vec<(std::time::SystemTime, PathBuf)> = entries
            .flatten()
            .filter_map(|e| Some((e.metadata().ok()?.modified().ok()?, e.path())))
            .collect();
        if files.len() <= keep {
            return;
        }
        files.sort();
        for (_, path) in &files[..files.len() - keep] {
            let name = path.file_name().and_then(|n| n.to_str()).unwrap_or("");
            if !still_used.iter().any(|used| used == name) {
                let _ = fs::remove_file(path);
            }
        }
    }

    // -------------------------------------------------------------- pinned baselines

    pub fn pins_dir(&self) -> PathBuf {
        self.dir.join("pinned")
    }

    /// The index, read leniently: an entry that doesn't parse is dropped,
    /// and a file that isn't JSON is an empty index.
    fn pin_index(&self) -> BTreeMap<String, PinEntry> {
        let text = fs::read_to_string(self.pins_dir().join("index.json")).unwrap_or_default();
        let Ok(serde_json::Value::Object(map)) = serde_json::from_str::<serde_json::Value>(&text) else {
            return BTreeMap::new();
        };
        map.into_iter()
            .filter_map(|(path, entry)| Some((path, serde_json::from_value::<PinEntry>(entry).ok()?)))
            .filter(|(_, entry)| plain_name(&entry.file))
            .collect()
    }

    fn save_pin_index(&self, index: &BTreeMap<String, PinEntry>) -> Result<(), String> {
        let text = serde_json::to_vec_pretty(index).map_err(|e| e.to_string())?;
        write_atomic(&self.pins_dir().join("index.json"), &text)
    }

    pub fn pin_entry(&self, workbook: &Path) -> Option<PinEntry> {
        let _guard = self.pins.lock().unwrap();
        self.pin_index().remove(&*workbook.to_string_lossy())
    }

    pub fn pin_bytes(&self, workbook: &Path) -> Option<Vec<u8>> {
        let entry = self.pin_entry(workbook)?;
        fs::read(self.pins_dir().join(entry.file)).ok()
    }

    /// Make these bytes the workbook's baseline: when it's pinned, when a
    /// check against the baseline passes, and on "Reset baseline".
    pub fn set_pin_baseline(&self, workbook: &Path, bytes: &[u8], ms: u64) -> Result<PinEntry, String> {
        let _guard = self.pins.lock().unwrap();
        let file = format!("{:016x}.xlsx", content_hash(workbook.to_string_lossy().as_bytes()));
        write_atomic(&self.pins_dir().join(&file), bytes)?;
        let entry = PinEntry { file, hash: content_hash(bytes), set_ms: ms };
        let mut index = self.pin_index();
        index.insert(workbook.to_string_lossy().into_owned(), entry.clone());
        self.save_pin_index(&index)?;
        Ok(entry)
    }

    /// A pinned workbook was renamed: its baseline goes with it.
    pub fn move_pin(&self, from: &Path, to: &Path) -> Result<(), String> {
        let _guard = self.pins.lock().unwrap();
        let mut index = self.pin_index();
        let Some(entry) = index.remove(&*from.to_string_lossy()) else { return Ok(()) };
        let file = format!("{:016x}.xlsx", content_hash(to.to_string_lossy().as_bytes()));
        fs::rename(self.pins_dir().join(&entry.file), self.pins_dir().join(&file)).map_err(|e| e.to_string())?;
        index.insert(to.to_string_lossy().into_owned(), PinEntry { file, ..entry });
        self.save_pin_index(&index)
    }

    /// Keep the baselines of these workbooks only: the others were unpinned.
    pub fn retain_pins(&self, pinned: &[PathBuf]) -> Result<(), String> {
        let _guard = self.pins.lock().unwrap();
        let mut index = self.pin_index();
        let keep: Vec<String> = pinned.iter().map(|p| p.to_string_lossy().into_owned()).collect();
        let gone: Vec<String> = index.keys().filter(|p| !keep.contains(p)).cloned().collect();
        for path in &gone {
            if let Some(entry) = index.remove(path) {
                let _ = fs::remove_file(self.pins_dir().join(entry.file));
            }
        }
        // Copies no entry names (a crash between writing one and the index).
        if let Ok(entries) = fs::read_dir(self.pins_dir()) {
            let named: Vec<&str> = index.values().map(|e| e.file.as_str()).collect();
            for entry in entries.flatten() {
                let name = entry.file_name().to_string_lossy().into_owned();
                if name != "index.json" && !named.contains(&name.as_str()) {
                    let _ = fs::remove_file(entry.path());
                }
            }
        }
        if gone.is_empty() {
            return Ok(());
        }
        self.save_pin_index(&index)
    }

    // -------------------------------------------------------------- migration

    /// The preview kept a baseline copy of every workbook in tracked folders,
    /// an index and receipts in `watch/`. Keep the receipts as reports and
    /// delete the rest. Never fails: whatever can't be moved is left out.
    pub fn migrate(&self) -> Migrated {
        let old = self.dir.join("watch");
        if !old.is_dir() {
            return Migrated::default();
        }
        let mut reports = 0;
        if let Ok(entries) = fs::read_dir(old.join("receipts")) {
            let _ = fs::create_dir_all(self.reports_dir());
            for entry in entries.flatten() {
                let name = entry.file_name();
                let is_html = name.to_string_lossy().to_ascii_lowercase().ends_with(".html");
                let target = self.reports_dir().join(&name);
                if is_html && !target.exists() && fs::rename(entry.path(), &target).is_ok() {
                    reports += 1;
                }
            }
        }
        let removed_old_folder = fs::remove_dir_all(&old).is_ok();
        self.prune_reports(KEEP_REPORTS, &[]);
        Migrated { reports, removed_old_folder }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn temp_store(name: &str) -> (PathBuf, Store) {
        let dir = std::env::temp_dir().join(format!("attestory-store-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        (dir.clone(), Store::open(&dir))
    }

    #[test]
    fn session_copies_have_names_of_their_own_and_are_deleted() {
        let (dir, s) = temp_store("copies");
        let a = s.keep_copy(Path::new("/a/Budget.xlsx"), b"a").unwrap();
        let b = s.keep_copy(Path::new("/b/Budget.xlsx"), b"b").unwrap();
        assert_ne!(a, b, "same name, different folders");
        assert_eq!(s.copy_bytes(&a).unwrap(), b"a");
        assert_eq!(s.copy_bytes(&b).unwrap(), b"b");
        // Kept again: a new name (the copy it replaces is dropped by name).
        let a2 = s.keep_copy(Path::new("/a/Budget.xlsx"), b"a2").unwrap();
        assert_ne!(a2, a);
        assert_eq!(s.copy_bytes(&a2).unwrap(), b"a2");
        s.drop_copy(&a);
        assert!(s.copy_bytes(&a).is_none());
        // Only names, never paths.
        assert!(s.copy_bytes("../settings.json").is_none());
        assert!(dir.join("session").join(&b).is_file());
    }

    #[test]
    fn leftover_session_copies_are_deleted_at_start_up() {
        let (dir, s) = temp_store("leftovers");
        assert_eq!(s.clear_leftovers(), 0, "no session folder yet");
        s.keep_copy(Path::new("/a/One.xlsx"), b"1").unwrap();
        s.keep_copy(Path::new("/a/Two.xlsx"), b"2").unwrap();
        fs::write(dir.join("session").join("half.partial"), b"x").unwrap();
        let s = Store::open(&dir); // the app starts again
        assert_eq!(s.clear_leftovers(), 3);
        assert_eq!(fs::read_dir(dir.join("session")).unwrap().count(), 0);
    }

    #[test]
    fn the_newest_reports_are_kept_and_those_in_use() {
        let (_dir, s) = temp_store("reports");
        let mut names = Vec::new();
        for ms in 0..5u64 {
            names.push(s.write_report("/w/M.xlsx", ms, "<p>r</p>").unwrap());
            std::thread::sleep(std::time::Duration::from_millis(20));
        }
        s.prune_reports(2, &[names[0].clone()]);
        let mut left: Vec<String> =
            fs::read_dir(s.reports_dir()).unwrap().flatten().map(|e| e.file_name().into_string().unwrap()).collect();
        left.sort();
        assert_eq!(left, vec![names[0].clone(), names[3].clone(), names[4].clone()]);
        assert!(s.report_path(&names[4]).is_some());
        assert!(s.report_path("../reports/x.html").is_none());
    }

    #[test]
    fn a_new_copy_of_a_workbook_outlives_the_one_it_replaces() {
        let (_dir, s) = temp_store("replaced");
        let book = Path::new("/w/Model.xlsx");
        let old = s.keep_copy(book, b"as opened").unwrap();
        let new = s.keep_copy(book, b"before the agent's edit").unwrap();
        assert_ne!(old, new);
        s.drop_copy(&old);
        assert_eq!(s.copy_bytes(&new).unwrap(), b"before the agent's edit");
        assert!(s.copy_bytes(&old).is_none());
    }

    #[test]
    fn report_names_are_safe_file_names() {
        assert_eq!(report_name("/w/Q4 Forecast (v2).xlsx", 7), "Q4_Forecast__v2_-7.html");
        assert_eq!(report_name("/w/../..xlsx", 7), "_-7.html");
        assert!(!report_name("C:\\a\\b/c<d>.xlsx", 1).contains(['<', '>', '/']));
    }

    #[test]
    fn a_pinned_baseline_is_kept_moved_and_removed() {
        let (dir, s) = temp_store("pins");
        let (a, b) = (Path::new("/w/Budget.xlsx"), Path::new("/x/Budget.xlsx"));
        assert!(s.pin_entry(a).is_none());
        let first = s.set_pin_baseline(a, b"v1", 10).unwrap();
        s.set_pin_baseline(b, b"other", 11).unwrap();
        assert_eq!(s.pin_bytes(a).unwrap(), b"v1");
        assert_eq!(first, PinEntry { file: first.file.clone(), hash: content_hash(b"v1"), set_ms: 10 });
        // A later pass replaces it.
        s.set_pin_baseline(a, b"v2", 20).unwrap();
        assert_eq!((s.pin_bytes(a).unwrap(), s.pin_entry(a).unwrap().set_ms), (b"v2".to_vec(), 20));
        // Survives a restart.
        let s = Store::open(&dir);
        assert_eq!(s.pin_bytes(b).unwrap(), b"other");
        // Renamed.
        let renamed = Path::new("/w/Budget 2027.xlsx");
        s.move_pin(a, renamed).unwrap();
        assert!(s.pin_entry(a).is_none());
        assert_eq!(s.pin_bytes(renamed).unwrap(), b"v2");
        // Unpinned (and a stray copy) removed.
        fs::write(s.pins_dir().join("stray.xlsx"), b"x").unwrap();
        s.retain_pins(&[renamed.to_path_buf()]).unwrap();
        assert!(s.pin_entry(b).is_none());
        assert_eq!(fs::read_dir(s.pins_dir()).unwrap().count(), 2, "the index and one baseline");
    }

    #[test]
    fn a_broken_pinned_index_is_read_as_empty_or_in_part() {
        let (_dir, s) = temp_store("pinindex");
        fs::create_dir_all(s.pins_dir()).unwrap();
        fs::write(s.pins_dir().join("index.json"), b"{nope").unwrap();
        assert!(s.pin_entry(Path::new("/w/A.xlsx")).is_none());
        fs::write(
            s.pins_dir().join("index.json"),
            br#"{"/w/A.xlsx": {"file": "a.xlsx", "hash": 1, "set_ms": 2}, "/w/B.xlsx": 7, "/w/C.xlsx": {"file": "../x", "hash": 1, "set_ms": 2}}"#,
        )
        .unwrap();
        assert_eq!(s.pin_entry(Path::new("/w/A.xlsx")).unwrap().file, "a.xlsx");
        assert!(s.pin_entry(Path::new("/w/B.xlsx")).is_none());
        assert!(s.pin_entry(Path::new("/w/C.xlsx")).is_none(), "only plain file names");
    }

    #[test]
    fn the_previews_folder_is_migrated_quietly() {
        let (dir, s) = temp_store("migrate");
        assert_eq!(s.migrate(), Migrated::default(), "nothing to migrate");
        let old = dir.join("watch");
        fs::create_dir_all(old.join("baselines")).unwrap();
        fs::create_dir_all(old.join("receipts")).unwrap();
        fs::write(old.join("baselines").join("0123456789abcdef.xlsx"), b"copy of a workbook").unwrap();
        fs::write(old.join("index.json"), b"{not json at all").unwrap();
        fs::write(old.join("receipts").join("Model-1.html"), b"<p>old receipt</p>").unwrap();
        fs::write(old.join("receipts").join("stray.partial"), b"x").unwrap();
        assert_eq!(s.migrate(), Migrated { reports: 1, removed_old_folder: true });
        assert!(!old.exists(), "baselines and the old index are gone");
        assert_eq!(fs::read(dir.join("reports").join("Model-1.html")).unwrap(), b"<p>old receipt</p>");
        assert_eq!(s.migrate(), Migrated::default(), "only once");
    }
}
