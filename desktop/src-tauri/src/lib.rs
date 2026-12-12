//! Attestory desktop app.
//!
//! Checks workbooks open in Excel, pins and agent requests. Linux uses
//! folder activity instead. The checks run in the window, in
//! `web/attestory-core.mjs`, the same file the browser checker runs. This
//! side does what a web page can't: watch the locations for file events,
//! tell which workbooks are in use (`desktop/watcher`, re-exported here as
//! `watch`), read them, keep the app's settings and reports in its private
//! storage, and live in the tray. `checker.rs` runs it all.
//! Nothing here uses the network.

pub mod active;
mod checker;
#[cfg(windows)]
#[path = "excel_windows.rs"]
mod excel;
#[cfg(target_os = "macos")]
#[path = "excel_macos.rs"]
mod excel;

const EXCEL_DISCOVERY: bool = cfg!(any(windows, target_os = "macos"));
pub mod store;
pub use attestory_watcher as watch;

use std::fs;
use std::path::{Path, PathBuf};

use serde::Serialize;
use serde_json::Value;
use tauri::image::Image;
use tauri::ipc::Response;
use tauri::menu::{Menu, MenuItem, PredefinedMenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Manager, WebviewUrl, WebviewWindowBuilder, WindowEvent};

use checker::{Checker, Msg, TrayItems};
use watch::sources::{default_locations, distinct_locations};

/// Workbooks larger than this aren't read.
pub const MAX_WORKBOOK_BYTES: u64 = 200 * 1024 * 1024;

#[derive(Clone, Debug, Default, PartialEq, Serialize)]
pub struct Settings {
    /// Where to look. `None`: the defaults, worked out at each start, so a
    /// OneDrive account added later is found.
    pub locations: Option<Vec<String>>,
    /// "Pause Checking" in the tray.
    pub paused_all: bool,
    /// How long saves must stop before a workbook is checked (default 30 s).
    pub quiet_seconds: Option<u64>,
    /// The first-run window was shown.
    pub welcomed: bool,
    /// Pinned workbooks: checked whenever they change, open or not, against
    /// the last version that passed.
    pub pinned: Vec<String>,
    /// "Only alert me about pinned workbooks": the tray colour and
    /// notifications follow pinned workbooks only.
    pub pinned_only_alerts: bool,
    /// The preview's tracked folders, read from an old settings file and
    /// added to the locations once.
    #[serde(skip)]
    pub old_folders: Vec<String>,
}

impl Settings {
    pub fn watching(&self) -> bool {
        !self.paused_all
    }

    /// The quiet period, between 2 seconds and 10 minutes.
    pub fn quiet(&self) -> std::time::Duration {
        std::time::Duration::from_secs(self.quiet_seconds.unwrap_or(30).clamp(2, 600))
    }
}

/// Read settings without ever failing: a field that is missing, of the
/// wrong type or unknown is left at its default, and a file that isn't JSON
/// gives the defaults. The preview's `folders` (tracked folders, each
/// `{path, paused}`) are kept aside to become locations.
pub fn parse_settings(text: &str) -> Settings {
    let Ok(Value::Object(map)) = serde_json::from_str::<Value>(text) else {
        return Settings::default();
    };
    let strings = |value: Option<&Value>| -> Option<Vec<String>> {
        Some(value?.as_array()?.iter().filter_map(|v| v.as_str().map(str::to_string)).collect())
    };
    let old_folders = map
        .get("folders")
        .and_then(|v| v.as_array())
        .map(|folders| {
            folders
                .iter()
                .filter(|f| !f.get("paused").and_then(Value::as_bool).unwrap_or(false))
                .filter_map(|f| f.get("path").and_then(Value::as_str).or_else(|| f.as_str()).map(str::to_string))
                .collect()
        })
        .unwrap_or_default();
    Settings {
        locations: strings(map.get("locations")),
        paused_all: map.get("paused_all").and_then(Value::as_bool).unwrap_or(false),
        quiet_seconds: map.get("quiet_seconds").and_then(Value::as_u64),
        welcomed: map.get("welcomed").and_then(Value::as_bool).unwrap_or(false),
        pinned: strings(map.get("pinned")).unwrap_or_default(),
        pinned_only_alerts: map.get("pinned_only_alerts").and_then(Value::as_bool).unwrap_or(false),
        old_folders,
    }
}

