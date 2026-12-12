//! Checking the workbooks in use each time they're saved, and saying so.
//!
//! A background thread watches pins and the agent inbox for changes. The
//! sources (`desktop/watcher/src/sources.rs`) say which workbooks are in use;
//! `active.rs` keeps their copies and results. When an active workbook's
//! saves have stopped (`desktop/watcher`), the thread reads it once and asks
//! the window to check it: the checks run in the window, in
//! `web/attestory-core.mjs`. The window sends back the result and the
//! report; this side stores the report, updates the tray and, when the save
//! brought a new problem, shows a notification. A pass stays quiet.
//!
//! Pinned workbooks are always listed. Their folders are watched (without
//! subfolders) when they aren't in a location, and a check against a pinned
//! baseline that passes makes the checked version the new baseline.

use std::collections::BTreeMap;
use std::path::{Path, PathBuf};
use std::sync::mpsc::{channel, RecvTimeoutError, Sender};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Mutex;
use std::time::{Duration, Instant};

use notify::Event;
use serde::{Deserialize, Serialize};
use tauri::image::Image;
use tauri::ipc::Response;
use tauri::menu::MenuItem;
use tauri::{AppHandle, Emitter, Manager, Wry};
use tauri_plugin_notification::NotificationExt;
use tauri_plugin_opener::OpenerExt;

use crate::active::{name_of, Active, Check, Problem};
use crate::store::{Store, KEEP_REPORTS};
use crate::watch::requests::{heartbeat, HEARTBEAT_EVERY};
use crate::watch::sources::{in_locations, Scope, Sources, Update};
use crate::watch::{fingerprint, lost_events, read_complete, Folders, Pipeline, Read};
use crate::{
    data_dir, is_workbook, load_settings, settings_path, update, with_pin, with_pin_moved, without_pin,
    Settings, MAX_WORKBOOK_BYTES,
};

const ICON_IDLE: &[u8] = include_bytes!("../icons/tray/idle.png");
const ICON_BUSY: &[u8] = include_bytes!("../icons/tray/busy.png");
const ICON_PASS: &[u8] = include_bytes!("../icons/tray/pass.png");
const ICON_FAIL: &[u8] = include_bytes!("../icons/tray/fail.png");

const TICK: Duration = Duration::from_millis(500);
/// How often to retry missing pin and inbox folders.
const LOCATION_REFRESH: Duration = Duration::from_secs(5);

pub enum Msg {
    Excel(crate::watch::excel::Snapshot),
    Fs(Event),
    /// The watcher may have missed changes: look again.
    Rescan,
    /// Locations, pins, pause or the quiet period changed.
    Settings,
}

pub struct Checker {
    /// The app's data folder: settings, session copies, reports, the inbox.
    dir: PathBuf,
    store: Store,
    active: Mutex<Active>,
    excel: std::sync::Arc<Mutex<crate::watch::excel::Snapshot>>,
    tx: Mutex<Option<Sender<Msg>>>,
    /// A workbook to check in the window ("Check with Attestory", `--check`),
    /// until the window takes it.
    check_request: Mutex<Option<String>>,
    /// Something shown changed: the tray and the windows are redrawn by the
    /// checker's loop, at most every [`REDRAW_EVERY`].
    refresh_due: AtomicBool,
}

/// The tray's menu items whose text or state changes.
pub struct TrayItems {
    pub report: MenuItem<Wry>,
    pub pause: MenuItem<Wry>,
    #[cfg(target_os = "linux")]
    pub menu: tauri::menu::Menu<Wry>,
    #[cfg(target_os = "linux")]
    pub rows: Mutex<Vec<MenuItem<Wry>>>,
}

fn now_ms() -> u64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_millis() as u64)
        .unwrap_or(0)
}

impl Checker {
    pub fn new(app: &AppHandle) -> Result<Checker, String> {
        let dir = data_dir(app)?;
        Ok(Checker {
            store: Store::open(&dir),
            dir,
            active: Mutex::new(Active::new()),
            excel: Default::default(),
            tx: Mutex::new(None),
            check_request: Mutex::new(None),
            refresh_due: AtomicBool::new(false),
        })
    }

    pub fn send(&self, msg: Msg) {
        if let Some(tx) = self.tx.lock().unwrap().as_ref() {
            let _ = tx.send(msg);
        }
    }
}

// ------------------------------------------------------------------ the watching thread

