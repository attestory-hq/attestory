//! The workbooks in use and their latest results, in memory only.
//!
//! The sources (`desktop/watcher/src/sources.rs`) say which workbooks are
//! active. This keeps, for each one: the copy its saves are compared with,
//! the save being checked, and the latest result. It decides nothing about
//! files and has no window: `checker.rs` feeds it and shows what it says.

use std::borrow::Cow;
use std::collections::{BTreeMap, BTreeSet, HashMap};
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};

use serde::{Deserialize, Serialize};

use crate::store::Store;
use crate::watch::sources::{Baseline, Claim, Update};

/// How long the window has to answer a check before it's tried once more.
pub const CHECK_TIMEOUT: Duration = Duration::from_secs(30);
/// How many times to read a workbook just opened before giving up on its copy
/// (twice a second: about 10 seconds).
pub const COPY_ATTEMPTS: u32 = 20;
pub const NO_COPY_NOTE: &str = "Attestory couldn't keep a copy of it as it was opened: checked on its own.";
pub const NO_BEFORE_NOTE: &str = "Attestory couldn't copy the version before the edit: checked on its own.";

/// The copy a workbook's saves are compared with.
#[derive(Clone, Debug, PartialEq)]
pub enum Copy {
    /// Nothing to compare with (a program saved it).
    None,
    /// To be read: Excel has just opened it. How many reads failed so far.
    Wanted(u32),
    /// The file in the store's `session/` folder.
    Kept(String),
    /// Couldn't be read; saves are checked on their own.
    Failed(String),
}

/// The latest check of a workbook.
#[derive(Clone, Debug, Default, PartialEq, Serialize)]
pub struct Check {
    /// PASS, FAIL, INCOMPLETE, or ERROR when it couldn't be checked.
    pub outcome: String,
    pub headline: String,
    /// A line of figures, such as "10 formulas • 1 cell edited".
    pub summary: String,
    /// Problems and things worth a look.
    pub issues: u32,
    /// The report's file name in `reports/`.
    pub report: Option<String>,
    pub checked_ms: u64,
    /// The time as the window wrote it, in the user's own format.
    pub checked_label: String,
    /// Why there was nothing to compare with, when there wasn't.
    pub note: Option<String>,
}

impl Check {
    pub fn error(headline: impl Into<String>, checked_ms: u64) -> Check {
        Check { outcome: "ERROR".into(), headline: headline.into(), checked_ms, ..Check::default() }
    }

    /// Whether the tray should show it in red.
    pub fn needs_attention(&self) -> bool {
        self.outcome != "PASS"
    }
}

/// A problem or a change worth a look, as the window found it.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Problem {
    /// The rule or kind and the cell: the same problem has the same key from one save to the next.
    pub key: String,
    pub title: String,
    pub location: String,
    /// "blocking" or "review".
    pub severity: String,
}

#[derive(Debug)]
pub struct Book {
    pub label: Cow<'static, str>,
    pub baseline: Baseline,
    pub since_ms: u64,
    pub copy: Copy,
    pub last: Option<Check>,
    /// The problems the latest check found, to tell new ones from old.
    pub known: BTreeSet<String>,
    /// Its source let go of it: it's forgotten once nothing is left to check.
    pub closing: bool,
    /// Size and time when last read, to notice saves missed by lost events.
    pub seen: Option<(u64, u64)>,
}

/// A save waiting for the window.
#[derive(Debug)]
struct Pending {
    path: PathBuf,
    bytes: Vec<u8>,
    sent: Instant,
    /// When the window began on it (asked for its bytes).
    started: Option<Instant>,
    /// The id it was first sent under: a retry answers for both.
    first_id: u64,
    retried: bool,
}

/// What the window is asked to check.
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Request {
    pub id: u64,
    pub path: String,
    pub name: String,
    /// Whether there is an earlier version to compare with (`check_bytes` "original").
    pub compare: bool,
    /// "the version as it was when Excel opened it", when there is one.
    pub compared_with: Option<String>,
    /// Why there isn't, when there isn't.
    pub note: Option<String>,
    /// The change list the edit is checked against, as JSON text, when an
    /// agent sent one.
    pub change_list: Option<String>,
}

