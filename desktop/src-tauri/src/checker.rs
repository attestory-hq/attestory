//! Checking tracked workbooks when they're saved (#120) and saying so (#121).
//!
//! A background thread watches the tracked folders. When a workbook's saves
//! have stopped (`watch.rs`) and it differs from its baseline (`store.rs`),
//! the thread reads it once and asks the window to check it: the checks run
//! in the window, in `web/attestory-core.mjs`, exactly as for a workbook the
//! user picks. The window sends back the outcome and the receipt; this side
//! stores them, advances the baseline on a PASS, updates the tray and, when
//! something needs a look, shows a notification. A PASS stays quiet.

use std::collections::HashMap;
use std::path::{Component, Path, PathBuf};
use std::sync::mpsc::{channel, RecvTimeoutError, Sender};
use std::sync::Mutex;
use std::time::{Duration, Instant};

use notify::event::{AccessKind, AccessMode, ModifyKind, RenameMode};
use notify::{Event, EventKind, RecursiveMode, Watcher};
use serde::Serialize;
use tauri::image::Image;
use tauri::ipc::Response;
use tauri::menu::MenuItem;
use tauri::{AppHandle, Emitter, Manager, Wry};
use tauri_plugin_notification::NotificationExt;
use tauri_plugin_opener::OpenerExt;

use crate::store::{self, Check, Light, Next, Store};
use crate::watch::{fingerprint, read_complete, Debouncer};
use crate::{is_workbook, load_settings, scan, settings_path, update, Settings, MAX_WORKBOOK_BYTES};

const ICON_IDLE: &[u8] = include_bytes!("../icons/tray/idle.png");
const ICON_BUSY: &[u8] = include_bytes!("../icons/tray/busy.png");
const ICON_PASS: &[u8] = include_bytes!("../icons/tray/pass.png");
const ICON_FAIL: &[u8] = include_bytes!("../icons/tray/fail.png");

/// Receipts kept in the app's data folder.
const KEEP_RECEIPTS: usize = 500;
const TICK: Duration = Duration::from_millis(500);

pub enum Msg {
    Fs(Event),
    /// Tracked folders, pauses or the quiet period changed.
    Settings,
}

/// A workbook read from disk, waiting for the window to check it.
struct Pending {
    path: String,
    bytes: Vec<u8>,
}

pub struct Checker {
    store: Mutex<Store>,
    pending: Mutex<HashMap<u64, Pending>>,
    next_id: Mutex<u64>,
    tx: Mutex<Option<Sender<Msg>>>,
}

/// The tray's menu items whose text or state changes.
pub struct TrayItems {
    pub receipt: MenuItem<Wry>,
    pub approve: MenuItem<Wry>,
    pub pause: MenuItem<Wry>,
}

#[derive(Clone, Serialize)]
pub struct CheckRequest {
    id: u64,
    path: String,
    name: String,
}

#[derive(Serialize)]
pub struct WorkbookStatus {
    path: String,
    name: String,
    baseline_ms: u64,
    last: Option<Check>,
    needs_attention: bool,
}

/// What the tray popover shows.
#[derive(Serialize)]
pub struct TraySummary {
    /// idle, busy, pass or fail: the tray icon's state.
    light: &'static str,
    /// "PASS • 0 issues", "Checking…", "Paused"…
    label: String,
    path: Option<String>,
    name: Option<String>,
    checked_ms: Option<u64>,
    headline: String,
    summary: String,
    has_receipt: bool,
    can_approve: bool,
    watching: bool,
    folders: usize,
}

#[derive(Serialize)]
pub struct WatchStatus {
    watching: bool,
    quiet_seconds: u64,
    checking: Vec<String>,
    workbooks: Vec<WorkbookStatus>,
}

fn name_of(path: &str) -> String {
    Path::new(path)
        .file_name()
        .map(|n| n.to_string_lossy().into_owned())
        .unwrap_or_else(|| path.to_string())
}

fn now_ms() -> u64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_millis() as u64)
        .unwrap_or(0)
}