pub fn start(app: &AppHandle, mut show_after_poll: bool) {
    let (tx, rx) = channel::<Msg>();
    *app.state::<Checker>().tx.lock().unwrap() = Some(tx.clone());
    let app = app.clone();
    std::thread::spawn(move || {
        let events = tx.clone();
        let mut watcher = match notify::recommended_watcher(move |res: notify::Result<Event>| {
            // Errors and "rescan" (Windows' queue overflowed while many files
            // changed, as when OneDrive syncs): saves may have gone unseen.
            if lost_events(&res) {
                let _ = events.send(Msg::Rescan);
            } else if let Ok(event) = res {
                let _ = events.send(Msg::Fs(event));
            }
        }) {
            Ok(w) => Some(w),
            Err(e) => {
                eprintln!("Attestory: can't watch pins and inbox for changes: {e}");
                None
            }
        };
        let dir = app.state::<Checker>().dir.clone();
        let inbox = dir.join("inbox");
        let _ = std::fs::create_dir_all(&inbox);
        let mut last_heartbeat: Option<Instant> = None;
        let mut folders = Folders::new();
        // Monitor just the pinned files in these folders.
        let mut pin_folders = Folders::non_recursive();
        let mut scope = Scope::default();
        let mut observed = crate::watch::excel::SavedFiles::default();
        let mut sources = {
            let mut excel = crate::watch::excel::Excel::default();
            excel.snapshot = app.state::<Checker>().excel.clone();
            crate::excel::start(move |snapshot| tx.send(Msg::Excel(snapshot)).is_ok());
            Sources::new(vec![
                Box::new(excel),
                Box::new(crate::watch::requests::AgentRequests::new(&inbox, MAX_WORKBOOK_BYTES)),
                Box::new(crate::watch::pins::PinnedFiles::new()),
            ])
        };
        let mut pipeline = Pipeline::new();
        let mut settings = Settings::default();
        // Capture Calc's active frame before taking focus on Linux.
        let show_deadline = Instant::now() + Duration::from_secs(2);
        let mut last_refresh = Instant::now();
        let mut last_redraw = Instant::now().checked_sub(REDRAW_EVERY).unwrap_or_else(Instant::now);
        let mut reload = true;
        loop {
            if reload {
                reload = false;
                settings = settings_path(&app).map(|p| load_settings(&p)).unwrap_or_default();
                let pinned: Vec<PathBuf> = settings.pinned.iter().map(PathBuf::from).collect();
                prepare_pins(&app, &pinned);
                scope = Scope { locations: Vec::new(), pinned };
                // The inbox too, for requests from `attestory notify`.
                if let Some(watcher) = &mut watcher {
                    folders.set(watcher, vec![inbox.clone()]);
                    pin_folders.set(watcher, pin_folders_of(&scope));
                }
                let updates = sources.start(&scope, Instant::now());
                apply(&app, &mut pipeline, updates);
                if !settings.watching() {
                    pipeline.debouncer.clear();
                }
                refresh(&app);
            }
            let received = rx.recv_timeout(TICK);
            if show_after_poll && (matches!(received, Ok(Msg::Excel(_))) || Instant::now() >= show_deadline) {
                show_after_poll = false;
                crate::show_main_window(&app);
            }
            match received {
                Ok(Msg::Excel(snapshot)) => {
                    let checker = app.state::<Checker>();
                    // Publish names before touching possibly slow network files.
                    let mut current = checker.excel.lock().unwrap();
                    let changed = *current != snapshot;
                    if changed { current.clone_from(&snapshot); }
                    drop(current);
                    if changed { redraw(&app); }
                    if settings.watching() {
                        // Record final writes before releasing closed sessions.
                        for (path, available) in observed.poll(&snapshot, fingerprint) {
                            if !available {
                                unreadable(&app, &path, "The saved file is missing or inaccessible.");
                                continue;
                            }
                            let mut active = checker.active.lock().unwrap();
                            if let Some(book) = active.books.get_mut(&path) {
                                match book.copy {
                                    crate::active::Copy::Failed(_) if book.seen.is_none() => book.copy = crate::active::Copy::Wanted(0),
                                    crate::active::Copy::Wanted(_) => {}
                                    _ => pipeline.debouncer.record(&path, Instant::now()),
                                }
                            }
                        }
                    }
                }
                Ok(Msg::Fs(event)) => {
                    if let Some(watcher) = &mut watcher {
                        folders.on_event(watcher, &event);
                        pin_folders.on_event(watcher, &event);
                    }
                    let now = Instant::now();
                    // The app's own files (session copies, reports) are never
                    // saves to check, even when its folder is in a location;
                    // only the inbox matters there.
                    let own = event.paths.iter().all(|p| p.starts_with(&dir));
                    if !own && settings.watching() {
                        // In a location, or held by a source (pinned, sent by an agent).
                        let tracked = |p: &Path| !p.starts_with(&dir) && sources.holder(p).is_some();
                        pipeline.on_event(&event, tracked, now);
                    }
                    if !own || event.paths.iter().any(|p| p.starts_with(&inbox)) {
                        let updates = sources.on_event(&event, now);
                        apply(&app, &mut pipeline, updates);
                    }
                }
                Ok(Msg::Rescan) => {
                    eprintln!("Attestory: file events may have been lost; looking again");
                    let updates = sources.start(&scope, Instant::now());
                    apply(&app, &mut pipeline, updates);
                    catch_up(&app, &mut pipeline);
                }
                Ok(Msg::Settings) => reload = true,
                Err(RecvTimeoutError::Timeout) => {}
                Err(RecvTimeoutError::Disconnected) => break,
            }
            let now = Instant::now();
            // Tells `attestory notify` the app is running and reads its inbox.
            if last_heartbeat.map_or(true, |t| now.saturating_duration_since(t) >= HEARTBEAT_EVERY) {
                last_heartbeat = Some(now);
                write_heartbeat(&dir);
            }
            if last_refresh.elapsed() >= LOCATION_REFRESH {
                last_refresh = now;
                let refresh_sources = match &mut watcher {
                    Some(watcher) => {
                        let back = !folders.refresh(watcher).is_empty();
                        !pin_folders.refresh(watcher).is_empty() || back
                    }
                    None => true,
                };
                if refresh_sources {
                    let updates = sources.start(&scope, now);
                    apply(&app, &mut pipeline, updates);
                    catch_up(&app, &mut pipeline);
                }
            }
            let updates = sources.tick(now);
            apply(&app, &mut pipeline, updates);
            make_copies(&app, settings.watching());
            if settings.watching() {
                // A workbook an agent told us about is checked wherever it is.
                let tracked = |p: &Path| !p.starts_with(&dir) && (sources.holder(p).is_some()
                    || app.state::<Checker>().active.lock().unwrap().is_closing(p));
                let ready = pipeline.take_ready(now, settings.quiet(), tracked, MAX_WORKBOOK_BYTES);
                for read in ready {
                    match read {
                        Read::Ready { path, bytes, .. } => {
                            // The last save of a workbook just closed is its own
                            // final check, not a new program's write.
                            let closing = app.state::<Checker>().active.lock().unwrap().is_closing(&path);
                            if !closing {
                                let updates = sources.on_saved(&path, Instant::now());
                                apply(&app, &mut pipeline, updates);
                            }
                            ask(&app, &path, bytes);
                        }
                        Read::Retrying { .. } => {}
                        Read::Skipped { path, reason } => unreadable(&app, &path, &reason),
                    }
                }
            } else {
                pipeline.debouncer.clear();
            }
            timeouts(&app);
            let forgotten = {
                let checker = app.state::<Checker>();
                let mut active = checker.active.lock().unwrap();
                active.sweep(&checker.store, |p| pipeline.debouncer.contains(p))
            };
            if !forgotten.is_empty() {
                refresh(&app);
            }
            if last_redraw.elapsed() >= REDRAW_EVERY && app.state::<Checker>().refresh_due.swap(false, Ordering::Relaxed) {
                last_redraw = Instant::now();
                redraw(&app);
            }
        }
    });
}

