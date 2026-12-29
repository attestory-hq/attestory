//! "Show in Excel". The window names a spreadsheet by its ID and a cell,
//! never by a path: this side holds the paths, and only a spreadsheet in the
//! watched folder or open in Excel can be shown. A closed one is opened the
//! system's normal way. Attestory then selects one cell, and nothing else:
//! it never unhides, edits, saves or enables anything.
use sha2::{Digest, Sha256};
use std::path::{Path, PathBuf};
use tauri::{AppHandle, WebviewWindow};

/// What selecting the cell came to.
#[derive(Debug, PartialEq)]
pub enum Selection {
    Selected,
    /// The sheet is hidden. It stays hidden.
    Hidden,
    /// The sheet is "very hidden": Excel's Unhide doesn't list it.
    VeryHidden,
    /// Excel didn't list the spreadsheet, or couldn't select the cell:
    /// Protected View, a busy Excel, a dialog or an edit in progress.
    Missing,
}

/// An open spreadsheet's ID: a digest of its path, so the window holds no
/// path to send back.
pub fn file_id(path: &Path) -> String {
    Sha256::digest(path.to_string_lossy().as_bytes())
        .iter()
        .take(16)
        .map(|b| format!("{b:02x}"))
        .collect()
}

/// The open spreadsheet with this ID, if there is one. Anything else the
/// window sends, a path included, finds nothing.
pub fn open_by_id(open: impl IntoIterator<Item = PathBuf>, id: &str) -> Option<PathBuf> {
    open.into_iter().find(|path| file_id(path) == id)
}

/// LBO!F57, or 'Cash flow'!F57, as Excel writes it.
pub fn address(sheet: &str, cell: &str) -> String {
    if sheet.chars().all(|c| c.is_alphanumeric() || c == '_') && !sheet.starts_with(|c: char| c.is_ascii_digit()) {
        format!("{sheet}!{cell}")
    } else {
        format!("'{}'!{cell}", sheet.replace('\'', "''"))
    }
}

/// The line the window shows: empty when the cell is selected and nothing
/// needs saying.
pub fn message(selection: &Selection, sheet: &str, cell: &str, changed: bool, opened_in: &str) -> String {
    let changed = if changed { "This file changed since this comparison. " } else { "" };
    let rest = match selection {
        Selection::Selected => String::new(),
        Selection::Hidden => format!(
            "Opened in {opened_in}. The sheet {sheet} is hidden. To see {}, right-click a sheet tab, choose Unhide, then pick {sheet}.",
            address(sheet, cell)
        ),
        Selection::VeryHidden => format!(
            "Opened in {opened_in}. The sheet {sheet} is set to very hidden, so Excel’s Unhide doesn’t list it. The cell is {}.",
            address(sheet, cell)
        ),
        Selection::Missing => format!("Opened in {opened_in}. Go to {}.", address(sheet, cell)),
    };
    format!("{changed}{rest}").trim_end().to_string()
}

fn valid(sheet: &str, cell: &str) -> bool {
    !sheet.is_empty() && sheet.chars().count() <= 31 && crate::stream::valid_cell(cell)
}

/// "Sheet!B2": one sheet and one cell, as the window sends them.
pub(crate) fn valid_location(location: &str) -> bool {
    location.rsplit_once('!').is_some_and(|(sheet, cell)| valid(sheet, cell))
}

/// The spreadsheets Excel has open, as it reports them.
#[cfg(any(windows, target_os = "macos"))]
fn open_in_excel(app: &AppHandle) -> Vec<PathBuf> {
    use tauri::Manager;
    let checker = app.state::<crate::checker::Checker>();
    let snapshot = checker.excel.lock().unwrap();
    if snapshot.disconnected {
        return Vec::new();
    }
    snapshot.books.iter().filter_map(|book| book.file.clone().ok()).collect()
}

#[cfg(target_os = "linux")]
fn open_in_excel(_: &AppHandle) -> Vec<PathBuf> {
    Vec::new()
}

#[cfg(windows)]
fn select(path: &Path, sheet: &str, cell: &str) -> Selection {
    crate::excel::go_to_cell(path, sheet, cell).unwrap_or(Selection::Missing)
}

#[cfg(target_os = "macos")]
fn select(path: &Path, sheet: &str, cell: &str) -> Selection {
    let Some(target) = path.to_str() else { return Selection::Missing };
    let output = std::process::Command::new("/usr/bin/osascript")
        .args(["-l", "JavaScript", "-e", include_str!("excel_macos.js"), target, sheet, cell])
        .output();
    match output {
        Ok(out) if out.status.success() && out.stdout == b"selected\n" => Selection::Selected,
        Ok(out) if out.status.success() && out.stdout == b"hidden\n" => Selection::Hidden,
        Ok(out) if out.status.success() && out.stdout == b"very hidden\n" => Selection::VeryHidden,
        _ => Selection::Missing,
    }
}