/// What a finished check changed.
#[derive(Debug, PartialEq)]
pub struct Finished {
    pub path: PathBuf,
    pub outcome: String,
    /// Problems this save brought that the check before didn't find.
    pub new: Vec<Problem>,
}

/// A check the window didn't answer in time.
#[derive(Debug, PartialEq)]
pub struct TimedOut {
    pub path: PathBuf,
    /// Sent again; `None` when it was already the second try.
    pub retry: Option<Request>,
}

pub fn name_of(path: &Path) -> String {
    path.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_else(|| path.to_string_lossy().into_owned())
}

/// The problems not found by the check before.
pub fn new_problems(known: &BTreeSet<String>, found: &[Problem]) -> Vec<Problem> {
    found.iter().filter(|p| !known.contains(&p.key)).cloned().collect()
}

#[derive(Debug, Default)]
pub struct Active {
    pub books: BTreeMap<PathBuf, Book>,
    pending: HashMap<u64, Pending>,
    next_id: u64,
    /// The last time the window asked for a check's bytes or answered one:
    /// checks waiting their turn behind a busy window aren't late.
    window_seen: Option<Instant>,
}

impl Active {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn is_closing(&self, path: &Path) -> bool {
        self.books.get(path).is_some_and(|b| b.closing)
    }

    pub fn checking(&self, path: &Path) -> bool {
        self.pending.values().any(|p| p.path == path)
    }

    pub fn busy(&self) -> Option<&Path> {
        self.pending.values().map(|p| p.path.as_path()).min()
    }

    /// A source said a workbook became active, or stopped being active.
    pub fn update(&mut self, update: Update, now_ms: u64) {
        match update {
            Update::Active(Claim { path, label, baseline, .. }) => {
                let copy = match baseline {
                    Baseline::CopyNow { .. } | Baseline::Earlier { .. } => Copy::Wanted(0),
                    Baseline::Alone { .. } => Copy::None,
                };
                match self.books.get_mut(&path) {
                    // Taken over by another source (a program's workbook now
                    // open in Excel): its saves are now compared as that one says.
                    Some(book) => {
                        let same = book.baseline == baseline;
                        book.label = label;
                        book.closing = false;
                        if !same {
                            book.baseline = baseline;
                            book.copy = copy;
                            book.known.clear();
                        }
                    }
                    None => {
                        self.books.insert(
                            path,
                            Book {
                                label,
                                baseline,
                                since_ms: now_ms,
                                copy,
                                last: None,
                                known: BTreeSet::new(),
                                closing: false,
                                seen: None,
                            },
                        );
                    }
                }
            }
            Update::Inactive(path) => {
                if let Some(book) = self.books.get_mut(&path) {
                    book.closing = true;
                }
            }
        }
    }

    /// Workbooks whose copy is still to be made, and the file to copy: the
    /// workbook itself as it is now, or the version before an agent's edit.
    pub fn copies_wanted(&self) -> Vec<(PathBuf, PathBuf)> {
        self.books
            .iter()
            .filter(|(_, b)| matches!(b.copy, Copy::Wanted(_)) && !b.closing)
            .map(|(p, b)| match &b.baseline {
                Baseline::Earlier { before, .. } => (p.clone(), before.clone()),
                _ => (p.clone(), p.clone()),
            })
            .collect()
    }

    /// The result of reading a workbook to copy it: its bytes, `None` if it
    /// was being written (read again next time), or why it can't be read.
    pub fn copy_read(&mut self, store: &Store, path: &Path, read: Result<Option<Vec<u8>>, String>, seen: Option<(u64, u64)>) {
        let Some(book) = self.books.get_mut(path) else { return };
        let Copy::Wanted(attempts) = book.copy else { return };
        book.copy = match read {
            Ok(Some(bytes)) => match store.keep_copy(path, &bytes) {
                Ok(name) => {
                    book.seen = seen;
                    Copy::Kept(name)
                }
                Err(e) => Copy::Failed(e),
            },
            Ok(None) if attempts + 1 < COPY_ATTEMPTS => Copy::Wanted(attempts + 1),
            Ok(None) => Copy::Failed("It was still being written.".into()),
            Err(e) => Copy::Failed(e),
        };
        if let Copy::Failed(reason) = &book.copy {
            eprintln!("Attestory: no copy of {} as opened: {reason}", path.display());
        }
    }

