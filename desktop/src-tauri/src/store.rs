//! Baselines and results for watched workbooks (#120), kept in the app's
//! private data folder, never next to the workbooks.
//!
//! - The first version of a workbook the app sees becomes its baseline.
//! - A save that passes becomes the new baseline.
//! - A save that fails (or can't be fully checked) never does: the last good
//!   baseline stays until the user approves the saved version.
//!
//! Layout: `index.json` maps each workbook's path to its entry, and each
//! baseline is a copy of the workbook in `baselines/`.

use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};

use serde::{Deserialize, Serialize};

use crate::watch::content_hash;

pub const PASS: &str = "PASS";

#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
pub struct Index {
    #[serde(default)]
    pub workbooks: BTreeMap<String, Entry>,
}

#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
pub struct Entry {
    /// File name of the baseline copy in `baselines/`.
    pub baseline: String,
    pub baseline_hash: u64,
    /// When the baseline was set, in milliseconds since 1970.
    pub baseline_ms: u64,
    /// Size and modification time when last looked at, to skip unchanged files at start-up.
    #[serde(default)]
    pub seen: Option<(u64, u64)>,
    #[serde(default)]
    pub last: Option<Check>,
}

/// The latest check of a saved version that differed from the baseline.
#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
pub struct Check {
    /// PASS, FAIL, INCOMPLETE, or ERROR when the workbook couldn't be read.
    pub outcome: String,
    pub headline: String,
    /// A line of figures for the tray popover, such as "10 checks ran • 1 cell edited".
    #[serde(default)]
    pub summary: String,
    /// Things that need attention or are worth a look.
    pub issues: u32,
    /// The receipt's file in the app's `receipts/` folder.
    pub receipt: Option<String>,
    pub checked_ms: u64,
    /// The check's time as the window wrote it, in the user's own format.
    pub checked_label: String,
    /// Hash of the version checked: approving needs the file to still be that version.
    pub candidate_hash: u64,
    #[serde(default)]
    pub approved: bool,
}

impl Check {
    /// Whether this result should hold the user's attention: a failure (or a
    /// check that didn't finish) not yet approved.
    pub fn needs_attention(&self) -> bool {
        self.outcome != PASS && !self.approved
    }
}

/// What to do with a version of a workbook just read from disk.
#[derive(Debug, PartialEq)]
pub enum Next {
    /// First time seen: it was stored as the baseline.
    BaselineSet,
    /// Same bytes as the baseline, or as the last version checked.
    Unchanged,
    /// Differs from the baseline: check it.
    Check,
}

pub struct Store {
    dir: PathBuf,
    pub index: Index,
}

fn now_ms() -> u64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_millis() as u64)
        .unwrap_or(0)
}

fn write_atomic(path: &Path, bytes: &[u8]) -> Result<(), String> {
    if let Some(dir) = path.parent() {
        fs::create_dir_all(dir).map_err(|e| e.to_string())?;
    }
    let partial = path.with_extension("partial");
    fs::write(&partial, bytes).map_err(|e| e.to_string())?;
    fs::rename(&partial, path).map_err(|e| e.to_string())
}

impl Store {
    pub fn open(dir: &Path) -> Store {
        let index = fs::read_to_string(dir.join("index.json"))
            .ok()
            .and_then(|text| serde_json::from_str(&text).ok())
            .unwrap_or_default();
        Store { dir: dir.to_path_buf(), index }
    }

    fn save(&self) -> Result<(), String> {
        let text = serde_json::to_vec_pretty(&self.index).map_err(|e| e.to_string())?;
        write_atomic(&self.dir.join("index.json"), &text)
    }

    pub fn receipts_dir(&self) -> PathBuf {
        self.dir.join("receipts")
    }

    pub fn entry(&self, path: &str) -> Option<&Entry> {
        self.index.workbooks.get(path)
    }

    pub fn baseline_bytes(&self, path: &str) -> Option<Vec<u8>> {
        let entry = self.entry(path)?;
        fs::read(self.dir.join("baselines").join(&entry.baseline)).ok()
    }

