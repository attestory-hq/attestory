//! Which workbooks the app checks: the ones in use right now.
//!
//! The app never indexes the folders it looks in. A workbook becomes
//! *active* because a [`WorkbookSource`] says so: Excel has it open
//! ([`ExcelLockFiles`]), or a program wrote it a moment ago
//! ([`RecentWrites`]). It stays active until the source that claimed it
//! lets go, and then every source forgets it, unless a claim was waiting its
//! turn ([`WorkbookSource::waits_its_turn`]). [`Sources`] holds the sources
//! in order of precedence and tells the app what became active or inactive.
//!
//! Adding a source (agent requests, pinned files, asking Excel directly)
//! means writing one more `WorkbookSource` and adding it to the list the app
//! builds in `desktop/src-tauri/src/checker.rs`; nothing else changes. See
//! "Adding a source" in desktop/README.md.

use std::borrow::Cow;
use std::collections::{BTreeMap, HashMap, HashSet};
use std::fs;
use std::path::{Component, Path, PathBuf};
use std::time::{Duration, Instant};

use notify::event::{AccessKind, AccessMode, ModifyKind};
use notify::{Event, EventKind};

use crate::{is_inside, is_workbook};

/// How long a workbook a program wrote stays active after its last write.
pub const RECENT_FOR: Duration = Duration::from_secs(5 * 60);
/// How deep the start-up look for Excel's lock files goes, and how many
/// folder entries it reads at most. It lists names only; it opens no file.
pub const LOCK_SEARCH_DEPTH: usize = 8;
pub const LOCK_SEARCH_ENTRIES: usize = 200_000;

/// Where the sources look: the locations (watched with their subfolders),
/// and the pinned workbooks, wherever they are.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Scope {
    pub locations: Vec<PathBuf>,
    pub pinned: Vec<PathBuf>,
}

impl Scope {
    /// Locations only, nothing pinned.
    pub fn of(locations: &[PathBuf]) -> Scope {
        Scope { locations: locations.to_vec(), pinned: Vec::new() }
    }

    /// Whether Excel's lock file belongs to a pinned workbook: in the same
    /// folder, named for it (exactly, or with its first two characters replaced).
    pub fn pinned_lock(&self, lock: &Path) -> bool {
        let Some(name) = lock.file_name().and_then(|n| n.to_str()) else { return false };
        self.pinned.iter().any(|pin| {
            pin.parent() == lock.parent()
                && pin.file_name().and_then(|n| n.to_str()).is_some_and(|pinned| {
                    matches!(match_lock(name, &[pinned.to_string()]), LockMatch::Exact(_) | LockMatch::Shortened(_))
                })
        })
    }
}

/// What a workbook's saves are compared with.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Baseline {
    /// Copy the workbook as it is now, into the app's private folder, and
    /// compare each later save with that copy. `when` finishes the sentence
    /// "Compared with the version …".
    CopyNow { when: &'static str },
    /// Nothing to compare with: each save is checked on its own. `note` says
    /// so in the result.
    Alone { note: Cow<'static, str> },
    /// Compare each save with a copy of another file, made now: the version
    /// before an edit, as an agent sent it. `change_list` is the list the
    /// edit is checked against (JSON), if one was sent. `request` tells two
    /// requests with the same files apart, so each is copied afresh.
    Earlier { before: PathBuf, when: String, change_list: Option<String>, request: u64 },
    /// Compare each save with the pinned baseline: the last version of a
    /// pinned workbook whose check passed, kept by the app in `pinned/`.
    Pinned,
}

/// A source saying a workbook is active.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Claim {
    pub path: PathBuf,
    /// Shown next to the workbook: "Open in Excel", "Saved by a program".
    pub label: Cow<'static, str>,
    pub baseline: Baseline,
    /// Check the workbook now, without waiting for a save: the source knows
    /// it was just written (an agent said so), wherever it is.
    pub check_now: bool,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Signal {
    /// This workbook is active (again, or with a new claim).
    Claim(Claim),
    /// This source no longer holds the workbook.
    Release(PathBuf),
    /// The workbook was renamed or moved: the same workbook, a new path.
    Moved { from: PathBuf, to: PathBuf },
}

/// Something that knows which workbooks are in use. Every method has a
/// default that does nothing, so a source implements only what it needs.
/// Sources only say what is active: the app does the reading, copying and
/// checking, the same way for every source.
pub trait WorkbookSource: Send {
    /// For the log.
    fn name(&self) -> &'static str;

    /// (Re)start with this scope: at start-up, when the user changes the
    /// locations or pins, and after file events were lost. Claim what is
    /// active already, release what no longer is. Never read workbooks here
    /// that nothing touched.
    fn start(&mut self, _scope: &Scope, _now: Instant) -> Vec<Signal> {
        Vec::new()
    }

    /// One file event inside the locations, as it comes.
    fn on_event(&mut self, _event: &Event, _now: Instant) -> Vec<Signal> {
        Vec::new()
    }

    /// A workbook in the locations was saved and its saves have settled:
    /// it is completely written and about to be checked.
    fn on_saved(&mut self, _path: &Path, _now: Instant) -> Vec<Signal> {
        Vec::new()
    }

    /// Called twice a second: for expiry.
    fn tick(&mut self, _now: Instant) -> Vec<Signal> {
        Vec::new()
    }

    /// The source holding this workbook let go of it: forget it too.
    fn forget(&mut self, _path: &Path) {}

    /// Whether a claim refused because a source earlier in the list holds
    /// the workbook waits for it to let go, and then takes over, instead of
    /// being forgotten. Agent requests do: an edit sent while Excel still
    /// has the workbook (just closed, its last save settling) is compared
    /// with its `before` once Excel lets go. A program's writes don't: Excel's
    /// own saves look like them.
    fn waits_its_turn(&self) -> bool {
        false
    }
}

/// What changed in the set of active workbooks.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Update {
    /// Check this workbook's saves from now on, as this claim says. Also
    /// sent when a source earlier in the list takes it over.
    Active(Claim),
    /// Forget this workbook.
    Inactive(PathBuf),
    /// The workbook was renamed or moved: carry what is known about it over.
    Moved { from: PathBuf, to: PathBuf },
}