/// Settings live in the app's private data folder.
pub(crate) fn settings_path(app: &AppHandle) -> Result<PathBuf, String> {
    Ok(data_dir(app)?.join("settings.json"))
}

/// The app's data folder: `ATTESTORY_APP_DIR` if set (tests, and
/// `attestory notify` honours it too), else Tauri's app data folder for
/// io.github.attestory-hq.attestory: `%APPDATA%\io.github.attestory-hq.attestory`
/// on Windows, `~/Library/Application Support/io.github.attestory-hq.attestory`
/// on macOS, `$XDG_DATA_HOME` (or `~/.local/share`)`/io.github.attestory-hq.attestory`
/// on Linux.
pub(crate) fn data_dir(app: &AppHandle) -> Result<PathBuf, String> {
    match std::env::var_os("ATTESTORY_APP_DIR").filter(|v| !v.is_empty()) {
        Some(dir) => Ok(PathBuf::from(dir)),
        None => app.path().app_data_dir().map_err(|e| e.to_string()),
    }
}

pub fn load_settings(path: &Path) -> Settings {
    fs::read_to_string(path).map(|text| parse_settings(&text)).unwrap_or_default()
}

pub fn save_settings(path: &Path, settings: &Settings) -> Result<(), String> {
    if let Some(dir) = path.parent() {
        fs::create_dir_all(dir).map_err(|e| e.to_string())?;
    }
    let text = serde_json::to_string_pretty(settings).map_err(|e| e.to_string())?;
    // Write a temporary file and rename it, so a crash never leaves half a file.
    let partial = path.with_extension("json.partial");
    fs::write(&partial, text).map_err(|e| e.to_string())?;
    fs::rename(&partial, path).map_err(|e| e.to_string())
}

/// The locations to watch: the user's list, or the defaults.
pub fn locations_of(settings: &Settings, defaults: &[PathBuf]) -> Vec<PathBuf> {
    match &settings.locations {
        Some(list) => distinct_locations(list.iter().map(PathBuf::from).collect()),
        None => defaults.to_vec(),
    }
}

/// The preview's tracked folders become locations, next to the defaults, once.
pub fn migrate_settings(mut settings: Settings, defaults: &[PathBuf]) -> (Settings, bool) {
    if settings.old_folders.is_empty() {
        return (settings, false);
    }
    let mut list: Vec<PathBuf> = locations_of(&settings, defaults);
    list.extend(settings.old_folders.drain(..).map(PathBuf::from));
    settings.locations = Some(distinct_locations(list).iter().map(|p| p.to_string_lossy().into_owned()).collect());
    (settings, true)
}

pub fn with_location(settings: Settings, defaults: &[PathBuf], path: &str) -> Settings {
    let mut list = locations_of(&settings, defaults);
    list.push(PathBuf::from(path));
    Settings { locations: Some(strings_of(distinct_locations(list))), ..settings }
}

pub fn without_location(settings: Settings, defaults: &[PathBuf], path: &str) -> Settings {
    let list: Vec<PathBuf> = locations_of(&settings, defaults).into_iter().filter(|p| p != Path::new(path)).collect();
    Settings { locations: Some(strings_of(list)), ..settings }
}

/// Pin a workbook (once).
pub fn with_pin(settings: Settings, path: &str) -> Settings {
    let mut pinned = settings.pinned.clone();
    if !pinned.iter().any(|p| p == path) {
        pinned.push(path.to_string());
    }
    Settings { pinned, ..settings }
}

pub fn without_pin(settings: Settings, path: &str) -> Settings {
    let pinned = settings.pinned.iter().filter(|p| *p != path).cloned().collect();
    Settings { pinned, ..settings }
}

/// A pinned workbook was renamed: the pin follows it.
pub fn with_pin_moved(settings: Settings, from: &str, to: &str) -> Settings {
    let pinned = settings.pinned.iter().map(|p| if p == from { to.to_string() } else { p.clone() }).collect();
    Settings { pinned, ..settings }
}

/// What the app was asked to do when launched, or launched again: from the
/// command line, or from a file manager's menu.
#[derive(Debug, PartialEq)]
pub enum LaunchAction {
    /// `--pin <path>`: pin the workbook.
    Pin(PathBuf),
    /// `--check <path>`: check the workbook now and show the report.
    Check(PathBuf),
}

