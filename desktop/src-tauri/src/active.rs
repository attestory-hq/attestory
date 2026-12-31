//! The workbooks in use and their latest results, in memory only.
//!
//! The sources (`desktop/watcher/src/sources.rs`) say which workbooks are
//! active. This keeps, for each one: the copy its saves are compared with,
//! the save being checked, and the latest result. It decides nothing about
//! files and has no window: `checker.rs` feeds it and shows what it says.
//!
//! A pinned workbook is always here. Its saves are compared with its pinned
//! baseline (kept by the store in `pinned/`): alone when it's only pinned,
//! or as a second comparison when another source holds it (open in Excel,
//! just edited by an agent) and that source's copy differs from the
//! baseline. A comparison with the baseline that passes makes the checked
//! version the new baseline.

use std::borrow::Cow;
use std::collections::{BTreeMap, BTreeSet, HashMap};
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};

use serde::{Deserialize, Serialize};

use crate::store::Store;
use crate::watch::content_hash;
use crate::watch::sources::{Baseline, Claim, Update};

/// How long the window has to answer a check before it's tried once more.
pub const CHECK_TIMEOUT: Duration = Duration::from_secs(120);
/// How many times to read a workbook just opened before giving up on its copy
/// (twice a second: about 10 seconds).
pub const COPY_ATTEMPTS: u32 = 20;
pub const NO_COPY_NOTE: &str = "Attestory couldn't keep a copy of it as it was opened: checked on its own.";
pub const NO_BEFORE_NOTE: &str = "Attestory couldn't copy the version before the edit: checked on its own.";
pub const NO_PIN_NOTE: &str = "Pinned, but no earlier version is kept to compare with: checked on its own.";
/// How a comparison with the pinned baseline is named in a report.
pub const PINNED_WITH: &str = "the last version that passed (pinned baseline)";

/// The copy a workbook's saves are compared with.
#[derive(Clone, Debug, PartialEq)]
pub enum Copy {
    /// Nothing to compare with (a program saved it), or the pinned baseline.
    None,
    /// To be read: Excel has just opened it. How many reads failed so far.
    Wanted(u32),
    /// The file in the store's `session/` folder.
    Kept(String),
    /// Couldn't be read; saves are checked on their own.
    Failed(String),
}

/// The latest check of a workbook.
#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
pub struct Check {
    /// PASS, FAIL, INCOMPLETE, or ERROR when it couldn't be checked.
    pub outcome: String,
    pub headline: String,
    /// The last known problem is context, never a verdict on unread bytes.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub previous_warning: Option<String>,
    /// A line of figures, such as "10 formulas • 1 cell edited".
    #[serde(default)]
    pub summary: String,
    /// Problems and things worth a look.
    #[serde(default)]
    pub issues: u32,
    /// In-memory report identifier in the main window.
    #[serde(default)]
    pub report: Option<String>,
    #[serde(default)]
    pub checked_ms: u64,
    /// The time as the window wrote it, in the user's own format.
    #[serde(default)]
    pub checked_label: String,
    /// Why there was nothing to compare with, when there wasn't.
    #[serde(default)]
    pub note: Option<String>,
    /// The comparison's own verdict, when the window sends one. `outcome` is
    /// the saved workbook's state; a pinned baseline moves on only when the
    /// edits since it passed, as before.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub compared_outcome: Option<String>,
}

impl Check {
    fn after(mut self, last: Option<&Check>) -> Self {
        if matches!(self.outcome.as_str(), "INCOMPLETE" | "ERROR") {
            self.previous_warning = last.and_then(|c| {
                if c.outcome == "FAIL" { Some(c.headline.clone()) } else { c.previous_warning.clone() }
            });
        }
        self
    }

    pub fn error(headline: impl Into<String>, checked_ms: u64) -> Check {
        Check { outcome: "ERROR".into(), headline: headline.into(), checked_ms, ..Check::default() }
    }

