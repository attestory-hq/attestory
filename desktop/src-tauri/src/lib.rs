//! Attestory desktop app.
//!
//! Checks workbooks open in Excel or Calc.
//! The checks run in the window, in
//! `web/attestory-core.mjs`, the same file the browser checker runs. This
//! side does what a web page can't: query the spreadsheet application,
//! tell which workbooks are in use (`desktop/watcher`, re-exported here as
//! `watch`), read them, keep the app's settings and reports in its private
//! storage, and live in the tray. `checker.rs` runs it all.
//! Nothing here uses the network.

pub mod active;
mod checker;
mod tray_art;
mod folder;
mod links;
mod show;
#[cfg(target_os = "macos")]
mod desktop_actions;
#[cfg(windows)]
#[path = "windows_login.rs"]
mod desktop_actions;
mod stream;
#[cfg(windows)]
#[path = "excel_windows.rs"]
mod excel;
#[cfg(target_os = "macos")]
#[path = "excel_macos.rs"]
mod excel;

#[cfg(target_os = "linux")]
#[path = "calc_linux.rs"]
mod excel;

pub mod store;
pub use attestory_watcher as watch;

use std::fs;
use std::path::{Path, PathBuf};

use serde::Serialize;
use serde_json::Value;
use tauri::image::Image;
use tauri::menu::{Menu, MenuItem, PredefinedMenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Manager, WindowEvent};
#[cfg(not(target_os = "linux"))]
use tauri::{WebviewUrl, WebviewWindowBuilder};

use checker::{Checker, Msg, TrayItems};
use watch::sources::distinct_locations;

/// Workbooks larger than this aren't read.
pub const MAX_WORKBOOK_BYTES: u64 = 200 * 1024 * 1024;

#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Settings {
    /// Where to look. `None`: the defaults, worked out at each start, so a
    /// OneDrive account added later is found.
    pub locations: Option<Vec<String>>,
    /// "Pause Checking" in the tray.
    pub paused_all: bool,
    /// How long saves must stop before a workbook is checked (default 3 s).
    pub quiet_seconds: Option<u64>,
    /// The first-run window was shown.
    pub welcomed: bool,
    pub alerts_muted: bool,
    pub private_alerts: bool,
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

impl Default for Settings {
    fn default() -> Self {
        Self {
            locations: None, paused_all: false, quiet_seconds: None, welcomed: false,
            alerts_muted: false, private_alerts: true, pinned: vec![],
            pinned_only_alerts: false, old_folders: vec![],
        }
    }
}

impl Settings {
    pub fn watching(&self) -> bool {
        !self.paused_all
    }

    /// Automatic settling is 300 ms. Explicit settings range from 2 seconds to 10 minutes.
    pub fn quiet(&self) -> std::time::Duration {
        self.quiet_seconds.map_or(std::time::Duration::from_millis(300), |seconds| {
            std::time::Duration::from_secs(seconds.clamp(2, 600))
        })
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
        alerts_muted: map.get("alerts_muted").and_then(Value::as_bool).unwrap_or(false),
        private_alerts: map.get("private_alerts").and_then(Value::as_bool).unwrap_or(true),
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
        return Err("Choose an Excel spreadsheet (.xlsx or .xlsm).".into());
    }
    let size = fs::metadata(path).map_err(|e| e.to_string())?.len();
    if size > MAX_WORKBOOK_BYTES {
        return Err("This spreadsheet is too large to check.".into());
    }
    fs::read(path).map_err(|e| e.to_string())
}

// ------------------------------------------------------------------ commands

/// Settings for the main window.
#[derive(Serialize)]
pub struct SettingsView {
    paused: bool,
    welcomed: bool,
    alerts_muted: bool,
    private_alerts: bool,
    /// windows, macos or linux.
    platform: &'static str,
    version: &'static str,
    /// When this version was built, in milliseconds since 1970.
    built: u64,
}

fn settings_view(settings: &Settings) -> SettingsView {
    SettingsView {
        paused: settings.paused_all,
        welcomed: settings.welcomed,
        alerts_muted: settings.alerts_muted,
        private_alerts: settings.private_alerts,
        platform: std::env::consts::OS,
        version: env!("CARGO_PKG_VERSION"),
        built: env!("ATTESTORY_BUILT_MS").parse().unwrap_or(0),
    }
}

fn changed(app: &AppHandle, change: impl FnOnce(Settings) -> Settings) -> Result<SettingsView, String> {
    let settings = update(app, change)?;
    app.state::<Checker>().send(Msg::Settings);
    Ok(settings_view(&settings))
}

#[tauri::command]
fn get_settings(app: AppHandle) -> Result<SettingsView, String> {
    Ok(settings_view(&load_settings(&settings_path(&app)?)))
}

/// The main window's size, as in tauri.conf.json, and setup's smaller one.
const MAIN_SIZE: (f64, f64) = (960.0, 720.0);
const SETUP_SIZE: (f64, f64) = (820.0, 540.0);

#[tauri::command]
fn set_preferences(app: AppHandle, welcomed: Option<bool>, alerts_muted: Option<bool>, private_alerts: Option<bool>) -> Result<SettingsView, String> {
    let first_run = !settings_path(&app).is_ok_and(|path| load_settings(&path).welcomed);
    let settings = update(&app, |mut s| {
        if let Some(value) = welcomed { s.welcomed = value; }
        if let Some(value) = alerts_muted { s.alerts_muted = value; }
        if let Some(value) = private_alerts { s.private_alerts = value; }
        s
    })?;
    // Setup is done: the window takes its own size again, set for setup at
    // start-up, so the list it opens on has room.
    if first_run && settings.welcomed {
        if let Some(main) = app.get_webview_window("main") {
            let _ = main.set_size(tauri::LogicalSize::new(MAIN_SIZE.0, MAIN_SIZE.1));
            let _ = main.center();
        }
    }
    Ok(settings_view(&settings))
}