/// `--pin <path>` and `--check <path>`, any number of them, in order. A path
/// that isn't absolute is taken from `cwd`. Anything else is ignored.
pub fn parse_launch_args(args: &[String], cwd: &Path) -> Vec<LaunchAction> {
    let mut actions = Vec::new();
    let mut words = args.iter();
    while let Some(word) = words.next() {
        let (flag, inline) = match word.split_once('=') {
            Some((flag, value)) => (flag, Some(value.to_string())),
            None => (word.as_str(), None),
        };
        if flag != "--pin" && flag != "--check" {
            continue;
        }
        let Some(value) = inline.or_else(|| words.next().cloned()).filter(|v| !v.is_empty()) else { continue };
        let path = Path::new(&value);
        let path = if path.is_absolute() { path.to_path_buf() } else { cwd.join(path) };
        actions.push(if flag == "--pin" { LaunchAction::Pin(path) } else { LaunchAction::Check(path) });
    }
    actions
}

fn strings_of(paths: Vec<PathBuf>) -> Vec<String> {
    paths.into_iter().map(|p| p.to_string_lossy().into_owned()).collect()
}

/// The default locations on this computer.
pub(crate) fn defaults(app: &AppHandle) -> Vec<PathBuf> {
    if EXCEL_DISCOVERY { return Vec::new(); }
    let paths = app.path();
    let home = paths.home_dir().ok();
    // As the system names them (a folder redirected into OneDrive is found
    // there), or else by their usual names in the home folder.
    let known: Vec<PathBuf> = [
        (paths.desktop_dir(), "Desktop"),
        (paths.document_dir(), "Documents"),
        (paths.download_dir(), "Downloads"),
    ]
    .into_iter()
    .filter_map(|(dir, name)| dir.ok().or_else(|| home.as_ref().map(|h| h.join(name))))
    .collect();
    default_locations(&known, home.as_deref(), |name| std::env::var(name).ok())
}

pub(crate) fn update(app: &AppHandle, change: impl FnOnce(Settings) -> Settings) -> Result<Settings, String> {
    let path = settings_path(app)?;
    let settings = change(load_settings(&path));
    save_settings(&path, &settings)?;
    Ok(settings)
}

// ------------------------------------------------------------------ workbooks

pub use attestory_watcher::is_workbook;

pub fn read_workbook_file(path: &Path) -> Result<Vec<u8>, String> {
    if !is_workbook(path) {
        return Err("Choose an Excel workbook (.xlsx or .xlsm).".into());
    }
    let size = fs::metadata(path).map_err(|e| e.to_string())?.len();
    if size > MAX_WORKBOOK_BYTES {
        return Err("This workbook is too large to check.".into());
    }
    fs::read(path).map_err(|e| e.to_string())
}

// ------------------------------------------------------------------ commands

/// What the window and the first-run window show about settings.
#[derive(Serialize)]
pub struct SettingsView {
    locations: Vec<String>,
    /// The user hasn't changed the list.
    defaults: bool,
    /// Locations that aren't there now.
    missing: Vec<String>,
    paused: bool,
    quiet_seconds: u64,
    pinned_only_alerts: bool,
    /// windows, macos or linux.
    platform: &'static str,
}

fn settings_view(app: &AppHandle, settings: &Settings) -> SettingsView {
    let locations = if EXCEL_DISCOVERY { Vec::new() } else { strings_of(locations_of(settings, &defaults(app))) };
    let missing = locations.iter().filter(|p| !Path::new(p).is_dir()).cloned().collect();
    SettingsView {
        locations,
        defaults: settings.locations.is_none(),
        missing,
        paused: settings.paused_all,
        quiet_seconds: settings.quiet().as_secs(),
        pinned_only_alerts: settings.pinned_only_alerts,
        platform: std::env::consts::OS,
    }
}

fn changed(app: &AppHandle, change: impl FnOnce(Settings) -> Settings) -> Result<SettingsView, String> {
    let settings = update(app, change)?;
    app.state::<Checker>().send(Msg::Settings);
    Ok(settings_view(app, &settings))
}

