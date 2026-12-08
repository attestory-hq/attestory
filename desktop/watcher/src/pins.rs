//! Pinned workbooks: the few the user always wants checked, open or not.
//!
//! [`PinnedFiles`] claims every pinned workbook for as long as it's pinned,
//! with [`Baseline::Pinned`]: each save is compared with the last version
//! whose check passed, which the app keeps in `pinned/`. Another source may
//! hold a pinned workbook for a while (Excel has it open, an agent just
//! edited it); when it lets go, the workbook is pinned again at once.
//!
//! Only the pinned file and its lock file matter; the folder is watched for
//! them (and, for a moment after the file disappears, for the workbook it
//! was renamed to). A pinned workbook that disappears is shown as not found
//! and stays pinned; when it's back, it's checked.

use std::collections::{BTreeMap, BTreeSet};
use std::fs;
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};

use notify::event::{AccessKind, AccessMode, ModifyKind, RenameMode};
use notify::{Event, EventKind};

use crate::sources::{Baseline, Claim, Scope, Signal, WorkbookSource};
use crate::{content_hash, is_workbook};

/// A workbook with the pinned one's content appearing in its folder this
/// soon after the pinned name disappeared is the pinned workbook, renamed.
/// Longer than that, a pinned workbook still gone is shown as not found.
pub const RENAME_WINDOW: Duration = Duration::from_secs(5);

#[derive(Debug, Default)]
struct Pin {
    /// Hash of the file's bytes when last read: how a rename is recognised.
    hash: Option<u64>,
    /// When the file was last seen gone, while it's gone.
    gone_since: Option<Instant>,
    missing: bool,
}

fn file_hash(path: &Path) -> Option<u64> {
    fs::read(path).ok().map(|bytes| content_hash(&bytes))
}

fn exists(path: &Path) -> bool {
    fs::metadata(path).is_ok_and(|m| m.is_file())
}

#[derive(Debug, Default)]
pub struct PinnedFiles {
    pins: BTreeMap<PathBuf, Pin>,
    /// Pinned workbooks another source let go of: claimed again next tick.
    reclaim: BTreeSet<PathBuf>,
}

impl PinnedFiles {
    pub const LABEL: &'static str = "Pinned";
    pub const MISSING_LABEL: &'static str = "Pinned • not found";

    pub fn new() -> Self {
        Self::default()
    }

    fn claim(path: &Path, missing: bool, check_now: bool) -> Signal {
        Signal::Claim(Claim {
            path: path.to_path_buf(),
            label: if missing { Self::MISSING_LABEL } else { Self::LABEL }.into(),
            baseline: Baseline::Pinned,
            check_now,
        })
    }

    /// Workbooks pinned and not found now, for tests and the log.
    pub fn missing(&self) -> Vec<PathBuf> {
        self.pins.iter().filter(|(_, p)| p.missing).map(|(path, _)| path.clone()).collect()
    }

    fn moved(&mut self, from: &Path, to: &Path, out: &mut Vec<Signal>) {
        let Some(mut pin) = self.pins.remove(from) else { return };
        pin.gone_since = None;
        pin.missing = false;
        self.pins.insert(to.to_path_buf(), pin);
        self.reclaim.remove(from);
        eprintln!("Attestory: pinned {} was renamed to {}", from.display(), to.display());
        out.push(Signal::Moved { from: from.to_path_buf(), to: to.to_path_buf() });
    }
}