/// Workbooks that became active or stopped being active.
fn apply(app: &AppHandle, pipeline: &mut Pipeline, updates: Vec<Update>) {
    if updates.is_empty() {
        return;
    }
    let checker = app.state::<Checker>();
    {
        let mut active = checker.active.lock().unwrap();
        for update in updates {
            match &update {
                Update::Active(claim) => {
                    eprintln!("Attestory: {} — {}", claim.path.display(), claim.label);
                    // An agent said it just wrote this: check it without waiting.
                    if claim.check_now {
                        pipeline.debouncer.force(&claim.path, Instant::now());
                    }
                }
                Update::Inactive(path) => {
                    eprintln!("Attestory: {} — no longer in use", path.display());
                    // Closed with a save still settling: check it now.
                    if pipeline.debouncer.contains(path) {
                        pipeline.debouncer.force(path, Instant::now());
                    }
                }
                Update::Moved { from, to } => {
                    // A pinned workbook renamed: the pin and its baseline follow.
                    let (old, new) = (from.to_string_lossy().into_owned(), to.to_string_lossy().into_owned());
                    if let Err(e) = checker.store.move_pin(from, to) {
                        eprintln!("Attestory: couldn't move the baseline of {old}: {e}");
                    }
                    if let Err(e) = crate::update(app, |s| with_pin_moved(s, &old, &new)) {
                        eprintln!("Attestory: couldn't save the renamed pin {new}: {e}");
                    }
                    pipeline.debouncer.forget(from);
                }
            }
            active.update(update, now_ms());
        }
    }
    refresh(app);
}

/// The folders of pinned workbooks that no location already covers.
pub fn pin_folders_of(scope: &Scope) -> Vec<PathBuf> {
    let mut folders: Vec<PathBuf> = scope
        .pinned
        .iter()
        .filter(|pin| !in_locations(&scope.locations, pin))
        .filter_map(|pin| pin.parent().map(Path::to_path_buf))
        .collect();
    folders.sort();
    folders.dedup();
    folders
}

/// Before watching: each pinned workbook has a baseline (the version when it
/// was pinned, if the app didn't make one then), unpinned ones lose theirs,
/// and the in-memory list knows them.
fn prepare_pins(app: &AppHandle, pinned: &[PathBuf]) {
    let checker = app.state::<Checker>();
    if let Err(e) = checker.store.retain_pins(pinned) {
        eprintln!("Attestory: couldn't tidy the pinned baselines: {e}");
    }
    let mut pins = BTreeMap::new();
    for path in pinned {
        let mut entry = checker.store.pin_entry(path);
        if entry.is_none() {
            if let Ok(Some(bytes)) = read_complete(path, MAX_WORKBOOK_BYTES) {
                entry = checker.store.set_pin_baseline(path, &bytes, now_ms()).ok();
            }
        }
        pins.insert(path.clone(), entry.map(|e| (e.hash, e.set_ms)));
    }
    checker.active.lock().unwrap().set_pins(pins);
}

/// The heartbeat `attestory notify` reads: `app-running.json`, written
/// whole or not at all.
fn write_heartbeat(dir: &Path) {
    let file = dir.join(HEARTBEAT_FILE);
    let partial = dir.join(".app-running.json.partial");
    let text = heartbeat(crate::watch::requests::now_ms(), env!("CARGO_PKG_VERSION"));
    if std::fs::write(&partial, text).and_then(|_| std::fs::rename(&partial, &file)).is_err() {
        eprintln!("Attestory: couldn't write {}", file.display());
    }
}

pub const HEARTBEAT_FILE: &str = "app-running.json";

/// Copy workbooks just opened in Excel as they are, and the versions before
/// agents' edits, to compare saves with.
fn make_copies(app: &AppHandle, watching: bool) {
    let checker = app.state::<Checker>();
    let wanted = checker.active.lock().unwrap().copies_wanted();
    for (path, from) in wanted {
        let opening = matches!(checker.active.lock().unwrap().books[&path].baseline,
            crate::watch::sources::Baseline::CopyNow { .. });
        if opening && !watching { continue; }
        let read = read_complete(&from, MAX_WORKBOOK_BYTES);
        let seen = if from == path { fingerprint(&path) } else { None };
        let mut active = checker.active.lock().unwrap();
        let bytes = active.copy_read(&checker.store, &path, read, seen);
        if !opening { continue; }
        if let Some(bytes) = bytes {
            let request = active.opened(&path, bytes, seen, Instant::now());
            drop(active);
            if let Some(request) = request {
                let _ = app.emit("check-requested", request);
                refresh(app);
            }
        } else if let crate::active::Copy::Failed(reason) = active.books[&path].copy.clone() {
            drop(active);
            let reason = std::fs::File::open(&path).err().map(|e| e.to_string()).unwrap_or(reason);
            unreadable(app, &path, &reason);
        }
    }
}

/// After lost events: workbooks in use whose file changed since they were
/// last read are checked again.
fn catch_up(app: &AppHandle, pipeline: &mut Pipeline) {
    let checker = app.state::<Checker>();
    let active = checker.active.lock().unwrap();
    for (path, book) in &active.books {
        if book.seen.is_some() && fingerprint(path) != book.seen {
            pipeline.debouncer.force(path, Instant::now());
        }
    }
}

/// A completely written save of a workbook in use: ask the window to check it.
fn ask(app: &AppHandle, path: &Path, bytes: Vec<u8>) {
    let checker = app.state::<Checker>();
    let request = checker.active.lock().unwrap().saved(path, bytes, fingerprint(path), Instant::now());
    if let Some(request) = request {
        let _ = app.emit("check-requested", request);
        refresh(app);
    }
}

