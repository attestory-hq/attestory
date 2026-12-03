//! Attestory desktop app.
//!
//! The checks themselves run in the window, in `web/attestory-core.mjs`, the
//! same file the browser checker runs. This side only does what a web page
//! can't: keep the app's settings in its private storage, list the workbooks
//! in tracked folders, read a workbook the user chose, and live in the tray.
//! Nothing here uses the network.

use std::fs;
use std::path::{Path, PathBuf};
use std::time::UNIX_EPOCH;

use serde::{Deserialize, Serialize};
use tauri::ipc::Response;
use tauri::menu::{Menu, MenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Manager, WindowEvent};

/// Workbooks larger than this aren't read.
const MAX_WORKBOOK_BYTES: u64 = 200 * 1024 * 1024;
/// How deep and how many workbooks a folder scan goes.
const MAX_SCAN_DEPTH: usize = 8;
const MAX_SCAN_WORKBOOKS: usize = 2_000;

#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
pub struct Settings {
    #[serde(default)]
    pub folders: Vec<Folder>,
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Folder {
    pub path: String,
    #[serde(default)]
    pub paused: bool,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Workbook {
    pub path: String,
    pub name: String,
    pub folder: String,
    /// Last modified, in milliseconds since 1970.
    pub modified: u64,
}

// ------------------------------------------------------------------ settings

/// Settings live in the app's private data folder, never in tracked folders.
fn settings_path(app: &AppHandle) -> Result<PathBuf, String> {
    let dir = app.path().app_data_dir().map_err(|e| e.to_string())?;
    Ok(dir.join("settings.json"))
}

pub fn load_settings(path: &Path) -> Settings {
    fs::read_to_string(path)
        .ok()
        .and_then(|text| serde_json::from_str(&text).ok())
        .unwrap_or_default()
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

pub fn with_folder(mut settings: Settings, path: &str) -> Settings {
    if !settings.folders.iter().any(|f| f.path == path) {
        settings.folders.push(Folder { path: path.to_string(), paused: false });
    }
    settings
}

pub fn without_folder(mut settings: Settings, path: &str) -> Settings {
    settings.folders.retain(|f| f.path != path);
    settings
}

pub fn with_paused(mut settings: Settings, path: &str, paused: bool) -> Settings {
    for folder in settings.folders.iter_mut().filter(|f| f.path == path) {
        folder.paused = paused;
    }
    settings
}

fn update(app: &AppHandle, change: impl FnOnce(Settings) -> Settings) -> Result<Settings, String> {
    let path = settings_path(app)?;
    let settings = change(load_settings(&path));
    save_settings(&path, &settings)?;
    Ok(settings)
}

// ------------------------------------------------------------------ workbooks

/// A workbook Excel saves, and not one of its temporary or lock files.
pub fn is_workbook(path: &Path) -> bool {
    let name = path.file_name().and_then(|n| n.to_str()).unwrap_or("");
    let lower = name.to_ascii_lowercase();
    !name.starts_with("~$")
        && !name.starts_with('.')
        && (lower.ends_with(".xlsx") || lower.ends_with(".xlsm"))
}

/// Workbooks in the folders that aren't paused, newest first.
pub fn scan(settings: &Settings) -> Vec<Workbook> {
    let mut found = Vec::new();
    for folder in settings.folders.iter().filter(|f| !f.paused) {
        walk(Path::new(&folder.path), &folder.path, 0, &mut found);
    }
    found.sort_by(|a, b| b.modified.cmp(&a.modified).then(a.path.cmp(&b.path)));
    found.truncate(MAX_SCAN_WORKBOOKS);
    found
}

fn walk(dir: &Path, folder: &str, depth: usize, found: &mut Vec<Workbook>) {
    if depth > MAX_SCAN_DEPTH || found.len() >= MAX_SCAN_WORKBOOKS {
        return;
    }
    let Ok(entries) = fs::read_dir(dir) else { return };
    for entry in entries.flatten() {
        let path = entry.path();
        let Ok(kind) = entry.file_type() else { continue };
        let hidden = entry.file_name().to_string_lossy().starts_with('.');
        if kind.is_dir() && !hidden {
            walk(&path, folder, depth + 1, found);
        } else if kind.is_file() && is_workbook(&path) {
            let modified = entry
                .metadata()
                .and_then(|m| m.modified())
                .ok()
                .and_then(|t| t.duration_since(UNIX_EPOCH).ok())
                .map(|d| d.as_millis() as u64)
                .unwrap_or(0);
            found.push(Workbook {
                path: path.to_string_lossy().into_owned(),
                name: entry.file_name().to_string_lossy().into_owned(),
                folder: folder.to_string(),
                modified,
            });
        }
    }
}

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

#[tauri::command]
fn get_settings(app: AppHandle) -> Result<Settings, String> {
    Ok(load_settings(&settings_path(&app)?))
}

#[tauri::command]
fn add_folder(app: AppHandle, path: String) -> Result<Settings, String> {
    if !Path::new(&path).is_dir() {
        return Err("That isn't a folder.".into());
    }
    update(&app, |s| with_folder(s, &path))
}

#[tauri::command]
fn remove_folder(app: AppHandle, path: String) -> Result<Settings, String> {
    update(&app, |s| without_folder(s, &path))
}

#[tauri::command]
fn set_paused(app: AppHandle, path: String, paused: bool) -> Result<Settings, String> {
    update(&app, |s| with_paused(s, &path, paused))
}

#[tauri::command]
fn list_workbooks(app: AppHandle) -> Result<Vec<Workbook>, String> {
    Ok(scan(&load_settings(&settings_path(&app)?)))
}

/// The workbook's bytes, for the checks that run in the window.
#[tauri::command]
fn read_workbook(path: String) -> Result<Response, String> {
    read_workbook_file(Path::new(&path)).map(Response::new)
}

fn show_main_window(app: &AppHandle) {
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.show();
        let _ = window.unminimize();
        let _ = window.set_focus();
    }
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .invoke_handler(tauri::generate_handler![
            get_settings,
            add_folder,
            remove_folder,
            set_paused,
            list_workbooks,
            read_workbook
        ])
        .setup(|app| {
            let open = MenuItem::with_id(app, "open", "Open Attestory", true, None::<&str>)?;
            let quit = MenuItem::with_id(app, "quit", "Quit Attestory", true, None::<&str>)?;
            let menu = Menu::with_items(app, &[&open, &quit])?;
            let mut tray = TrayIconBuilder::with_id("main")
                .tooltip("Attestory")
                .menu(&menu)
                .show_menu_on_left_click(false)
                .on_menu_event(|app, event| match event.id.as_ref() {
                    "open" => show_main_window(app),
                    "quit" => app.exit(0),
                    _ => {}
                })
                .on_tray_icon_event(|tray, event| {
                    if let TrayIconEvent::Click {
                        button: MouseButton::Left,
                        button_state: MouseButtonState::Up,
                        ..
                    } = event
                    {
                        show_main_window(tray.app_handle());
                    }
                });
            if let Some(icon) = app.default_window_icon() {
                tray = tray.icon(icon.clone());
            }
            tray.build(app)?;
            Ok(())
        })
        // Closing the window keeps Attestory running in the tray / menu bar.
        .on_window_event(|window, event| {
            if let WindowEvent::CloseRequested { api, .. } = event {
                let _ = window.hide();
                api.prevent_close();
            }
        })
        .run(tauri::generate_context!())
        .expect("error while running Attestory");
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
    fn settings_round_trip_and_missing_file_is_empty() {
        let dir = temp_dir("settings");
        let path = dir.join("nested").join("settings.json");
        assert_eq!(load_settings(&path), Settings::default());
        let settings = with_paused(with_folder(Settings::default(), "/a"), "/a", true);
        save_settings(&path, &settings).unwrap();
        assert_eq!(load_settings(&path), settings);
        assert!(!path.with_extension("json.partial").exists());
    }

    #[test]
    fn folders_are_added_once_and_removed() {
        let settings = with_folder(with_folder(Settings::default(), "/a"), "/a");
        assert_eq!(settings.folders.len(), 1);
        let settings = without_folder(with_folder(settings, "/b"), "/a");
        assert_eq!(settings.folders, vec![Folder { path: "/b".into(), paused: false }]);
    }

    #[test]
    fn scan_finds_workbooks_and_skips_temporary_hidden_and_paused() {
        let dir = temp_dir("scan");
        for name in ["Model.xlsx", "Macro.XLSM", "~$Model.xlsx", ".hidden.xlsx", "notes.txt"] {
            fs::write(dir.join(name), b"x").unwrap();
        }
        fs::create_dir_all(dir.join("sub")).unwrap();
        fs::write(dir.join("sub").join("Deep.xlsx"), b"x").unwrap();
        fs::create_dir_all(dir.join(".git")).unwrap();
        fs::write(dir.join(".git").join("Hidden.xlsx"), b"x").unwrap();
        let folder = dir.to_string_lossy().into_owned();

        let mut names: Vec<String> = scan(&with_folder(Settings::default(), &folder))
            .into_iter()
            .map(|w| w.name)
            .collect();
        names.sort();
        assert_eq!(names, vec!["Deep.xlsx", "Macro.XLSM", "Model.xlsx"]);

        let paused = with_paused(with_folder(Settings::default(), &folder), &folder, true);
        assert!(scan(&paused).is_empty());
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