/// The sources, first one first: when two claim the same workbook, the one
/// earlier in the list holds it. When the holder releases it, every source
/// forgets it, except a claim waiting its turn, which takes over.
pub struct Sources {
    sources: Vec<Box<dyn WorkbookSource>>,
    held: BTreeMap<PathBuf, (usize, Claim)>,
    /// Claims that wait for the holder to let go ([`WorkbookSource::waits_its_turn`]).
    waiting: BTreeMap<PathBuf, (usize, Claim)>,
}

impl Sources {
    pub fn new(sources: Vec<Box<dyn WorkbookSource>>) -> Self {
        Sources { sources, held: BTreeMap::new(), waiting: BTreeMap::new() }
    }

    /// The app's sources, in order: open in Excel, then sent by an agent
    /// (through `inbox`), then pinned, then written by a program. A request
    /// about a workbook a program just wrote upgrades it to a comparison; a
    /// workbook open in Excel stays Excel's, and a request sent meanwhile
    /// takes over when Excel lets go; a pinned workbook another
    /// source lets go of is pinned again at once.
    pub fn standard(inbox: &Path, max_bytes: u64) -> Self {
        Self::new(vec![
            Box::new(ExcelLockFiles::new()),
            Box::new(crate::requests::AgentRequests::new(inbox, max_bytes)),
            Box::new(crate::pins::PinnedFiles::new()),
            Box::new(RecentWrites::new()),
        ])
    }

    pub fn names(&self) -> Vec<&'static str> {
        self.sources.iter().map(|s| s.name()).collect()
    }

    /// The claim the workbook is checked under, if it is active.
    pub fn holder(&self, path: &Path) -> Option<&Claim> {
        self.held.get(path).map(|(_, claim)| claim)
    }

    pub fn active(&self) -> impl Iterator<Item = &Claim> {
        self.held.values().map(|(_, claim)| claim)
    }

    pub fn start(&mut self, scope: &Scope, now: Instant) -> Vec<Update> {
        self.each(|source| source.start(scope, now))
    }

    pub fn on_event(&mut self, event: &Event, now: Instant) -> Vec<Update> {
        self.each(|source| source.on_event(event, now))
    }

    pub fn on_saved(&mut self, path: &Path, now: Instant) -> Vec<Update> {
        self.each(|source| source.on_saved(path, now))
    }

    pub fn tick(&mut self, now: Instant) -> Vec<Update> {
        self.each(|source| source.tick(now))
    }

    fn each(&mut self, mut call: impl FnMut(&mut dyn WorkbookSource) -> Vec<Signal>) -> Vec<Update> {
        let mut updates = Vec::new();
        for i in 0..self.sources.len() {
            let signals = call(self.sources[i].as_mut());
            for signal in signals {
                self.apply(i, signal, &mut updates);
            }
        }
        updates
    }

    fn apply(&mut self, from: usize, signal: Signal, updates: &mut Vec<Update>) {
        match signal {
            Signal::Claim(claim) => {
                let replace = match self.held.get(&claim.path) {
                    None => true,
                    Some((holder, held)) => from < *holder || (from == *holder && *held != claim),
                };
                if replace {
                    if self.waiting.get(&claim.path).is_some_and(|(waiter, _)| *waiter >= from) {
                        self.waiting.remove(&claim.path);
                    }
                    self.held.insert(claim.path.clone(), (from, claim.clone()));
                    updates.push(Update::Active(claim));
                } else if self.sources[from].waits_its_turn()
                    && self.held.get(&claim.path).is_some_and(|(holder, _)| *holder < from)
                    && self.waiting.get(&claim.path).map_or(true, |(waiter, _)| *waiter >= from)
                {
                    self.waiting.insert(claim.path.clone(), (from, claim));
                }
            }
            Signal::Moved { from: old, to } => {
                // The holder keeps it under its new name; the others forget the old one.
                self.waiting.remove(&old);
                if let Some((holder, claim)) = self.held.remove(&old) {
                    self.held.insert(to.clone(), (holder, Claim { path: to.clone(), ..claim }));
                }
                for (i, source) in self.sources.iter_mut().enumerate() {
                    if i != from {
                        source.forget(&old);
                    }
                }
                updates.push(Update::Moved { from: old, to });
            }
            Signal::Release(path) => {
                if self.held.get(&path).is_some_and(|(holder, _)| *holder == from) {
                    self.held.remove(&path);
                    // A claim waiting its turn takes over; every other source forgets it.
                    let next = self.waiting.remove(&path).filter(|(waiter, _)| *waiter != from);
                    let keeps = next.as_ref().map(|(waiter, _)| *waiter);
                    for (i, source) in self.sources.iter_mut().enumerate() {
                        if i != from && Some(i) != keeps {
                            source.forget(&path);
                        }
                    }
                    match next {
                        Some((waiter, claim)) => {
                            self.held.insert(path, (waiter, claim.clone()));
                            updates.push(Update::Active(claim));
                        }
                        None => updates.push(Update::Inactive(path)),
                    }
                } else if self.waiting.get(&path).is_some_and(|(waiter, _)| *waiter == from) {
                    // It stopped waiting (the request expired).
                    self.waiting.remove(&path);
                }
            }
        }
    }
}