#[tauri::command]
fn get_settings(app: AppHandle) -> Result<SettingsView, String> {
    Ok(settings_view(&app, &load_settings(&settings_path(&app)?)))
}

#[tauri::command]
fn add_location(app: AppHandle, path: String) -> Result<SettingsView, String> {
    if !Path::new(&path).is_dir() {
        return Err("That isn't a folder.".into());
    }
    let defaults = defaults(&app);
    changed(&app, |s| with_location(s, &defaults, &path))
}

#[tauri::command]
fn remove_location(app: AppHandle, path: String) -> Result<SettingsView, String> {
    let defaults = defaults(&app);
    changed(&app, |s| without_location(s, &defaults, &path))
}

#[tauri::command]
fn reset_locations(app: AppHandle) -> Result<SettingsView, String> {
    changed(&app, |s| Settings { locations: None, ..s })
}

#[tauri::command]
fn set_paused(app: AppHandle, paused: bool) -> Result<SettingsView, String> {
    changed(&app, |s| Settings { paused_all: paused, ..s })
}

#[tauri::command]
fn set_quiet_seconds(app: AppHandle, seconds: u64) -> Result<SettingsView, String> {
    changed(&app, |s| Settings { quiet_seconds: Some(seconds), ..s })
}

#[tauri::command]
fn set_pinned_only_alerts(app: AppHandle, on: bool) -> Result<SettingsView, String> {
    let view = changed(&app, |s| Settings { pinned_only_alerts: on, ..s })?;
    checker::refresh(&app);
    Ok(view)
}

/// Do what a launch asked for: pin, or check and show the report.
fn launched(app: &AppHandle, args: &[String], cwd: &Path) {
    for action in parse_launch_args(args, cwd) {
        let result = match &action {
            LaunchAction::Pin(path) => checker::pin_path(app, path).map(|()| {
                use tauri_plugin_notification::NotificationExt;
                let name = path.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default();
                let _ = app
                    .notification()
                    .builder()
                    .title(format!("Pinned {name}"))
                    .body("Attestory checks it whenever it changes, against the last version that passed.")
                    .show();
            }),
            LaunchAction::Check(path) => checker::open_check(app, path),
        };
        if let Err(error) = result {
            eprintln!("Attestory: {action:?}: {error}");
            use tauri_plugin_notification::NotificationExt;
            let _ = app.notification().builder().title("Attestory").body(error).show();
        }
    }
}

/// The workbook's bytes, for a check the user starts in the window.
#[tauri::command]
fn read_workbook(path: String) -> Result<Response, String> {
    read_workbook_file(Path::new(&path)).map(Response::new)
}

/// The first-run window's notification button: a first notification, which
/// is what makes macOS ask whether Attestory may show them.
#[tauri::command]
fn try_notification(app: AppHandle) -> Result<(), String> {
    use tauri_plugin_notification::NotificationExt;
    app.notification()
        .builder()
        .title("Attestory")
        .body("Notifications are on. Attestory tells you here when a save brings a new problem.")
        .show()
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn close_welcome(app: AppHandle) {
    if let Some(window) = app.get_webview_window("welcome") {
        let _ = window.close();
    }
}

pub(crate) fn show_main_window(app: &AppHandle) {
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.show();
        let _ = window.unminimize();
        let _ = window.set_focus();
    }
}

/// Whether the tray icon was created. Without one (some Linux desktops),
/// the window shows at start-up and closing it quits, instead of hiding the
/// app where no one can reach it.
struct HasTray(bool);