impl WorkbookSource for PinnedFiles {
    fn name(&self) -> &'static str {
        "pinned workbooks"
    }

    fn start(&mut self, scope: &Scope, _now: Instant) -> Vec<Signal> {
        let mut out = Vec::new();
        let unpinned: Vec<PathBuf> = self.pins.keys().filter(|p| !scope.pinned.contains(p)).cloned().collect();
        for path in unpinned {
            self.pins.remove(&path);
            self.reclaim.remove(&path);
            out.push(Signal::Release(path));
        }
        for path in &scope.pinned {
            let there = exists(path);
            let pin = self.pins.entry(path.clone()).or_default();
            if there && pin.hash.is_none() {
                pin.hash = file_hash(path);
            }
            pin.missing = !there;
            pin.gone_since = None;
            // Claiming again what is held already changes nothing.
            out.push(Self::claim(path, !there, false));
        }
        out
    }

    fn on_event(&mut self, event: &Event, now: Instant) -> Vec<Signal> {
        let mut out = Vec::new();
        match event.kind {
            EventKind::Access(AccessKind::Close(AccessMode::Write)) => {}
            EventKind::Access(_) | EventKind::Modify(ModifyKind::Metadata(_)) => return out,
            EventKind::Modify(ModifyKind::Name(RenameMode::Both)) if event.paths.len() == 2 => {
                // A rename the system reported whole: a workbook to another
                // name in the same folder. (Excel's saves rename to temporary
                // names that aren't workbooks, and back.)
                let (from, to) = (&event.paths[0], &event.paths[1]);
                if self.pins.contains_key(from) && is_workbook(to) && from.parent() == to.parent() && !exists(from) {
                    self.moved(from, to, &mut out);
                    return out;
                }
            }
            _ => {}
        }
        for path in &event.paths {
            if let Some(pin) = self.pins.get_mut(path) {
                if exists(path) {
                    pin.gone_since = None;
                    if pin.missing {
                        pin.missing = false;
                        out.push(Self::claim(path, false, true)); // back: check it
                    }
                } else {
                    pin.gone_since.get_or_insert(now);
                }
            } else if is_workbook(path) && exists(path) {
                // A workbook appeared next to a pinned one that just went:
                // the same bytes means the pinned one was renamed.
                let candidates: Vec<PathBuf> = self
                    .pins
                    .iter()
                    .filter(|(pinned, pin)| {
                        pinned.parent() == path.parent()
                            && pin.gone_since.is_some_and(|t| now.saturating_duration_since(t) <= RENAME_WINDOW)
                            && !exists(pinned)
                    })
                    .map(|(pinned, _)| pinned.clone())
                    .collect();
                if candidates.is_empty() {
                    continue;
                }
                let hash = file_hash(path);
                if let Some(from) = candidates.into_iter().find(|p| hash.is_some() && self.pins[p].hash == hash) {
                    self.moved(&from, path, &mut out);
                }
            }
        }
        out
    }

    fn on_saved(&mut self, path: &Path, _now: Instant) -> Vec<Signal> {
        if let Some(pin) = self.pins.get_mut(path) {
            pin.hash = file_hash(path).or(pin.hash);
        }
        Vec::new()
    }

    fn tick(&mut self, now: Instant) -> Vec<Signal> {
        let mut out = Vec::new();
        for path in std::mem::take(&mut self.reclaim) {
            if let Some(pin) = self.pins.get(&path) {
                out.push(Self::claim(&path, pin.missing, false));
            }
        }
        // A few pinned files, looked at twice a second: cheap, and it catches
        // a file coming back on a drive or share that reports no events.
        for (path, pin) in self.pins.iter_mut() {
            if exists(path) {
                pin.gone_since = None;
                if pin.missing {
                    pin.missing = false;
                    out.push(Self::claim(path, false, true)); // back: check it
                }
            } else if !pin.missing {
                let since = *pin.gone_since.get_or_insert(now);
                if now.saturating_duration_since(since) >= RENAME_WINDOW {
                    pin.missing = true;
                    eprintln!("Attestory: pinned {} isn't there; still pinned", path.display());
                    out.push(Self::claim(path, true, false));
                }
            }
        }
        out
    }

    fn forget(&mut self, path: &Path) {
        if self.pins.contains_key(path) {
            self.reclaim.insert(path.to_path_buf());
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::sources::{ExcelLockFiles, RecentWrites, Sources, Update};
    use notify::event::{CreateKind, RemoveKind};

    fn temp(name: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!("attestory-pins-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        dir
    }

    fn pinned(paths: &[PathBuf]) -> Scope {
        Scope { locations: Vec::new(), pinned: paths.to_vec() }
    }

    fn ev(kind: EventKind, paths: &[&Path]) -> Event {
        paths.iter().fold(Event::new(kind), |e, p| e.add_path(p.to_path_buf()))
    }

    #[test]
    fn pinned_workbooks_are_claimed_and_unpinned_ones_released() {
        let dir = temp("claim");
        let (a, b) = (dir.join("A.xlsx"), dir.join("B.xlsx"));
        fs::write(&a, b"a").unwrap();
        let mut pins = PinnedFiles::new();
        let t = Instant::now();
        assert_eq!(
            pins.start(&pinned(&[a.clone(), b.clone()]), t),
            vec![PinnedFiles::claim(&a, false, false), PinnedFiles::claim(&b, true, false)],
            "B isn't there: pinned, not found"
        );
        assert_eq!(pins.start(&pinned(std::slice::from_ref(&a)), t), vec![Signal::Release(b.clone()), PinnedFiles::claim(&a, false, false)]);
    }

    #[test]
    fn a_deleted_pin_is_shown_missing_after_a_moment_and_checked_when_back() {
        let dir = temp("delete");
        let a = dir.join("A.xlsx");
        fs::write(&a, b"a").unwrap();
        let mut pins = PinnedFiles::new();
        let t0 = Instant::now();
        pins.start(&pinned(std::slice::from_ref(&a)), t0);
        fs::remove_file(&a).unwrap();
        assert!(pins.on_event(&ev(EventKind::Remove(RemoveKind::File), &[&a]), t0).is_empty());
        assert!(pins.tick(t0 + RENAME_WINDOW - Duration::from_secs(1)).is_empty(), "maybe a save or a rename");
        assert_eq!(pins.tick(t0 + RENAME_WINDOW), vec![PinnedFiles::claim(&a, true, false)]);
        assert_eq!(pins.missing(), vec![a.clone()]);
        assert!(pins.tick(t0 + RENAME_WINDOW * 2).is_empty());
        // Back, with or without an event.
        fs::write(&a, b"a2").unwrap();
        assert_eq!(pins.tick(t0 + RENAME_WINDOW * 3), vec![PinnedFiles::claim(&a, false, true)]);
        assert!(pins.missing().is_empty());
    }

    #[test]
    fn excels_save_swap_is_neither_a_rename_nor_a_deletion() {
        let dir = temp("swap");
        let a = dir.join("Model.xlsx");
        fs::write(&a, b"v1").unwrap();
        let mut pins = PinnedFiles::new();
        let t0 = Instant::now();
        pins.start(&pinned(std::slice::from_ref(&a)), t0);
        let backup = dir.join("~RF1234.TMP");
        fs::rename(&a, &backup).unwrap();
        let rename = |from: &Path, to: &Path| ev(EventKind::Modify(ModifyKind::Name(RenameMode::Both)), &[from, to]);
        assert!(pins.on_event(&rename(&a, &backup), t0).is_empty());
        fs::write(&a, b"v2").unwrap();
        assert!(pins.on_event(&ev(EventKind::Create(CreateKind::File), &[&a]), t0).is_empty());
        fs::remove_file(&backup).unwrap();
        assert!(pins.tick(t0 + RENAME_WINDOW * 2).is_empty());
        assert!(pins.missing().is_empty());
    }

    #[test]
    fn a_rename_in_the_same_folder_keeps_the_pin() {
        let dir = temp("rename");
        let (old, new) = (dir.join("Budget.xlsx"), dir.join("Budget 2027.xlsx"));
        fs::write(&old, b"content").unwrap();
        let mut pins = PinnedFiles::new();
        let t0 = Instant::now();
        pins.start(&pinned(std::slice::from_ref(&old)), t0);

        // Reported as two events: the old name goes, a workbook with the same bytes comes.
        fs::rename(&old, &new).unwrap();
        assert!(pins.on_event(&ev(EventKind::Modify(ModifyKind::Name(RenameMode::From)), &[&old]), t0).is_empty());
        let t1 = t0 + Duration::from_secs(1);
        assert_eq!(
            pins.on_event(&ev(EventKind::Modify(ModifyKind::Name(RenameMode::To)), &[&new]), t1),
            vec![Signal::Moved { from: old.clone(), to: new.clone() }]
        );
        assert!(pins.tick(t0 + RENAME_WINDOW * 2).is_empty(), "not missing");

        // Reported whole.
        let third = dir.join("Budget final.xlsx");
        fs::rename(&new, &third).unwrap();
        assert_eq!(
            pins.on_event(&ev(EventKind::Modify(ModifyKind::Name(RenameMode::Both)), &[&new, &third]), t1),
            vec![Signal::Moved { from: new.clone(), to: third.clone() }]
        );
    }

    #[test]
    fn a_different_workbook_appearing_is_not_a_rename() {
        let dir = temp("notrename");
        let (old, other) = (dir.join("Budget.xlsx"), dir.join("Other.xlsx"));
        fs::write(&old, b"content").unwrap();
        let mut pins = PinnedFiles::new();
        let t0 = Instant::now();
        pins.start(&pinned(std::slice::from_ref(&old)), t0);
        fs::remove_file(&old).unwrap();
        pins.on_event(&ev(EventKind::Remove(RemoveKind::File), &[&old]), t0);
        fs::write(&other, b"different").unwrap();
        assert!(pins.on_event(&ev(EventKind::Create(CreateKind::File), &[&other]), t0).is_empty());
        // Same bytes, but too late: a copy, not the rename.
        fs::write(dir.join("Late.xlsx"), b"content").unwrap();
        let late = t0 + RENAME_WINDOW + Duration::from_secs(1);
        assert!(pins.on_event(&ev(EventKind::Create(CreateKind::File), &[&dir.join("Late.xlsx")]), late).is_empty());
        assert_eq!(pins.tick(late), vec![PinnedFiles::claim(&old, true, false)]);
    }

    #[test]
    fn a_pinned_workbook_closed_in_excel_is_pinned_again() {
        let dir = temp("excel");
        let book = dir.join("Model.xlsx");
        fs::write(&book, b"v").unwrap();
        let mut sources = Sources::new(vec![
            Box::new(ExcelLockFiles::new()),
            Box::new(PinnedFiles::new()),
            Box::new(RecentWrites::new()),
        ]);
        let t0 = Instant::now();
        // Outside any location: only pinned.
        let scope = pinned(std::slice::from_ref(&book));
        let updates = sources.start(&scope, t0);
        assert!(matches!(&updates[..], [Update::Active(c)] if c.baseline == Baseline::Pinned));

        // Opened in Excel: its lock file is seen, though the folder isn't a location.
        let lock = dir.join("~$Model.xlsx");
        fs::write(&lock, b"owner").unwrap();
        let updates = sources.on_event(&ev(EventKind::Create(CreateKind::File), &[&lock]), t0);
        assert!(matches!(&updates[..], [Update::Active(c)] if c.label == ExcelLockFiles::LABEL));

        // Closed: released, then pinned again on the next tick.
        fs::remove_file(&lock).unwrap();
        let updates = sources.on_event(&ev(EventKind::Remove(RemoveKind::File), &[&lock]), t0);
        assert_eq!(updates, vec![Update::Inactive(book.clone())]);
        let updates = sources.tick(t0);
        assert!(matches!(&updates[..], [Update::Active(c)] if c.label == PinnedFiles::LABEL));
        assert_eq!(sources.holder(&book).unwrap().baseline, Baseline::Pinned);
    }

    #[test]
    fn a_lock_file_already_there_for_a_pinned_workbook_is_found_at_start() {
        let dir = temp("lockstart");
        let book = dir.join("Quarterly forecast.xlsx");
        fs::write(&book, b"v").unwrap();
        fs::write(dir.join("~$arterly forecast.xlsx"), b"owner").unwrap();
        fs::write(dir.join("Other.xlsx"), b"v").unwrap();
        fs::write(dir.join("~$Other.xlsx"), b"owner").unwrap();
        let scope = pinned(std::slice::from_ref(&book));
        assert!(scope.pinned_lock(&dir.join("~$arterly forecast.xlsx")));
        assert!(!scope.pinned_lock(&dir.join("~$Other.xlsx")));
        let mut excel = ExcelLockFiles::new();
        let signals = excel.start(&scope, Instant::now());
        assert_eq!(signals.len(), 1, "only the pinned workbook's lock, not the other one: {signals:?}");
        assert_eq!(excel.open(), vec![book]);
    }
}