#[cfg(any(windows, target_os = "macos"))]
fn show(app: &AppHandle, path: &Path, sheet: &str, cell: &str, changed: bool) -> Result<String, String> {
    use std::time::{Duration, Instant};
    let listed = |app: &AppHandle| open_in_excel(app).iter().any(|p| p == path);
    if !listed(app) {
        tauri_plugin_opener::open_path(path, None::<&str>).map_err(|e| e.to_string())?;
        // Wait until Excel reports the file. One opened in Protected View
        // never is: it's open, and the message says where to go.
        let started = Instant::now();
        while !listed(app) {
            if started.elapsed() > Duration::from_secs(20) {
                return Ok(message(&Selection::Missing, sheet, cell, changed, "Excel"));
            }
            std::thread::sleep(Duration::from_millis(500));
        }
    }
    // Excel lists a spreadsheet a moment before it can select in it.
    let mut selection = select(path, sheet, cell);
    for _ in 0..4 {
        if selection != Selection::Missing {
            break;
        }
        std::thread::sleep(Duration::from_millis(750));
        selection = select(path, sheet, cell);
    }
    Ok(message(&selection, sheet, cell, changed, "Excel"))
}

#[cfg(target_os = "linux")]
fn show(_: &AppHandle, path: &Path, sheet: &str, cell: &str, changed: bool) -> Result<String, String> {
    tauri_plugin_opener::open_path(path, None::<&str>).map_err(|e| e.to_string())?;
    Ok(message(&Selection::Missing, sheet, cell, changed, "your spreadsheet app"))
}

/// `source` is "folder", with the comparison's version (`hash`), or "open".
#[tauri::command]
pub async fn show_cell(
    window: WebviewWindow,
    app: AppHandle,
    source: String,
    id: String,
    hash: Option<String>,
    sheet: String,
    cell: String,
) -> Result<String, String> {
    if window.label() != "main" {
        return Err("Unavailable".into());
    }
    if !valid(&sheet, &cell) {
        return Err("This cell can’t be shown.".into());
    }
    let (path, changed) = match source.as_str() {
        "folder" => crate::folder::show_source(&app, &id, hash.as_deref())?,
        "open" => (
            open_by_id(open_in_excel(&app), &id).ok_or("This spreadsheet is no longer open in Excel.")?,
            false,
        ),
        _ => return Err("This spreadsheet can’t be shown.".into()),
    };
    tauri::async_runtime::spawn_blocking(move || show(&app, &path, &sheet, &cell, changed))
        .await
        .map_err(|e| e.to_string())?
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_window_cannot_name_a_path() {
        let open = vec![PathBuf::from("/Users/a/Plan.xlsx"), PathBuf::from("/Users/a/Budget.xlsx")];
        let id = file_id(&open[1]);
        assert_eq!(open_by_id(open.clone(), &id), Some(open[1].clone()));
        for made_up in ["/Users/a/Budget.xlsx", "/etc/passwd", "../Plan.xlsx", "", &file_id(Path::new("/etc/passwd"))] {
            assert_eq!(open_by_id(open.clone(), made_up), None, "{made_up}");
        }
    }

    #[test]
    fn what_the_window_says() {
        assert_eq!(message(&Selection::Selected, "LBO", "F57", false, "Excel"), "");
        assert_eq!(message(&Selection::Missing, "LBO", "F57", false, "Excel"), "Opened in Excel. Go to LBO!F57.");
        assert_eq!(
            message(&Selection::Missing, "Cash flow", "B2", true, "Excel"),
            "This file changed since this comparison. Opened in Excel. Go to 'Cash flow'!B2."
        );
        assert_eq!(
            message(&Selection::Hidden, "Inputs", "B2", false, "Excel"),
            "Opened in Excel. The sheet Inputs is hidden. To see Inputs!B2, right-click a sheet tab, choose Unhide, then pick Inputs."
        );
        assert_eq!(
            message(&Selection::VeryHidden, "Old data", "B2", false, "Excel"),
            "Opened in Excel. The sheet Old data is set to very hidden, so Excel’s Unhide doesn’t list it. The cell is 'Old data'!B2."
        );
        assert_eq!(message(&Selection::Selected, "LBO", "F57", true, "Excel"), "This file changed since this comparison.");
        assert_eq!(address("Bob's", "A1"), "'Bob''s'!A1");
        assert!(!valid("", "A1") && !valid("LBO", "A1:B2") && !valid("LBO", "=CMD()") && valid("LBO", "F57"));
    }
}