    /// Whether the file's size and time match the last look, so it needn't be read.
    pub fn seen_unchanged(&self, path: &str, fingerprint: Option<(u64, u64)>) -> bool {
        fingerprint.is_some() && self.entry(path).and_then(|e| e.seen) == fingerprint
    }

    /// Decide what to do with this version of the workbook.
    pub fn consider(&mut self, path: &str, bytes: &[u8], seen: Option<(u64, u64)>) -> Result<Next, String> {
        let hash = content_hash(bytes);
        let Some(entry) = self.index.workbooks.get_mut(path) else {
            self.set_baseline(path, bytes)?;
            if let Some(entry) = self.index.workbooks.get_mut(path) {
                entry.seen = seen;
            }
            self.save()?;
            return Ok(Next::BaselineSet);
        };
        entry.seen = seen;
        if hash == entry.baseline_hash {
            // Back to the baseline (saved again unchanged, or the edit was undone).
            entry.last = None;
            self.save()?;
            return Ok(Next::Unchanged);
        }
        if entry.last.as_ref().is_some_and(|c| c.candidate_hash == hash) {
            self.save()?;
            return Ok(Next::Unchanged);
        }
        self.save()?;
        Ok(Next::Check)
    }

    fn set_baseline(&mut self, path: &str, bytes: &[u8]) -> Result<(), String> {
        // One baseline file per workbook path, replaced each time.
        let file = format!("{:016x}.xlsx", content_hash(path.as_bytes()));
        write_atomic(&self.dir.join("baselines").join(&file), bytes)?;
        let entry = self.index.workbooks.entry(path.to_string()).or_default();
        entry.baseline = file;
        entry.baseline_hash = content_hash(bytes);
        entry.baseline_ms = now_ms();
        Ok(())
    }

    /// Record a finished check. A PASS makes the checked bytes the baseline.
    pub fn record(&mut self, path: &str, bytes: &[u8], check: Check) -> Result<(), String> {
        if check.outcome == PASS {
            self.set_baseline(path, bytes)?;
        }
        let entry = self.index.workbooks.entry(path.to_string()).or_default();
        entry.last = Some(check);
        self.save()
    }

    /// A saved version couldn't be read (locked too long, too large): show
    /// that, with why, until a later save is read. Only for a workbook with a
    /// baseline; returns whether it was recorded.
    pub fn mark_unreadable(&mut self, path: &str, reason: &str, checked_ms: u64) -> Result<bool, String> {
        let Some(entry) = self.index.workbooks.get_mut(path) else {
            return Ok(false);
        };
        entry.last = Some(Check {
            outcome: "ERROR".to_string(),
            headline: reason.to_string(),
            checked_ms,
            ..Check::default()
        });
        self.save()?;
        Ok(true)
    }

    /// The user approves the saved version that failed: it becomes the
    /// baseline, but only if the file is still exactly the version checked.
    pub fn approve(&mut self, path: &str, current: &[u8]) -> Result<(), String> {
        let hash = content_hash(current);
        let Some(last) = self.entry(path).and_then(|e| e.last.clone()) else {
            return Err("There is nothing to approve for this workbook.".into());
        };
        if last.candidate_hash != hash {
            return Err("The workbook changed since it was checked. Wait for the new check, then approve it.".into());
        }
        self.set_baseline(path, current)?;
        if let Some(entry) = self.index.workbooks.get_mut(path) {
            entry.last = Some(Check { approved: true, ..last });
        }
        self.save()
    }

    /// A workbook was renamed or moved: keep its baseline and result.
    pub fn rename(&mut self, from: &str, to: &str) -> Result<bool, String> {
        if from == to || self.index.workbooks.contains_key(to) {
            return Ok(false);
        }
        let Some(entry) = self.index.workbooks.remove(from) else {
            return Ok(false);
        };
        let baselines = self.dir.join("baselines");
        let file = format!("{:016x}.xlsx", content_hash(to.as_bytes()));
        fs::rename(baselines.join(&entry.baseline), baselines.join(&file)).map_err(|e| e.to_string())?;
        self.index.workbooks.insert(to.to_string(), Entry { baseline: file, ..entry });
        self.save()?;
        Ok(true)
    }