    /// A save of an active workbook settled and was read: what to ask the
    /// window. `None` if the workbook isn't active.
    pub fn saved(&mut self, path: &Path, bytes: Vec<u8>, seen: Option<(u64, u64)>, now: Instant) -> Option<Request> {
        let book = self.books.get_mut(path)?;
        book.seen = seen;
        // A newer save replaces one still waiting for its check.
        self.pending.retain(|_, p| p.path != path);
        self.next_id += 1;
        let id = self.next_id;
        self.pending.insert(id, Pending { path: path.to_path_buf(), bytes, sent: now, started: None, first_id: id, retried: false });
        Some(self.request(id))
    }

    fn request(&self, id: u64) -> Request {
        let pending = &self.pending[&id];
        let book = &self.books[&pending.path];
        let (compare, compared_with, note) = match (&book.copy, &book.baseline) {
            (Copy::Kept(_), Baseline::CopyNow { when }) => (true, Some(format!("the version {when}")), None),
            (Copy::Kept(_), Baseline::Earlier { when, .. }) => (true, Some(format!("the version {when}")), None),
            (_, Baseline::Alone { note }) => (false, None, Some(note.to_string())),
            (_, Baseline::Earlier { .. }) => (false, None, Some(NO_BEFORE_NOTE.to_string())),
            _ => (false, None, Some(NO_COPY_NOTE.to_string())),
        };
        let change_list = match (&book.copy, &book.baseline) {
            (Copy::Kept(_), Baseline::Earlier { change_list, .. }) => change_list.clone(),
            _ => None,
        };
        Request {
            id,
            path: pending.path.to_string_lossy().into_owned(),
            name: name_of(&pending.path),
            compare,
            compared_with,
            note,
            change_list,
        }
    }

    /// The check this id answers, if it still waits.
    pub fn request_of(&self, id: u64) -> Option<Request> {
        self.answering(id).map(|id| self.request(id))
    }

    /// Checks the window hasn't answered, for when it (re)loads.
    pub fn requests(&self) -> Vec<Request> {
        let mut ids: Vec<u64> = self.pending.keys().copied().collect();
        ids.sort();
        ids.into_iter().map(|id| self.request(id)).collect()
    }

    /// The bytes the window checks: the save, or the copy it's compared with
    /// (empty if there is none).
    pub fn bytes(&mut self, store: &Store, id: u64, original: bool, now: Instant) -> Result<Vec<u8>, String> {
        self.window_seen = Some(now);
        let pending = self.pending.get_mut(&id).ok_or("This check was replaced by a newer save.")?;
        pending.started.get_or_insert(now);
        let pending = &self.pending[&id];
        if !original {
            return Ok(pending.bytes.clone());
        }
        Ok(match self.books.get(&pending.path).map(|b| &b.copy) {
            Some(Copy::Kept(name)) => store.copy_bytes(name).unwrap_or_default(),
            _ => Vec::new(),
        })
    }

    /// The pending check this id answers: itself, or the retry of it after
    /// a timeout (a late answer still counts).
    fn answering(&self, id: u64) -> Option<u64> {
        if self.pending.contains_key(&id) {
            return Some(id);
        }
        self.pending.iter().find(|(_, p)| p.first_id == id).map(|(retry, _)| *retry)
    }

    /// The window's answer. `None` if the check was replaced by a newer
    /// save: that one's answer counts.
    pub fn finish(&mut self, id: u64, check: Check, problems: &[Problem], now: Instant) -> Option<Finished> {
        self.window_seen = Some(now);
        let pending = self.pending.remove(&self.answering(id)?)?;
        let book = self.books.get_mut(&pending.path)?;
        let new = new_problems(&book.known, problems);
        book.known = problems.iter().map(|p| p.key.clone()).collect();
        let outcome = check.outcome.clone();
        book.last = Some(check);
        Some(Finished { path: pending.path, outcome, new })
    }