/// A save that couldn't be read: say so in the list, instead of leaving the
/// old result showing.
fn unreadable(app: &AppHandle, path: &Path, reason: &str) {
    eprintln!("Attestory: skipped {}: {reason}", path.display());
    let checker = app.state::<Checker>();
    if checker.active.lock().unwrap().unreadable(path, reason, now_ms()) {
        refresh(app);
    }
}

/// Checks the window didn't answer in time: tried once more, then shown as
/// couldn't be checked.
fn timeouts(app: &AppHandle) {
    let checker = app.state::<Checker>();
    let late = checker.active.lock().unwrap().timeouts(Instant::now(), now_ms());
    if late.is_empty() {
        return;
    }
    for timed_out in late {
        match timed_out.retry {
            Some(request) => {
                eprintln!("Attestory: the window didn't answer the check of {} in 30 s; trying once more", timed_out.path.display());
                let _ = app.emit("check-requested", request);
            }
            None => eprintln!("Attestory: the window didn't answer the check of {} in 30 s, twice; giving up", timed_out.path.display()),
        }
    }
    refresh(app);
}

// ------------------------------------------------------------------ tray

/// The tray's four states.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Light {
    Idle,
    Busy,
    Pass,
    Fail,
}

/// One workbook in use, for the window and the popover.
#[derive(Clone, Serialize)]
pub struct BookStatus {
    excel: bool,
    unavailable: Option<String>,
    path: String,
    name: String,
    /// "Open in Excel", "Saved by a program", "Edited by claude".
    label: String,
    since_ms: u64,
    checking: bool,
    last: Option<Check>,
    pinned: bool,
    /// The comparison with the pinned baseline, when it differed from the one above.
    last_pinned: Option<Check>,
    /// When the pinned baseline was set (the last pass, or pinning, or a reset).
    pin_since_ms: Option<u64>,
}

fn statuses(active: &Active) -> Vec<BookStatus> {
    let mut list: Vec<BookStatus> = active
        .books
        .iter()
        .map(|(path, book)| BookStatus {
            excel: matches!(book.baseline, crate::watch::sources::Baseline::CopyNow { .. }),
            unavailable: None,
            path: path.to_string_lossy().into_owned(),
            name: name_of(path),
            label: book.label.to_string(),
            since_ms: book.since_ms,
            checking: active.checking(path),
            last: book.last.clone(),
            pinned: book.pinned,
            last_pinned: book.last_pinned.clone(),
            pin_since_ms: active.pin_baseline(path).map(|(_, ms)| ms),
        })
        .collect();
    // The latest activity first.
    list.sort_by_key(|b| (std::cmp::Reverse(b.last.as_ref().map(|c| c.checked_ms).unwrap_or(b.since_ms)), b.name.clone()));
    list
}

// Keep the Excel inventory separate from explicit pins and agent requests.
// A closing session can finish its receipt without remaining in the list.
fn display(checker: &Checker) -> (Vec<BookStatus>, Option<&'static str>) {
    let sessions = statuses(&checker.active.lock().unwrap());
    {
        let snapshot = checker.excel.lock().unwrap();
        let mut rows = Vec::new();
        for book in &snapshot.books {
            let path = book.file.as_ref().map(|p| p.to_string_lossy().into_owned())
                .unwrap_or_else(|_| book.location.clone());
            let mut row = sessions.iter().find(|s| s.path == path).cloned().unwrap_or_else(|| BookStatus {
                name: book.name.clone(), path, label: String::new(), since_ms: now_ms(),
                excel: true, unavailable: None, checking: false, last: None,
                pinned: false, last_pinned: None, pin_since_ms: None,
            });
            row.excel = true;
            row.name.clone_from(&book.name);
            row.unavailable = book.file.as_ref().err().map(|s| s.to_string());
            let app = if cfg!(target_os = "linux") { "Calc" } else { "Excel" };
            row.label = format!("{} in {app}", if book.active { "Active" } else { "Open" });
            if book.read_only { row.label.push_str(" • Read-only"); }
            rows.push(row);
        }
        let message = if snapshot.disconnected {
            if cfg!(target_os = "macos") {
                "Couldn’t connect to Excel. Check System Settings → Privacy & Security → Automation."
            } else if cfg!(target_os = "linux") {
                "Couldn’t connect to LibreOffice Calc"
            } else {
                "Couldn’t connect to Excel"
            }
        } else if rows.is_empty() {
            "No workbooks open"
        } else {
            ""
        };
        rows.extend(sessions.into_iter().filter(|s| {
            !s.excel && !snapshot.books.iter().any(|b| b.file.as_ref().is_ok_and(|p| p == Path::new(&s.path)))
        }));
        (rows, Some(message))
    }
}

/// The worse of a workbook's two results (compared with what it was
/// opened or sent as, and with its pinned baseline).
fn worst(book: &BookStatus) -> Option<&Check> {
    match (&book.last, &book.last_pinned) {
        (Some(a), Some(b)) if b.needs_attention() && !a.needs_attention() => Some(b),
        (a, _) => a.as_ref(),
    }
}

/// The tray icon and its hover text. With `pinned_only`, only pinned
/// workbooks count ("Only alert me about pinned workbooks").
pub fn light(books: &[BookStatus], paused: bool, pinned_only: bool) -> (Light, String) {
    if paused {
        return (Light::Idle, "Attestory — Paused".into());
    }
    let counted: Vec<BookStatus> = books.iter().filter(|b| b.pinned || !pinned_only).cloned().collect();
    let books = &counted[..];
    if let Some(book) = books.iter().find(|b| b.checking) {
        return (Light::Busy, format!("Attestory — Checking {}…", book.name));
    }
    let checked: Vec<(&BookStatus, &Check)> = books.iter().filter_map(|b| worst(b).map(|c| (b, c))).collect();
    if let Some((book, check)) = checked.iter().find(|(_, c)| c.needs_attention()) {
        let more = checked.iter().filter(|(_, c)| c.needs_attention()).count() - 1;
        let more = if more > 0 { format!(" (+{more} more)") } else { String::new() };
        return (Light::Fail, format!("Attestory — {} • {}{more} • {}", outcome_label(check), book.name, check.checked_label));
    }
    if let Some((book, check)) = checked.first() {
        return (Light::Pass, format!("Attestory — {} • {} • {}", outcome_label(check), book.name, check.checked_label));
    }
    let what = match (books.len(), pinned_only) {
        (0, true) => "no pinned workbook".to_string(),
        (0, false) => "no workbook in use".to_string(),
        (1, _) => "1 workbook in use".to_string(),
        (n, _) => format!("{n} workbooks in use"),
    };
    (Light::Idle, format!("Attestory — {what}"))
}