/// Whether a path is in one of the locations, outside hidden folders.
pub fn in_locations(locations: &[PathBuf], path: &Path) -> bool {
    locations.iter().any(|location| is_inside(location, path))
}

/// Whether an event can change what is in a folder or a file's bytes:
/// not a read, and not a change of dates, permissions or tags.
fn changes_files(event: &Event) -> bool {
    match event.kind {
        EventKind::Access(AccessKind::Close(AccessMode::Write)) => true,
        EventKind::Access(_) | EventKind::Modify(ModifyKind::Metadata(_)) => false,
        _ => true,
    }
}

// ------------------------------------------------------------------ Excel's lock files

/// How a lock file's name led to a workbook, or didn't.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum LockMatch {
    /// `~$Model.xlsx` and `Model.xlsx`.
    Exact(String),
    /// Excel replaces the first two characters of a long name by `~$`:
    /// `~$arterly.xlsx` and `Quarterly.xlsx`, the only workbook that fits.
    Shortened(String),
    /// Several workbooks fit a shortened name: none is taken.
    Ambiguous(Vec<String>),
    /// Not a lock file, or no workbook fits.
    None,
}

/// The name of a workbook Excel's lock file belongs to, from the names in
/// its folder: the same name without `~$`, or else the one workbook whose
/// first two characters `~$` replaced.
pub fn match_lock(lock_name: &str, names_in_folder: &[String]) -> LockMatch {
    let Some(rest) = lock_name.strip_prefix("~$") else {
        return LockMatch::None;
    };
    if rest.is_empty() {
        return LockMatch::None;
    }
    if is_workbook(Path::new(rest)) && names_in_folder.iter().any(|n| n == rest) {
        return LockMatch::Exact(rest.to_string());
    }
    let mut fits: Vec<String> = names_in_folder
        .iter()
        .filter(|n| is_workbook(Path::new(n.as_str())))
        .filter(|n| n.char_indices().nth(2).is_some_and(|(at, _)| &n[at..] == rest))
        .cloned()
        .collect();
    fits.sort();
    match fits.len() {
        0 => LockMatch::None,
        1 => LockMatch::Shortened(fits.remove(0)),
        _ => LockMatch::Ambiguous(fits),
    }
}

/// Whether a file name is a lock file Excel makes for a workbook (by its extension).
pub fn is_excel_lock(path: &Path) -> bool {
    let name = path.file_name().and_then(|n| n.to_str()).unwrap_or("");
    let lower = name.to_ascii_lowercase();
    name.starts_with("~$") && name.len() > 2 && (lower.ends_with(".xlsx") || lower.ends_with(".xlsm"))
}

fn names_in(dir: &Path) -> Vec<String> {
    fs::read_dir(dir)
        .map(|entries| entries.flatten().filter_map(|e| e.file_name().into_string().ok()).collect())
        .unwrap_or_default()
}

fn exists(path: &Path) -> bool {
    fs::symlink_metadata(path).is_ok()
}

/// Excel's lock files in the locations, by folder names only: no workbook
/// is opened. Hidden folders are skipped, and the search stops at
/// [`LOCK_SEARCH_DEPTH`] levels and [`LOCK_SEARCH_ENTRIES`] entries.
pub fn find_locks(locations: &[PathBuf]) -> Vec<PathBuf> {
    let mut found = Vec::new();
    let mut entries_read = 0usize;
    let mut seen = HashSet::new();
    for location in locations {
        let mut stack = vec![(location.clone(), 0usize)];
        while let Some((dir, depth)) = stack.pop() {
            if !seen.insert(dir.clone()) {
                continue;
            }
            let Ok(entries) = fs::read_dir(&dir) else { continue };
            for entry in entries.flatten() {
                entries_read += 1;
                if entries_read > LOCK_SEARCH_ENTRIES {
                    eprintln!("Attestory: stopped looking for open workbooks after {LOCK_SEARCH_ENTRIES} entries");
                    found.sort();
                    return found;
                }
                let name = entry.file_name();
                let name = name.to_string_lossy();
                let Ok(kind) = entry.file_type() else { continue };
                if kind.is_dir() && !name.starts_with('.') && depth < LOCK_SEARCH_DEPTH {
                    stack.push((entry.path(), depth + 1));
                } else if kind.is_file() && is_excel_lock(&entry.path()) {
                    found.push(entry.path());
                }
            }
        }
    }
    found.sort();
    found
}

/// How a lock file was found: as Excel made it, or already there.
#[derive(Clone, Copy, Debug)]
enum Found {
    Opened,
    AtStart,
    Later,
}