    /// A save that couldn't be read (locked too long, too large).
    pub fn unreadable(&mut self, path: &Path, reason: &str, now_ms: u64) -> bool {
        let Some(book) = self.books.get_mut(path) else { return false };
        book.last = Some(Check::error(format!("Couldn't be checked. {reason}"), now_ms));
        true
    }

    /// Checks the window didn't answer within [`CHECK_TIMEOUT`] of starting
    /// them (or, for one still waiting its turn, of being sent and of the
    /// window's last sign of life): each is sent once more, then given up,
    /// and shown as couldn't be checked.
    pub fn timeouts(&mut self, now: Instant, now_ms: u64) -> Vec<TimedOut> {
        let seen = self.window_seen;
        // The window checks one save at a time: while it works on one, that
        // one carries the timeout, and the others wait their turn.
        let working = self.pending.values().any(|p| p.started.is_some());
        let mut late: Vec<u64> = self
            .pending
            .iter()
            .filter(|(_, p)| {
                let from = match p.started {
                    Some(started) => started,
                    None if working => return false,
                    None => seen.map_or(p.sent, |s| s.max(p.sent)),
                };
                now.saturating_duration_since(from) >= CHECK_TIMEOUT
            })
            .map(|(id, _)| *id)
            .collect();
        if !late.is_empty() {
            // Checks sent again start a new wait, and so do those behind them.
            self.window_seen = Some(now);
        }
        late.sort();
        let mut out = Vec::new();
        for id in late {
            let Some(pending) = self.pending.remove(&id) else { continue };
            let path = pending.path.clone();
            let retry = if pending.retried {
                None
            } else {
                self.next_id += 1;
                let again = self.next_id;
                self.pending.insert(again, Pending { sent: now, started: None, retried: true, ..pending });
                Some(self.request(again))
            };
            let headline = if retry.is_some() {
                "Couldn't be checked: no answer in 30 seconds. Trying once more."
            } else {
                "Couldn't be checked: no answer in 30 seconds, twice."
            };
            if let Some(book) = self.books.get_mut(&path) {
                book.last = Some(Check::error(headline, now_ms));
            }
            out.push(TimedOut { path, retry });
        }
        out
    }

    /// Forget workbooks whose source let go of them once no save of theirs
    /// is waiting (`waiting`) or being checked, and delete their copies.
    pub fn sweep(&mut self, store: &Store, waiting: impl Fn(&Path) -> bool) -> Vec<PathBuf> {
        let done: Vec<PathBuf> = self
            .books
            .iter()
            .filter(|(path, book)| book.closing && !waiting(path) && !self.checking(path))
            .map(|(path, _)| path.clone())
            .collect();
        for path in &done {
            if let Some(Book { copy: Copy::Kept(name), .. }) = self.books.remove(path) {
                store.drop_copy(&name);
            }
        }
        done
    }