/// "PASS", "PASS (1 to review)", "FAIL (2 issues)"…
pub fn outcome_label(check: &Check) -> String {
    let issues = |n: u32| format!("{n} {}", if n == 1 { "issue" } else { "issues" });
    match check.outcome.as_str() {
        "PASS" if check.issues == 0 => "PASS".to_string(),
        "PASS" => format!("PASS ({} to review)", check.issues),
        "FAIL" => format!("FAIL ({})", issues(check.issues)),
        "INCOMPLETE" => "Not fully checked".to_string(),
        _ => "Couldn't be checked".to_string(),
    }
}

/// The notification for a save that brought new problems, naming the file
/// and the first cell: `None` when nothing is new.
pub fn notification(name: &str, new: &[Problem]) -> Option<(String, String)> {
    let first = new.iter().find(|p| p.severity == "blocking").or_else(|| new.first())?;
    let title = if first.severity == "blocking" {
        format!("{name}: a new problem")
    } else {
        format!("{name}: a change worth a look")
    };
    let more = match new.len() - 1 {
        0 => String::new(),
        1 => " And 1 more in the report.".to_string(),
        n => format!(" And {n} more in the report."),
    };
    Some((title, format!("{} at {}.{more}", first.title, first.location)))
}

/// Something the tray or the windows show changed. They're redrawn by the
/// checker's loop, at most every [`REDRAW_EVERY`]: with hundreds of workbooks
/// in use at once, redrawing for every save and check kept the loop from
/// copying workbooks as Excel opened them, and the window from checking.
pub fn refresh(app: &AppHandle) {
    app.state::<Checker>().refresh_due.store(true, Ordering::Relaxed);
}

/// The longest wait for a redraw is about this, or [`TICK`] when the loop is idle.
const REDRAW_EVERY: Duration = Duration::from_millis(250);

// Linux tray hosts expose a native menu instead of click coordinates for
// the popover. Mirror the ordered workbook rows there, reusing menu items.
#[cfg(target_os = "linux")]
fn calc_menu(app: &AppHandle, items: &TrayItems, books: &[BookStatus], message: Option<&str>) -> tauri::Result<()> {
    let mut rows = items.rows.lock().unwrap();
    let mut labels: Vec<_> = message.filter(|s| !s.is_empty()).map(str::to_owned).into_iter().collect();
    for book in books.iter().filter(|b| b.excel) {
        let state = if book.checking {
            "Checking…".to_string()
        } else if let Some(reason) = &book.unavailable {
            reason.clone()
        } else {
            worst(book).map(outcome_label).unwrap_or_else(|| "Pending".into())
        };
        labels.push(format!("{} • {} • {state}", book.name, book.label));
    }
    while rows.len() > labels.len() {
        items.menu.remove(rows.last().unwrap())?;
        rows.pop();
    }
    for (i, label) in labels.into_iter().enumerate() {
        if let Some(row) = rows.get(i) {
            row.set_text(label)?;
        } else {
            let row = MenuItem::with_id(app, format!("calc-row-{i}"), label, true, None::<&str>)?;
            items.menu.insert(&row, i)?;
            rows.push(row);
        }
    }
    Ok(())
}

/// Set the tray icon, its hover text and menu, and tell the windows to redraw.
fn redraw(app: &AppHandle) {
    let settings = settings_path(app).map(|p| load_settings(&p)).unwrap_or_default();
    let checker = app.state::<Checker>();
    let (books, message) = display(&checker);
    let (state, tooltip) = light(&books, !settings.watching(), settings.pinned_only_alerts);
    let tooltip = match message {
        Some(msg) if !msg.is_empty() && state == Light::Idle && settings.watching() => format!("Attestory — {msg}"),
        _ => tooltip,
    };
    if let Some(tray) = app.tray_by_id("main") {
        let bytes = match state {
            Light::Idle => ICON_IDLE,
            Light::Busy => ICON_BUSY,
            Light::Pass => ICON_PASS,
            Light::Fail => ICON_FAIL,
        };
        if let Ok(icon) = Image::from_bytes(bytes) {
            let _ = tray.set_icon(Some(icon));
        }
        let _ = tray.set_tooltip(Some(&tooltip));
    }
    if let Some(items) = app.try_state::<TrayItems>() {
        #[cfg(target_os = "linux")]
        if let Err(e) = calc_menu(app, &items, &books, message) {
            eprintln!("Attestory: could not update tray menu: {e}");
        }
        let _ = items.report.set_enabled(latest_report(&books).is_some());
        let _ = items.pause.set_text(if settings.watching() { "Pause Checking" } else { "Resume Checking" });
    }
    let _ = app.emit("status-changed", ());
}

fn latest_report(books: &[BookStatus]) -> Option<String> {
    books
        .iter()
        .flat_map(|b| [b.last.as_ref(), b.last_pinned.as_ref()])
        .flatten()
        .filter(|c| c.report.is_some())
        .max_by_key(|c| c.checked_ms)
        .and_then(|c| c.report.clone())
}

fn open_report_file(app: &AppHandle, name: Option<String>) -> Result<(), String> {
    let checker = app.state::<Checker>();
    let path = name.and_then(|n| checker.store.report_path(&n)).ok_or("No report for this workbook yet.")?;
    app.opener().open_path(path.to_string_lossy(), None::<&str>).map_err(|e| e.to_string())
}

pub fn open_latest_report(app: &AppHandle) -> Result<(), String> {
    let books = statuses(&app.state::<Checker>().active.lock().unwrap());
    open_report_file(app, latest_report(&books))
}

