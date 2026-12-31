//! Checking the workbooks in use each time they're saved, and saying so.
//!
//! Only paths reported by the spreadsheet application enter the pipeline.
//! The main window requests one read at a time. Small workbooks use the
//! shared checker. Larger ones use the bounded streaming reader.
use std::collections::BTreeMap;
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::sync::mpsc::{channel, RecvTimeoutError, Sender};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Mutex;
use std::time::{Duration, Instant};

use serde::Serialize;
use crate::tray_art::{Symbol, TrayArt};
use tauri::ipc::Response;
use tauri::menu::MenuItem;
use tauri::{AppHandle, Emitter, Manager, Wry};
use tauri_plugin_notification::NotificationExt;
use crate::stream::{self, Input, Snapshot};

use crate::active::{name_of, Active, Check, Problem};
use crate::store::Store;
use crate::watch::sources::{Scope, Sources, Update};
use crate::watch::{fingerprint, Pipeline};
use crate::{
    data_dir, load_settings, settings_path, update,
    Settings, MAX_WORKBOOK_BYTES,
};

const OPEN_TICK: Duration = Duration::from_millis(150);
const TICK: Duration = Duration::from_millis(500);

pub enum Msg {
    CheckNow(PathBuf),
    Excel(crate::watch::excel::Snapshot, Sender<()>),
    /// Pause or the quiet period changed.
    Settings,
}

// Both sources share a single interruption budget. Keep only paths during
// the quiet period and check the current verdict before sending a digest.
#[derive(Default)]
struct AlertWindow {
    until: Option<Instant>,
    pending: std::collections::BTreeSet<PathBuf>,
}

impl AlertWindow {
    fn immediate(&mut self, now: Instant, paths: impl IntoIterator<Item = PathBuf>) -> bool {
        if self.until.is_some_and(|end| end > now) || !self.pending.is_empty() {
            self.pending.extend(paths);
            return false;
        }
        self.until = Some(now + Duration::from_secs(600));
        true
    }

    fn digest(&mut self, now: Instant, enabled: bool, relevant: impl Fn(&Path) -> bool) -> usize {
        if !enabled {
            self.pending.clear();
            return 0;
        }
        if self.pending.is_empty() || self.until.is_some_and(|end| end > now) {
            return 0;
        }
        let count = std::mem::take(&mut self.pending).iter().filter(|p| relevant(p)).count();
        if count > 0 {
            self.until = Some(now + Duration::from_secs(600));
        }
        count
    }
}

pub(crate) fn immediate_alert(app: &AppHandle, paths: impl IntoIterator<Item = PathBuf>) -> bool {
    app.state::<Checker>().alert_window.lock().unwrap().immediate(Instant::now(), paths)
}

fn digest_alerts(app: &AppHandle, settings: &Settings) {
    let checker = app.state::<Checker>();
    let now = Instant::now();
    let enabled = settings.watching() && !settings.alerts_muted;
    {
        let mut window = checker.alert_window.lock().unwrap();
        if !enabled { window.pending.clear(); }
        if window.pending.is_empty() || window.until.is_some_and(|end| end > now) { return; }
    }
    let folder = crate::folder::tray_coverage(app);
    let active = checker.active.lock().unwrap();
    let count = checker.alert_window.lock().unwrap().digest(now, enabled, |path| {
        active.books.get(path).is_some_and(|b| b.last.as_ref().is_some_and(|c| c.outcome == "FAIL"))
            || crate::folder::flags(folder.as_ref(), &path.to_string_lossy())
    });
    drop(active);
    if count > 0 {
        let noun = if count == 1 { "spreadsheet" } else { "spreadsheets" };
        let _ = app.notification().builder().title("Attestory")
            .body(format!("{count} more {noun} to check.")).show();
    }
}

#[test]
fn mixed_alerts_batch_and_drop_resolved_or_muted_files() {
    let mut w = AlertWindow::default();
    let now = Instant::now();
    assert!(w.immediate(now, [PathBuf::from("initial")]));
    for i in 0..100 {
        assert!(!w.immediate(now + Duration::from_secs(i), [PathBuf::from(i.to_string())]));
    }
    assert!(!w.immediate(now, [PathBuf::from("1")]));
    assert_eq!(w.digest(now + Duration::from_secs(599), true, |_| true), 0);
    let later = now + Duration::from_secs(600);
    assert_eq!(w.digest(later, true, |p| p != Path::new("1")), 99);
    assert!(!w.immediate(later, [PathBuf::from("muted")]));
    assert_eq!(w.digest(later, false, |_| true), 0);
    assert_eq!(w.digest(later + Duration::from_secs(600), true, |_| true), 0);
}

pub struct Checker {
    alert_window: Mutex<AlertWindow>,
    store: Store,
    // Short-lived notices only. No workbook contents or full reports.
    alerts: Mutex<BTreeMap<i32, (PathBuf, String)>>,
    notices: Mutex<BTreeMap<PathBuf, (Instant, ClosedNotice)>>,
    snapshots: Mutex<BTreeMap<PathBuf, Arc<Snapshot>>>,
    pub(crate) active: Mutex<Active>,
    pub(crate) excel: std::sync::Arc<Mutex<crate::watch::excel::Snapshot>>,
    tx: Mutex<Option<Sender<Msg>>>,
    /// How long Excel hasn't answered.
    silence: Mutex<Silence>,
    /// Something shown changed: the tray and the windows are redrawn by the
    /// checker's loop, at most every [`REDRAW_EVERY`].
    refresh_due: AtomicBool,
    discovering: AtomicBool,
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
            alert_window: Default::default(),
            alerts: Default::default(),
            notices: Default::default(),
            store: Store::open(&dir),
            snapshots: Default::default(),
            active: Mutex::new(Active::new()),
            excel: Default::default(),
            tx: Mutex::new(None),
            silence: Default::default(),
            refresh_due: AtomicBool::new(false),
            discovering: AtomicBool::new(true),
        })
    }

    pub fn send(&self, msg: Msg) {
        if let Some(tx) = self.tx.lock().unwrap().as_ref() {
            let _ = tx.send(msg);
        }
    }
}

// ------------------------------------------------------------------ the watching thread

// Ask Excel for the first inventory while the windows and tray are being
// built. Discovery waits for acknowledgement before polling again. Checks
// and UI events still start only after the desktop has finished setup.
type Discovery = (Sender<Msg>, std::sync::mpsc::Receiver<Msg>);
pub fn discover(send: Sender<Msg>) {
    crate::excel::start(move |snapshot| {
        let (ack, done) = channel();
        send.send(Msg::Excel(snapshot, ack)).is_ok() && done.recv().is_ok()
    });
}