/// Start-up housekeeping, before anything is watched: the preview's files
/// migrated, leftover session copies deleted, old settings brought over.
fn prepare(app: &AppHandle) -> Result<Settings, String> {
    let store = store::Store::open(&data_dir(app)?);
    let migrated = store.migrate();
    if migrated.reports > 0 || migrated.removed_old_folder {
        eprintln!("Attestory: moved {} receipts to reports and removed the preview's baselines", migrated.reports);
    }
    let leftovers = store.clear_leftovers();
    if leftovers > 0 {
        eprintln!("Attestory: deleted {leftovers} session copies left from the last run");
    }
    let path = settings_path(app)?;
    let (settings, migrated) = migrate_settings(load_settings(&path), &defaults(app));
    if migrated {
        save_settings(&path, &settings)?;
    }
    Ok(settings)
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        // Launching Attestory again shows the running app instead of a second one.
        // Launching Attestory again (from a file manager's menu, say) passes
        // its arguments here: --pin and --check.
        .plugin(tauri_plugin_single_instance::init(|app, args, cwd| {
            let actions = parse_launch_args(&args, Path::new(&cwd));
            if actions.is_empty() {
                show_main_window(app);
            }
            launched(app, &args, Path::new(&cwd));
        }))
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_notification::init())
        .plugin(tauri_plugin_opener::init())
        .invoke_handler(tauri::generate_handler![
            get_settings,
            add_location,
            remove_location,
            reset_locations,
            set_paused,
            set_quiet_seconds,
            set_pinned_only_alerts,
            read_workbook,
            try_notification,
            close_welcome,
            checker::pending_checks,
            checker::check_bytes,
            checker::finish_check,
            checker::active_status,
            checker::open_report,
            checker::tray_summary,
            checker::tray_action,
            checker::pin,
            checker::unpin,
            checker::reset_baseline,
            checker::take_check_request
        ])
        .setup(|app| {
            let settings = prepare(app.handle()).unwrap_or_else(|e| {
                eprintln!("Attestory: start-up housekeeping failed: {e}");
                Settings::default()
            });
            app.manage(Checker::new(app.handle())?);
            WebviewWindowBuilder::new(app, "popover", WebviewUrl::App("popover.html".into()))
                .title("Attestory")
                .inner_size(380.0, 380.0)
                .resizable(false)
                .decorations(false)
                .always_on_top(true)
                .skip_taskbar(true)
                .visible(false)
                .build()?;
            let open = MenuItem::with_id(app, "open", "Open Attestory", true, None::<&str>)?;
            let report = MenuItem::with_id(app, "report", "Open Latest Report", false, None::<&str>)?;
            let pause = MenuItem::with_id(app, "pause", "Pause Checking", true, None::<&str>)?;
            let quit = MenuItem::with_id(app, "quit", "Quit Attestory", true, None::<&str>)?;
            let separator = PredefinedMenuItem::separator(app)?;
            let menu = Menu::with_items(app, &[&open, &report, &separator, &pause, &quit])?;
            let tray = TrayIconBuilder::with_id("main")
                .tooltip("Attestory")
                .icon(Image::from_bytes(include_bytes!("../icons/tray/idle.png"))?)
                .menu(&menu)
                .show_menu_on_left_click(false)
                .on_menu_event(|app, event| {
                    let result = match event.id.as_ref() {
                        "open" => {
                            show_main_window(app);
                            Ok(())
                        }
                        "report" => checker::open_latest_report(app),
                        "pause" => checker::toggle_paused(app),
                        "quit" => {
                            app.exit(0);
                            Ok(())
                        }
                        _ => Ok(()),
                    };
                    if let Err(error) = result {
                        eprintln!("Attestory: {error}");
                    }
                })
                // Left-click shows the popover; right-click the menu.
                // (Linux tray icons only have the menu.)
                .on_tray_icon_event(|tray, event| {
                    if let TrayIconEvent::Click {
                        button: MouseButton::Left,
                        button_state: MouseButtonState::Up,
                        rect,
                        ..
                    } = event
                    {
                        let app = tray.app_handle();
                        let scale = app
                            .get_webview_window("popover")
                            .and_then(|w| w.scale_factor().ok())
                            .unwrap_or(1.0);
                        let position = rect.position.to_physical::<f64>(scale);
                        let size = rect.size.to_physical::<f64>(scale);
                        checker::toggle_popover(app, (position.x, position.y, size.width, size.height));
                    }
                })
                .build(app);
            if let Err(error) = &tray {
                eprintln!("Attestory: no tray icon ({error}); the window stays open and closing it quits.");
                show_main_window(app.handle());
            }
            app.manage(HasTray(tray.is_ok()));
            app.manage(TrayItems { report, pause });
            let args: Vec<String> = std::env::args().skip(1).collect();
            let cwd = std::env::current_dir().unwrap_or_default();
            if EXCEL_DISCOVERY {
                if parse_launch_args(&args, &cwd).is_empty() {
                    show_main_window(app.handle());
                }
            } else if !settings.welcomed {
                WebviewWindowBuilder::new(app, "welcome", WebviewUrl::App("welcome.html".into()))
                    .title("Welcome to Attestory")
                    .inner_size(520.0, 600.0)
                    .resizable(true)
                    .center()
                    .build()?;
                // Shown once, however it's closed.
                update(app.handle(), |s| Settings { welcomed: true, ..s })?;
            }
            checker::start(app.handle());
            // Launched with --pin or --check.
            launched(app.handle(), &args, &cwd);
            Ok(())
        })
        // Closing the window keeps Attestory running in the tray / menu bar.
        .on_window_event(|window, event| {
            // The popover closes when you click anywhere else.
            if window.label() == "popover" {
                if let WindowEvent::Focused(false) = event {
                    let _ = window.hide();
                }
                return;
            }
            if window.label() != "main" {
                return;
            }
            if let WindowEvent::CloseRequested { api, .. } = event {
                if window.app_handle().state::<HasTray>().0 {
                    let _ = window.hide();
                    api.prevent_close();
                }
            }
        })
        .build(tauri::generate_context!())
        .expect("error while starting Attestory")
        .run(|app, event| {
            // Quitting: `attestory notify` mustn't think anyone reads the inbox.
            if let tauri::RunEvent::Exit = event {
                if let Ok(dir) = data_dir(app) {
                    let _ = fs::remove_file(dir.join(checker::HEARTBEAT_FILE));
                }
            }
            // macOS: the window starts hidden, so clicking the Dock icon with
            // no window showing opens it.
            #[cfg(target_os = "macos")]
            if let tauri::RunEvent::Reopen { has_visible_windows: false, .. } = event {
                show_main_window(app);
            }
        });
}