pub fn toggle_paused(app: &AppHandle) -> Result<(), String> {
    update(app, |s| Settings { paused_all: !s.paused_all, ..s })?;
    app.state::<Checker>().send(Msg::Settings);
    Ok(())
}

// ------------------------------------------------------------------ commands for the window

/// Checks the window hasn't finished, for when it (re)loads.
#[tauri::command]
pub fn pending_checks(app: AppHandle) -> Vec<crate::active::Request> {
    app.state::<Checker>().active.lock().unwrap().requests()
}

/// The bytes the window checks: the save ("edited"), or the copy it is
/// compared with ("original"; empty if there is none).
#[tauri::command]
pub fn check_bytes(app: AppHandle, id: u64, which: String) -> Result<Response, String> {
    let checker = app.state::<Checker>();
    let bytes = checker.active.lock().unwrap().bytes(&checker.store, id, &which, Instant::now())?;
    Ok(Response::new(bytes))
}

/// The second comparison of a pinned workbook, with its pinned baseline.
#[derive(Deserialize)]
pub struct PinnedAnswer {
    outcome: String,
    headline: String,
    #[serde(default)]
    summary: String,
    #[serde(default)]
    issues: u32,
    /// The report page.
    report: Option<String>,
    #[serde(default)]
    problems: Vec<Problem>,
}

fn known_outcome(outcome: String) -> String {
    match outcome.as_str() {
        "PASS" | "FAIL" | "INCOMPLETE" => outcome,
        _ => "ERROR".to_string(),
    }
}

/// Whether a check of this workbook may notify: not when only pinned
/// workbooks alert and this one isn't pinned.
pub fn may_alert(pinned: bool, pinned_only: bool) -> bool {
    pinned || !pinned_only
}

#[tauri::command]
#[allow(clippy::too_many_arguments)]
pub fn finish_check(
    app: AppHandle,
    id: u64,
    outcome: String,
    headline: String,
    summary: Option<String>,
    problems: Option<Vec<Problem>>,
    issues: u32,
    report: Option<String>,
    checked_label: String,
    pinned: Option<PinnedAnswer>,
) -> Result<(), String> {
    let checker = app.state::<Checker>();
    let ms = now_ms();
    let outcome = known_outcome(outcome);
    let request = checker.active.lock().unwrap().request_of(id);
    let Some(crate::active::Request { path, note, .. }) = request else {
        return Ok(()); // replaced by a newer save, or retried: that one's answer counts
    };
    let report = match report {
        Some(html) => Some(checker.store.write_report(&path, ms, &html)?),
        None => None,
    };
    let pinned = match pinned {
        Some(answer) => {
            let report = match answer.report {
                // A moment later than the first, so the two reports have different names.
                Some(html) => Some(checker.store.write_report(&path, ms + 1, &html)?),
                None => None,
            };
            let check = Check {
                outcome: known_outcome(answer.outcome),
                headline: answer.headline,
                summary: answer.summary,
                issues: answer.issues,
                report,
                checked_ms: ms,
                checked_label: checked_label.clone(),
                note: None,
            };
            Some((check, answer.problems))
        }
        None => None,
    };
    let check = Check { outcome, headline, summary: summary.unwrap_or_default(), issues, report, checked_ms: ms, checked_label, note };
    let problems = problems.unwrap_or_default();
    let (finished, pinned_book) = {
        let mut active = checker.active.lock().unwrap();
        let finished = active.finish_both(id, check, &problems, pinned, Instant::now());
        checker.store.prune_reports(KEEP_REPORTS, &active.reports_in_use());
        let pinned_book = finished.as_ref().is_some_and(|f| active.books.get(&f.path).is_some_and(|b| b.pinned));
        (finished, pinned_book)
    };
    if let Some(finished) = finished {
        // Passed against the pinned baseline: this version is the new one.
        if let Some(bytes) = &finished.new_baseline {
            match checker.store.set_pin_baseline(&finished.path, bytes, ms) {
                Ok(entry) => checker.active.lock().unwrap().set_pin_baseline(&finished.path, entry.hash, entry.set_ms),
                Err(e) => eprintln!("Attestory: couldn't keep the new baseline of {}: {e}", finished.path.display()),
            }
        }
        let settings = settings_path(&app).map(|p| load_settings(&p)).unwrap_or_default();
        if may_alert(pinned_book, settings.pinned_only_alerts) {
            if let Some((title, body)) = notification(&name_of(&finished.path), &finished.new) {
                let _ = app.notification().builder().title(title).body(body).show();
            }
        }
    }
    refresh(&app);
    Ok(())
}

/// Pin a workbook: its current version is the starting baseline.
pub fn pin_path(app: &AppHandle, path: &Path) -> Result<(), String> {
    if !is_workbook(path) || !path.is_file() {
        return Err(format!("Only Excel workbooks (.xlsx or .xlsm) can be pinned: {}", path.display()));
    }
    let bytes = read_complete(path, MAX_WORKBOOK_BYTES)?.ok_or("The workbook is being saved. Try again in a moment.")?;
    let checker = app.state::<Checker>();
    checker.store.set_pin_baseline(path, &bytes, now_ms())?;
    let text = path.to_string_lossy().into_owned();
    update(app, |s| with_pin(s, &text))?;
    checker.send(Msg::Settings);
    Ok(())
}

#[tauri::command]
pub fn pin(app: AppHandle, path: String) -> Result<(), String> {
    pin_path(&app, Path::new(&path))
}

#[tauri::command]
pub fn unpin(app: AppHandle, path: String) -> Result<(), String> {
    update(&app, |s| without_pin(s, &path))?;
    app.state::<Checker>().send(Msg::Settings);
    Ok(())
}

/// "Reset baseline": accept the pinned workbook's current version.
#[tauri::command]
pub fn reset_baseline(app: AppHandle, path: String) -> Result<(), String> {
    let path = PathBuf::from(path);
    let bytes = read_complete(&path, MAX_WORKBOOK_BYTES)?.ok_or("The workbook is being saved. Try again in a moment.")?;
    let checker = app.state::<Checker>();
    let entry = checker.store.set_pin_baseline(&path, &bytes, now_ms())?;
    {
        let mut active = checker.active.lock().unwrap();
        active.set_pin_baseline(&path, entry.hash, entry.set_ms);
        active.reset(&path);
    }
    refresh(&app);
    Ok(())
}