pub fn start(app: &AppHandle, mut show_after_poll: bool, (tx, rx): Discovery) {
    let handle = app.clone();
    let _ = app.notification().on_action(move |action| {
        if action.action_id() != "tap" { return; }
        let checker = handle.state::<Checker>();
        let target = action.notification().and_then(|n| checker.alerts.lock().unwrap().get(&n.id()).cloned());
        crate::show_main_window(&handle);
        let _ = handle.emit_to("main", "show-finding", target);
    });
    *app.state::<Checker>().tx.lock().unwrap() = Some(tx);
    let app = app.clone();
    std::thread::spawn(move || {
        let scope = Scope::default();
        let mut connected = false;
        let mut last_inventory = Instant::now();
        let mut last_poll = Instant::now();
        let mut observed = crate::watch::excel::SavedFiles::default();
        let mut sources = {
            let mut excel = crate::watch::excel::Excel::default();
            excel.snapshot = app.state::<Checker>().excel.clone();
            Sources::new(vec![Box::new(excel)])
        };
        // Scope the macOS activity to outstanding checks. Idle monitoring
        // should not prevent App Nap or keep the machine awake.
        #[cfg(target_os = "macos")]
        let mut activity = None;
        let mut pipeline = Pipeline::new();
        let mut settings = Settings::default();
        // Capture Calc's active frame before taking focus on Linux.
        let show_deadline = Instant::now() + Duration::from_secs(2);
        let mut tray_art = TrayArt::new();
        let mut last_redraw = Instant::now().checked_sub(REDRAW_EVERY).unwrap_or_else(Instant::now);
        let mut said_silence = false;
        let mut reload = true;
        loop {
            if reload {
                reload = false;
                settings = settings_path(&app).map(|p| load_settings(&p)).unwrap_or_default();
                let updates = sources.start(&scope, Instant::now());
                apply(&app, &mut pipeline, updates);
                // Resume only after the next inventory. Mark pending saves
                // unseen so they get checked again if still open.
                if !settings.watching() {
                    connected = false;
                    for path in app.state::<Checker>().active.lock().unwrap().books.keys() {
                        if pipeline.debouncer.contains(path) { observed.record_manual(path.clone(), None); }
                    }
                    pipeline.debouncer.clear();
                }
                refresh(&app);
            }
            // Keep the idle cadence when there are no open workbooks.
            // Inventory discovery runs separately from these file metadata checks.
            let watching = connected && settings.watching()
                && !app.state::<Checker>().active.lock().unwrap().books.is_empty();
            let interval = if watching { OPEN_TICK } else { TICK };
            let received = rx.recv_timeout(interval);
            if show_after_poll && (matches!(received, Ok(Msg::Excel(..))) || Instant::now() >= show_deadline) {
                show_after_poll = false;
                crate::show_main_window(&app);
            }
            let mut inventory_ack = None;
            match received {
                Ok(Msg::Excel(snapshot, ack)) => {
                    last_inventory = Instant::now();
                    let checker = app.state::<Checker>();
                    // Publish names before touching possibly slow network files.
                    let mut current = checker.excel.lock().unwrap();
                    let changed = *current != snapshot;
                    if changed { current.clone_from(&snapshot); }
                    drop(current);
                    checker.silence.lock().unwrap().update(!snapshot.disconnected, Instant::now());
                    let first = !snapshot.disconnected && checker.discovering.swap(false, Ordering::Relaxed);
                    if first || changed { refresh(&app); }
                    connected = !snapshot.disconnected && settings.watching();
                    if !settings.watching() && !snapshot.disconnected {
                        observed.take_closed(&snapshot);
                    }
                    if connected && settings.watching() {
                        for (path, previous) in observed.take_closed(&snapshot) {
                            let stamp = fingerprint(&path);
                            let changed = stamp != previous || pipeline.debouncer.contains(&path);
                            let mut active = checker.active.lock().unwrap();
                            if let Some(request) = active.close_save(&path, changed, stamp, Instant::now(), now_ms()) {
                                let _ = app.emit_to("main", "check-requested", request);
                            }
                        }
                    }
                    inventory_ack = Some(ack);
                }
                Ok(Msg::CheckNow(path)) => {
                    let checker = app.state::<Checker>();
                    if connected && settings.watching() && sources.holder(&path).is_some() {
                        let stamp = fingerprint(&path);
                        let mut active = checker.active.lock().unwrap();
                        if !active.checking(&path) {
                            if let Some(request) = active.recheck(&path, stamp, Instant::now()) {
                                observed.record_manual(path.clone(), stamp);
                                pipeline.debouncer.forget(&path);
                                let _ = app.emit_to("main", "check-requested", request);
                            }
                        }
                    }
                    refresh(&app);
                }
                Ok(Msg::Settings) => reload = true,
                Err(RecvTimeoutError::Timeout) => {}
                Err(RecvTimeoutError::Disconnected) => break,
            }
            // A hung automation call must not leave an old green check up.
            if connected && last_inventory.elapsed() > Duration::from_secs(10) {
                connected = false;
                app.state::<Checker>().excel.lock().unwrap().disconnected = true;
                // Silent since it was last asked.
                app.state::<Checker>().silence.lock().unwrap().update(false, last_inventory);
                refresh(&app);
            }
            // Thirty seconds without an answer: say it, once.
            let checker = app.state::<Checker>();
            let long = checker.excel.lock().unwrap().disconnected && checker.silence.lock().unwrap().long(Instant::now());
            if long != said_silence {
                said_silence = long;
                refresh(&app);
            }
            // Discovery (COM / Apple Events) can take seconds. Between inventories,
            // poll only the already open files. Never hold the Excel mutex over I/O.
            if connected && settings.watching() && (inventory_ack.is_some() || last_poll.elapsed() >= interval) {
                let checker = app.state::<Checker>();
                let snapshot = checker.excel.lock().unwrap().clone();
                for (path, available) in observed.poll(&snapshot, fingerprint) {
                    #[cfg(debug_assertions)]
                    eprintln!("Attestory: save observed at {}", now_ms());
                    if !available {
                        pipeline.debouncer.forget(&path);
                        checker.active.lock().unwrap().cancel_checks(&path);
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
                last_poll = Instant::now();
            }
            if let Some(ack) = inventory_ack { let _ = ack.send(()); }
            let now = Instant::now();
            let updates = if connected || !settings.watching() { sources.tick(now) } else { Vec::new() };
            apply(&app, &mut pipeline, updates);
            if connected && settings.watching() {
                let checker = app.state::<Checker>();
                let mut active = checker.active.lock().unwrap();
                // Queue paths only. A single consumer reads bytes just before use.
                for (path, _) in active.copies_wanted() {
                    active.books.get_mut(&path).unwrap().copy = crate::active::Copy::None;
                    if let Some(request) = active.opened(&path, Vec::new(), None, now) {
                        let _ = app.emit_to("main", "check-requested", request);
                        refresh(&app);
                    }
                }
                for (path, _) in pipeline.debouncer.take_due(now, settings.quiet()) {
                    if sources.holder(&path).is_some() {
                        if let Some(request) = active.saved(&path, Vec::new(), None, now) {
                            let _ = app.emit_to("main", "check-requested", request);
                            refresh(&app);
                        }
                    }
                }
            }
            timeouts(&app);
            #[cfg(target_os = "macos")]
            {
                use objc2_foundation::{NSActivityOptions, NSProcessInfo, NSString};
                let pending = app.state::<Checker>().active.lock().unwrap().has_pending_checks();
                if pending && activity.is_none() {
                    activity = Some(NSProcessInfo::processInfo().beginActivityWithOptions_reason(
                        NSActivityOptions::UserInitiatedAllowingIdleSystemSleep,
                        &NSString::from_str("Checking a saved spreadsheet"),
                    ));
                } else if !pending {
                    if let Some(token) = activity.take() {
                        // SAFETY: this is the token returned above, consumed exactly once.
                        unsafe { NSProcessInfo::processInfo().endActivity(&token) };
                    }
                }
            }
            let forgotten = {
                let checker = app.state::<Checker>();
                let mut active = checker.active.lock().unwrap();
                for (path, book) in &mut active.books {
                    let settling = pipeline.debouncer.contains(path);
                    if book.settling != settling {
                        book.settling = settling;
                        refresh(&app);
                    }
                }
                let mut notices = checker.notices.lock().unwrap();
                let count = notices.len();
                notices.retain(|_, (since, _)| since.elapsed() < Duration::from_secs(300));
                if notices.len() != count { refresh(&app); }
                for (path, book) in &active.books {
                    if !book.closing || !book.final_check || active.checking(path) { continue; }
                    // Gone when Excel closed it: moved, deleted, or its folder is away.
                    let gone = book.seen.is_none();
                    let watched = gone && crate::folder::watches(&app, path);
                    if let Some(result) = closed_result(book.last.as_ref(), gone, watched) {
                        let notice = ClosedNotice::new(path, book.last.as_ref(), result, gone);
                        notices.insert(path.clone(), (now, notice));
                    }
                }
                active.sweep(&checker.store, |p| pipeline.debouncer.contains(p))
            };
            for path in &forgotten {
                crate::folder::closed_in_excel(&app, path);
                app.state::<Checker>().alerts.lock().unwrap().retain(|_, (p, _)| p != path);
                app.state::<Checker>().snapshots.lock().unwrap().remove(path);
                let _ = app.emit_to("main", "forget-workbook", path);
            }
            if !forgotten.is_empty() {
                refresh(&app);
            }
            if last_redraw.elapsed() >= REDRAW_EVERY && app.state::<Checker>().refresh_due.swap(false, Ordering::Relaxed) {
                last_redraw = Instant::now();
                tray_art.set(redraw(&app));
            }
            tray_art.tick(&app);
            digest_alerts(&app, &settings);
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
                    // Keep the prior warning until the new session has a verdict.
                    let mut notices = checker.notices.lock().unwrap();
                    if notices.get(&claim.path).is_some_and(|(_, n)| n.outcome != "FAIL") {
                        notices.remove(&claim.path);
                    }
                }
                Update::Inactive(path) => {
                    pipeline.debouncer.forget(path);
                    if !active.books.get(path).is_some_and(|b| b.final_check) {
                        active.cancel_checks(path);
                    }
                }
                Update::Moved { from, .. } => pipeline.debouncer.forget(from),
            }
            active.update(update, now_ms());
        }
    }
    refresh(app);
}

/// The line a spreadsheet leaves after Excel closes it, if any. A file gone
/// at close had no final save to check: unless an earlier check found
/// something, one in the watched folder leaves no line, since the folder
/// says it can't reach it or counts it as missing.
fn closed_result(last: Option<&crate::active::Check>, gone: bool, watched: bool) -> Option<String> {
    match last {
        Some(c) if c.outcome == "PASS" && c.issues == 0 => None,
        // The window's sentence, without the report's counts ("1 error · 0 warnings").
        Some(c) if c.outcome == "FAIL" || c.outcome == "PASS" => Some(c.headline.clone()),
        Some(c) if c.previous_warning.is_some() => Some(format!("Final save could not be fully checked · Last check found: {}", c.previous_warning.as_deref().unwrap_or_default())),
        _ if gone && watched => None,
        _ if gone => Some("Moved or deleted before its final check".into()),
        _ => Some("Final save could not be fully checked".into()),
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
                eprintln!("Attestory: the window didn't answer the check of {} in 120 s; trying once more", timed_out.path.display());
                let _ = app.emit_to("main", "check-requested", request);
            }
            None => eprintln!("Attestory: the window didn't answer the check of {} in 120 s, twice; giving up", timed_out.path.display()),
        }
    }
    refresh(app);
}