    /// Reports shown for workbooks in use: never pruned.
    pub fn reports_in_use(&self) -> Vec<String> {
        self.books.values().filter_map(|b| b.last.as_ref()?.report.clone()).collect()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::watch::sources::{ExcelLockFiles, RecentWrites};

    fn temp_store(name: &str) -> (PathBuf, Store) {
        let dir = std::env::temp_dir().join(format!("attestory-active-{name}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        (dir.clone(), Store::open(&dir))
    }

    fn excel(path: &str) -> Update {
        Update::Active(Claim {
            path: path.into(),
            label: ExcelLockFiles::LABEL.into(),
            baseline: Baseline::CopyNow { when: "as it was when Excel opened it" },
            check_now: false,
        })
    }

    fn program(path: &str) -> Update {
        Update::Active(Claim {
            path: path.into(),
            label: RecentWrites::LABEL.into(),
            baseline: Baseline::Alone { note: RecentWrites::NOTE.into() },
            check_now: false,
        })
    }

    fn problem(key: &str, severity: &str) -> Problem {
        Problem { key: key.into(), title: format!("Problem {key}"), location: "Sheet1!A1".into(), severity: severity.into() }
    }

    fn check(outcome: &str) -> Check {
        Check { outcome: outcome.into(), headline: "h".into(), ..Check::default() }
    }

    #[test]
    fn an_excel_session_copies_compares_and_forgets() {
        let (dir, store) = temp_store("session");
        let path = PathBuf::from("/w/Model.xlsx");
        let mut active = Active::new();
        let t0 = Instant::now();

        // Opened: a copy is wanted, made once the file reads complete.
        active.update(excel("/w/Model.xlsx"), 1);
        assert_eq!(active.copies_wanted(), vec![(path.clone(), path.clone())]);
        active.copy_read(&store, &path, Ok(None), None);
        assert_eq!(active.books[&path].copy, Copy::Wanted(1));
        active.copy_read(&store, &path, Ok(Some(b"as opened".to_vec())), Some((9, 1)));
        assert!(active.copies_wanted().is_empty());
        let Copy::Kept(copy) = active.books[&path].copy.clone() else { panic!() };
        assert!(dir.join("session").join(&copy).is_file());

        // Saved: compared with the copy.
        let request = active.saved(&path, b"saved".to_vec(), Some((5, 2)), t0).unwrap();
        assert!(request.compare);
        assert_eq!(request.compared_with.as_deref(), Some("the version as it was when Excel opened it"));
        assert_eq!(request.note, None);
        assert_eq!(active.bytes(&store, request.id, true, t0).unwrap(), b"as opened");
        assert_eq!(active.bytes(&store, request.id, false, t0).unwrap(), b"saved");
        assert_eq!(active.busy(), Some(path.as_path()));

        // A newer save replaces the one waiting.
        let newer = active.saved(&path, b"saved again".to_vec(), None, t0).unwrap();
        assert!(active.bytes(&store, request.id, false, t0).is_err());
        assert_eq!(active.finish(request.id, check("PASS"), &[], t0), None);
        let finished = active.finish(newer.id, check("FAIL"), &[problem("ERR001|A1", "blocking")], t0).unwrap();
        assert_eq!(finished.new.len(), 1);

        // Closed while a save is still settling: kept until it's checked.
        active.update(Update::Inactive(path.clone()), 3);
        assert!(active.is_closing(&path));
        assert!(active.sweep(&store, |_| true).is_empty());
        let last = active.saved(&path, b"final".to_vec(), None, t0).unwrap();
        assert!(active.sweep(&store, |_| false).is_empty(), "being checked");
        active.finish(last.id, check("PASS"), &[], t0).unwrap();
        assert_eq!(active.sweep(&store, |_| false), vec![path.clone()]);
        assert!(active.books.is_empty());
        assert!(!dir.join("session").join(&copy).exists(), "the copy is deleted");
        assert!(active.saved(&path, b"later".to_vec(), None, t0).is_none(), "forgotten");
    }

    #[test]
    fn a_workbook_saved_by_a_program_is_checked_on_its_own() {
        let (_dir, store) = temp_store("program");
        let path = PathBuf::from("/w/Agent.xlsx");
        let mut active = Active::new();
        active.update(program("/w/Agent.xlsx"), 1);
        assert!(active.copies_wanted().is_empty());
        let request = active.saved(&path, b"v1".to_vec(), None, Instant::now()).unwrap();
        assert!(!request.compare);
        assert_eq!(request.note.as_deref(), Some("Saved by a program, not open in Excel: checked on its own."));
        assert_eq!(active.bytes(&store, request.id, true, Instant::now()).unwrap(), b"");

        // Then opened in Excel: from now on compared with a copy.
        active.update(excel("/w/Agent.xlsx"), 2);
        assert_eq!(active.books[&path].label, ExcelLockFiles::LABEL);
        assert_eq!(active.copies_wanted(), vec![(path.clone(), path.clone())]);
    }

    fn agent(path: &str, before: &str, request: u64, change_list: Option<&str>) -> Update {
        Update::Active(Claim {
            path: path.into(),
            label: "Edited by claude".into(),
            baseline: Baseline::Earlier {
                before: before.into(),
                when: "before the edit, as claude sent it".into(),
                change_list: change_list.map(str::to_string),
                request,
            },
            check_now: true,
        })
    }

    #[test]
    fn an_agent_request_copies_before_and_upgrades_a_program_write() {
        let (dir, store) = temp_store("agent");
        let path = PathBuf::from("/w/Agent.xlsx");
        let mut active = Active::new();
        let t = Instant::now();
        // Written by a program: checked on its own.
        active.update(program("/w/Agent.xlsx"), 1);
        let first = active.saved(&path, b"v1".to_vec(), None, t).unwrap();
        active.finish(first.id, check("FAIL"), &[problem("ERR001|S!A1", "blocking")], t).unwrap();

        // The agent sends the version before: the same entry, now compared.
        active.update(agent("/w/Agent.xlsx", "/tmp/before.xlsx", 1, Some("{\"requests\":[]}")), 2);
        assert_eq!(active.books.len(), 1);
        assert_eq!(active.books[&path].label, "Edited by claude");
        assert!(active.books[&path].known.is_empty(), "a new comparison: earlier problems may be new again");
        assert_eq!(active.copies_wanted(), vec![(path.clone(), PathBuf::from("/tmp/before.xlsx"))]);
        active.copy_read(&store, &path, Ok(Some(b"before".to_vec())), None);
        let Copy::Kept(copy) = active.books[&path].copy.clone() else { panic!() };
        assert!(dir.join("session").join(&copy).is_file(), "copied at once: the agent may delete it");

        let request = active.saved(&path, b"v2".to_vec(), None, t).unwrap();
        assert!(request.compare);
        assert_eq!(request.compared_with.as_deref(), Some("the version before the edit, as claude sent it"));
        assert_eq!(request.change_list.as_deref(), Some("{\"requests\":[]}"));
        assert_eq!(active.bytes(&store, request.id, true, t).unwrap(), b"before");

        // A second request about the same files is copied afresh.
        active.update(agent("/w/Agent.xlsx", "/tmp/before.xlsx", 2, None), 3);
        assert_eq!(active.copies_wanted().len(), 1);
        // A before that can't be read: checked on its own, and it says why.
        active.copy_read(&store, &path, Err("not found".into()), None);
        let request = active.saved(&path, b"v3".to_vec(), None, t).unwrap();
        assert!(!request.compare);
        assert_eq!(request.note.as_deref(), Some(NO_BEFORE_NOTE));
        assert_eq!(request.change_list, None);
    }

    #[test]
    fn without_a_copy_saves_are_checked_on_their_own_and_say_why() {
        let (_dir, store) = temp_store("nocopy");
        let path = PathBuf::from("/w/Locked.xlsx");
        let mut active = Active::new();
        active.update(excel("/w/Locked.xlsx"), 1);
        for _ in 0..COPY_ATTEMPTS {
            active.copy_read(&store, &path, Ok(None), None);
        }
        assert!(matches!(active.books[&path].copy, Copy::Failed(_)));
        let request = active.saved(&path, b"v".to_vec(), None, Instant::now()).unwrap();
        assert!(!request.compare);
        assert_eq!(request.note.as_deref(), Some(NO_COPY_NOTE));
    }

    #[test]
    fn only_problems_the_last_check_didnt_find_are_new() {
        let (_dir, _store) = temp_store("new");
        let path = PathBuf::from("/w/M.xlsx");
        let mut active = Active::new();
        active.update(program("/w/M.xlsx"), 1);
        let t = Instant::now();
        let mut run = |found: Vec<Problem>| {
            let request = active.saved(&path, b"v".to_vec(), None, t).unwrap();
            active.finish(request.id, check(if found.is_empty() { "PASS" } else { "FAIL" }), &found, t).unwrap().new
        };
        assert!(run(vec![]).is_empty(), "a pass stays quiet");
        let first = run(vec![problem("ERR001|Sheet1!B4", "blocking")]);
        assert_eq!(first.len(), 1);
        assert!(run(vec![problem("ERR001|Sheet1!B4", "blocking")]).is_empty(), "the same problem saved again");
        let more = run(vec![problem("ERR001|Sheet1!B4", "blocking"), problem("formula_changed|Sheet1!C9", "review")]);
        assert_eq!(more.iter().map(|p| p.key.as_str()).collect::<Vec<_>>(), vec!["formula_changed|Sheet1!C9"]);
        // Fixed, then back: new again.
        assert!(run(vec![]).is_empty());
        assert_eq!(run(vec![problem("ERR001|Sheet1!B4", "blocking")]).len(), 1);
    }

    #[test]
    fn a_check_the_window_doesnt_answer_is_retried_once_then_shown_as_not_checked() {
        let (_dir, store) = temp_store("timeout");
        let path = PathBuf::from("/w/M.xlsx");
        let mut active = Active::new();
        active.update(program("/w/M.xlsx"), 1);
        let t0 = Instant::now();
        let first = active.saved(&path, b"v".to_vec(), None, t0).unwrap();
        active.bytes(&store, first.id, false, t0).unwrap(); // the window starts on it
        assert!(active.timeouts(t0 + CHECK_TIMEOUT - Duration::from_secs(1), 2).is_empty());

        let late = active.timeouts(t0 + CHECK_TIMEOUT, 3);
        let retry = late[0].retry.clone().unwrap();
        assert_ne!(retry.id, first.id);
        assert_eq!(active.books[&path].last.as_ref().unwrap().outcome, "ERROR");

        let given_up = active.timeouts(t0 + CHECK_TIMEOUT * 2, 4);
        assert_eq!(given_up, vec![TimedOut { path: path.clone(), retry: None }]);
        let last = active.books[&path].last.clone().unwrap();
        assert_eq!((last.outcome.as_str(), last.headline.as_str()), ("ERROR", "Couldn't be checked: no answer in 30 seconds, twice."));
        assert!(active.busy().is_none());
        assert!(active.timeouts(t0 + CHECK_TIMEOUT * 5, 5).is_empty());
    }

    #[test]
    fn a_late_answer_still_counts_and_a_busy_window_isnt_late() {
        let (_dir, store) = temp_store("late");
        let (a, b) = (PathBuf::from("/w/A.xlsx"), PathBuf::from("/w/B.xlsx"));
        let mut active = Active::new();
        active.update(program("/w/A.xlsx"), 1);
        active.update(program("/w/B.xlsx"), 1);
        let t0 = Instant::now();
        let first = active.saved(&a, b"a".to_vec(), None, t0).unwrap();
        let queued = active.saved(&b, b"b".to_vec(), None, t0).unwrap();
        active.bytes(&store, first.id, false, t0).unwrap();
        // A's check is slow: retried at 30 s. B waits its turn behind it.
        let t30 = t0 + CHECK_TIMEOUT;
        let late = active.timeouts(t30, 2);
        assert_eq!(late.len(), 1);
        assert_eq!(late[0].path, a);
        // A's first try answers after all: it counts, and the retry is done.
        let t40 = t30 + Duration::from_secs(10);
        let finished = active.finish(first.id, check("PASS"), &[], t40).unwrap();
        assert_eq!(finished.path, a);
        assert!(!active.checking(&a));
        assert_eq!(active.books[&a].last.as_ref().unwrap().outcome, "PASS");
        // B, still waiting, isn't late while the window keeps answering.
        assert!(active.timeouts(t40 + CHECK_TIMEOUT - Duration::from_secs(1), 3).is_empty());
        assert_eq!(active.timeouts(t40 + CHECK_TIMEOUT, 4)[0].path, b);
        let _ = queued;
    }

    #[test]
    fn an_unreadable_save_shows_why() {
        let mut active = Active::new();
        assert!(!active.unreadable(Path::new("/w/Unknown.xlsx"), "Locked.", 1));
        active.update(program("/w/M.xlsx"), 1);
        assert!(active.unreadable(Path::new("/w/M.xlsx"), "It was still being written after many tries.", 2));
        let last = active.books[Path::new("/w/M.xlsx")].last.clone().unwrap();
        assert!(last.needs_attention());
        assert_eq!(last.headline, "Couldn't be checked. It was still being written after many tries.");
    }
}