    /// Forget workbooks no longer in any tracked folder, and their baselines.
    pub fn retain(&mut self, keep: impl Fn(&str) -> bool) -> Result<(), String> {
        let gone: Vec<String> = self.index.workbooks.keys().filter(|p| !keep(p)).cloned().collect();
        if gone.is_empty() {
            return Ok(());
        }
        for path in gone {
            if let Some(entry) = self.index.workbooks.remove(&path) {
                let _ = fs::remove_file(self.dir.join("baselines").join(entry.baseline));
            }
        }
        self.save()
    }

    /// Keep the newest `keep` receipts and delete the rest.
    pub fn prune_receipts(&self, keep: usize) {
        let Ok(entries) = fs::read_dir(self.receipts_dir()) else { return };
        let mut files: Vec<(std::time::SystemTime, PathBuf)> = entries
            .flatten()
            .filter_map(|e| Some((e.metadata().ok()?.modified().ok()?, e.path())))
            .collect();
        if files.len() <= keep {
            return;
        }
        files.sort();
        let still_used: Vec<String> = self
            .index
            .workbooks
            .values()
            .filter_map(|e| e.last.as_ref()?.receipt.clone())
            .collect();
        for (_, path) in &files[..files.len() - keep] {
            let name = path.file_name().and_then(|n| n.to_str()).unwrap_or("").to_string();
            if !still_used.contains(&name) {
                let _ = fs::remove_file(path);
            }
        }
    }
}

// ------------------------------------------------------------------ status

/// The tray's four states.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Light {
    Idle,
    Busy,
    Pass,
    Fail,
}

/// The tray icon and its hover text, worked out from the results.
pub fn status(index: &Index, busy: Option<&str>, watching: bool, folders: usize) -> (Light, String) {
    let name = |path: &str| {
        Path::new(path)
            .file_name()
            .map(|n| n.to_string_lossy().into_owned())
            .unwrap_or_else(|| path.to_string())
    };
    if !watching {
        return (Light::Idle, "Attestory — Paused".into());
    }
    if let Some(path) = busy {
        return (Light::Busy, format!("Attestory — Checking {}…", name(path)));
    }
    if let Some((path, check)) = headline_check(index) {
        if check.needs_attention() {
            let more = match attention_count(index) {
                1 => String::new(),
                n => format!(" (+{} more)", n - 1),
            };
            return (Light::Fail, format!("Attestory — {} • {}{more} • {}", outcome_label(check), name(path), check.checked_label));
        }
        return (Light::Pass, format!("Attestory — {} • {} • {}", outcome_label(check), name(path), check.checked_label));
    }
    let folders = match folders {
        0 => "no folders yet".to_string(),
        1 => "1 folder".to_string(),
        n => format!("{n} folders"),
    };
    (Light::Idle, format!("Attestory — Watching {folders}"))
}

/// What the tray shows for a check: "PASS", "PASS (1 to review)", "FAIL (2 issues)"…
pub fn outcome_label(check: &Check) -> String {
    let issues = |n: u32| format!("{n} {}", if n == 1 { "issue" } else { "issues" });
    match check.outcome.as_str() {
        _ if check.approved => "Approved".to_string(),
        PASS if check.issues == 0 => "PASS".to_string(),
        PASS => format!("PASS ({} to review)", check.issues),
        "FAIL" => format!("FAIL ({})", issues(check.issues)),
        "INCOMPLETE" => "Not fully checked".to_string(),
        _ => "Couldn't check".to_string(),
    }
}

fn attention_count(index: &Index) -> usize {
    index.workbooks.values().filter(|e| e.last.as_ref().is_some_and(|c| c.needs_attention())).count()
}