    /// Whether the edits it compared passed (the verdict, when no comparison verdict was sent).
    pub fn changes_passed(&self) -> bool {
        self.compared_outcome.as_deref().unwrap_or(&self.outcome) == "PASS"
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
    pub settling: bool,
    pub final_check: bool,
    /// Hash of the copy's bytes, to tell whether it's the pinned baseline.
    pub copy_hash: Option<u64>,
    pub last: Option<Check>,
    /// The comparison with the pinned baseline, when it was a second one.
    pub last_pinned: Option<Check>,
    pub pinned: bool,
    /// The problems the latest check found, to tell new ones from old.
    pub known: BTreeSet<String>,
    /// Its source let go of it: it's forgotten once nothing is left to check
    /// (a pinned workbook stays, and only its session copy goes).
    pub closing: bool,
    /// Size and time when last read, to notice saves missed by lost events.
    pub seen: Option<(u64, u64)>,
    /// Saved while open. Opened and closed without a save, its check only
    /// listed what the file already had: closing it says nothing more.
    pub saved: bool,
}

/// What a save is compared with, decided when it's queued.
#[derive(Clone, Debug, PartialEq)]
enum Original {
    None,
    Session(String),
    Pinned,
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
    opening: bool,
    original: Original,
    /// The request as sent; its id is the pending check's.
    request: Request,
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
    /// The comparison above is with the pinned baseline.
    pub primary_is_pin: bool,
    /// Also compare with the pinned baseline (`check_bytes` "pinned"): the
    /// workbook is pinned and its baseline isn't the copy above.
    pub pinned_compare: bool,
    /// When the pinned baseline was set, for the report.
    pub pinned_since_ms: Option<u64>,
}

/// What a finished check changed.
#[derive(Debug, PartialEq)]
pub struct Finished {
    pub path: PathBuf,
    pub outcome: String,
    /// Problems this save brought that the check before didn't find.
    pub new: Vec<Problem>,
    /// The checked bytes, when the comparison with the pinned baseline
    /// passed: they're the new baseline.
    pub new_baseline: Option<Vec<u8>>,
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

/// A spreadsheet's title, as the window shows it: its name without .xlsx or .xlsm.
pub fn title_of(name: &str) -> String {
    let lower = name.to_ascii_lowercase();
    if lower.ends_with(".xlsx") || lower.ends_with(".xlsm") {
        name[..name.len() - 5].to_string()
    } else {
        name.to_string()
    }
}

/// "1 spreadsheet to check", as the window's heading says it.
pub fn to_check(n: usize) -> String {
    format!("{n} {} to check", if n == 1 { "spreadsheet" } else { "spreadsheets" })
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
    /// Pinned workbooks, with their baseline's hash and when it was set.
    pins: BTreeMap<PathBuf, Option<(u64, u64)>>,
    /// Session copies no workbook uses any more: deleted at the next sweep.
    orphans: Vec<String>,
}

impl Active {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn is_closing(&self, path: &Path) -> bool {
        self.books.get(path).is_some_and(|b| b.closing)
    }

    /// Ignore late answers and retries after the spreadsheet app releases a file.
    pub fn cancel_checks(&mut self, path: &Path) {
        self.pending.retain(|_, pending| pending.path != path);
    }

    #[cfg(target_os = "macos")]
    pub(crate) fn has_pending_checks(&self) -> bool {
        !self.pending.is_empty()
    }

    pub fn checking(&self, path: &Path) -> bool {
        self.pending.values().any(|p| p.path == path)
    }

    pub fn busy(&self) -> Option<&Path> {
        self.pending.values().map(|p| p.path.as_path()).min()
    }

    /// The pinned workbooks and their baselines (hash, when set), as settings
    /// and the store say. Workbooks no longer pinned lose their pinned result.
    pub fn set_pins(&mut self, pins: BTreeMap<PathBuf, Option<(u64, u64)>>) {
        for (path, book) in self.books.iter_mut() {
            book.pinned = pins.contains_key(path);
            if !book.pinned {
                book.last_pinned = None;
            }
        }
        self.pins = pins;
    }

    /// A pinned workbook's baseline changed (a pass, or "Reset baseline").
    pub fn set_pin_baseline(&mut self, path: &Path, hash: u64, set_ms: u64) {
        if let Some(info) = self.pins.get_mut(path) {
            *info = Some((hash, set_ms));
        }
    }

    pub fn pin_baseline(&self, path: &Path) -> Option<(u64, u64)> {
        self.pins.get(path).copied().flatten()
    }

    /// "Reset baseline": the current version is accepted, earlier results go.
    pub fn reset(&mut self, path: &Path) {
        if let Some(book) = self.books.get_mut(path) {
            book.last = None;
            book.last_pinned = None;
            book.known.clear();
        }
    }

