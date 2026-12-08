//! What the app keeps on disk, all in its private data folder and never
//! next to a workbook:
//!
//! - `session/`: one copy of each workbook open in Excel, as it was opened,
//!   to compare its saves with. Deleted when the workbook is closed, and any
//!   left over (the app quit or crashed) at start-up.
//! - `reports/`: the newest [`KEEP_REPORTS`] reports, standalone HTML pages.
//!
//! Nothing else: no history and no list of workbooks. Results live in memory
//! while a workbook is in use. The preview's `watch/` folder (baselines, an
//! index, receipts) is migrated once: its receipts become reports, the rest
//! is deleted.

use std::fs;
use std::path::{Path, PathBuf};

use crate::watch::content_hash;

/// Reports kept in `reports/`.
pub const KEEP_REPORTS: usize = 100;

pub struct Store {
    dir: PathBuf,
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
        Store { dir: dir.to_path_buf() }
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
    pub fn keep_copy(&self, workbook: &Path, bytes: &[u8]) -> Result<String, String> {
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
    fn session_copies_are_one_per_workbook_path_and_deleted() {
        let (dir, s) = temp_store("copies");
        let a = s.keep_copy(Path::new("/a/Budget.xlsx"), b"a").unwrap();
        let b = s.keep_copy(Path::new("/b/Budget.xlsx"), b"b").unwrap();
        assert_ne!(a, b, "same name, different folders");
        assert_eq!(s.copy_bytes(&a).unwrap(), b"a");
        assert_eq!(s.copy_bytes(&b).unwrap(), b"b");
        // Kept again (opened again): replaced, not added.
        assert_eq!(s.keep_copy(Path::new("/a/Budget.xlsx"), b"a2").unwrap(), a);
        assert_eq!(s.copy_bytes(&a).unwrap(), b"a2");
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
    fn report_names_are_safe_file_names() {
        assert_eq!(report_name("/w/Q4 Forecast (v2).xlsx", 7), "Q4_Forecast__v2_-7.html");
        assert_eq!(report_name("/w/../..xlsx", 7), "_-7.html");
        assert!(!report_name("C:\\a\\b/c<d>.xlsx", 1).contains(['<', '>', '/']));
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