/// The check the tray is about: the newest one that needs attention, or else the newest.
pub fn headline_check(index: &Index) -> Option<(&String, &Check)> {
    let checks = || index.workbooks.iter().filter_map(|(path, e)| e.last.as_ref().map(|c| (path, c)));
    checks()
        .filter(|(_, c)| c.needs_attention())
        .max_by_key(|(_, c)| c.checked_ms)
        .or_else(|| checks().max_by_key(|(_, c)| c.checked_ms))
}

/// The most recent workbook that failed and could be approved.
pub fn latest_attention(index: &Index) -> Option<String> {
    index
        .workbooks
        .iter()
        .filter_map(|(path, e)| e.last.as_ref().filter(|c| c.needs_attention()).map(|c| (path, c.checked_ms)))
        .max_by_key(|(_, ms)| *ms)
        .map(|(path, _)| path.clone())
}

/// The most recent receipt written.
pub fn latest_receipt(index: &Index) -> Option<String> {
    index
        .workbooks
        .values()
        .filter_map(|e| e.last.as_ref())
        .filter(|c| c.receipt.is_some())
        .max_by_key(|c| c.checked_ms)
        .and_then(|c| c.receipt.clone())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn temp_store(name: &str) -> (PathBuf, Store) {
        let dir = std::env::temp_dir().join(format!("attestory-store-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        (dir.clone(), Store::open(&dir))
    }

    fn check(outcome: &str, bytes: &[u8], ms: u64) -> Check {
        Check {
            outcome: outcome.into(),
            headline: "h".into(),
            issues: if outcome == PASS { 0 } else { 2 },
            summary: String::new(),
            receipt: Some(format!("r{ms}.html")),
            checked_ms: ms,
            checked_label: format!("t{ms}"),
            candidate_hash: content_hash(bytes),
            approved: false,
        }
    }

    #[test]
    fn first_version_is_the_baseline_and_a_pass_advances_it() {
        let (dir, mut s) = temp_store("pass");
        assert_eq!(s.consider("/w/M.xlsx", b"v1", None).unwrap(), Next::BaselineSet);
        assert_eq!(s.baseline_bytes("/w/M.xlsx").unwrap(), b"v1");
        assert_eq!(s.consider("/w/M.xlsx", b"v1", None).unwrap(), Next::Unchanged);
        assert_eq!(s.consider("/w/M.xlsx", b"v2", None).unwrap(), Next::Check);
        s.record("/w/M.xlsx", b"v2", check(PASS, b"v2", 1)).unwrap();
        assert_eq!(s.baseline_bytes("/w/M.xlsx").unwrap(), b"v2");
        // Survives a restart.
        let s = Store::open(&dir);
        assert_eq!(s.baseline_bytes("/w/M.xlsx").unwrap(), b"v2");
    }

    #[test]
    fn a_fail_never_becomes_the_baseline_without_approval() {
        let (_dir, mut s) = temp_store("fail");
        s.consider("/w/M.xlsx", b"v1", None).unwrap();
        s.record("/w/M.xlsx", b"bad", check("FAIL", b"bad", 1)).unwrap();
        assert_eq!(s.baseline_bytes("/w/M.xlsx").unwrap(), b"v1");
        // The same failing version saved again isn't checked again.
        assert_eq!(s.consider("/w/M.xlsx", b"bad", None).unwrap(), Next::Unchanged);
        // Approval needs the file to still be the version checked.
        assert!(s.approve("/w/M.xlsx", b"other").is_err());
        assert_eq!(s.baseline_bytes("/w/M.xlsx").unwrap(), b"v1");
        s.approve("/w/M.xlsx", b"bad").unwrap();
        assert_eq!(s.baseline_bytes("/w/M.xlsx").unwrap(), b"bad");
        assert!(!s.entry("/w/M.xlsx").unwrap().last.as_ref().unwrap().needs_attention());
    }

    #[test]
    fn undoing_a_failed_edit_clears_it() {
        let (_dir, mut s) = temp_store("undo");
        s.consider("/w/M.xlsx", b"v1", None).unwrap();
        s.record("/w/M.xlsx", b"bad", check("FAIL", b"bad", 1)).unwrap();
        assert_eq!(s.consider("/w/M.xlsx", b"v1", None).unwrap(), Next::Unchanged);
        assert!(s.entry("/w/M.xlsx").unwrap().last.is_none());
    }

    #[test]
    fn an_unreadable_save_shows_until_the_next_one_is_read() {
        let (_dir, mut s) = temp_store("unreadable");
        assert!(!s.mark_unreadable("/w/New.xlsx", "Locked.", 1).unwrap());
        s.consider("/w/M.xlsx", b"v1", None).unwrap();
        assert!(s.mark_unreadable("/w/M.xlsx", "It was still being written after many tries.", 5).unwrap());
        let last = s.entry("/w/M.xlsx").unwrap().last.clone().unwrap();
        assert_eq!((last.outcome.as_str(), last.needs_attention()), ("ERROR", true));
        assert_eq!(outcome_label(&last), "Couldn't check");
        // The next version read is checked as usual.
        assert_eq!(s.consider("/w/M.xlsx", b"v2", None).unwrap(), Next::Check);
    }

    #[test]
    fn renames_keep_the_baseline_and_removed_folders_are_forgotten() {
        let (_dir, mut s) = temp_store("rename");
        s.consider("/w/M.xlsx", b"v1", None).unwrap();
        assert!(s.rename("/w/M.xlsx", "/w/N.xlsx").unwrap());
        assert!(s.entry("/w/M.xlsx").is_none());
        assert_eq!(s.baseline_bytes("/w/N.xlsx").unwrap(), b"v1");
        assert!(!s.rename("/w/Unknown.xlsx", "/w/X.xlsx").unwrap());
        s.consider("/other/O.xlsx", b"o", None).unwrap();
        s.retain(|p| p.starts_with("/w/")).unwrap();
        assert!(s.entry("/other/O.xlsx").is_none());
        assert!(s.entry("/w/N.xlsx").is_some());
    }

    #[test]
    fn seen_fingerprint_skips_unchanged_files() {
        let (_dir, mut s) = temp_store("seen");
        s.consider("/w/M.xlsx", b"v1", Some((2, 100))).unwrap();
        assert!(s.seen_unchanged("/w/M.xlsx", Some((2, 100))));
        assert!(!s.seen_unchanged("/w/M.xlsx", Some((2, 101))));
        assert!(!s.seen_unchanged("/w/M.xlsx", None));
    }

    #[test]
    fn status_shows_fail_first_then_pass_then_idle() {
        let mut index = Index::default();
        assert_eq!(status(&index, None, true, 0), (Light::Idle, "Attestory — Watching no folders yet".into()));
        assert_eq!(status(&index, None, false, 2).0, Light::Idle);
        let pass = Entry { last: Some(check(PASS, b"a", 5)), ..Entry::default() };
        index.workbooks.insert("/w/Q4_Forecast.xlsx".into(), pass);
        assert_eq!(
            status(&index, None, true, 1),
            (Light::Pass, "Attestory — PASS • Q4_Forecast.xlsx • t5".into())
        );
        assert_eq!(status(&index, Some("/w/B.xlsx"), true, 1).0, Light::Busy);
        let fail = Entry { last: Some(check("FAIL", b"b", 3)), ..Entry::default() };
        index.workbooks.insert("/w/Budget.xlsx".into(), fail);
        assert_eq!(
            status(&index, None, true, 1),
            (Light::Fail, "Attestory — FAIL (2 issues) • Budget.xlsx • t3".into())
        );
        assert_eq!(latest_attention(&index).as_deref(), Some("/w/Budget.xlsx"));
        assert_eq!(latest_receipt(&index).as_deref(), Some("r5.html"));
    }
}