/// "Check with Attestory" (`--check`): show the window, which checks the workbook.
pub fn open_check(app: &AppHandle, path: &Path) -> Result<(), String> {
    if !is_workbook(path) || !path.is_file() {
        return Err(format!("Only Excel workbooks (.xlsx or .xlsm) can be checked: {}", path.display()));
    }
    *app.state::<Checker>().check_request.lock().unwrap() = Some(path.to_string_lossy().into_owned());
    crate::show_main_window(app);
    let _ = app.emit_to("main", "check-requested-by-user", ());
    Ok(())
}

/// The workbook the user asked to check, once.
#[tauri::command]
pub fn take_check_request(app: AppHandle) -> Option<String> {
    app.state::<Checker>().check_request.lock().unwrap().take()
}

#[derive(Serialize)]
pub struct ActiveStatus {
    excel_message: Option<&'static str>,
    paused: bool,
    pinned_only_alerts: bool,
    workbooks: Vec<BookStatus>,
}

#[tauri::command]
pub fn active_status(app: AppHandle) -> ActiveStatus {
    let settings = settings_path(&app).map(|p| load_settings(&p)).unwrap_or_default();
    let (workbooks, excel_message) = display(&app.state::<Checker>());
    ActiveStatus { excel_message, paused: !settings.watching(), pinned_only_alerts: settings.pinned_only_alerts, workbooks }
}

/// A workbook's latest report; `pinned` for its comparison with the pinned baseline.
#[tauri::command]
pub fn open_report(app: AppHandle, path: String, pinned: Option<bool>) -> Result<(), String> {
    let name = {
        let checker = app.state::<Checker>();
        let active = checker.active.lock().unwrap();
        active.books.get(Path::new(&path)).and_then(|b| {
            let check = if pinned.unwrap_or(false) { b.last_pinned.as_ref() } else { b.last.as_ref() };
            check?.report.clone()
        })
    };
    open_report_file(&app, name)
}

/// What the tray popover shows.
#[derive(Serialize)]
pub struct TraySummary {
    excel_message: Option<&'static str>,
    /// idle, busy, pass or fail: the tray icon's state.
    light: &'static str,
    /// "PASS • 0 issues", "Checking…", "Paused"…
    label: String,
    paused: bool,
    /// The other workbooks in use.
    workbooks: Vec<BookStatus>,
}

#[tauri::command]
pub fn tray_summary(app: AppHandle) -> TraySummary {
    let settings = settings_path(&app).map(|p| load_settings(&p)).unwrap_or_default();
    let (all, excel_message) = display(&app.state::<Checker>());
    let (state, _) = light(&all, !settings.watching(), settings.pinned_only_alerts);
    let counted = || all.iter().filter(|b| b.pinned || !settings.pinned_only_alerts);
    let headline = counted().filter_map(worst).find(|c| c.needs_attention()).or_else(|| counted().find_map(worst));
    let label = match (state, headline) {
        (Light::Busy, _) => "Checking…".to_string(),
        (Light::Idle, _) if !settings.watching() => "Paused".to_string(),
        (_, Some(check)) => outcome_label(check).replacen(" (", " • ", 1).replace(')', ""),
        _ => "Ready".to_string(),
    };
    TraySummary {
        excel_message,
        light: match state {
            Light::Idle => "idle",
            Light::Busy => "busy",
            Light::Pass => "pass",
            Light::Fail => "fail",
        },
        label,
        paused: !settings.watching(),
        workbooks: all,
    }
}

/// The popover's buttons.
#[tauri::command]
pub fn tray_action(app: AppHandle, action: String, path: Option<String>) -> Result<(), String> {
    if let Some(popover) = app.get_webview_window("popover") {
        let _ = popover.hide();
    }
    match (action.as_str(), path) {
        ("report", Some(path)) => open_report(app, path, None),
        ("pinned-report", Some(path)) => open_report(app, path, Some(true)),
        ("report", None) => open_latest_report(&app),
        ("open", _) => {
            crate::show_main_window(&app);
            Ok(())
        }
        _ => Err("Unknown action.".into()),
    }
}

/// Show the popover next to the tray icon, or hide it if it's showing.
/// `icon` is the icon's position and size on screen, in physical pixels.
pub fn toggle_popover(app: &AppHandle, icon: (f64, f64, f64, f64)) {
    let Some(popover) = app.get_webview_window("popover") else { return };
    if popover.is_visible().unwrap_or(false) {
        let _ = popover.hide();
        return;
    }
    let (x, y, w, h) = icon;
    let size = popover.outer_size().unwrap_or_default();
    let (pw, ph) = (f64::from(size.width), f64::from(size.height));
    let screen = popover
        .current_monitor()
        .ok()
        .flatten()
        .or_else(|| popover.primary_monitor().ok().flatten());
    let (sx, sy, sw, sh) = screen
        .map(|m| {
            let (p, s) = (m.position(), m.size());
            (f64::from(p.x), f64::from(p.y), f64::from(s.width), f64::from(s.height))
        })
        .unwrap_or((0.0, 0.0, 1920.0, 1080.0));
    let (px, py) = popover_position((x, y, w, h), (pw, ph), (sx, sy, sw, sh));
    let _ = popover.set_position(tauri::PhysicalPosition::new(px.round() as i32, py.round() as i32));
    let _ = app.emit_to("popover", "status-changed", ());
    let _ = popover.show();
    let _ = popover.set_focus();
}