    /// A source said a workbook became active, stopped being active, or moved.
    pub fn update(&mut self, update: Update, now_ms: u64) {
        match update {
            Update::Active(Claim { path, label, baseline, .. }) => {
                let copy = match baseline {
                    Baseline::CopyNow { .. } | Baseline::Earlier { .. } => Copy::Wanted(0),
                    Baseline::Alone { .. } | Baseline::Pinned => Copy::None,
                };
                let pinned = self.pins.contains_key(&path);
                match self.books.get_mut(&path) {
                    // Taken over by another source (a program's workbook now
                    // open in Excel): its saves are now compared as that one says.
                    Some(book) => {
                        let same = book.baseline == baseline;
                        book.label = label;
                        book.closing = false;
                        book.final_check = false;
                        if !same {
                            if let Copy::Kept(name) = std::mem::replace(&mut book.copy, copy) {
                                self.orphans.push(name);
                            }
                            book.baseline = baseline;
                            book.copy_hash = None;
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
                                settling: false,
                                final_check: false,
                                copy_hash: None,
                                last: None,
                                last_pinned: None,
                                pinned,
                                known: BTreeSet::new(),
                                closing: false,
                                seen: None,
                                saved: false,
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
            Update::Moved { from, to } => {
                if let Some(book) = self.books.remove(&from) {
                    self.books.insert(to.clone(), book);
                }
                if let Some(info) = self.pins.remove(&from) {
                    self.pins.insert(to.clone(), info);
                }
                for pending in self.pending.values_mut() {
                    if pending.path == from {
                        pending.path = to.clone();
                        pending.request.path = to.to_string_lossy().into_owned();
                        pending.request.name = name_of(&to);
                    }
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
    /// Return the bytes for opening lint without allocating a second buffer.
    pub fn copy_read(&mut self, store: &Store, path: &Path, read: Result<Option<Vec<u8>>, String>, seen: Option<(u64, u64)>) -> Option<Vec<u8>> {
        let book = self.books.get_mut(path)?;
        let Copy::Wanted(attempts) = book.copy else { return None };
        book.copy = match &read {
            Ok(Some(bytes)) => match store.keep_copy(path, bytes) {
                Ok(name) => {
                    book.seen = seen;
                    book.copy_hash = Some(content_hash(bytes));
                    Copy::Kept(name)
                }
                Err(e) => Copy::Failed(e),
            },
            Ok(None) if attempts + 1 < COPY_ATTEMPTS => Copy::Wanted(attempts + 1),
            Ok(None) => Copy::Failed("It was still being written.".into()),
            Err(e) => Copy::Failed(e.clone()),
        };
        if let Copy::Failed(reason) = &book.copy {
            eprintln!("Attestory: no copy of {} as opened: {reason}", path.display());
        }
        read.ok().flatten()
    }

    /// A save may happen between the last discovery poll and close.
    /// Never replace an in-flight check unless a newer save was observed.
    pub fn close_save(&mut self, path: &Path, changed: bool, stamp: Option<(u64, u64)>, now: Instant, ms: u64) -> Option<Request> {
        let pending = self.checking(path);
        let book = self.books.get_mut(path)?;
        // The final verdict may already have arrived before Excel's close poll.
        // Never saved: what its opening check found was already there.
        book.final_check = changed || pending || stamp.is_none()
            || (book.saved && book.last.as_ref().is_some_and(|c| c.outcome == "FAIL" || c.previous_warning.is_some()));
        book.seen = stamp;
        if stamp.is_none() {
            self.cancel_checks(path);
            self.unreadable(path, "Final save unavailable.", ms);
            return None;
        }
        if changed { self.saved(path, Vec::new(), stamp, now) } else { None }
    }

    pub fn saved(&mut self, path: &Path, bytes: Vec<u8>, seen: Option<(u64, u64)>, now: Instant) -> Option<Request> {
        if let Some(book) = self.books.get_mut(path) {
            book.saved = true;
        }
        self.queue(path, bytes, seen, now, false)
    }

    /// "Check now": the file as it is, checked again. Not a save.
    pub fn recheck(&mut self, path: &Path, seen: Option<(u64, u64)>, now: Instant) -> Option<Request> {
        self.queue(path, Vec::new(), seen, now, false)
    }

    /// Check the saved bytes used to seed the session. Comparing them
    /// against themselves would hide all existing findings.
    pub fn opened(&mut self, path: &Path, bytes: Vec<u8>, seen: Option<(u64, u64)>, now: Instant) -> Option<Request> {
        self.queue(path, bytes, seen, now, true)
    }

    fn queue(&mut self, path: &Path, bytes: Vec<u8>, seen: Option<(u64, u64)>, now: Instant, opening: bool) -> Option<Request> {
        let (mut original, mut request) = self.plan(path)?;
        if opening {
            original = Original::None;
            request.compare = false;
            request.compared_with = None;
            request.primary_is_pin = false;
            request.pinned_compare = false;
            request.note = Some("Existing findings at the start of this session.".into());
        }
        if let Some(book) = self.books.get_mut(path) {
            book.seen = seen;
        }
        // A newer save replaces one still waiting for its check.
        self.pending.retain(|_, p| p.path != path);
        self.next_id += 1;
        let id = self.next_id;
        let request = Request { id, ..request };
        self.pending.insert(
            id,
            Pending { path: path.to_path_buf(), bytes, sent: now, started: None, first_id: id, retried: false, opening, original, request: request.clone() },
        );
        Some(request)
    }

    /// What a save of this workbook is compared with, now.
    fn plan(&self, path: &Path) -> Option<(Original, Request)> {
        let book = self.books.get(path)?;
        let (mut compare, mut compared_with, mut note) = match (&book.copy, &book.baseline) {
            (Copy::Kept(_), Baseline::CopyNow { when }) => (true, Some(format!("the version {when}")), None),
            (Copy::Kept(_), Baseline::Earlier { when, .. }) => (true, Some(format!("the version {when}")), None),
            (_, Baseline::Alone { note }) => (false, None, Some(note.to_string())),
            (_, Baseline::Earlier { .. }) => (false, None, Some(NO_BEFORE_NOTE.to_string())),
            (_, Baseline::Pinned) => (false, None, Some(NO_PIN_NOTE.to_string())),
            _ => (false, None, Some(NO_COPY_NOTE.to_string())),
        };
        let mut change_list = match (&book.copy, &book.baseline) {
            (Copy::Kept(_), Baseline::Earlier { change_list, .. }) => change_list.clone(),
            _ => None,
        };
        let mut original = match &book.copy {
            Copy::Kept(name) if compare => Original::Session(name.clone()),
            _ => Original::None,
        };
        let pin = if book.pinned { self.pin_baseline(path) } else { None };
        let (mut primary_is_pin, mut pinned_compare) = (false, false);
        match pin {
            // Nothing else to compare with: the pinned baseline is the comparison.
            Some(_) if !compare => {
                compare = true;
                original = Original::Pinned;
                compared_with = Some(PINNED_WITH.to_string());
                note = None;
                change_list = None;
                primary_is_pin = true;
            }
            // The copy compared with is the pinned baseline: one comparison does for both.
            Some((hash, _)) if book.copy_hash == Some(hash) => primary_is_pin = true,
            Some(_) => pinned_compare = true,
            None => {}
        }
        let request = Request {
            id: 0,
            path: path.to_string_lossy().into_owned(),
            name: name_of(path),
            compare,
            compared_with,
            note,
            change_list,
            primary_is_pin,
            pinned_compare,
            pinned_since_ms: pin.map(|(_, ms)| ms),
        };
        Some((original, request))
    }

    /// The check this id answers, if it still waits.
    pub fn start_read(&mut self, id: u64) -> Option<PathBuf> {
        let pending = self.pending.get_mut(&id)?;
        pending.started = Some(Instant::now());
        Some(pending.path.clone())
    }

    pub fn request_of(&self, id: u64) -> Option<Request> {
        self.answering(id).map(|id| self.pending[&id].request.clone())
    }

    /// Checks the window hasn't answered, for when it (re)loads.
    pub fn requests(&self) -> Vec<Request> {
        let mut ids: Vec<u64> = self.pending.keys().copied().collect();
        ids.sort();
        ids.into_iter().map(|id| self.pending[&id].request.clone()).collect()
    }

    /// The bytes the window checks: "edited" (the save), "original" (the copy
    /// it's compared with) or "pinned" (the pinned baseline); empty when
    /// there is none.
    ///
    /// A first try that timed out before the window got to it (it was
    /// queued behind others) gets the bytes of its retry and starts it: its
    /// answer counts for the retry, instead of failing for an unknown id.
    pub fn bytes(&mut self, store: &Store, id: u64, which: &str, now: Instant) -> Result<Vec<u8>, String> {
        self.window_seen = Some(now);
        let id = self.answering(id).ok_or("This check was replaced by a newer save.")?;
        let pending = self.pending.get_mut(&id).ok_or("This check was replaced by a newer save.")?;
        pending.started.get_or_insert(now);
        let pending = &self.pending[&id];
        Ok(match (which, &pending.original) {
            ("edited", _) => pending.bytes.clone(),
            ("original", Original::Session(name)) => store.copy_bytes(name).unwrap_or_default(),
            ("original", Original::Pinned) | ("pinned", _) => store.pin_bytes(&pending.path).unwrap_or_default(),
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
        self.finish_both(id, check, problems, None, now)
    }

    /// The window's answer, with the second comparison (with the pinned
    /// baseline) when one was asked for.
    pub fn finish_both(
        &mut self,
        id: u64,
        check: Check,
        problems: &[Problem],
        pinned: Option<(Check, Vec<Problem>)>,
        now: Instant,
    ) -> Option<Finished> {
        self.window_seen = Some(now);
        let pending = self.pending.remove(&self.answering(id)?)?;
        let book = self.books.get_mut(&pending.path)?;
        let plan = &pending.request;
        let pinned = pinned.filter(|_| plan.pinned_compare);
        // Problems of both comparisons; those with the baseline are told apart.
        let mut found: Vec<Problem> = problems.to_vec();
        if let Some((_, pinned_problems)) = &pinned {
            found.extend(pinned_problems.iter().map(|p| Problem { key: format!("pinned|{}", p.key), ..p.clone() }));
        }
        let limited = matches!(check.outcome.as_str(), "ERROR" | "INCOMPLETE");
        let new = if pending.opening || limited { Vec::new() } else { new_problems(&book.known, &found) };
        if !limited {
            book.known = found.iter().map(|p| p.key.clone()).collect();
        }
        let passed = (plan.primary_is_pin && check.changes_passed())
            || pinned.as_ref().is_some_and(|(c, _)| c.changes_passed());
        let outcome = check.outcome.clone();
        book.last = Some(check.after(book.last.as_ref()));
        book.last_pinned = pinned.map(|(c, _)| c);
        let new_baseline = (passed && book.pinned).then_some(pending.bytes);
        Some(Finished { path: pending.path, outcome, new, new_baseline })
    }

    /// A save that couldn't be read (locked too long, too large).
    pub fn unreadable(&mut self, path: &Path, reason: &str, now_ms: u64) -> bool {
        let Some(book) = self.books.get_mut(path) else { return false };
        book.last = Some(Check::error(format!("Couldn't be checked. {reason}"), now_ms).after(book.last.as_ref()));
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
                let request = Request { id: again, ..pending.request.clone() };
                self.pending.insert(again, Pending { sent: now, started: None, retried: true, request: request.clone(), ..pending });
                Some(request)
            };
            let headline = if retry.is_some() {
                "Couldn't be checked: no answer in 120 seconds. Trying once more."
            } else {
                "Couldn't be checked: no answer in 120 seconds, twice."
            };
            if let Some(book) = self.books.get_mut(&path) {
                book.last = Some(Check::error(headline, now_ms).after(book.last.as_ref()));
            }
            out.push(TimedOut { path, retry });
        }
        out
    }

    /// Forget workbooks whose source let go of them once no save of theirs
    /// is waiting (`waiting`) or being checked, and delete their copies. A
    /// pinned workbook stays (its pin claims it again); only its copy goes.
    pub fn sweep(&mut self, store: &Store, waiting: impl Fn(&Path) -> bool) -> Vec<PathBuf> {
        for name in self.orphans.drain(..) {
            store.drop_copy(&name);
        }
        let done: Vec<PathBuf> = self
            .books
            .iter()
            .filter(|(path, book)| book.closing && !waiting(path) && !self.checking(path))
            .map(|(path, _)| path.clone())
            .collect();
        for path in &done {
            let book = self.books.get_mut(path).expect("listed above");
            if let Copy::Kept(name) = std::mem::replace(&mut book.copy, Copy::None) {
                store.drop_copy(&name);
            }
            if book.pinned {
                book.copy_hash = None;
                book.closing = false;
                        book.final_check = false;
            } else {
                self.books.remove(path);
            }
        }
        done
    }

    /// Reports shown for workbooks in use: never pruned.
    pub fn reports_in_use(&self) -> Vec<String> {
        self.books
            .values()
            .flat_map(|b| [b.last.as_ref(), b.last_pinned.as_ref()])
            .filter_map(|c| c?.report.clone())
            .collect()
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
    fn opening_lints_without_alerting_then_compares_against_those_bytes() {
        let (_, store) = temp_store("opening");
        let mut active = Active::new();
        let path = Path::new("/w/Book.xlsx");
        let now = Instant::now();
        active.update(excel("/w/Book.xlsx"), 0);
        active.copy_read(&store, path, Ok(Some(vec![1])), None);
        let first = active.opened(path, vec![1], None, now).unwrap();
        assert!(!first.compare);
        let existing = problem("existing", "blocking");
        assert!(active.finish(first.id, check("FAIL"), &[existing.clone()], now).unwrap().new.is_empty());
        let save = active.saved(path, vec![2], None, now).unwrap();
        assert!(save.compare);
        assert_eq!(active.bytes(&store, save.id, "original", now).unwrap(), vec![1]);
        let added = problem("added", "blocking");
        assert_eq!(active.finish(save.id, check("FAIL"), &[existing, added.clone()], now).unwrap().new, vec![added]);
    }

    #[test]
    fn a_completed_error_survives_close_without_another_read() {
        let path = PathBuf::from("/w/Final.xlsx");
        let mut active = Active::new();
        let now = Instant::now();
        active.update(excel("/w/Final.xlsx"), 1);
        for outcome in ["FAIL", "PASS"] {
            let request = active.saved(&path, vec![], None, now).unwrap();
            active.finish(request.id, check(outcome), &[], now).unwrap();
            assert!(active.close_save(&path, false, Some((1, 1)), now, 2).is_none());
            assert_eq!(active.books[&path].final_check, outcome == "FAIL");
        }
    }

    #[test]
    fn opened_and_closed_without_a_save_says_nothing_when_it_closes() {
        // Its opening check listed what the file already had. Closing it
        // unsaved isn't news; after a save, a possible mistake still is, and
        // "Check now" alone isn't a save.
        let (_, store) = temp_store("unsaved-close");
        let path = PathBuf::from("/w/Kept.xlsx");
        let mut active = Active::new();
        let now = Instant::now();
        active.update(excel("/w/Kept.xlsx"), 1);
        active.copy_read(&store, &path, Ok(Some(vec![1])), None);
        let first = active.opened(&path, vec![1], None, now).unwrap();
        active.finish(first.id, check("FAIL"), &[problem("existing", "blocking")], now).unwrap();
        assert!(active.close_save(&path, false, Some((1, 1)), now, 2).is_none());
        assert!(!active.books[&path].final_check);
        let again = active.recheck(&path, Some((1, 1)), now).unwrap();
        active.finish(again.id, check("FAIL"), &[problem("existing", "blocking")], now).unwrap();
        active.close_save(&path, false, Some((1, 1)), now, 3);
        assert!(!active.books[&path].final_check);
        let save = active.saved(&path, vec![2], None, now).unwrap();
        active.finish(save.id, check("FAIL"), &[problem("existing", "blocking")], now).unwrap();
        active.close_save(&path, false, Some((1, 2)), now, 4);
        assert!(active.books[&path].final_check);
    }

    #[test]
    fn final_save_replaces_older_work_and_survives_release() {
        let (_, store) = temp_store("final-save");
        let path = PathBuf::from("/w/Final.xlsx");
        let mut active = Active::new();
        let now = Instant::now();
        active.update(excel("/w/Final.xlsx"), 1);
        let old = active.saved(&path, vec![], None, now).unwrap();
        assert!(active.close_save(&path, false, Some((1, 1)), now, 2).is_none());
        assert!(active.request_of(old.id).is_some());
        let last = active.close_save(&path, true, Some((1, 2)), now, 3).unwrap();
        active.update(Update::Inactive(path.clone()), 4);
        assert!(active.finish(old.id, check("PASS"), &[], now).is_none());
        assert!(active.sweep(&store, |_| false).is_empty());
        let done = active.finish(last.id, check("FAIL"), &[problem("E2", "blocking")], now).unwrap();
        assert_eq!(done.new.len(), 1);
        assert_eq!(active.sweep(&store, |_| false), vec![path.clone()]);
        active.update(excel("/w/Final.xlsx"), 5);
        active.close_save(&path, true, None, now, 6);
        assert_eq!(active.books[&path].last.as_ref().unwrap().outcome, "ERROR");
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
        assert_eq!(active.bytes(&store, request.id, "original", t0).unwrap(), b"as opened");
        assert_eq!(active.bytes(&store, request.id, "edited", t0).unwrap(), b"saved");
        assert_eq!(active.busy(), Some(path.as_path()));

        // A newer save replaces the one waiting.
        let newer = active.saved(&path, b"saved again".to_vec(), None, t0).unwrap();
        assert!(active.bytes(&store, request.id, "edited", t0).is_err());
        assert_eq!(active.finish(request.id, check("PASS"), &[], t0), None);
        let finished = active.finish(newer.id, check("FAIL"), &[problem("ERR001|A1", "blocking")], t0).unwrap();
        assert_eq!(finished.new.len(), 1);

        // Explicit cancellation ignores late answers.
        let last = active.saved(&path, b"final".to_vec(), None, t0).unwrap();
        active.cancel_checks(&path);
        active.update(Update::Inactive(path.clone()), 3);
        assert!(active.is_closing(&path));
        assert!(active.requests().is_empty());
        assert!(active.finish(last.id, check("PASS"), &[], t0).is_none());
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
        assert_eq!(active.bytes(&store, request.id, "original", Instant::now()).unwrap(), b"");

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
        assert_eq!(active.bytes(&store, request.id, "original", t).unwrap(), b"before");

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
    fn a_second_request_compares_with_its_own_before_after_the_sweep() {
        // An agent's second request (or Excel letting go to a request): the
        // old copy is deleted by name at the next sweep, after the new copy
        // was made. With one name per workbook that deleted the new copy,
        // and the save was linted on its own though it said "Compared with".
        let (_dir, store) = temp_store("second");
        let path = PathBuf::from("/w/Agent.xlsx");
        let mut active = Active::new();
        let t = Instant::now();
        active.update(agent("/w/Agent.xlsx", "/tmp/before1.xlsx", 1, None), 1);
        active.copy_read(&store, &path, Ok(Some(b"before 1".to_vec())), None);
        active.update(agent("/w/Agent.xlsx", "/tmp/before2.xlsx", 2, None), 2);
        active.copy_read(&store, &path, Ok(Some(b"before 2".to_vec())), None);
        active.sweep(&store, |_| false);
        let request = active.saved(&path, b"edited".to_vec(), None, t).unwrap();
        assert!(request.compare);
        assert_eq!(active.bytes(&store, request.id, "original", t).unwrap(), b"before 2");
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
        active.bytes(&store, first.id, "edited", t0).unwrap(); // the window starts on it
        assert!(active.timeouts(t0 + CHECK_TIMEOUT - Duration::from_secs(1), 2).is_empty());

        let late = active.timeouts(t0 + CHECK_TIMEOUT, 3);
        let retry = late[0].retry.clone().unwrap();
        assert_ne!(retry.id, first.id);
        assert_eq!(active.books[&path].last.as_ref().unwrap().outcome, "ERROR");

        let given_up = active.timeouts(t0 + CHECK_TIMEOUT * 2, 4);
        assert_eq!(given_up, vec![TimedOut { path: path.clone(), retry: None }]);
        let last = active.books[&path].last.clone().unwrap();
        assert_eq!((last.outcome.as_str(), last.headline.as_str()), ("ERROR", "Couldn't be checked: no answer in 120 seconds, twice."));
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
        active.bytes(&store, first.id, "edited", t0).unwrap();
        // A's check is slow: retried at the deadline. B waits its turn behind it.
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
    fn a_first_try_still_queued_when_it_timed_out_is_checked_not_lost() {
        // Many saves at once: the window hadn't got to these when they timed
        // out and were sent again. It then reaches the first tries in its
        // queue: they get the bytes and their answers count.
        let (_dir, store) = temp_store("queued");
        let (a, b) = (PathBuf::from("/w/A.xlsx"), PathBuf::from("/w/B.xlsx"));
        let mut active = Active::new();
        active.update(program("/w/A.xlsx"), 1);
        active.update(program("/w/B.xlsx"), 1);
        let t0 = Instant::now();
        let first_a = active.saved(&a, b"a".to_vec(), None, t0).unwrap();
        let first_b = active.saved(&b, b"b".to_vec(), None, t0).unwrap();
        let late = active.timeouts(t0 + CHECK_TIMEOUT, 2);
        assert_eq!(late.len(), 2);
        let retry_b = late.iter().find(|l| l.path == b).unwrap().retry.clone().unwrap();

        let t31 = t0 + CHECK_TIMEOUT + Duration::from_secs(1);
        assert_eq!(active.bytes(&store, first_a.id, "edited", t31).unwrap(), b"a");
        active.finish(first_a.id, check("PASS"), &[], t31).unwrap();
        assert_eq!(active.bytes(&store, first_b.id, "edited", t31).unwrap(), b"b");
        active.finish(first_b.id, check("FAIL"), &[], t31).unwrap();
        assert_eq!(active.books[&a].last.as_ref().unwrap().outcome, "PASS");
        assert_eq!(active.books[&b].last.as_ref().unwrap().outcome, "FAIL");
        // The retries, reached later, are already answered.
        assert!(active.bytes(&store, retry_b.id, "edited", t31).is_err());
        assert!(active.timeouts(t0 + CHECK_TIMEOUT * 3, 3).is_empty());
        assert!(active.busy().is_none());
    }

    #[test]
    fn interrupted_checks_preserve_the_previous_warning_until_a_real_verdict() {
        let failed = check("FAIL");
        let stopped = Check::error("Locked", 1).after(Some(&failed));
        let partial = check("INCOMPLETE").after(Some(&stopped));
        assert_eq!(partial.previous_warning.as_deref(), Some("h"));
        assert!(check("PASS").after(Some(&partial)).previous_warning.is_none());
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

    fn pin_claim(path: &str) -> Update {
        Update::Active(Claim { path: path.into(), label: "Pinned".into(), baseline: Baseline::Pinned, check_now: false })
    }

    /// A store with a pinned baseline for `path`, and an Active that knows it.
    fn pinned_setup(name: &str, path: &Path, baseline: &[u8]) -> (Store, Active) {
        let (_dir, store) = temp_store(name);
        let entry = store.set_pin_baseline(path, baseline, 5).unwrap();
        let mut active = Active::new();
        active.set_pins(BTreeMap::from([(path.to_path_buf(), Some((entry.hash, entry.set_ms)))]));
        (store, active)
    }

    #[test]
    fn a_pinned_workbook_is_compared_with_its_baseline_which_moves_only_on_a_pass() {
        let path = PathBuf::from("/w/Budget.xlsx");
        let (store, mut active) = pinned_setup("pinpass", &path, b"v1");
        active.update(pin_claim("/w/Budget.xlsx"), 1);
        let t = Instant::now();

        let failing = active.saved(&path, b"bad".to_vec(), None, t).unwrap();
        assert!(failing.compare && failing.primary_is_pin && !failing.pinned_compare);
        assert_eq!(failing.compared_with.as_deref(), Some(PINNED_WITH));
        assert_eq!(failing.pinned_since_ms, Some(5));
        assert_eq!(active.bytes(&store, failing.id, "original", t).unwrap(), b"v1");
        let finished = active.finish(failing.id, check("FAIL"), &[problem("formula_replaced|S!B4", "blocking")], t).unwrap();
        assert_eq!(finished.new_baseline, None, "a failure never becomes the baseline");

        let passing = active.saved(&path, b"good".to_vec(), None, t).unwrap();
        let finished = active.finish(passing.id, check("PASS"), &[], t).unwrap();
        assert_eq!(finished.new_baseline.as_deref(), Some(&b"good"[..]));

        // Incomplete isn't a pass either.
        let unsure = active.saved(&path, b"unsure".to_vec(), None, t).unwrap();
        assert_eq!(active.finish(unsure.id, check("INCOMPLETE"), &[], t).unwrap().new_baseline, None);
    }

    #[test]
    fn the_baseline_moves_when_the_edits_pass_even_if_old_errors_keep_the_workbook_failing() {
        let path = PathBuf::from("/w/Budget.xlsx");
        let (_store, mut active) = pinned_setup("pinstate", &path, b"v1");
        active.update(pin_claim("/w/Budget.xlsx"), 1);
        let t = Instant::now();
        // The workbook still shows an error it already had: it fails, but the edits passed.
        let carried = Check { compared_outcome: Some("PASS".into()), ..check("FAIL") };
        let save = active.saved(&path, b"v2".to_vec(), None, t).unwrap();
        let finished = active.finish(save.id, carried, &[], t).unwrap();
        assert_eq!(finished.outcome, "FAIL");
        assert_eq!(finished.new_baseline.as_deref(), Some(&b"v2"[..]));
        // Edits that fail never move it, whatever else.
        let broken = Check { compared_outcome: Some("FAIL".into()), ..check("FAIL") };
        let save = active.saved(&path, b"v3".to_vec(), None, t).unwrap();
        assert_eq!(active.finish(save.id, broken, &[], t).unwrap().new_baseline, None);
    }

    #[test]
    fn open_in_excel_a_pinned_workbook_is_compared_twice_only_when_the_versions_differ() {
        let path = PathBuf::from("/w/Budget.xlsx");
        let (store, mut active) = pinned_setup("pintwice", &path, b"v1");
        active.update(pin_claim("/w/Budget.xlsx"), 1);
        let t = Instant::now();

        // Opened as the baseline itself: one comparison does for both.
        active.update(excel("/w/Budget.xlsx"), 2);
        active.copy_read(&store, &path, Ok(Some(b"v1".to_vec())), None);
        let one = active.saved(&path, b"v2".to_vec(), None, t).unwrap();
        assert!(one.compare && one.primary_is_pin && !one.pinned_compare);
        assert_eq!(one.compared_with.as_deref(), Some("the version as it was when Excel opened it"));
        let finished = active.finish(one.id, check("PASS"), &[], t).unwrap();
        assert_eq!(finished.new_baseline.as_deref(), Some(&b"v2"[..]));
        let hash = content_hash(b"v2");
        active.set_pin_baseline(&path, hash, 9);

        // Now the version as opened (v1) and the baseline (v2) differ: both.
        let two = active.saved(&path, b"v3".to_vec(), None, t).unwrap();
        assert!(two.compare && !two.primary_is_pin && two.pinned_compare);
        assert_eq!(active.bytes(&store, two.id, "original", t).unwrap(), b"v1");
        store.set_pin_baseline(&path, b"v2", 9).unwrap();
        assert_eq!(active.bytes(&store, two.id, "pinned", t).unwrap(), b"v2");
        let pinned = (check("FAIL"), vec![problem("formula_removed|S!C9", "blocking")]);
        let finished = active.finish_both(two.id, check("PASS"), &[], Some(pinned), t).unwrap();
        assert_eq!(finished.new_baseline, None, "the comparison with the baseline failed");
        assert_eq!(finished.new.iter().map(|p| p.key.as_str()).collect::<Vec<_>>(), vec!["pinned|formula_removed|S!C9"]);
        assert_eq!(active.books[&path].last.as_ref().unwrap().outcome, "PASS");
        assert_eq!(active.books[&path].last_pinned.as_ref().unwrap().outcome, "FAIL");

        let three = active.saved(&path, b"v4".to_vec(), None, t).unwrap();
        let finished = active.finish_both(three.id, check("FAIL"), &[], Some((check("PASS"), vec![])), t).unwrap();
        assert_eq!(finished.new_baseline.as_deref(), Some(&b"v4"[..]), "it passed against the baseline");
    }

    #[test]
    fn a_closed_pinned_workbook_stays_and_only_its_session_copy_goes() {
        let path = PathBuf::from("/w/Budget.xlsx");
        let (store, mut active) = pinned_setup("pinsweep", &path, b"v1");
        active.update(pin_claim("/w/Budget.xlsx"), 1);
        active.update(excel("/w/Budget.xlsx"), 2);
        active.copy_read(&store, &path, Ok(Some(b"v1".to_vec())), None);
        let Copy::Kept(copy) = active.books[&path].copy.clone() else { panic!() };
        active.update(Update::Inactive(path.clone()), 3);
        assert_eq!(active.sweep(&store, |_| false), vec![path.clone()]);
        assert!(active.books.contains_key(&path), "still pinned");
        assert!(store.copy_bytes(&copy).is_none(), "the session copy is deleted");
        active.update(pin_claim("/w/Budget.xlsx"), 4);
        let request = active.saved(&path, b"v2".to_vec(), None, Instant::now()).unwrap();
        assert!(request.primary_is_pin);

        // Unpinned: then it's forgotten like any other.
        active.set_pins(BTreeMap::new());
        active.update(Update::Inactive(path.clone()), 5);
        active.finish(request.id, check("PASS"), &[], Instant::now());
        active.sweep(&store, |_| false);
        assert!(active.books.is_empty());
    }

    #[test]
    fn a_renamed_pinned_workbook_keeps_its_results_and_baseline() {
        let path = PathBuf::from("/w/Budget.xlsx");
        let (_store, mut active) = pinned_setup("pinmove", &path, b"v1");
        active.update(pin_claim("/w/Budget.xlsx"), 1);
        let t = Instant::now();
        let request = active.saved(&path, b"v2".to_vec(), None, t).unwrap();
        let renamed = PathBuf::from("/w/Budget 2027.xlsx");
        active.update(Update::Moved { from: path.clone(), to: renamed.clone() }, 2);
        assert!(!active.books.contains_key(&path));
        assert_eq!(active.request_of(request.id).unwrap().name, "Budget 2027.xlsx");
        let finished = active.finish(request.id, check("PASS"), &[], t).unwrap();
        assert_eq!(finished.path, renamed);
        assert!(active.books[&renamed].pinned);
        assert!(active.pin_baseline(&renamed).is_some());
    }

    #[test]
    fn reset_baseline_clears_the_results() {
        let path = PathBuf::from("/w/Budget.xlsx");
        let (_store, mut active) = pinned_setup("pinreset", &path, b"v1");
        active.update(pin_claim("/w/Budget.xlsx"), 1);
        let t = Instant::now();
        let request = active.saved(&path, b"bad".to_vec(), None, t).unwrap();
        active.finish(request.id, check("FAIL"), &[problem("k", "blocking")], t);
        active.reset(&path);
        let book = &active.books[&path];
        assert!(book.last.is_none() && book.known.is_empty());
    }
}