/// Workbooks open in Excel, from the lock files Excel keeps next to them
/// (`~$Model.xlsx` while `Model.xlsx` is open; deleted when it's closed).
/// Excel doesn't make one for a workbook opened read-only.
#[derive(Debug, Default)]
pub struct ExcelLockFiles {
    scope: Scope,
    /// Each lock file and the workbook it belongs to.
    locks: HashMap<PathBuf, PathBuf>,
    /// Lock files whose workbook wasn't found yet (Excel can make the lock
    /// file before it first saves a new workbook).
    unmatched: HashSet<PathBuf>,
    /// Started once already: workbooks found by a later look (after lost
    /// events, or in a location just added) weren't open "when Attestory started".
    started: bool,
}

impl ExcelLockFiles {
    pub const LABEL: &'static str = "Open in Excel";

    pub fn new() -> Self {
        Self::default()
    }

    fn claim(workbook: &Path, found: Found) -> Signal {
        Signal::Claim(Claim {
            path: workbook.to_path_buf(),
            label: Self::LABEL.into(),
            check_now: false,
            baseline: Baseline::CopyNow {
                when: match found {
                    Found::Opened => "as it was when Excel opened it",
                    Found::AtStart => "open in Excel when Attestory started",
                    Found::Later => "open in Excel when Attestory found it",
                },
            },
        })
    }

    /// A lock file is there: find its workbook and claim it.
    fn appeared(&mut self, lock: &Path, found: Found, out: &mut Vec<Signal>) {
        if self.locks.contains_key(lock) || !is_excel_lock(lock) {
            return;
        }
        let Some(dir) = lock.parent() else { return };
        let name = lock.file_name().and_then(|n| n.to_str()).unwrap_or("");
        match match_lock(name, &names_in(dir)) {
            LockMatch::Exact(workbook) | LockMatch::Shortened(workbook) => {
                self.unmatched.remove(lock);
                let workbook = dir.join(workbook);
                // Excel keeps one lock per workbook; another lock for the same
                // workbook (a second Excel instance) adds nothing new.
                let new = !self.locks.values().any(|w| *w == workbook);
                self.locks.insert(lock.to_path_buf(), workbook.clone());
                if new {
                    out.push(Self::claim(&workbook, found));
                }
            }
            LockMatch::Ambiguous(names) => {
                if self.unmatched.insert(lock.to_path_buf()) {
                    eprintln!("Attestory: {} could belong to {}; not checking either", lock.display(), names.join(", "));
                }
            }
            LockMatch::None => {
                if self.unmatched.insert(lock.to_path_buf()) {
                    eprintln!("Attestory: no workbook found for {}", lock.display());
                }
            }
        }
    }

    /// A lock file is gone: its workbook was closed.
    fn disappeared(&mut self, lock: &Path, out: &mut Vec<Signal>) {
        self.unmatched.remove(lock);
        if let Some(workbook) = self.locks.remove(lock) {
            if !self.locks.values().any(|w| *w == workbook) {
                out.push(Signal::Release(workbook));
            }
        }
    }

    /// Workbooks open now, for tests and the log.
    pub fn open(&self) -> Vec<PathBuf> {
        let mut open: Vec<PathBuf> = self.locks.values().cloned().collect();
        open.sort();
        open.dedup();
        open
    }
}

impl WorkbookSource for ExcelLockFiles {
    fn name(&self) -> &'static str {
        "Excel lock files"
    }

    fn start(&mut self, scope: &Scope, _now: Instant) -> Vec<Signal> {
        self.scope = scope.clone();
        let mut out = Vec::new();
        let mut there: HashSet<PathBuf> = find_locks(&scope.locations).into_iter().collect();
        // Pinned workbooks outside the locations: their own folder, names only.
        let folders: HashSet<&Path> = scope.pinned.iter().filter_map(|p| p.parent()).collect();
        for folder in folders {
            for name in names_in(folder) {
                let lock = folder.join(name);
                if is_excel_lock(&lock) && scope.pinned_lock(&lock) && lock.is_file() {
                    there.insert(lock);
                }
            }
        }
        let known: Vec<PathBuf> = self.locks.keys().chain(self.unmatched.iter()).cloned().collect();
        for lock in known {
            if !there.contains(&lock) {
                self.disappeared(&lock, &mut out);
            }
        }
        let found = if self.started { Found::Later } else { Found::AtStart };
        self.started = true;
        let mut there: Vec<PathBuf> = there.into_iter().collect();
        there.sort();
        for lock in there {
            self.appeared(&lock, found, &mut out);
        }
        out
    }

    fn on_event(&mut self, event: &Event, _now: Instant) -> Vec<Signal> {
        let mut out = Vec::new();
        if !changes_files(event) {
            return out;
        }
        for path in &event.paths {
            let pinned = self.scope.pinned_lock(path) || self.scope.pinned.contains(path);
            if !in_locations(&self.scope.locations, path) && !pinned {
                continue;
            }
            if is_excel_lock(path) {
                // Event kinds differ between systems; whether the file is
                // there now is what counts.
                let known = self.locks.contains_key(path) || self.unmatched.contains(path);
                match (known, exists(path)) {
                    (false, true) => self.appeared(path, Found::Opened, &mut out),
                    (true, false) => self.disappeared(path, &mut out),
                    _ => {}
                }
            } else if is_workbook(path) && exists(path) {
                // A workbook arrived: it may be the one a lock file was waiting for.
                let waiting: Vec<PathBuf> =
                    self.unmatched.iter().filter(|lock| lock.parent() == path.parent()).cloned().collect();
                for lock in waiting {
                    self.unmatched.remove(&lock);
                    self.appeared(&lock, Found::Opened, &mut out);
                }
            }
        }
        out
    }
}