/// Whether a path is inside a tracked folder that isn't paused, and not under a hidden folder.
pub fn is_tracked(settings: &Settings, path: &Path) -> bool {
    settings.folders.iter().filter(|f| !f.paused).any(|folder| {
        path.strip_prefix(&folder.path).is_ok_and(|rest| {
            rest.components().all(|c| match c {
                Component::Normal(part) => !part.to_string_lossy().starts_with('.'),
                _ => false,
            })
        })
    })
}

/// A file name safe for a receipt, from the workbook's name.
pub fn receipt_name(path: &str, ms: u64) -> String {
    let stem = Path::new(path).file_stem().map(|s| s.to_string_lossy().into_owned()).unwrap_or_default();
    let safe: String = stem
        .chars()
        .map(|c| if c.is_alphanumeric() || c == '-' || c == '_' { c } else { '_' })
        .take(80)
        .collect();
    format!("{}-{ms}.html", if safe.is_empty() { "workbook" } else { &safe })
}

impl Checker {
    pub fn new(app: &AppHandle) -> Result<Checker, String> {
        let dir = app.path().app_data_dir().map_err(|e| e.to_string())?.join("watch");
        Ok(Checker {
            store: Mutex::new(Store::open(&dir)),
            pending: Mutex::new(HashMap::new()),
            next_id: Mutex::new(1),
            tx: Mutex::new(None),
        })
    }

    pub fn send(&self, msg: Msg) {
        if let Some(tx) = self.tx.lock().unwrap().as_ref() {
            let _ = tx.send(msg);
        }
    }
}

// ------------------------------------------------------------------ the watching thread

pub fn start(app: &AppHandle) {
    let (tx, rx) = channel::<Msg>();
    *app.state::<Checker>().tx.lock().unwrap() = Some(tx.clone());
    let app = app.clone();
    std::thread::spawn(move || {
        let events = tx.clone();
        let mut watcher = match notify::recommended_watcher(move |res: notify::Result<Event>| {
            if let Ok(event) = res {
                let _ = events.send(Msg::Fs(event));
            }
        }) {
            Ok(w) => w,
            Err(e) => {
                eprintln!("Attestory: can't watch folders: {e}");
                return;
            }
        };
        let mut watched: Vec<PathBuf> = Vec::new();
        let mut debouncer = Debouncer::new();
        let mut settings = Settings::default();
        let mut reload = true;
        loop {
            if reload {
                reload = false;
                settings = settings_path(&app).map(|p| load_settings(&p)).unwrap_or_default();
                rewatch(&mut watcher, &mut watched, &settings);
                forget_untracked(&app, &settings);
                if settings.watching() {
                    rescan(&app, &settings, &mut debouncer);
                } else {
                    debouncer.clear();
                }
                refresh(&app);
            }
            match rx.recv_timeout(TICK) {
                Ok(Msg::Fs(event)) => on_event(&app, &settings, &mut debouncer, event),
                Ok(Msg::Settings) => reload = true,
                Err(RecvTimeoutError::Timeout) => {}
                Err(RecvTimeoutError::Disconnected) => break,
            }
            if !settings.watching() {
                debouncer.clear();
                continue;
            }
            let quiet = settings.quiet();
            for (path, attempts) in debouncer.take_due(Instant::now(), quiet) {
                read_and_queue(&app, &settings, &mut debouncer, &path, attempts, quiet);
            }
        }
    });
}

/// Watch exactly the folders that are tracked and not paused.
fn rewatch(watcher: &mut impl Watcher, watched: &mut Vec<PathBuf>, settings: &Settings) {
    let wanted: Vec<PathBuf> = if settings.watching() {
        settings.folders.iter().filter(|f| !f.paused).map(|f| PathBuf::from(&f.path)).collect()
    } else {
        Vec::new()
    };
    for path in watched.iter().filter(|p| !wanted.contains(p)) {
        let _ = watcher.unwatch(path);
    }
    let mut now_watched = Vec::new();
    for path in wanted {
        if watched.contains(&path) || watcher.watch(&path, RecursiveMode::Recursive).is_ok() {
            now_watched.push(path);
        } else {
            eprintln!("Attestory: can't watch {}", path.display());
        }
    }
    *watched = now_watched;
}