#[cfg(test)]
mod tests {
    use super::*;

    fn temp_dir(name: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!("attestory-desktop-test-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        dir
    }

    #[test]
    fn settings_round_trip_and_missing_file_is_default() {
        let dir = temp_dir("settings");
        let path = dir.join("nested").join("settings.json");
        assert_eq!(load_settings(&path), Settings::default());
        let settings = Settings {
            locations: Some(vec!["/a".into()]),
            paused_all: true,
            quiet_seconds: Some(12),
            welcomed: true,
            pinned: vec!["/w/Budget.xlsx".into()],
            pinned_only_alerts: true,
            old_folders: vec![],
        };
        save_settings(&path, &settings).unwrap();
        assert_eq!(load_settings(&path), settings);
        assert!(!path.with_extension("json.partial").exists());
    }

    #[test]
    fn broken_and_odd_settings_files_never_fail() {
        for text in ["", "not json", "[]", "null", "{\"paused_all\": \"yes\", \"quiet_seconds\": -4, \"locations\": 7}", "{\"folders\": 3}", "{\"folders\": [1, null, {}]}"] {
            let settings = parse_settings(text);
            assert_eq!((settings.paused_all, settings.locations.clone(), settings.quiet_seconds), (false, None, None), "{text}");
            assert!(settings.old_folders.is_empty(), "{text}");
        }
        let settings = parse_settings("{\"quiet_seconds\": 45, \"welcomed\": true, \"future\": {\"x\": 1}}");
        assert_eq!((settings.quiet_seconds, settings.welcomed), (Some(45), true));
    }

    #[test]
    fn the_previews_tracked_folders_become_locations_once() {
        let old = r#"{"folders": [{"path": "/work/models", "paused": false}, {"path": "/work/old", "paused": true},
                      {"path": "/home/u/Documents/Team"}], "paused_all": false, "quiet_seconds": 20}"#;
        let settings = parse_settings(old);
        assert_eq!(settings.old_folders, vec!["/work/models", "/home/u/Documents/Team"]);
        assert_eq!(settings.quiet_seconds, Some(20));
        let defaults = vec![PathBuf::from("/home/u/Desktop"), PathBuf::from("/home/u/Documents")];
        let (migrated, changed) = migrate_settings(settings, &defaults);
        assert!(changed);
        // A folder inside a default location adds nothing; a paused one is left out.
        let paths: Vec<_> = migrated.locations.as_ref().unwrap().iter().map(PathBuf::from).collect();
        assert_eq!(paths, vec![defaults[0].clone(), defaults[1].clone(), PathBuf::from("/work/models")]);
        // Saved and read again: nothing left to migrate.
        let again = parse_settings(&serde_json::to_string(&migrated).unwrap());
        assert!(again.old_folders.is_empty());
        assert!(!migrate_settings(again, &defaults).1);
    }

    #[test]
    fn locations_are_the_defaults_until_changed() {
        let defaults = vec![PathBuf::from("/u/Desktop"), PathBuf::from("/u/Documents")];
        let s = Settings::default();
        assert_eq!(locations_of(&s, &defaults), defaults);
        let s = with_location(s, &defaults, "/data/Models");
        assert_eq!(s.locations.as_ref().unwrap().len(), 3);
        let s = with_location(s, &defaults, "/data/Models/2026");
        assert_eq!(s.locations.as_ref().unwrap().len(), 3, "inside a location already");
        let s = without_location(s, &defaults, "/u/Desktop");
        assert_eq!(locations_of(&s, &defaults), vec![PathBuf::from("/u/Documents"), PathBuf::from("/data/Models")]);
    }

    #[test]
    fn pins_are_kept_once_removed_and_follow_a_rename() {
        let dir = temp_dir("pins");
        let path = dir.join("settings.json");
        let s = with_pin(with_pin(Settings::default(), "/w/A.xlsx"), "/w/A.xlsx");
        let s = with_pin(s, "/w/B.xlsx");
        assert_eq!(s.pinned, vec!["/w/A.xlsx", "/w/B.xlsx"]);
        assert!(!s.pinned_only_alerts, "off by default");
        save_settings(&path, &s).unwrap();
        let s = load_settings(&path);
        assert_eq!(s.pinned, vec!["/w/A.xlsx", "/w/B.xlsx"], "kept across restarts");
        let s = with_pin_moved(s, "/w/A.xlsx", "/w/A 2027.xlsx");
        assert_eq!(s.pinned, vec!["/w/A 2027.xlsx", "/w/B.xlsx"]);
        let s = without_pin(s, "/w/B.xlsx");
        save_settings(&path, &s).unwrap();
        assert_eq!(load_settings(&path).pinned, vec!["/w/A 2027.xlsx"]);
        // Odd values don't break the file.
        let odd = parse_settings(r#"{"pinned": [1, "/w/C.xlsx", null], "pinned_only_alerts": "yes"}"#);
        assert_eq!((odd.pinned, odd.pinned_only_alerts), (vec!["/w/C.xlsx".to_string()], false));
    }

    #[test]
    fn pin_and_check_arguments_are_read_from_a_launch() {
        let cwd = Path::new("/home/u/Documents");
        let args = |list: &[&str]| list.iter().map(|s| s.to_string()).collect::<Vec<_>>();
        let abs = if cfg!(windows) { "C:\\w\\Budget.xlsx" } else { "/w/Budget.xlsx" };
        assert_eq!(
            parse_launch_args(&args(&["attestory", "--pin", abs, "--check", "Model.xlsx", "--check=Other.xlsx"]), cwd),
            vec![
                LaunchAction::Pin(PathBuf::from(abs)),
                LaunchAction::Check(cwd.join("Model.xlsx")),
                LaunchAction::Check(cwd.join("Other.xlsx")),
            ]
        );
        assert!(parse_launch_args(&args(&["attestory"]), cwd).is_empty());
        assert!(parse_launch_args(&args(&["--pin"]), cwd).is_empty(), "no path");
        assert!(parse_launch_args(&args(&["--pin="]), cwd).is_empty());
        assert!(parse_launch_args(&args(&["--verbose", "x.xlsx", "-psn_0_12345"]), cwd).is_empty(), "other words ignored");
    }

    #[test]
    fn only_workbooks_are_read() {
        let dir = temp_dir("read");
        fs::write(dir.join("Model.xlsx"), b"bytes").unwrap();
        fs::write(dir.join("secret.txt"), b"no").unwrap();
        assert_eq!(read_workbook_file(&dir.join("Model.xlsx")).unwrap(), b"bytes");
        assert!(read_workbook_file(&dir.join("secret.txt")).is_err());
        assert!(read_workbook_file(&dir.join("~$Model.xlsx")).is_err());
    }
}