// ------------------------------------------------------------------ recent writes

/// Workbooks a program wrote (an AI agent, a script, a sync client) that no
/// open Excel holds. Active from the first settled write until
/// [`RECENT_FOR`] after the last one. Nothing was there before to compare
/// with, so each save is checked on its own.
#[derive(Debug)]
pub struct RecentWrites {
    locations: Vec<PathBuf>,
    keep_for: Duration,
    last_write: HashMap<PathBuf, Instant>,
    claimed: HashSet<PathBuf>,
}

impl Default for RecentWrites {
    fn default() -> Self {
        Self::new()
    }
}

impl RecentWrites {
    pub const LABEL: &'static str = "Saved by a program";
    pub const NOTE: &'static str = "Saved by a program, not open in Excel: checked on its own.";

    pub fn new() -> Self {
        Self::keeping_for(RECENT_FOR)
    }

    pub fn keeping_for(keep_for: Duration) -> Self {
        RecentWrites { locations: Vec::new(), keep_for, last_write: HashMap::new(), claimed: HashSet::new() }
    }

    /// When this workbook stops being active, if it is.
    pub fn expires(&self, path: &Path) -> Option<Instant> {
        self.last_write.get(path).map(|t| *t + self.keep_for)
    }
}

impl WorkbookSource for RecentWrites {
    fn name(&self) -> &'static str {
        "recent writes"
    }

    fn start(&mut self, scope: &Scope, _now: Instant) -> Vec<Signal> {
        self.locations = scope.locations.clone();
        let gone: Vec<PathBuf> =
            self.last_write.keys().filter(|p| !in_locations(&scope.locations, p)).cloned().collect();
        let mut out = Vec::new();
        for path in gone {
            self.last_write.remove(&path);
            if self.claimed.remove(&path) {
                out.push(Signal::Release(path));
            }
        }
        out
    }

    fn on_event(&mut self, event: &Event, now: Instant) -> Vec<Signal> {
        if changes_files(event) {
            for path in &event.paths {
                if is_workbook(path) && in_locations(&self.locations, path) {
                    self.last_write.insert(path.clone(), now);
                }
            }
        }
        Vec::new()
    }

    fn on_saved(&mut self, path: &Path, now: Instant) -> Vec<Signal> {
        self.last_write.entry(path.to_path_buf()).or_insert(now);
        if !self.claimed.insert(path.to_path_buf()) {
            return Vec::new();
        }
        vec![Signal::Claim(Claim {
            path: path.to_path_buf(),
            label: Self::LABEL.into(),
            baseline: Baseline::Alone { note: Self::NOTE.into() },
            check_now: false,
        })]
    }

    fn tick(&mut self, now: Instant) -> Vec<Signal> {
        let expired: Vec<PathBuf> = self
            .last_write
            .iter()
            .filter(|(_, t)| now.saturating_duration_since(**t) >= self.keep_for)
            .map(|(p, _)| p.clone())
            .collect();
        let mut out = Vec::new();
        for path in expired {
            self.last_write.remove(&path);
            if self.claimed.remove(&path) {
                out.push(Signal::Release(path));
            }
        }
        out.sort_by(|a, b| format!("{a:?}").cmp(&format!("{b:?}")));
        out
    }

    fn forget(&mut self, path: &Path) {
        self.last_write.remove(path);
        self.claimed.remove(path);
    }
}

// ------------------------------------------------------------------ locations

/// Where the app looks unless the user says otherwise: the Desktop,
/// Documents and Downloads folders (`known`, as the system names them, so a
/// folder redirected into OneDrive is found where it is) and every OneDrive
/// or SharePoint folder synced to this computer. Only folders that exist,
/// and none inside another one already in the list.
pub fn default_locations(known: &[PathBuf], home: Option<&Path>, env: impl Fn(&str) -> Option<String>) -> Vec<PathBuf> {
    let mut wanted: Vec<PathBuf> = known.to_vec();
    if cfg!(windows) {
        for var in ["OneDrive", "OneDriveCommercial", "OneDriveConsumer"] {
            if let Some(value) = env(var).filter(|v| !v.trim().is_empty()) {
                wanted.push(PathBuf::from(value));
            }
        }
    }
    if let Some(home) = home {
        // Windows: %USERPROFILE%\OneDrive, "OneDrive - Contoso"; macOS: ~/OneDrive*.
        wanted.extend(children_starting_with(home, "OneDrive"));
        if cfg!(target_os = "macos") {
            // Current OneDrive and SharePoint libraries: ~/Library/CloudStorage/OneDrive-*.
            wanted.extend(children_starting_with(&home.join("Library").join("CloudStorage"), "OneDrive-"));
        }
    }
    distinct_locations(wanted.into_iter().filter(|p| p.is_dir()).collect())
}

fn children_starting_with(dir: &Path, prefix: &str) -> Vec<PathBuf> {
    let mut found: Vec<PathBuf> = fs::read_dir(dir)
        .map(|entries| {
            entries
                .flatten()
                .filter(|e| e.file_name().to_string_lossy().starts_with(prefix))
                .filter(|e| e.file_type().is_ok_and(|k| k.is_dir() || k.is_symlink()))
                .map(|e| e.path())
                .collect()
        })
        .unwrap_or_default();
    found.sort();
    found
}