// ------------------------------------------------------------------ tray

/// Excel refuses calls while someone types in a cell or a dialog is open
/// (RPC_E_CALL_REJECTED, or VBA_E_IGNORE). That is normal: only a silence
/// of [`SILENCE`] or more is said, and then on one line.
const SILENCE: Duration = Duration::from_secs(30);

#[derive(Default)]
pub(crate) struct Silence {
    since: Option<Instant>,
}

impl Silence {
    /// `since`: when Excel last answered, or was last asked.
    fn update(&mut self, answering: bool, since: Instant) {
        if answering {
            self.since = None;
        } else {
            self.since.get_or_insert(since);
        }
    }
    fn long(&self, now: Instant) -> bool {
        self.since.is_some_and(|since| now.saturating_duration_since(since) >= SILENCE)
    }
}

/// The one line said when Excel hasn't answered for a while.
fn excel_message(long: bool) -> Option<&'static str> {
    long.then_some(if cfg!(target_os = "macos") {
        "Excel isn’t answering. Attestory will try again. If this lasts, allow Attestory in System Settings → Privacy & Security → Automation."
    } else if cfg!(target_os = "linux") {
        "LibreOffice Calc isn’t answering. Attestory will try again."
    } else {
        "Excel isn’t answering. Attestory will try again."
    })
}

/// While Excel doesn't answer, saves aren't seen: the tray isn't green.
fn with_excel(state: (Light, String), message: Option<&str>, watching: bool) -> (Light, String) {
    match (state.0, message) {
        (Light::Pass | Light::Idle, Some(msg)) if watching => (Light::Idle, format!("Attestory — {msg}")),
        _ => state,
    }
}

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
    /// The ID the window uses for "Show in Excel": never the path.
    id: String,
    excel: bool,
    unavailable: Option<String>,
    path: String,
    name: String,
    /// Its subfolder in the watched folder, as the folder's rows show it.
    subfolder: String,
    /// "Open in Excel", "Saved by a program", "Edited by claude".
    label: String,
    since_ms: u64,
    checking: bool,
    settling: bool,
    last: Option<Check>,
    pinned: bool,
    /// The comparison with the pinned baseline, when it differed from the one above.
    last_pinned: Option<Check>,
    /// When the pinned baseline was set (the last pass, or pinning, or a reset).
    pin_since_ms: Option<u64>,
    /// The watched folder flags this file too: one row and one count for it.
    folder_needs: bool,
    /// The folder's first look lists this file too: one count for it.
    first_needs: bool,
}

fn statuses(active: &Active) -> Vec<BookStatus> {
    let mut list: Vec<BookStatus> = active
        .books
        .iter()
        .map(|(path, book)| BookStatus {
            id: crate::show::file_id(path),
            excel: matches!(book.baseline, crate::watch::sources::Baseline::CopyNow { .. }),
            unavailable: None,
            path: path.to_string_lossy().into_owned(),
            name: name_of(path),
            subfolder: String::new(),
            label: book.label.to_string(),
            since_ms: book.since_ms,
            checking: active.checking(path),
            settling: book.settling,
            last: book.last.clone(),
            pinned: book.pinned,
            last_pinned: book.last_pinned.clone(),
            pin_since_ms: active.pin_baseline(path).map(|(_, ms)| ms),
            folder_needs: false,
            first_needs: false,
        })
        .collect();
    // The latest activity first.
    list.sort_by_key(|b| (std::cmp::Reverse(b.last.as_ref().map(|c| c.checked_ms).unwrap_or(b.since_ms)), b.name.clone()));
    list
}