/// Workbooks in folders no longer tracked lose their baselines.
fn forget_untracked(app: &AppHandle, settings: &Settings) {
    let folders: Vec<&str> = settings.folders.iter().map(|f| f.path.as_str()).collect();
    let checker = app.state::<Checker>();
    let mut store = checker.store.lock().unwrap();
    let _ = store.retain(|path| folders.iter().any(|f| Path::new(path).starts_with(f)));
}

/// At start-up and when folders change: read workbooks that are new or
/// changed since the app last looked, so they get a baseline or a check.
fn rescan(app: &AppHandle, settings: &Settings, debouncer: &mut Debouncer) {
    let checker = app.state::<Checker>();
    let store = checker.store.lock().unwrap();
    let now = Instant::now();
    for workbook in scan(settings) {
        let path = Path::new(&workbook.path);
        if !store.seen_unchanged(&workbook.path, fingerprint(path)) {
            debouncer.force(path, now);
        }
    }
}

fn on_event(app: &AppHandle, settings: &Settings, debouncer: &mut Debouncer, event: Event) {
    if !settings.watching() {
        return;
    }
    let now = Instant::now();
    match event.kind {
        // Opening and reading files (ours included) isn't a save.
        EventKind::Access(AccessKind::Close(AccessMode::Write)) => {}
        EventKind::Access(_) => return,
        EventKind::Modify(ModifyKind::Name(RenameMode::Both)) if event.paths.len() == 2 => {
            let (from, to) = (&event.paths[0], &event.paths[1]);
            // Excel saves by renaming the workbook to a temporary name and back,
            // so only a rename from one workbook to another is a move.
            if is_workbook(from) && is_workbook(to) && is_tracked(settings, to) {
                let checker = app.state::<Checker>();
                let moved = checker
                    .store
                    .lock()
                    .unwrap()
                    .rename(&from.to_string_lossy(), &to.to_string_lossy())
                    .unwrap_or(false);
                if moved {
                    debouncer.forget(from);
                    refresh(app);
                }
            }
        }
        _ => {}
    }
    for path in &event.paths {
        let name = path.file_name().and_then(|n| n.to_str()).unwrap_or("");
        if name.starts_with("~$") {
            if matches!(event.kind, EventKind::Remove(_)) {
                debouncer.lock_removed(path, now);
            }
        } else if is_workbook(path) && is_tracked(settings, path) {
            debouncer.record(path, now);
        }
    }
}

fn read_and_queue(app: &AppHandle, settings: &Settings, debouncer: &mut Debouncer, path: &Path, attempts: u32, quiet: Duration) {
    if !path.is_file() || !is_tracked(settings, path) {
        return; // deleted, or moved out; a rename event already kept its baseline
    }
    let bytes = match read_complete(path, MAX_WORKBOOK_BYTES) {
        Ok(Some(bytes)) => bytes,
        Ok(None) => {
            // Still being written: look again shortly.
            debouncer.retry(path, Instant::now(), quiet, attempts + 1);
            return;
        }
        Err(e) => {
            eprintln!("Attestory: skipped {}: {e}", path.display());
            return;
        }
    };
    let key = path.to_string_lossy().into_owned();
    let checker = app.state::<Checker>();
    let next = checker.store.lock().unwrap().consider(&key, &bytes, fingerprint(path));
    match next {
        Ok(Next::Check) => {
            let id = {
                let mut next_id = checker.next_id.lock().unwrap();
                *next_id += 1;
                *next_id
            };
            {
                // A newer save replaces one still waiting for its check.
                let mut pending = checker.pending.lock().unwrap();
                pending.retain(|_, p| p.path != key);
                pending.insert(id, Pending { path: key.clone(), bytes });
            }
            let _ = app.emit("check-requested", CheckRequest { id, name: name_of(&key), path: key });
            refresh(app);
        }
        Ok(Next::BaselineSet) | Ok(Next::Unchanged) => refresh(app),
        Err(e) => eprintln!("Attestory: couldn't store the baseline of {key}: {e}"),
    }
}