/// Paths as written, without `.` parts or trailing separators.
fn tidy(path: &Path) -> PathBuf {
    path.components().filter(|c| !matches!(c, Component::CurDir)).collect()
}

/// The locations in the order given, without repeats and without any inside
/// another: watching both would report each save twice.
pub fn distinct_locations(paths: Vec<PathBuf>) -> Vec<PathBuf> {
    let paths: Vec<PathBuf> = paths.iter().map(|p| tidy(p)).collect();
    let mut out: Vec<PathBuf> = Vec::new();
    for (i, path) in paths.iter().enumerate() {
        let inside_other = paths
            .iter()
            .enumerate()
            .any(|(j, other)| j != i && other != path && path.starts_with(other));
        if !inside_other && !out.contains(path) {
            out.push(path.clone());
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    use notify::event::{CreateKind, DataChange, MetadataKind, RemoveKind};

    fn temp(name: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!("attestory-sources-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        dir
    }

    fn names(list: &[&str]) -> Vec<String> {
        list.iter().map(|s| s.to_string()).collect()
    }

    fn ev(kind: EventKind, path: &Path) -> Event {
        Event::new(kind).add_path(path.to_path_buf())
    }

    #[test]
    fn a_lock_file_names_its_workbook() {
        let folder = names(&["Model.xlsx", "Other.xlsx", "~$Model.xlsx"]);
        assert_eq!(match_lock("~$Model.xlsx", &folder), LockMatch::Exact("Model.xlsx".into()));
        assert_eq!(match_lock("Model.xlsx", &folder), LockMatch::None);
        assert_eq!(match_lock("~$", &folder), LockMatch::None);
        assert_eq!(match_lock("~$Missing.xlsx", &folder), LockMatch::None);
        // Word's lock files aren't Excel's.
        assert_eq!(match_lock("~$Report.docx", &names(&["Report.docx"])), LockMatch::None);
    }

    #[test]
    fn a_shortened_lock_file_matches_the_one_workbook_that_fits() {
        // Excel replaces the first two characters of a long name.
        let folder = names(&["Quarterly forecast with a very long name.xlsx", "Budget.xlsx"]);
        assert_eq!(
            match_lock("~$arterly forecast with a very long name.xlsx", &folder),
            LockMatch::Shortened("Quarterly forecast with a very long name.xlsx".into())
        );
        // Characters, not bytes: an accented first letter counts as one.
        assert_eq!(match_lock("~$udget.xlsx", &names(&["Ébudget.xlsx"])), LockMatch::Shortened("Ébudget.xlsx".into()));
        assert_eq!(match_lock("~$budget.xlsx", &names(&["ÉÉbudget.xlsx"])), LockMatch::Shortened("ÉÉbudget.xlsx".into()));
        // Exactly two characters, no more and no fewer.
        assert_eq!(match_lock("~$dget.xlsx", &names(&["Ébudget.xlsx"])), LockMatch::None);
        assert_eq!(match_lock("~$budget.xlsx", &names(&["Ébudget.xlsx"])), LockMatch::None);
        // Only workbooks fit.
        assert_eq!(match_lock("~$port.xlsx", &names(&["Report.xlsx.tmp"])), LockMatch::None);
    }

    #[test]
    fn two_workbooks_that_fit_a_shortened_name_are_ambiguous() {
        let folder = names(&["Q1 Sales.xlsx", "Q2 Sales.xlsx", "Q3 Costs.xlsx"]);
        assert_eq!(
            match_lock("~$ Sales.xlsx", &folder),
            LockMatch::Ambiguous(vec!["Q1 Sales.xlsx".into(), "Q2 Sales.xlsx".into()])
        );
        // The exact name wins over shortened ones.
        let folder = names(&["Sales.xlsx", "Q1Sales.xlsx"]);
        assert_eq!(match_lock("~$Sales.xlsx", &folder), LockMatch::Exact("Sales.xlsx".into()));
    }

    #[test]
    fn excel_lock_files_open_and_close_a_session() {
        let dir = temp("locks");
        fs::write(dir.join("Model.xlsx"), b"x").unwrap();
        fs::write(dir.join("Quarterly.xlsx"), b"x").unwrap();
        let mut excel = ExcelLockFiles::new();
        let t0 = Instant::now();
        assert!(excel.start(&Scope::of(std::slice::from_ref(&dir)), t0).is_empty());

        // Opened: the lock file appears.
        let lock = dir.join("~$Model.xlsx");
        fs::write(&lock, b"owner").unwrap();
        let signals = excel.on_event(&ev(EventKind::Create(CreateKind::File), &lock), t0);
        assert_eq!(signals, vec![ExcelLockFiles::claim(&dir.join("Model.xlsx"), Found::Opened)]);
        // Saves touch the lock file again; no new claim.
        assert!(excel.on_event(&ev(EventKind::Modify(ModifyKind::Any), &lock), t0).is_empty());

        // The shortened name of another workbook.
        let short = dir.join("~$arterly.xlsx");
        fs::write(&short, b"owner").unwrap();
        assert_eq!(excel.on_event(&ev(EventKind::Create(CreateKind::File), &short), t0).len(), 1);
        assert_eq!(excel.open(), vec![dir.join("Model.xlsx"), dir.join("Quarterly.xlsx")]);

        // Closed: the lock file goes.
        fs::remove_file(&lock).unwrap();
        assert_eq!(
            excel.on_event(&ev(EventKind::Remove(RemoveKind::File), &lock), t0),
            vec![Signal::Release(dir.join("Model.xlsx"))]
        );
        // Reads and attribute changes say nothing either way.
        assert!(excel.on_event(&ev(EventKind::Modify(ModifyKind::Metadata(MetadataKind::Any)), &short), t0).is_empty());
        assert_eq!(excel.open(), vec![dir.join("Quarterly.xlsx")]);
    }

    #[test]
    fn a_lock_file_waits_for_its_new_workbook() {
        let dir = temp("new");
        let mut excel = ExcelLockFiles::new();
        let t0 = Instant::now();
        excel.start(&Scope::of(std::slice::from_ref(&dir)), t0);
        let lock = dir.join("~$Book1.xlsx");
        fs::write(&lock, b"owner").unwrap();
        assert!(excel.on_event(&ev(EventKind::Create(CreateKind::File), &lock), t0).is_empty());
        let workbook = dir.join("Book1.xlsx");
        fs::write(&workbook, b"x").unwrap();
        assert_eq!(excel.on_event(&ev(EventKind::Create(CreateKind::File), &workbook), t0).len(), 1);
    }

    #[test]
    fn lock_files_already_there_at_start_up_are_found() {
        let dir = temp("start");
        fs::create_dir_all(dir.join("sub")).unwrap();
        fs::create_dir_all(dir.join(".hidden")).unwrap();
        for name in ["sub/Model.xlsx", "sub/~$Model.xlsx", ".hidden/X.xlsx", ".hidden/~$X.xlsx", "~$Report.docx"] {
            fs::write(dir.join(name), b"x").unwrap();
        }
        assert_eq!(find_locks(std::slice::from_ref(&dir)), vec![dir.join("sub").join("~$Model.xlsx")]);
        let mut excel = ExcelLockFiles::new();
        let signals = excel.start(&Scope::of(std::slice::from_ref(&dir)), Instant::now());
        assert_eq!(signals, vec![ExcelLockFiles::claim(&dir.join("sub").join("Model.xlsx"), Found::AtStart)]);
        // Started again (events were lost) after the workbook closed, and
        // another opened meanwhile.
        fs::remove_file(dir.join("sub").join("~$Model.xlsx")).unwrap();
        fs::write(dir.join("Other.xlsx"), b"x").unwrap();
        fs::write(dir.join("~$Other.xlsx"), b"owner").unwrap();
        assert_eq!(
            excel.start(&Scope::of(std::slice::from_ref(&dir)), Instant::now()),
            vec![Signal::Release(dir.join("sub").join("Model.xlsx")), ExcelLockFiles::claim(&dir.join("Other.xlsx"), Found::Later)]
        );
    }

    #[test]
    fn recent_writes_expire_five_minutes_after_the_last_write() {
        let dir = PathBuf::from("/w");
        let book = dir.join("Agent.xlsx");
        let mut recent = RecentWrites::new();
        let t0 = Instant::now();
        recent.start(&Scope::of(std::slice::from_ref(&dir)), t0);
        let write = ev(EventKind::Modify(ModifyKind::Data(DataChange::Any)), &book);
        assert!(recent.on_event(&write, t0).is_empty());
        let claims = recent.on_saved(&book, t0 + Duration::from_secs(30));
        assert_eq!(
            claims,
            vec![Signal::Claim(Claim {
                path: book.clone(),
                label: RecentWrites::LABEL.into(),
                baseline: Baseline::Alone { note: RecentWrites::NOTE.into() },
                check_now: false
            })]
        );
        // Written again at 4 minutes: the 5 minutes start over.
        let t4 = t0 + Duration::from_secs(240);
        recent.on_event(&write, t4);
        assert!(recent.on_saved(&book, t4).is_empty());
        assert!(recent.tick(t0 + RECENT_FOR).is_empty());
        assert!(recent.tick(t4 + RECENT_FOR - Duration::from_secs(1)).is_empty());
        assert_eq!(recent.tick(t4 + RECENT_FOR), vec![Signal::Release(book.clone())]);
        assert!(recent.tick(t4 + RECENT_FOR * 2).is_empty());
        // Attribute changes and reads aren't writes.
        let touch = ev(EventKind::Modify(ModifyKind::Metadata(MetadataKind::WriteTime)), &book);
        recent.on_event(&touch, t4);
        assert!(recent.expires(&book).is_none());
        // Outside the locations, or not a workbook: nothing.
        recent.on_event(&ev(EventKind::Create(CreateKind::File), Path::new("/elsewhere/X.xlsx")), t4);
        recent.on_event(&ev(EventKind::Create(CreateKind::File), Path::new("/w/notes.txt")), t4);
        assert!(recent.last_write.is_empty());
    }

    type Shared<T> = std::sync::Arc<std::sync::Mutex<T>>;

    /// A source for tests: claims and releases what it's told to.
    struct Told {
        name: &'static str,
        script: Shared<Vec<Signal>>,
        forgotten: Shared<Vec<PathBuf>>,
    }

    impl WorkbookSource for Told {
        fn name(&self) -> &'static str {
            self.name
        }
        fn tick(&mut self, _now: Instant) -> Vec<Signal> {
            std::mem::take(&mut *self.script.lock().unwrap())
        }
        fn forget(&mut self, path: &Path) {
            self.forgotten.lock().unwrap().push(path.to_path_buf());
        }
    }

    fn claim(path: &str, label: &'static str) -> Claim {
        Claim { path: PathBuf::from(path), label: label.into(), baseline: Baseline::Alone { note: "n".into() }, check_now: false }
    }

    #[test]
    fn the_first_source_in_the_list_holds_a_workbook_and_its_release_is_final() {
        let forgotten: Shared<Vec<PathBuf>> = Default::default();
        let (first, second): (Shared<Vec<Signal>>, Shared<Vec<Signal>>) = Default::default();
        let mut sources = Sources::new(vec![
            Box::new(Told { name: "first", script: first.clone(), forgotten: forgotten.clone() }),
            Box::new(Told { name: "second", script: second.clone(), forgotten: forgotten.clone() }),
        ]);
        assert_eq!(sources.names(), vec!["first", "second"]);
        let t = Instant::now();
        let set = |script: &Shared<Vec<Signal>>, signals: Vec<Signal>| *script.lock().unwrap() = signals;

        // The second source claims a workbook: it's active.
        set(&second, vec![Signal::Claim(claim("/w/A.xlsx", "Second"))]);
        assert_eq!(sources.tick(t), vec![Update::Active(claim("/w/A.xlsx", "Second"))]);
        // Claiming it again the same way changes nothing.
        set(&second, vec![Signal::Claim(claim("/w/A.xlsx", "Second"))]);
        assert!(sources.tick(t).is_empty());
        // The first takes it over.
        set(&first, vec![Signal::Claim(claim("/w/A.xlsx", "First"))]);
        assert_eq!(sources.tick(t), vec![Update::Active(claim("/w/A.xlsx", "First"))]);
        assert_eq!(sources.holder(Path::new("/w/A.xlsx")).unwrap().label, "First");
        // The second can neither take it back nor release it.
        set(&second, vec![Signal::Claim(claim("/w/A.xlsx", "Second")), Signal::Release("/w/A.xlsx".into())]);
        assert!(sources.tick(t).is_empty());
        // The holder's release ends it for everyone.
        set(&first, vec![Signal::Release("/w/A.xlsx".into())]);
        assert_eq!(sources.tick(t), vec![Update::Inactive("/w/A.xlsx".into())]);
        assert_eq!(*forgotten.lock().unwrap(), vec![PathBuf::from("/w/A.xlsx")]);
        assert_eq!(sources.active().count(), 0);
    }

    #[test]
    fn a_workbook_written_by_a_program_then_opened_in_excel_is_excels_until_closed() {
        let dir = temp("handover");
        let book = dir.join("Agent.xlsx");
        fs::write(&book, b"x").unwrap();
        let mut sources = Sources::new(vec![Box::new(ExcelLockFiles::new()), Box::new(RecentWrites::new())]);
        let t0 = Instant::now();
        assert!(sources.start(&Scope::of(std::slice::from_ref(&dir)), t0).is_empty());
        sources.on_event(&ev(EventKind::Create(CreateKind::File), &book), t0);
        let updates = sources.on_saved(&book, t0);
        assert!(matches!(&updates[..], [Update::Active(c)] if c.label == RecentWrites::LABEL));

        let lock = dir.join("~$Agent.xlsx");
        fs::write(&lock, b"owner").unwrap();
        let updates = sources.on_event(&ev(EventKind::Create(CreateKind::File), &lock), t0);
        assert!(matches!(&updates[..], [Update::Active(c)] if c.label == ExcelLockFiles::LABEL));
        // Saves in Excel don't hand it back, and five minutes pass quietly.
        assert!(sources.on_saved(&book, t0 + Duration::from_secs(10)).is_empty());
        assert!(sources.tick(t0 + RECENT_FOR * 2).is_empty());
        assert_eq!(sources.holder(&book).unwrap().label, ExcelLockFiles::LABEL);

        fs::remove_file(&lock).unwrap();
        let updates = sources.on_event(&ev(EventKind::Remove(RemoveKind::File), &lock), t0);
        assert_eq!(updates, vec![Update::Inactive(book.clone())]);
        assert!(sources.tick(t0 + RECENT_FOR * 3).is_empty());
    }

    #[test]
    fn default_locations_are_the_known_folders_and_onedrive_without_overlap() {
        let home = temp("home");
        for dir in ["Desktop", "Documents", "Downloads", "OneDrive - Contoso", "OneDrive - Contoso/Documents", "Other"] {
            fs::create_dir_all(home.join(dir)).unwrap();
        }
        fs::write(home.join("OneDrive notes.txt"), b"x").unwrap();
        let known = vec![home.join("Desktop"), home.join("OneDrive - Contoso").join("Documents"), home.join("Downloads"), home.join("Missing")];
        let found = default_locations(&known, Some(&home), |_| None);
        assert_eq!(found, vec![home.join("Desktop"), home.join("Downloads"), home.join("OneDrive - Contoso")]);
    }

    #[test]
    fn distinct_locations_drop_repeats_and_nested_folders() {
        let p = |s: &str| PathBuf::from(s);
        assert_eq!(
            distinct_locations(vec![p("/u/Documents/Work"), p("/u/Documents"), p("/u/Documents/"), p("/u/Docs"), p("/u/./Docs")]),
            vec![p("/u/Documents"), p("/u/Docs")]
        );
    }
}