/// Centred on the icon, below it when the icon is in the top half of the
/// screen (macOS menu bar, top panels), above it otherwise (Windows taskbar),
/// and kept on screen.
pub fn popover_position(icon: (f64, f64, f64, f64), popover: (f64, f64), screen: (f64, f64, f64, f64)) -> (f64, f64) {
    const GAP: f64 = 6.0;
    let (x, y, w, h) = icon;
    let (pw, ph) = popover;
    let (sx, sy, sw, sh) = screen;
    let px = (x + w / 2.0 - pw / 2.0).clamp(sx + GAP, (sx + sw - pw - GAP).max(sx + GAP));
    let py = if y + h / 2.0 < sy + sh / 2.0 { y + h + GAP } else { y - ph - GAP };
    (px, py.clamp(sy, (sy + sh - ph).max(sy)))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn book(name: &str, checking: bool, last: Option<(&str, u32, u64)>) -> BookStatus {
        BookStatus {
            excel: false,
            unavailable: None,
            path: format!("/w/{name}"),
            name: name.into(),
            label: "Open in Excel".into(),
            since_ms: 1,
            checking,
            pinned: false,
            last_pinned: None,
            pin_since_ms: None,
            last: last.map(|(outcome, issues, ms)| Check {
                outcome: outcome.into(),
                issues,
                checked_ms: ms,
                checked_label: format!("t{ms}"),
                ..Check::default()
            }),
        }
    }

    #[test]
    fn the_tray_shows_checking_then_problems_then_passes() {
        assert_eq!(light(&[], false, false), (Light::Idle, "Attestory — no workbook in use".into()));
        assert_eq!(light(&[book("A.xlsx", false, None)], false, false).1, "Attestory — 1 workbook in use");
        assert_eq!(light(&[book("A.xlsx", true, None)], true, false).0, Light::Idle, "paused");
        let pass = book("Q4.xlsx", false, Some(("PASS", 0, 5)));
        assert_eq!(light(std::slice::from_ref(&pass), false, false), (Light::Pass, "Attestory — PASS • Q4.xlsx • t5".into()));
        let fail = book("Budget.xlsx", false, Some(("FAIL", 2, 3)));
        let error = book("Other.xlsx", false, Some(("ERROR", 0, 2)));
        assert_eq!(
            light(&[pass.clone(), fail, error], false, false),
            (Light::Fail, "Attestory — FAIL (2 issues) • Budget.xlsx (+1 more) • t3".into())
        );
        assert_eq!(light(&[pass, book("B.xlsx", true, None)], false, false).0, Light::Busy);
    }

    #[test]
    fn only_pinned_workbooks_count_when_the_setting_is_on() {
        let pinned_pass = BookStatus { pinned: true, ..book("Pinned.xlsx", false, Some(("PASS", 0, 5))) };
        let other_fail = book("Other.xlsx", false, Some(("FAIL", 1, 6)));
        let both = [pinned_pass.clone(), other_fail.clone()];
        assert_eq!(light(&both, false, false).0, Light::Fail);
        assert_eq!(light(&both, false, true), (Light::Pass, "Attestory — PASS • Pinned.xlsx • t5".into()));
        assert_eq!(light(std::slice::from_ref(&other_fail), false, true), (Light::Idle, "Attestory — no pinned workbook".into()));
        // A pinned workbook whose comparison with its baseline failed is red,
        // even when the comparison with the version as opened passed.
        let second = Check { outcome: "FAIL".into(), issues: 1, checked_label: "t7".into(), ..Check::default() };
        let pinned_fail = BookStatus { last_pinned: Some(second), ..pinned_pass };
        assert_eq!(light(&[pinned_fail, other_fail], false, true).0, Light::Fail);
        assert!(may_alert(true, true) && may_alert(false, false) && may_alert(true, false));
        assert!(!may_alert(false, true), "an unpinned workbook stays quiet");
    }

    #[test]
    fn pinned_folders_are_watched_only_outside_the_locations() {
        let p = PathBuf::from;
        let scope = Scope {
            locations: vec![p("/u/Documents")],
            pinned: vec![p("/u/Documents/Team/A.xlsx"), p("/data/B.xlsx"), p("/data/C.xlsx"), p("/mnt/share/D.xlsx")],
        };
        assert_eq!(pin_folders_of(&scope), vec![p("/data"), p("/mnt/share")]);
    }

    #[test]
    fn a_notification_names_the_file_and_the_first_cell() {
        let p = |key: &str, title: &str, location: &str, severity: &str| Problem {
            key: key.into(),
            title: title.into(),
            location: location.into(),
            severity: severity.into(),
        };
        assert_eq!(notification("M.xlsx", &[]), None, "nothing new: quiet");
        let review = p("formula_changed|S!C9", "Formula changed", "S!C9", "review");
        assert_eq!(
            notification("M.xlsx", std::slice::from_ref(&review)),
            Some(("M.xlsx: a change worth a look".into(), "Formula changed at S!C9.".into()))
        );
        let blocking = p("formula_replaced|Revenue!B4", "Formula replaced by a typed value", "Revenue!B4", "blocking");
        assert_eq!(
            notification("Q4 Forecast.xlsx", &[review, blocking]),
            Some((
                "Q4 Forecast.xlsx: a new problem".into(),
                "Formula replaced by a typed value at Revenue!B4. And 1 more in the report.".into()
            ))
        );
    }

    #[test]
    fn outcome_labels() {
        let c = |outcome: &str, issues| Check { outcome: outcome.into(), issues, ..Check::default() };
        assert_eq!(outcome_label(&c("PASS", 0)), "PASS");
        assert_eq!(outcome_label(&c("PASS", 2)), "PASS (2 to review)");
        assert_eq!(outcome_label(&c("FAIL", 1)), "FAIL (1 issue)");
        assert_eq!(outcome_label(&c("INCOMPLETE", 0)), "Not fully checked");
        assert_eq!(outcome_label(&c("ERROR", 0)), "Couldn't be checked");
    }

    #[test]
    fn popover_opens_below_a_menu_bar_and_above_a_taskbar() {
        let screen = (0.0, 0.0, 1920.0, 1080.0);
        // macOS menu bar: below the icon.
        assert_eq!(popover_position((1500.0, 0.0, 30.0, 24.0), (340.0, 200.0), screen), (1345.0, 30.0));
        // Windows taskbar: above the icon, kept on screen at the right edge.
        assert_eq!(popover_position((1880.0, 1040.0, 40.0, 40.0), (340.0, 200.0), screen), (1574.0, 834.0));
    }
}