// ------------------------------------------------------------------ tray

/// Set the tray icon, its hover text and menu from the stored results, and
/// tell the window to redraw.
pub fn refresh(app: &AppHandle) {
    let settings = settings_path(app).map(|p| load_settings(&p)).unwrap_or_default();
    let checker = app.state::<Checker>();
    let busy = checker.pending.lock().unwrap().values().map(|p| p.path.clone()).min();
    let (light, tooltip, attention, receipt) = {
        let store = checker.store.lock().unwrap();
        let (light, tooltip) = store::status(&store.index, busy.as_deref(), settings.watching(), settings.folders.len());
        (light, tooltip, store::latest_attention(&store.index), store::latest_receipt(&store.index))
    };
    if let Some(tray) = app.tray_by_id("main") {
        let bytes = match light {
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
        let _ = items.receipt.set_enabled(receipt.is_some());
        let _ = items.approve.set_enabled(attention.is_some());
        let _ = items.approve.set_text(match &attention {
            Some(path) => format!("Approve {} as Saved", name_of(path)),
            None => "Approve Current Version".to_string(),
        });
        let _ = items.pause.set_text(if settings.watching() { "Pause Watching" } else { "Resume Watching" });
    }
    let _ = app.emit("status-changed", ());
}

pub fn open_latest_receipt(app: &AppHandle) -> Result<(), String> {
    let checker = app.state::<Checker>();
    let (dir, receipt) = {
        let store = checker.store.lock().unwrap();
        (store.receipts_dir(), store::latest_receipt(&store.index))
    };
    let receipt = receipt.ok_or("No receipt yet.")?;
    app.opener()
        .open_path(dir.join(receipt).to_string_lossy(), None::<&str>)
        .map_err(|e| e.to_string())
}

pub fn approve_path(app: &AppHandle, path: &str) -> Result<(), String> {
    let current = read_complete(Path::new(path), MAX_WORKBOOK_BYTES)?
        .ok_or("The workbook is being saved. Try again in a moment.")?;
    let checker = app.state::<Checker>();
    checker.store.lock().unwrap().approve(path, &current)?;
    refresh(app);
    Ok(())
}

pub fn approve_latest(app: &AppHandle) -> Result<(), String> {
    let path = {
        let checker = app.state::<Checker>();
        let store = checker.store.lock().unwrap();
        store::latest_attention(&store.index)
    };
    approve_path(app, &path.ok_or("Nothing to approve.")?)
}

pub fn toggle_watching(app: &AppHandle) -> Result<(), String> {
    update(app, |mut s| {
        s.paused_all = !s.paused_all;
        s
    })?;
    app.state::<Checker>().send(Msg::Settings);
    Ok(())
}

// ------------------------------------------------------------------ commands for the window

/// Checks the window hasn't finished, for when it (re)loads.
#[tauri::command]
pub fn pending_checks(app: AppHandle) -> Vec<CheckRequest> {
    let checker = app.state::<Checker>();
    let pending = checker.pending.lock().unwrap();
    let mut list: Vec<CheckRequest> = pending
        .iter()
        .map(|(id, p)| CheckRequest { id: *id, path: p.path.clone(), name: name_of(&p.path) })
        .collect();
    list.sort_by_key(|c| c.id);
    list
}

/// The bytes the window checks: the saved version read from disk, or its
/// baseline (empty if there is none).
#[tauri::command]
pub fn check_bytes(app: AppHandle, id: u64, which: String) -> Result<Response, String> {
    let checker = app.state::<Checker>();
    let path = {
        let pending = checker.pending.lock().unwrap();
        let p = pending.get(&id).ok_or("This check was replaced by a newer save.")?;
        if which == "edited" {
            return Ok(Response::new(p.bytes.clone()));
        }
        p.path.clone()
    };
    let baseline = checker.store.lock().unwrap().baseline_bytes(&path).unwrap_or_default();
    Ok(Response::new(baseline))
}

#[tauri::command]
#[allow(clippy::too_many_arguments)]
pub fn finish_check(
    app: AppHandle,
    id: u64,
    outcome: String,
    headline: String,
    summary: Option<String>,
    notice: Option<String>,
    issues: u32,
    receipt: Option<String>,
    checked_label: String,
) -> Result<(), String> {
    let checker = app.state::<Checker>();
    let Some(pending) = checker.pending.lock().unwrap().remove(&id) else {
        return Ok(()); // replaced by a newer save; its own check follows
    };
    let ms = now_ms();
    let outcome = match outcome.as_str() {
        "PASS" | "FAIL" | "INCOMPLETE" => outcome,
        _ => "ERROR".to_string(),
    };
    let receipt_file = {
        let mut store = checker.store.lock().unwrap();
        let receipt_file = match receipt {
            Some(html) => {
                let name = receipt_name(&pending.path, ms);
                let dir = store.receipts_dir();
                std::fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
                std::fs::write(dir.join(&name), html).map_err(|e| e.to_string())?;
                Some(name)
            }
            None => None,
        };
        let check = Check {
            outcome: outcome.clone(),
            headline: headline.clone(),
            summary: summary.unwrap_or_default(),
            issues,
            receipt: receipt_file.clone(),
            checked_ms: ms,
            checked_label,
            candidate_hash: crate::watch::content_hash(&pending.bytes),
            approved: false,
        };
        store.record(&pending.path, &pending.bytes, check)?;
        store.prune_receipts(KEEP_RECEIPTS);
        receipt_file
    };
    if outcome != store::PASS {
        let title = match outcome.as_str() {
            "FAIL" => format!("{} needs a look", name_of(&pending.path)),
            "INCOMPLETE" => format!("{} wasn't fully checked", name_of(&pending.path)),
            _ => format!("Couldn't check {}", name_of(&pending.path)),
        };
        // The first problem and its cell, when there is one.
        let first = notice.map(|n| format!(" {n}")).unwrap_or_default();
        let body = if receipt_file.is_some() {
            format!("{headline}{first} Open the receipt from the Attestory menu.")
        } else {
            format!("{headline}{first}")
        };
        let _ = app.notification().builder().title(title).body(body).show();
    }
    refresh(&app);
    Ok(())
}

#[tauri::command]
pub fn watch_status(app: AppHandle) -> WatchStatus {
    let settings = settings_path(&app).map(|p| load_settings(&p)).unwrap_or_default();
    let checker = app.state::<Checker>();
    let checking: Vec<String> = checker.pending.lock().unwrap().values().map(|p| p.path.clone()).collect();
    let store = checker.store.lock().unwrap();
    let mut workbooks: Vec<WorkbookStatus> = store
        .index
        .workbooks
        .iter()
        .map(|(path, entry)| WorkbookStatus {
            path: path.clone(),
            name: name_of(path),
            baseline_ms: entry.baseline_ms,
            needs_attention: entry.last.as_ref().is_some_and(|c| c.needs_attention()),
            last: entry.last.clone(),
        })
        .collect();
    workbooks.sort_by_key(|w| {
        (
            !w.needs_attention,
            std::cmp::Reverse(w.last.as_ref().map(|c| c.checked_ms).unwrap_or(0)),
            w.name.clone(),
        )
    });
    WatchStatus { watching: settings.watching(), quiet_seconds: settings.quiet().as_secs(), checking, workbooks }
}

#[tauri::command]
pub fn tray_summary(app: AppHandle) -> TraySummary {
    let settings = settings_path(&app).map(|p| load_settings(&p)).unwrap_or_default();
    let checker = app.state::<Checker>();
    let busy = checker.pending.lock().unwrap().values().map(|p| p.path.clone()).min();
    let store = checker.store.lock().unwrap();
    let (light, _) = store::status(&store.index, busy.as_deref(), settings.watching(), settings.folders.len());
    let latest = store::headline_check(&store.index);
    let label = match (light, latest) {
        (Light::Busy, _) => "Checking…".to_string(),
        (Light::Idle, _) if !settings.watching() => "Paused".to_string(),
        (_, Some((_, check))) => store::outcome_label(check).replacen(" (", " • ", 1).replace(')', ""),
        _ => "Watching".to_string(),
    };
    let path = busy.clone().or_else(|| latest.map(|(p, _)| p.clone()));
    let shown = latest.filter(|(p, _)| busy.is_none() || busy.as_ref() == Some(*p)).map(|(_, c)| c);
    TraySummary {
        light: match light {
            Light::Idle => "idle",
            Light::Busy => "busy",
            Light::Pass => "pass",
            Light::Fail => "fail",
        },
        label,
        name: path.as_deref().map(name_of),
        path,
        checked_ms: shown.map(|c| c.checked_ms),
        headline: shown.map(|c| c.headline.clone()).unwrap_or_default(),
        summary: shown.map(|c| c.summary.clone()).unwrap_or_default(),
        has_receipt: store::latest_receipt(&store.index).is_some(),
        can_approve: store::latest_attention(&store.index).is_some(),
        watching: settings.watching(),
        folders: settings.folders.iter().filter(|f| !f.paused).count(),
    }
}

/// The popover's buttons, which do what the tray menu does.
#[tauri::command]
pub fn tray_action(app: AppHandle, action: String) -> Result<(), String> {
    if let Some(popover) = app.get_webview_window("popover") {
        let _ = popover.hide();
    }
    match action.as_str() {
        "receipt" => open_latest_receipt(&app),
        "approve" => approve_latest(&app),
        "open" => {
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

#[tauri::command]
pub fn approve(app: AppHandle, path: String) -> Result<(), String> {
    approve_path(&app, &path)
}

#[tauri::command]
pub fn open_receipt(app: AppHandle, path: String) -> Result<(), String> {
    let checker = app.state::<Checker>();
    let file = {
        let store = checker.store.lock().unwrap();
        let receipt = store.entry(&path).and_then(|e| e.last.as_ref()?.receipt.clone());
        store.receipts_dir().join(receipt.ok_or("No receipt for this workbook yet.")?)
    };
    app.opener().open_path(file.to_string_lossy(), None::<&str>).map_err(|e| e.to_string())
}

#[tauri::command]
pub fn set_watching(app: AppHandle, watching: bool) -> Result<Settings, String> {
    let settings = update(&app, |mut s| {
        s.paused_all = !watching;
        s
    })?;
    app.state::<Checker>().send(Msg::Settings);
    Ok(settings)
}

#[tauri::command]
pub fn set_quiet_seconds(app: AppHandle, seconds: u64) -> Result<Settings, String> {
    let settings = update(&app, |mut s| {
        s.quiet_seconds = Some(seconds);
        s
    })?;
    app.state::<Checker>().send(Msg::Settings);
    Ok(settings)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::{with_folder, with_paused};

    #[test]
    fn only_unpaused_folders_and_no_hidden_subfolders_are_tracked() {
        let settings = with_paused(with_folder(with_folder(Settings::default(), "/a"), "/b"), "/b", true);
        assert!(is_tracked(&settings, Path::new("/a/M.xlsx")));
        assert!(is_tracked(&settings, Path::new("/a/sub/M.xlsx")));
        assert!(!is_tracked(&settings, Path::new("/a/.git/M.xlsx")));
        assert!(!is_tracked(&settings, Path::new("/b/M.xlsx")));
        assert!(!is_tracked(&settings, Path::new("/ab/M.xlsx")));
        assert!(!is_tracked(&settings, Path::new("/a/../c/M.xlsx")));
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
    fn receipt_names_are_safe_file_names() {
        assert_eq!(receipt_name("/w/Q4 Forecast (v2).xlsx", 7), "Q4_Forecast__v2_-7.html");
        assert_eq!(receipt_name("/w/../..xlsx", 7), "_-7.html");
        assert!(!receipt_name("C:\\a\\b/c<d>.xlsx", 1).contains(['<', '>', '/']));
    }
}