#[tauri::command]
fn set_paused(app: AppHandle, paused: bool) -> Result<SettingsView, String> {
    changed(&app, |s| Settings { paused_all: paused, ..s })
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
fn prepare(app: &AppHandle) -> Result<(), String> {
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
    let (settings, migrated) = migrate_settings(load_settings(&path), &[]);
    if migrated {
        save_settings(&path, &settings)?;
    }
    Ok(())
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let discovery = std::sync::mpsc::channel::<Msg>();
    let sender = discovery.0.clone();
    tauri::Builder::default()
        // Launching Attestory again shows the running app instead of a second one.
        .plugin(tauri_plugin_single_instance::init(|app, _, _| show_main_window(app)))
        // The single-instance check runs first. Start the read-only query
        // before WebKit/WebView2 creates the main window.
        .plugin(tauri::plugin::Builder::<_, ()>::new("workbook-discovery")
            .setup(move |_, _| {
                checker::discover(sender);
                Ok(())
            }).build())
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_notification::init())
        .plugin(tauri_plugin_opener::init())
        .invoke_handler(tauri::generate_handler![
            get_settings,
            set_paused,
            set_preferences,
            folder::folder_action,
            folder::folder_bytes,
            folder::folder_copy,
            checker::pending_checks,
            checker::check_bytes,
            checker::inflate_entry,
            checker::finish_check,
            checker::active_status,
            checker::review_status,
            #[cfg(any(windows, target_os = "macos"))]
            desktop_actions::launch_at_login,
            #[cfg(any(windows, target_os = "macos"))]
            desktop_actions::can_launch_at_login,
            show::show_cell,
            checker::open_report,
            checker::tray_summary,
            checker::fit_popover,
            checker::tray_action,
            links::open_link
        ])
        .setup(move |app| {
            if let Err(e) = prepare(app.handle()) {
                eprintln!("Attestory: start-up housekeeping failed: {e}");
            }
            if settings_path(app.handle()).is_ok_and(|path| !load_settings(&path).welcomed) {
                if let Some(main) = app.get_webview_window("main") {
                    let _ = main.set_size(tauri::LogicalSize::new(SETUP_SIZE.0, SETUP_SIZE.1));
                    let _ = main.center();
                }
            }
            app.manage(checker::PopoverLayout::default());
            app.manage(Checker::new(app.handle())?);
            folder::start(app.handle());
            // Linux shows workbook rows in the native tray menu.
            #[cfg(not(target_os = "linux"))]
            WebviewWindowBuilder::new(app, "popover", WebviewUrl::App("popover.html".into()))
                .theme(Some(tauri::Theme::Light))
                .title("Attestory")
                .inner_size(380.0, 254.0)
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
                .icon_templated(Image::from_bytes(tray_art::initial())?)
                .menu(&menu)
                .show_menu_on_left_click(false)
                .on_menu_event(|app, event| {
                    let result = match event.id.as_ref() {
                        "open" => {
                            show_main_window(app);
                            Ok(())
                        }
                        #[cfg(target_os = "linux")]
                        id if id.starts_with("calc-row-") => {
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
            app.manage(TrayItems {
                report,
                pause,
                #[cfg(target_os = "linux")]
                menu,
                #[cfg(target_os = "linux")]
                rows: Default::default(),
            });
            let background = cfg!(any(windows, target_os = "macos")) && std::env::args().any(|a| a == "--background");
            if !cfg!(target_os = "linux") && !background {
                show_main_window(app.handle());
            }
            checker::start(app.handle(), cfg!(target_os = "linux"), discovery);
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
            #[cfg(not(target_os = "macos"))]
            let _ = (app, event);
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

    #[test]
    fn setup_gives_the_window_its_own_size_back() {
        let conf: Value = serde_json::from_str(include_str!("../tauri.conf.json")).unwrap();
        let main = &conf["app"]["windows"][0];
        assert_eq!((main["width"].as_f64(), main["height"].as_f64()), (Some(MAIN_SIZE.0), Some(MAIN_SIZE.1)));
        assert!(SETUP_SIZE.0 < MAIN_SIZE.0 && SETUP_SIZE.1 < MAIN_SIZE.1);
    }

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
        assert!(load_settings(&path).private_alerts);
        assert!(parse_settings("{}").private_alerts);
        assert!(parse_settings("invalid").private_alerts);
        assert!(!parse_settings(r#"{"private_alerts":false}"#).private_alerts);
        let settings = Settings {
            locations: Some(vec!["/a".into()]),
            paused_all: true,
            quiet_seconds: Some(12),
            welcomed: true,
            alerts_muted: true,
            private_alerts: true,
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
            assert_eq!(settings.quiet().as_millis(), 300);
            assert!(settings.old_folders.is_empty(), "{text}");
        }
        let settings = parse_settings("{\"quiet_seconds\": 45, \"welcomed\": true, \"future\": {\"x\": 1}}");
        assert_eq!((settings.quiet_seconds, settings.welcomed), (Some(45), true));
        assert_eq!(settings.quiet().as_secs(), 45);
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