// Keep the Excel inventory separate from explicit pins and agent requests.
// A closing session can finish its receipt without remaining in the list.
fn display(app: &AppHandle) -> (Vec<BookStatus>, Option<&'static str>) {
    let checker = app.state::<Checker>();
    let sessions = statuses(&checker.active.lock().unwrap());
    {
        let snapshot = checker.excel.lock().unwrap();
        let mut rows = Vec::new();
        for book in &snapshot.books {
            let path = book.file.as_ref().map(|p| p.to_string_lossy().into_owned())
                .unwrap_or_else(|_| book.location.clone());
            let mut row = sessions.iter().find(|s| s.path == path).cloned().unwrap_or_else(|| BookStatus {
                id: book.file.as_ref().map(|p| crate::show::file_id(p)).unwrap_or_default(),
                name: book.name.clone(), path, subfolder: String::new(), label: String::new(), since_ms: now_ms(),
                excel: true, unavailable: None, checking: false, settling: false, last: None,
                pinned: false, last_pinned: None, pin_since_ms: None, folder_needs: false, first_needs: false,
            });
            row.excel = true;
            row.name.clone_from(&book.name);
            row.unavailable = book.file.as_ref().err().map(|s| s.to_string());
            let app = if cfg!(target_os = "linux") { "Calc" } else { "Excel" };
            row.label = format!("{} in {app}", if book.active { "Active" } else { "Open" });
            if book.read_only { row.label.push_str(" • Read-only"); }
            rows.push(row);
        }
        for mut row in sessions {
            if !row.checking || rows.iter().any(|r| r.path == row.path) { continue; }
            row.label = "Closed · Final check".into();
            rows.push(row);
        }
        let coverage = crate::folder::tray_coverage(app);
        for row in &mut rows {
            row.folder_needs = crate::folder::flags(coverage.as_ref(), &row.path);
            // Checked in Excel since: Excel's full check speaks for it.
            row.first_needs = crate::folder::first_flags(coverage.as_ref(), &row.path) && row.last.is_none();
        }
        // The rows stay as they were: Excel keeps the last list it gave.
        let long = snapshot.disconnected && checker.silence.lock().unwrap().long(Instant::now());
        (rows, excel_message(long))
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

/// With closed spreadsheets' notices (their outcomes), in the heading's
/// words: a closed one with a possible mistake counts with the open ones,
/// then "Review a closed spreadsheet", then "Some checks couldn’t finish".
fn overall(books: &[BookStatus], paused: bool, closed: &[&str]) -> (Light, String) {
    let result = light(books, paused, false);
    if paused || closed.is_empty() || result.0 == Light::Busy {
        return result;
    }
    let failed = closed.iter().filter(|o| **o == "FAIL").count();
    if failed > 0 {
        return (Light::Fail, format!("Attestory — {}", crate::active::to_check(failed + open_mistakes(books))));
    }
    let open_fail = books.iter().any(|b| worst(b).is_some_and(|c| c.outcome == "FAIL"));
    if open_fail {
        return result;
    }
    let words = if closed.contains(&"REVIEW") { "Review a closed spreadsheet" } else { "Some checks couldn’t finish" };
    (Light::Fail, format!("Attestory — {words}"))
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
    if let Some(book) = books.iter().find(|b| b.settling) {
        return (Light::Busy, format!("Attestory — Save detected • {}", book.name));
    }
    let checked: Vec<(&BookStatus, &Check)> = books.iter().filter_map(|b| worst(b).map(|c| (b, c))).collect();
    // The words of the window's heading: possible mistakes first, then checks
    // that failed or stopped halfway.
    if checked.iter().any(|(_, c)| c.needs_attention()) {
        let mistakes = checked.iter().filter(|(_, c)| c.outcome == "FAIL").count();
        let words = if mistakes > 0 { crate::active::to_check(mistakes) } else { "Some checks couldn’t finish".into() };
        return (Light::Fail, format!("Attestory — {words}"));
    }
    if books.iter().any(|b| b.unavailable.is_some() || worst(b).is_none()) {
        return (Light::Idle, if books.len() == 1 && books[0].unavailable.is_none() {
            "Attestory — 1 spreadsheet open".into()
        } else { "Attestory — Some spreadsheets haven’t been checked".into() });
    }
    if !checked.is_empty() {
        return (Light::Pass, "Attestory — You’re up to date".into());
    }
    let what = match (books.len(), pinned_only) {
        (0, true) => "no pinned workbook".to_string(),
        // The window's heading without a folder and before any check.
        (0, false) => "Ready to check your next save".to_string(),
        (1, _) => "1 spreadsheet open".to_string(),
        (n, _) => format!("{n} spreadsheets open"),
    };
    (Light::Idle, format!("Attestory — {what}"))
}

/// Spreadsheets open in Excel whose last check found a possible mistake and
/// that the folder doesn't list already: each spreadsheet counts once.
/// The folder's findings the tray lists: a spreadsheet the first look found
/// that Excel has checked since is Excel's row instead, counted once.
fn listed<'a>(findings: &'a [crate::folder::TrayFinding], books: &'a [BookStatus]) -> impl Iterator<Item = &'a crate::folder::TrayFinding> {
    findings.iter().filter(|f| !(f.first && books.iter().any(|b| b.last.is_some() && crate::folder::same_file(&b.path, &f.path))))
}

fn open_mistakes(books: &[BookStatus]) -> usize {
    books.iter()
        .filter(|b| !b.folder_needs && !b.first_needs && !b.checking && !b.settling && b.unavailable.is_none())
        .filter(|b| b.last.as_ref().is_some_and(|c| c.outcome == "FAIL"))
        .count()
}

/// "2 spreadsheets waiting to be checked", as the heading says it.
fn waiting_to_be_checked(n: usize) -> String {
    format!("{n} {} waiting to be checked", if n == 1 { "spreadsheet" } else { "spreadsheets" })
}

/// "PASS", "PASS (1 to review)", "FAIL (2 issues)"…: Linux's tray menu.
#[cfg(any(target_os = "linux", test))]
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

/// The notification for a save that brought new problems: the file's title,
/// then the window's sentence and the first cell. `None` when nothing is new.
pub fn notification(name: &str, new: &[Problem]) -> Option<(String, String)> {
    let first = new.iter().find(|p| p.severity == "blocking").or_else(|| new.first())?;
    let more = match new.len() - 1 {
        0 => String::new(),
        n => format!(" And {n} more."),
    };
    Some((crate::active::title_of(name), format!("{} at {}.{more}", first.title, first.location)))
}

/// Something the tray or the windows show changed. They're redrawn by the
/// checker's loop, at most every [`REDRAW_EVERY`]: with hundreds of workbooks
/// in use at once, redrawing for every save and check kept the loop from
/// copying workbooks as Excel opened them, and the window from checking.
pub fn refresh(app: &AppHandle) {
    app.state::<Checker>().refresh_due.store(true, Ordering::Relaxed);
}

/// The longest wait for a redraw is about this, or [`TICK`] when the loop is idle.
const REDRAW_EVERY: Duration = Duration::from_millis(150);

// Linux tray hosts expose a native menu instead of click coordinates for
// the popover. Mirror the ordered workbook rows there, reusing menu items.
#[cfg(target_os = "linux")]
fn calc_menu(app: &AppHandle, items: &TrayItems, books: &[BookStatus], message: Option<&str>) -> tauri::Result<()> {
    let mut rows = items.rows.lock().unwrap();
    let mut labels: Vec<_> = message.filter(|s| !s.is_empty()).map(str::to_owned).into_iter().collect();
    for book in books.iter().filter(|b| b.excel) {
        let state = if book.settling {
            "Save detected".to_string()
        } else if book.checking {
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
fn redraw(app: &AppHandle) -> Symbol {
    let settings = settings_path(app).map(|p| load_settings(&p)).unwrap_or_default();
    let checker = app.state::<Checker>();
    let (books, message) = display(app);
    let folder = crate::folder::tray_coverage(app);
    let closed: Vec<&str> = notices(app, folder.as_ref(), &mut []).iter().map(|n| n.outcome).collect();
    let state = overall(&books, !settings.watching(), &closed);
    let (state, tooltip) = with_excel(state, message, settings.watching());
    let interrupted = !settings.watching() || message.is_some() ||
        folder.as_ref().is_some_and(|c| c.interrupted());
    let checking = books.iter().any(|b| b.checking) ||
        folder.as_ref().is_some_and(|c| c.checking());
    let (state, tooltip) = match folder.filter(|_| settings.watching()) {
        // The tray's heading counts: the folder's spreadsheets to check, and
        // those open in Excel with a possible mistake the folder doesn't list.
        Some(c) if listed(&c.findings, &books).count() > 0 => {
            let n = listed(&c.findings, &books).count() + open_mistakes(&books) + closed.iter().filter(|o| **o == "FAIL").count();
            (Light::Fail, format!("Attestory — {}", crate::active::to_check(n)))
        }
        _ if state == Light::Fail => (state, tooltip),
        Some(c) if c.checking() => (Light::Busy, "Attestory — Checking folder".into()),
        Some(c) if c.limited() => (Light::Idle, format!("Attestory — {}", c.limited_words())),
        Some(c) if c.awaiting_comparison > 0 && state != Light::Busy =>
            (Light::Idle, format!("Attestory — {}", waiting_to_be_checked(c.awaiting_comparison))),
        Some(c) if c.no_coverage() && state != Light::Busy =>
            (Light::Idle, "Attestory — No spreadsheets checked in this folder".into()),
        _ if settings.watching() && message.is_none() && checker.discovering.load(Ordering::Relaxed) =>
            (Light::Busy, "Attestory — Looking for open spreadsheets…".into()),
        // Only while the open spreadsheets, if any, are checked and fine.
        Some(c) if message.is_none() && (books.is_empty() || state == Light::Pass) && c.quiet_words().is_some() => {
            let light = if c.fully_checked() { Light::Pass } else { Light::Idle };
            (light, format!("Attestory — {}", c.quiet_words().unwrap_or_default()))
        }
        Some(_) if books.is_empty() && message.is_none() => (Light::Idle, "Attestory — Watching folder".into()),
        _ => (state, tooltip),
    };
    if let Some(tray) = app.tray_by_id("main") {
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
    Symbol::select(state, interrupted, checking)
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

fn show_report(app: &AppHandle, name: Option<String>) -> Result<(), String> {
    let id = name.ok_or("No report for this spreadsheet yet.")?;
    crate::show_main_window(app);
    app.emit_to("main", "show-report", id).map_err(|e| e.to_string())
}

pub fn open_latest_report(app: &AppHandle) -> Result<(), String> {
    let books = statuses(&app.state::<Checker>().active.lock().unwrap());
    show_report(app, latest_report(&books))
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
    #[cfg(debug_assertions)]
    eprintln!("Attestory: window ready");
    app.state::<Checker>().active.lock().unwrap().requests()
}

/// Read from the active session path only. A ZIP response goes to the shared
/// checker. JSON carries the result of a streaming scan, never workbook data.
#[tauri::command]
pub async fn check_bytes(app: AppHandle, id: u64) -> Result<Response, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let checker = app.state::<Checker>();
        let path = checker.active.lock().unwrap().start_read(id).ok_or("Check cancelled")?;
        #[cfg(debug_assertions)]
        eprintln!("Attestory: check {id} reading at {}", now_ms());
        let old = checker.snapshots.lock().unwrap().get(&path).cloned();
        let mut retries = 0;
        loop {
            if checker.active.lock().unwrap().request_of(id).is_none() {
                return Err("Check cancelled".to_string());
            }
            let stamp = fingerprint(&path);
            {
                let active = checker.active.lock().unwrap();
                if active.books.get(&path).is_some_and(|b| b.final_check && b.seen != stamp) {
                    return Err("File changed after closing. Reopen it to check the latest save.".into());
                }
            }
            let live = || checker.active.lock().unwrap().request_of(id).is_some();
            #[cfg(debug_assertions)]
            let scan_started = Instant::now();
            let result = stream::scan(&path, old.as_deref(), &live);
            #[cfg(debug_assertions)]
            eprintln!("Attestory: check {id} scan_us={}", scan_started.elapsed().as_micros());
            if !live() { return Err("Check cancelled".into()); }
            if stamp.is_none() || fingerprint(&path) != stamp || (result.as_ref().is_err_and(|e| !e.contains("limit reached") && !e.contains("exceeds")) && retries < 2) {
                retries += 1;
                if retries > 10 {return Err("File is still changing or unavailable.".into());}
                std::thread::sleep(Duration::from_millis(500));
                continue;
            }
            let active = checker.active.lock().unwrap();
            active.request_of(id).ok_or("Check cancelled")?;
            let mut cache = checker.snapshots.lock().unwrap();
            match result {
                Ok(Input::Full(bytes)) => {
                    cache.remove(&path);
                    return Ok(Response::new(bytes));
                }
                Ok(Input::Limited(snapshot, summary)) => {
                    // Bound retained fingerprints across all open workbooks.
                    cache.remove(&path);
                    while cache.values().map(|s| s.cells).sum::<usize>() + snapshot.cells > 1_000_000 || cache.len() >= 32 {
                        cache.pop_first();
                    }
                    cache.insert(path, Arc::new(snapshot));
                    return Ok(Response::new(serde_json::to_vec(&summary).map_err(|e| e.to_string())?));
                }
                Err(reason) => return Err(reason),
            }
        }
    }).await.map_err(|e| e.to_string())?
}

/// Decode a single workbook ZIP entry for older WebKit versions.
#[tauri::command]
pub fn inflate_entry(request: tauri::ipc::Request<'_>) -> Result<Response, String> {
    use std::io::Read;
    let tauri::ipc::InvokeBody::Raw(bytes) = request.body() else {
        return Err("Expected compressed workbook bytes".into());
    };
    let mut out = Vec::new();
    flate2::read::DeflateDecoder::new(bytes.as_slice())
        .take(MAX_WORKBOOK_BYTES as u64 + 1)
        .read_to_end(&mut out)
        .map_err(|e| e.to_string())?;
    if out.len() > MAX_WORKBOOK_BYTES as usize {
        return Err("A part of this spreadsheet is too large".into());
    }
    Ok(Response::new(out))
}

fn known_outcome(outcome: String) -> String {
    match outcome.as_str() {
        "PASS" | "FAIL" | "INCOMPLETE" => outcome,
        _ => "ERROR".to_string(),
    }
}

/// Whether a check of this workbook may notify: not when only pinned
/// workbooks alert and this one isn't pinned.
#[cfg(test)]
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
    profile: Option<[u64; 11]>,
    worker_start_ms: Option<u64>,
    reused_reopen: Option<bool>,
    unverified: Option<bool>,
    compared_outcome: Option<String>,
    aside: Option<Vec<String>>,
    flagged: Option<Vec<String>>,
) -> Result<(), String> {
    // Numeric counters only. Never log workbook data or paths for profiling.
    if cfg!(debug_assertions) {
        if let Some(ms) = worker_start_ms {
            eprintln!("Attestory: check {id} worker startup ms={ms}");
        }
        if reused_reopen == Some(true) {
            eprintln!("Attestory: check {id} matched the complete saved version");
        }
        if let Some([queue, file, bridge, unpack, read, inflate, xml, lint, compare, review, calls]) = profile {
            eprintln!("Attestory: check {id} ms queue={queue} file={file} bridge={bridge} unpack={unpack} read={read} inflate={inflate} xml={xml} lint={lint} compare={compare} review={review} inflate_calls={calls}");
        }
    }
    #[cfg(debug_assertions)]
    if outcome == "ERROR" {
        eprintln!("Attestory: check {id} failed: {headline}");
    } else {
        eprintln!("Attestory: check {id} returned {outcome} ({issues} findings) at {}", now_ms());
    }
    let checker = app.state::<Checker>();
    let ms = now_ms();
    let outcome = known_outcome(outcome);
    let note = None;
    let check = Check { outcome, headline, previous_warning: None, summary: summary.unwrap_or_default(), issues, report, checked_ms: ms, checked_label, note,
        compared_outcome: compared_outcome.map(known_outcome) };
    let problems = problems.unwrap_or_default();
    let finished = {
        let mut active = checker.active.lock().unwrap();
        let done = active.finish(id, check, &problems, Instant::now());
        if let Some(done) = &done {
            let prior = checker.notices.lock().unwrap().remove(&done.path);
            if let Some(last) = active.books.get_mut(&done.path).and_then(|b| b.last.as_mut()) {
                if unverified == Some(true) {
                    // A different workbook can occupy the old path.
                    last.previous_warning = None;
                } else if matches!(last.outcome.as_str(), "ERROR" | "INCOMPLETE") && last.previous_warning.is_none() {
                    last.previous_warning = prior.filter(|(_, n)| n.outcome == "FAIL").map(|(_, n)| n.message);
                }
            }
            if let Some(book) = active.books.get(&done.path) {
                checker.alerts.lock().unwrap().retain(|_, (path, key)| path != &done.path || book.known.contains(key));
            }
        }
        done
    };
    // What this check sets aside with "It’s intentional": the folder's
    // comparison of the same file follows it.
    if let (Some(done), Some(keys)) = (&finished, aside) {
        crate::folder::excel_aside(&app, &done.path, keys, flagged.unwrap_or_default());
    }
    if let Some(finished) = finished {
        let settings = settings_path(&app).map(|p| load_settings(&p))?;
        if !settings.watching() || settings.alerts_muted {
            refresh(&app);
            return Ok(());
        }
        let alerts: Vec<_> = finished.new.into_iter().filter(|p| p.severity == "blocking").collect();
        if let Some((title, body)) = notification(&name_of(&finished.path), &alerts) {
            crate::folder::open_alert(&app, &finished.path, &alerts);
            let (title, body) = if settings.private_alerts {
                ("Attestory".to_string(), crate::active::to_check(1) + ".")
            } else { (title, body) };
            if !immediate_alert(&app, [finished.path.clone()]) {
                refresh(&app);
                return Ok(());
            }
            let token = id as i32;
            {
                let mut targets = checker.alerts.lock().unwrap();
                if targets.len() >= 64 { targets.pop_first(); }
                targets.insert(token, (finished.path, alerts[0].key.clone()));
            }
            let _ = app.notification().builder().id(token).title(title).body(body).show();
        }
    }
    refresh(&app);
    Ok(())
}


/// Acknowledging a finding updates the app surfaces, never sends a notification.
#[tauri::command]
#[allow(clippy::too_many_arguments)]
pub fn review_status(app: AppHandle, path: String, checked_label: String, outcome: String,
                     headline: String, issues: u32, summary: String, aside: Option<Vec<String>>,
                     flagged: Option<Vec<String>>) -> Result<(), String> {
    let checker = app.state::<Checker>();
    let mut active = checker.active.lock().unwrap();
    let check = active.books.get_mut(Path::new(&path)).and_then(|b| b.last.as_mut())
        .filter(|c| c.checked_label == checked_label && c.report.as_ref() == Some(&path))
        .ok_or("A newer check is available. Reopen the spreadsheet details.")?;
    check.headline = headline;
    check.outcome = known_outcome(outcome);
    check.issues = issues;
    check.summary = summary;
    drop(active);
    if let Some(keys) = aside {
        crate::folder::excel_aside(&app, Path::new(&path), keys, flagged.unwrap_or_default());
    }
    refresh(&app);
    Ok(())
}

// Only the short result survives closing a workbook. Keep its path on
// the native side and expire its reveal action with the notice.
#[derive(Clone, Serialize)]
struct ClosedNotice {
    place: String,
    name: String,
    message: String,
    outcome: &'static str,
    reveal: Option<String>,
}

impl ClosedNotice {
    fn new(path: &std::path::Path, last: Option<&Check>, message: String, gone: bool) -> Self {
        let outcome = match last.map(|c| c.outcome.as_str()) {
            Some("FAIL") => "FAIL",
            Some("PASS") => "REVIEW",
            _ => "INCOMPLETE",
        };
        Self {
            place: String::new(),
            name: name_of(path),
            message,
            outcome,
            reveal: (!gone).then(|| crate::show::file_id(path)),
        }
    }
}

// A folder finding already has a review action. Prefer it to a second
// notice for the same file. Only expose distinguishing parent names.
fn visible_notices(entries: &BTreeMap<PathBuf, (Instant, ClosedNotice)>, folder: Option<&crate::folder::Coverage>, books: &mut [BookStatus]) -> Vec<ClosedNotice> {
    let mut groups = BTreeMap::<String, Vec<(&Path, &ClosedNotice)>>::new();
    for (path, (_, notice)) in entries {
        let key = path.to_string_lossy();
        if crate::folder::flags(folder, &key) || crate::folder::first_flags(folder, &key) { continue; }
        groups.entry(notice.name.to_lowercase()).or_default().push((path, notice));
    }
    let mut result = Vec::new();
    for (name, group) in groups {
        let mut paths: Vec<&Path> = group.iter().map(|(path, _)| *path).collect();
        let mut matching = Vec::new();
        for (index, book) in books.iter().enumerate() {
            if !book.path.is_empty() && book.name.to_lowercase() == name {
                let path = Path::new(&book.path);
                if !paths.contains(&path) { paths.push(path); }
                matching.push((index, path));
            }
        }
        for (path, notice) in group {
            let mut row = notice.clone();
            row.place = distinct_parent(path, &paths);
            result.push(row);
        }
        if paths.len() > 1 {
            let labels: Vec<_> = matching.into_iter().map(|(i, path)| (i, distinct_parent(path, &paths))).collect();
            for (i, place) in labels { books[i].subfolder = place; }
        }
    }
    result
}

fn distinct_parent(path: &Path, paths: &[&Path]) -> String {
    if paths.len() < 2 { return String::new(); }
    let mut suffix = PathBuf::new();
    for dir in path.ancestors().skip(1).filter_map(Path::file_name) {
        suffix = Path::new(dir).join(suffix);
        if paths.iter().all(|other| *other == path || !other.parent().is_some_and(|p| p.ends_with(&suffix))) { break; }
    }
    suffix.to_string_lossy().trim_end_matches(std::path::MAIN_SEPARATOR).to_owned()
}

fn notices(app: &AppHandle, folder: Option<&crate::folder::Coverage>, books: &mut [BookStatus]) -> Vec<ClosedNotice> {
    visible_notices(&app.state::<Checker>().notices.lock().unwrap(), folder, books)
}

#[derive(Serialize)]
pub struct ActiveStatus {
    discovering: bool,
    notices: Vec<ClosedNotice>,
    excel_message: Option<&'static str>,
    paused: bool,
    workbooks: Vec<BookStatus>,
}

#[tauri::command]
pub fn active_status(app: AppHandle) -> ActiveStatus {
    let folder = crate::folder::tray_coverage(&app);
    status_with_folder(app, folder.as_ref())
}

fn status_with_folder(app: AppHandle, folder: Option<&crate::folder::Coverage>) -> ActiveStatus {
    let settings = settings_path(&app).map(|p| load_settings(&p)).unwrap_or_default();
    let (mut workbooks, excel_message) = display(&app);
    for w in &mut workbooks {
        w.subfolder = crate::folder::subfolder(&app, Path::new(&w.path)).unwrap_or_default();
    }
    let discovering = app.state::<Checker>().discovering.load(Ordering::Relaxed);
    ActiveStatus { discovering, notices: notices(&app, folder, &mut workbooks), excel_message, paused: !settings.watching(), workbooks }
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
    show_report(&app, name)
}

/// What the tray popover shows.
#[derive(Serialize)]
pub struct TraySummary {
    findings: Vec<crate::folder::TrayFinding>,
    folder: Option<crate::folder::Coverage>,
    #[serde(flatten)]
    active: ActiveStatus,
}

#[tauri::command]
pub fn tray_summary(app: AppHandle) -> TraySummary {
    let mut folder = crate::folder::tray_coverage(&app);
    let mut findings = folder.as_mut().map(|c| std::mem::take(&mut c.findings)).unwrap_or_default();
    let (books, _) = display(&app);
    let shown: Vec<_> = listed(&findings, &books).map(|f| f.path.clone()).collect();
    findings.retain(|f| !f.first || shown.contains(&f.path));
    TraySummary { findings, active: status_with_folder(app, folder.as_ref()), folder }
}

type TrayRect = (f64, f64, f64, f64);

#[derive(Default)]
pub struct PopoverLayout {
    icon: Mutex<Option<TrayRect>>,
    height: Mutex<Option<u32>>,
}

// Re-anchor on every content resize. On a bottom taskbar the top edge
// must move up as rows arrive. Use the icon monitor's DPI and work area.
fn layout(window: &tauri::WebviewWindow, icon: TrayRect, height: u32) -> tauri::Result<()> {
    let (x, y, w, h) = icon;
    let Some(monitor) = window.monitor_from_point(x + w / 2.0, y + h / 2.0)?
        .or(window.current_monitor()?) else { return Ok(()) };
    let scale = monitor.scale_factor();
    let area = monitor.work_area();
    let (p, s) = (area.position, area.size);
    let screen = (f64::from(p.x), f64::from(p.y), f64::from(s.width), f64::from(s.height));
    let width = (380.0 * scale).round().min(screen.2);
    let height = (f64::from(height) * scale).ceil().min(screen.3);
    let (px, py) = popover_position(icon, (width, height), screen);
    window.set_position(tauri::PhysicalPosition::new(px.round() as i32, py.round() as i32))?;
    window.set_size(tauri::PhysicalSize::new(width as u32, height as u32))
}

#[tauri::command]
pub async fn fit_popover(window: tauri::WebviewWindow, height: u32) -> Result<(), String> {
    if window.label() != "popover" {
        return Err("Expected the menu window".into());
    }
    let state = window.state::<PopoverLayout>();
    let height = height.clamp(160, 480);
    *state.height.lock().unwrap() = Some(height);
    let icon = *state.icon.lock().unwrap();
    if let Some(icon) = icon {
        layout(&window, icon, height).map_err(|e| e.to_string())?;
    }
    Ok(())
}

/// The popover's buttons.
#[tauri::command]
pub fn tray_action(app: AppHandle, action: String, path: Option<String>) -> Result<(), String> {
    if action == "reveal-closed" {
        let id = path.ok_or("Missing spreadsheet.")?;
        let checker = app.state::<Checker>();
        let file = checker.notices.lock().unwrap().iter()
            .find(|(_, (since, n))| since.elapsed() < Duration::from_secs(300)
                && n.reveal.as_ref() == Some(&id))
            .map(|(p, _)| p.clone()).ok_or("This notice has expired. Check the latest list.")?;
        return tauri_plugin_opener::reveal_item_in_dir(file)
            .map_err(|_| "Couldn’t locate this spreadsheet. It may have moved.".into());
    }
    if action == "check" {
        let checker = app.state::<Checker>();
        let snapshot = checker.excel.lock().unwrap();
        let file = snapshot.books.iter().filter_map(|book| book.file.as_ref().ok())
            .find(|file| Some(file.to_string_lossy().as_ref()) == path.as_deref())
            .ok_or("This spreadsheet is no longer available.")?;
        if snapshot.disconnected {
            return Err("Excel isn’t answering. Try again in a moment.".into());
        }
        checker.send(Msg::CheckNow(file.clone()));
        return Ok(());
    }
    if let Some(popover) = app.get_webview_window("popover") {
        let _ = popover.hide();
    }
    match (action.as_str(), path) {
        ("report", Some(path)) => open_report(app, path, None),
        ("report", None) => open_latest_report(&app),
        ("dismiss", None) => Ok(()),
        ("finish-setup", None) => {
            if app.state::<crate::HasTray>().0 {
                if let Some(main) = app.get_webview_window("main") {
                    #[cfg(target_os = "linux")]
                    main.hide().map_err(|e| e.to_string())?;
                    #[cfg(not(target_os = "linux"))]
                    if let Some(icon) = visible_tray_icon(&app) {
                        main.hide().map_err(|e| e.to_string())?;
                        if !show_popover(&app, icon) {
                            crate::show_main_window(&app);
                        }
                    }
                }
            }
            Ok(())
        }
        ("review-folder", Some(target)) => {
            crate::show_main_window(&app);
            app.emit_to("main", "review-folder", target).map_err(|e| e.to_string())
        }
        ("folder", None) => {
            crate::show_main_window(&app);
            app.emit_to("main", "show-folder", ()).map_err(|e| e.to_string())
        }
        ("settings", None) => {
            crate::show_main_window(&app);
            app.emit_to("main", "show-settings", ()).map_err(|e| e.to_string())
        }
        ("quit", None) => {
            app.exit(0);
            Ok(())
        }
        ("open", _) => {
            crate::show_main_window(&app);
            Ok(())
        }
        _ => Err("Unknown action.".into()),
    }
}

// If the system hides the icon (including Windows overflow), keep the
// workspace visible instead of opening a floating panel at a guessed point.
#[cfg(not(target_os = "linux"))]
fn visible_tray_icon(app: &AppHandle) -> Option<TrayRect> {
    let rect = app.tray_by_id("main")?.rect().ok()??;
    let window = app.get_webview_window("popover")?;
    let scale = window.scale_factor().ok()?;
    let p = rect.position.to_physical::<f64>(scale);
    let s = rect.size.to_physical::<f64>(scale);
    if s.width <= 0.0 || s.height <= 0.0 { return None; }
    let (x, y) = (p.x + s.width / 2.0, p.y + s.height / 2.0);
    let monitor = window.monitor_from_point(x, y).ok()??;
    let area = monitor.work_area();
    let (left, top) = (f64::from(area.position.x), f64::from(area.position.y));
    if (left..left + f64::from(area.size.width)).contains(&x)
        && (top..top + f64::from(area.size.height)).contains(&y) {
        return None;
    }
    Some((p.x, p.y, s.width, s.height))
}

/// Show the popover next to the tray icon, or hide it if it's showing.
/// `icon` is the icon's position and size on screen, in physical pixels.
pub fn toggle_popover(app: &AppHandle, icon: (f64, f64, f64, f64)) {
    let Some(popover) = app.get_webview_window("popover") else { return };
    if popover.is_visible().unwrap_or(false) {
        let _ = popover.hide();
        return;
    }
    show_popover(app, icon);
}

fn show_popover(app: &AppHandle, icon: TrayRect) -> bool {
    let Some(popover) = app.get_webview_window("popover") else { return false };
    let state = app.state::<PopoverLayout>();
    *state.icon.lock().unwrap() = Some(icon);
    let height = state.height.lock().unwrap().unwrap_or(254);
    if let Err(error) = layout(&popover, icon, height) {
        eprintln!("Attestory: could not position menu: {error}");
        return false;
    }
    let _ = app.emit_to("popover", "status-changed", ());
    if popover.show().and_then(|_| popover.set_focus()).is_err() {
        let _ = popover.hide();
        return false;
    }
    true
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

    #[test]
    fn closed_spreadsheets_say_what_the_heading_says() {
        let pass = book("A.xlsx", false, Some(("PASS", 0, 1)));
        let fail = book("B.xlsx", false, Some(("FAIL", 1, 2)));
        let say = |books: &[BookStatus], closed: &[&str]| overall(books, false, closed);
        assert_eq!(say(&[pass.clone()], &["REVIEW"]), (Light::Fail, "Attestory — Review a closed spreadsheet".into()));
        assert_eq!(say(&[pass.clone()], &["INCOMPLETE"]), (Light::Fail, "Attestory — Some checks couldn’t finish".into()));
        assert_eq!(say(&[pass.clone()], &["INCOMPLETE", "REVIEW"]).1, "Attestory — Review a closed spreadsheet");
        assert_eq!(say(&[pass.clone()], &["FAIL"]), (Light::Fail, "Attestory — 1 spreadsheet to check".into()));
        assert_eq!(say(&[pass.clone(), fail.clone()], &["FAIL", "REVIEW"]).1, "Attestory — 2 spreadsheets to check");
        assert_eq!(say(std::slice::from_ref(&fail), &["REVIEW"]).1, "Attestory — 1 spreadsheet to check");
        assert_eq!(say(std::slice::from_ref(&pass), &[]), (Light::Pass, "Attestory — You’re up to date".into()));
        assert_eq!(overall(std::slice::from_ref(&pass), true, &["FAIL"]).1, "Attestory — Paused");
        assert_eq!(say(&[book("C.xlsx", true, None)], &["FAIL"]).0, Light::Busy);
    }

    #[test]
    fn closed_names_show_only_distinguishing_parents_and_yield_to_folder_reviews() {
        let mut entries = BTreeMap::new();
        for client in ["North", "South"] {
            let path = PathBuf::from(format!("private/{client}/Reports/Plan.xlsx"));
            let notice = ClosedNotice::new(&path, None, "Stopped".into(), false);
            entries.insert(path, (Instant::now(), notice));
        }
        let rows = visible_notices(&entries, None, &mut []);
        assert_eq!(rows.len(), 2);
        assert_eq!(Path::new(&rows[0].place), Path::new("North/Reports"));
        assert_eq!(Path::new(&rows[1].place), Path::new("South/Reports"));
        let mut folder = crate::folder::Coverage::default();
        folder.flagged.insert("private/north/reports/plan.xlsx".into());
        let rows = visible_notices(&entries, Some(&folder), &mut []);
        assert_eq!(rows.len(), 1);
        assert!(rows[0].place.is_empty());
        let mut open = book("Plan.xlsx", false, None);
        open.path = "private/North/Reports/Plan.xlsx".into();
        let rows = visible_notices(&entries, Some(&folder), std::slice::from_mut(&mut open));
        assert_eq!(Path::new(&rows[0].place), Path::new("South/Reports"));
        assert_eq!(Path::new(&open.subfolder), Path::new("North/Reports"));
        folder.first_flagged.insert("private/south/reports/plan.xlsx".into());
        assert!(visible_notices(&entries, Some(&folder), &mut []).is_empty());
    }

    #[test]
    fn closed_notices_keep_the_verdict_and_only_reveal_a_present_file() {
        let path = Path::new("/Reports/Plan.xlsx");
        let mut last = Check::error("Stopped", 0);
        for (outcome, expected) in [("FAIL", "FAIL"), ("ERROR", "INCOMPLETE"),
            ("INCOMPLETE", "INCOMPLETE"), ("PASS", "REVIEW")] {
            last.outcome = outcome.into();
            let notice = ClosedNotice::new(path, Some(&last), "Final check".into(), false);
            assert_eq!(notice.outcome, expected);
            assert_eq!(notice.reveal, Some(crate::show::file_id(path)));
            assert!(!serde_json::to_string(&notice).unwrap().contains("/Reports"));
        }
        let missing = ClosedNotice::new(path, None, "Moved".into(), true);
        assert_eq!(missing.outcome, "INCOMPLETE");
        assert!(missing.reveal.is_none());
    }


    #[test]
    fn a_file_gone_at_close_says_so_or_leaves_it_to_the_folder() {
        let failed = crate::active::Check::error("Couldn't be checked. The saved file is missing or inaccessible.", 1);
        // In the watched folder: the folder's lines say it can't reach it.
        assert_eq!(closed_result(Some(&failed), true, true), None);
        assert_eq!(closed_result(None, true, true), None);
        // Elsewhere: no final save could be read, and no check failed.
        assert_eq!(closed_result(Some(&failed), true, false).as_deref(), Some("Moved or deleted before its final check"));
        // Still there, but its final save couldn't be checked.
        assert_eq!(closed_result(Some(&failed), false, true).as_deref(), Some("Final save could not be fully checked"));
        // An earlier result stays, gone or not.
        let mut found = crate::active::Check::error("2 problems", 1);
        found.outcome = "FAIL".into();
        found.summary = "10 formulas".into();
        assert_eq!(closed_result(Some(&found), true, true).as_deref(), Some("2 problems"));
        // A check that stopped keeps what the last one found.
        let mut stopped = crate::active::Check::error("Locked", 1);
        stopped.previous_warning = Some("A formula was deleted".into());
        assert_eq!(closed_result(Some(&stopped), false, false).as_deref(),
            Some("Final save could not be fully checked · Last check found: A formula was deleted"));
        let clean = crate::active::Check { outcome: "PASS".into(), ..Default::default() };
        assert_eq!(closed_result(Some(&clean), true, false), None);
    }

    #[test]
    fn incomplete_inventory_cannot_be_green() {
        let pass = book("A", false, Some(("PASS", 0, 1)));
        let mut missing = pass.clone();
        missing.unavailable = Some("Offline".into());
        assert_eq!(light(&[pass.clone(), missing], false, false).0, Light::Idle);
        assert_eq!(overall(&[pass], false, &["REVIEW"]).0, Light::Fail);
    }

    #[test]
    fn the_tray_counts_each_open_mistake_once_with_the_folders() {
        let fail = |name| book(name, false, Some(("FAIL", 1, 3)));
        let listed = BookStatus { folder_needs: true, ..fail("Listed.xlsx") };
        let first = BookStatus { first_needs: true, ..fail("First.xlsx") };
        let checking = BookStatus { checking: true, ..fail("Again.xlsx") };
        let away = BookStatus { unavailable: Some("Offline".into()), ..fail("Away.xlsx") };
        let pass = book("Fine.xlsx", false, Some(("PASS", 0, 3)));
        assert_eq!(open_mistakes(&[fail("Open.xlsx"), listed, first, checking, away, pass]), 1);
        assert_eq!(waiting_to_be_checked(1), "1 spreadsheet waiting to be checked");
        assert_eq!(waiting_to_be_checked(2), "2 spreadsheets waiting to be checked");
    }

    #[test]
    fn a_first_look_file_checked_in_excel_since_is_one_row() {
        // The first look listed it; open in Excel, waiting for its check, it
        // stays the first look's. Once Excel checked it, Excel's row speaks
        // for it and the tray lists and counts it once.
        let found = [crate::folder::first_finding("/w/Plan.xlsx"), crate::folder::first_finding("/w/Other.xlsx")];
        let waiting = book("plan.xlsx", true, None);
        assert_eq!(listed(&found, &[waiting]).count(), 2);
        let checked = book("Plan.xlsx", false, Some(("FAIL", 1, 3)));
        assert_eq!(listed(&found, std::slice::from_ref(&checked)).count(), 1);
        assert_eq!(open_mistakes(&[checked]), 1);
    }

    #[test]
    fn pending_save_supersedes_previous_pass() {
        let mut row = book("A.xlsx", false, Some(("PASS", 0, 1)));
        row.settling = true;
        let (light, label) = light(&[row], false, false);
        assert_eq!(light, Light::Busy);
        assert!(label.contains("Save detected"));
    }

    fn book(name: &str, checking: bool, last: Option<(&str, u32, u64)>) -> BookStatus {
        BookStatus {
            id: String::new(),
            excel: false,
            unavailable: None,
            path: format!("/w/{name}"),
            name: name.into(),
            subfolder: String::new(),
            label: "Open in Excel".into(),
            since_ms: 1,
            checking,
            settling: false,
            pinned: false,
            last_pinned: None,
            pin_since_ms: None,
            folder_needs: false,
            first_needs: false,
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
        assert_eq!(light(&[], false, false), (Light::Idle, "Attestory — Ready to check your next save".into()));
        assert!(include_str!("../../ui/coverage.js").contains("\"Ready to check your next save\""));
        assert_eq!(light(&[book("A.xlsx", false, None)], false, false).1, "Attestory — 1 spreadsheet open");
        assert_eq!(light(&[book("A.xlsx", true, None)], true, false).0, Light::Idle, "paused");
        let pass = book("Q4.xlsx", false, Some(("PASS", 0, 5)));
        assert_eq!(light(std::slice::from_ref(&pass), false, false), (Light::Pass, "Attestory — You’re up to date".into()));
        let fail = book("Budget.xlsx", false, Some(("FAIL", 2, 3)));
        let error = book("Other.xlsx", false, Some(("ERROR", 0, 2)));
        assert_eq!(
            light(&[pass.clone(), fail.clone(), error.clone()], false, false),
            (Light::Fail, "Attestory — 1 spreadsheet to check".into())
        );
        let other = book("Plan.xlsx", false, Some(("FAIL", 1, 4)));
        assert_eq!(light(&[fail, other], false, false).1, "Attestory — 2 spreadsheets to check");
        // No possible mistake, only a check that failed: as the heading says it.
        assert_eq!(light(&[pass.clone(), error], false, false), (Light::Fail, "Attestory — Some checks couldn’t finish".into()));
        assert_eq!(light(&[pass, book("B.xlsx", true, None)], false, false).0, Light::Busy);
    }

    #[test]
    fn only_pinned_workbooks_count_when_the_setting_is_on() {
        let pinned_pass = BookStatus { pinned: true, ..book("Pinned.xlsx", false, Some(("PASS", 0, 5))) };
        let other_fail = book("Other.xlsx", false, Some(("FAIL", 1, 6)));
        let both = [pinned_pass.clone(), other_fail.clone()];
        assert_eq!(light(&both, false, false).0, Light::Fail);
        assert_eq!(light(&both, false, true), (Light::Pass, "Attestory — You’re up to date".into()));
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
            Some(("M".into(), "Formula changed at S!C9.".into()))
        );
        let blocking = p("formula_replaced|Revenue!B4", "A formula was replaced by a number", "Revenue!B4", "blocking");
        assert_eq!(
            notification("Q4 Forecast.xlsx", &[review, blocking]),
            Some((
                "Q4 Forecast".into(),
                "A formula was replaced by a number at Revenue!B4. And 1 more.".into()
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
    fn tray_stays_above_taskbar_when_resized_at_windows_display_scales() {
        for scale in [1.0, 1.25, 1.5] {
            let screen = (-1920.0, 0.0, 1920.0, 1040.0);
            let icon = (-48.0, 1040.0, 32.0, 40.0);
            for height in [240.0, 480.0] {
                let size = (380.0 * scale, height * scale);
                let (x, y) = popover_position(icon, size, screen);
                assert!(x >= screen.0 && x + size.0 <= 0.0);
                assert_eq!(y + size.1, 1034.0);
            }
        }
    }

    #[test]
    fn popover_opens_below_a_menu_bar_and_above_a_taskbar() {
        let screen = (0.0, 0.0, 1920.0, 1080.0);
        // macOS menu bar: below the icon.
        assert_eq!(popover_position((1500.0, 0.0, 30.0, 24.0), (340.0, 200.0), screen), (1345.0, 30.0));
        // Windows taskbar: above the icon, kept on screen at the right edge.
        assert_eq!(popover_position((1880.0, 1040.0, 40.0, 40.0), (340.0, 200.0), screen), (1574.0, 834.0));
    }

    #[test]
    fn a_short_silence_from_excel_changes_nothing() {
        // Excel refuses calls while someone types in a cell or a dialog is open.
        let start = Instant::now();
        let at = |s: u64| start + Duration::from_secs(s);
        let mut silence = Silence::default();
        silence.update(true, start);
        assert!(!silence.long(at(60)));
        silence.update(false, at(1));
        silence.update(false, at(10));
        assert!(!silence.long(at(30)));
        assert!(silence.long(at(31)));
        // It answers again: the line goes at once, and a new silence starts over.
        silence.update(true, at(40));
        assert!(!silence.long(at(40)));
        silence.update(false, at(50));
        assert!(!silence.long(at(79)) && silence.long(at(80)));
    }

    #[test]
    fn excel_not_answering_is_one_quiet_line() {
        assert_eq!(excel_message(false), None);
        let line = excel_message(true).unwrap();
        let app = if cfg!(target_os = "linux") { "LibreOffice Calc" } else { "Excel" };
        assert!(line.starts_with(&format!("{app} isn’t answering. Attestory will try again.")), "{line}");
        // While it doesn't answer, the tray isn't green: saves aren't seen.
        let pass = (Light::Pass, "Attestory — Up to date".to_string());
        assert_eq!(with_excel(pass.clone(), Some(line), true).0, Light::Idle);
        assert_eq!(with_excel(pass.clone(), None, true), pass);
        let fail = (Light::Fail, "Attestory — Needs review".to_string());
        assert_eq!(with_excel(fail.clone(), Some(line), true), fail);
        let paused = (Light::Idle, "Attestory — Paused".to_string());
        assert_eq!(with_excel(paused.clone(), Some(line), false), paused);
    }
}
