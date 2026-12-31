//! Read-only discovery and explicit Go to cell on separate COM apartments. The running object table
//! can return just one Excel instance. OBJID_NATIVEOM on an EXCEL7 window
//! gives us that window's Excel.Application without starting a server.
use crate::watch::excel::{Instances, Snapshot, Workbook};
use std::{path::PathBuf, time::Duration};
use windows::{
    core::{Interface, Result, BOOL, BSTR, GUID, PCWSTR},
    Win32::{
        Foundation::{HWND, LPARAM},
        System::{Com::*, Variant::VARIANT},
        UI::{Accessibility::AccessibleObjectFromWindow, WindowsAndMessaging::*},
    },
};

pub fn start(send: impl Fn(Snapshot) -> bool + Send + 'static) {
    std::thread::spawn(move || {
        // No interface or VARIANT leaves this thread or survives a poll.
        if unsafe { CoInitializeEx(None, COINIT_APARTMENTTHREADED) }.is_err() {
            send(Snapshot {
                disconnected: true,
                ..Snapshot::default()
            });
            return;
        }
        let mut instances = Instances::default();
        let mut snapshot = Snapshot::default();
        let mut first_poll = true;
        loop {
            let started = std::time::Instant::now();
            match poll(&mut instances) {
                Ok(next) => snapshot = next,
                Err(_) => snapshot.disconnected = true,
            }
            if !send(snapshot.clone()) {
                break;
            }
            // Slow or busy Excel instances need breathing room between queries.
            let base = Duration::from_millis(650);
            // Excel may still be opening the first workbook at launch.
            // Retry one fast, empty inventory early; keep the usual backoff
            // for slow calls, disconnected instances and steady-state polls.
            let retry_open = first_poll && snapshot.books.is_empty() && started.elapsed() < base;
            first_poll = false;
            let delay = if snapshot.disconnected { Duration::from_secs(2) }
                else if retry_open { Duration::from_millis(250) }
                else { started.elapsed().saturating_mul(2).clamp(base, Duration::from_secs(3)) };
            std::thread::sleep(delay);
        }
        unsafe { CoUninitialize() };
    });
}

fn class(hwnd: HWND, expected: &str) -> bool {
    let mut name = [0; 64];
    let len = unsafe { GetClassNameW(hwnd, &mut name) };
    name[..len as usize]
        .iter()
        .copied()
        .eq(expected.encode_utf16())
}

// Both enumeration functions call back synchronously, with a live Vec.
unsafe extern "system" fn top(hwnd: HWND, data: LPARAM) -> BOOL {
    if class(hwnd, "XLMAIN") && IsWindowVisible(hwnd).as_bool() {
        (*(data.0 as *mut Vec<HWND>)).push(hwnd);
    }
    true.into()
}

unsafe extern "system" fn document(hwnd: HWND, data: LPARAM) -> BOOL {
    if class(hwnd, "EXCEL7") {
        (*(data.0 as *mut Vec<HWND>)).push(hwnd);
    }
    true.into()
}

fn processes() -> Result<Vec<(u32, Vec<HWND>)>> {
    let mut frames: Vec<HWND> = Vec::new();
    unsafe { EnumWindows(Some(top), LPARAM(std::ptr::addr_of_mut!(frames) as isize))? };
    // Multiple XLMAIN frames can belong to one process, including an
    // empty start screen. Group all document handles before attaching.
    let mut processes: Vec<(u32, Vec<HWND>)> = Vec::new();
    for frame in frames {
        let mut pid = 0;
        unsafe { GetWindowThreadProcessId(frame, Some(&mut pid)) };
        if !processes.iter().any(|(id, _)| *id == pid) {
            processes.push((pid, Vec::new()));
        }
        let (_, children) = processes.iter_mut().find(|(id, _)| *id == pid).unwrap();
        unsafe {
            let _ = EnumChildWindows(
                Some(frame),
                Some(document),
                LPARAM(children as *mut Vec<HWND> as isize),
            );
        }
    }
    Ok(processes)
}

fn poll(instances: &mut Instances) -> Result<Snapshot> {
    let mut results = Vec::new();
    for (pid, children) in processes()? {
        // The Excel start screen has no document window.
        let books = if children.is_empty() {
            Some(Vec::new())
        } else {
            children.into_iter().find_map(|hwnd| workbooks(hwnd).ok())
        };
        results.push((pid, books));
    }
    Ok(instances.merge(results))
}

struct Object(IDispatch);

impl Object {
    fn property(&self, name: &str, index: Option<i32>) -> Result<VARIANT> {
        self.invoke(name, DISPATCH_PROPERTYGET, index.map(VARIANT::from))
    }

    fn invoke(
        &self,
        name: &str,
        flags: DISPATCH_FLAGS,
        mut value: Option<VARIANT>,
    ) -> Result<VARIANT> {
        let wide: Vec<_> = name.encode_utf16().chain([0]).collect();
        let mut id = 0;
        let mut args = DISPPARAMS::default();
        if let Some(arg) = &mut value {
            args.rgvarg = arg;
            args.cArgs = 1;
        }
        let mut out = VARIANT::default();
        // Arguments and output remain alive until Invoke returns.
        unsafe {
            self.0
                .GetIDsOfNames(&GUID::zeroed(), &PCWSTR(wide.as_ptr()), 1, 0x400, &mut id)?;
            self.0.Invoke(
                id,
                &GUID::zeroed(),
                0x400,
                flags,
                &args,
                Some(&mut out),
                None,
                None,
            )?;
        }
        Ok(out)
    }

    fn object(&self, name: &str) -> Result<Self> {
        Ok(Self(IDispatch::try_from(&self.property(name, None)?)?))
    }

    fn string(&self, name: &str) -> Result<String> {
        Ok(BSTR::try_from(&self.property(name, None)?)?.to_string())
    }
}

fn application(hwnd: HWND) -> Result<Object> {
    let mut raw = std::ptr::null_mut();
    let window = unsafe {
        AccessibleObjectFromWindow(hwnd, OBJID_NATIVEOM.0 as u32, &IDispatch::IID, &mut raw)?;
        Object(IDispatch::from_raw(raw))
    };
    window.object("Application")
}

fn workbooks(hwnd: HWND) -> Result<Vec<Workbook>> {
    let app = application(hwnd)?;
    let books = app.object("Workbooks")?;
    let count = i32::try_from(&books.property("Count", None)?)?;
    let active = app
        .object("ActiveWorkbook")
        .and_then(|b| b.string("Name"))
        .ok();
    let mut result = Vec::new();
    for i in 1..=count {
        let book = Object(IDispatch::try_from(&books.property("Item", Some(i))?)?);
        let name = book.string("Name")?;
        let location = if book.string("Path")?.is_empty() {
            String::new()
        } else {
            book.string("FullName")?
        };
        let file = local_file(&location);
        result.push(Workbook {
            active: active.as_ref() == Some(&name),
            read_only: bool::try_from(&book.property("ReadOnly", None)?)?,
            name,
            location,
            file,
        });
    }
    Ok(result)
}

fn local_file(location: &str) -> std::result::Result<PathBuf, &'static str> {
    if location.is_empty() {
        Err("Waiting for first save")
    } else if !crate::is_workbook(std::path::Path::new(location)) {
        Err("Only .xlsx and .xlsm files can be checked")
    } else if location.contains("://") {
        synced_file(location).ok_or("Excel reported a cloud URL with no readable local copy")
    } else {
        Ok(PathBuf::from(location))
    }
}

// Resolve the full path again on the click. Never open a workbook, attach
// by basename, or pass a string expression to Excel's Goto method.
fn select_in(
    app: &Object,
    target: &std::path::Path,
    sheet: &str,
    cell: &str,
) -> Result<Option<crate::show::Selection>> {
    let books = app.object("Workbooks")?;
    let count = i32::try_from(&books.property("Count", None)?)?;
    for i in 1..=count {
        let book = Object(IDispatch::try_from(&books.property("Item", Some(i))?)?);
        if book.string("Path")?.is_empty()
            || local_file(&book.string("FullName")?).as_deref() != Ok(target)
        {
            continue;
        }
        let sheets = book.object("Worksheets")?;
        let ws = Object(IDispatch::try_from(&sheets.invoke(
            "Item",
            DISPATCH_PROPERTYGET,
            Some(sheet.into()),
        )?)?);
        if ws.string("Name")? != sheet {
            return Ok(None);
        }
        let front = || {
            if let Ok(handle) = app.property("Hwnd", None).and_then(|v| i32::try_from(&v)) {
                let frame = HWND(handle as isize as *mut _);
                if class(frame, "XLMAIN") {
                    unsafe {
                        let _ = SetForegroundWindow(frame);
                    }
                }
            }
        };
        // xlSheetVisible is -1. A hidden sheet stays hidden: say so instead,
        // with the workbook in front, where the person will unhide it.
        // xlSheetVeryHidden is 2: Excel's Unhide doesn't list such a sheet.
        let hidden = match ws.property("Visible", None).and_then(|v| i32::try_from(&v)) {
            Ok(2) => Some(crate::show::Selection::VeryHidden),
            Ok(v) if v != -1 => Some(crate::show::Selection::Hidden),
            _ => None,
        };
        if let Some(hidden) = hidden {
            let _ = book.invoke("Activate", DISPATCH_METHOD, None);
            front();
            return Ok(Some(hidden));
        }
        let range = ws.invoke("Range", DISPATCH_PROPERTYGET, Some(cell.into()))?;
        let reference = IDispatch::try_from(&range)?;
        app.invoke("Goto", DISPATCH_METHOD, Some(reference.into()))?;
        front();
        return Ok(Some(crate::show::Selection::Selected));
    }
    Ok(None)
}

pub fn go_to_cell(
    target: &std::path::Path,
    sheet: &str,
    cell: &str,
) -> std::result::Result<crate::show::Selection, String> {
    unsafe { CoInitializeEx(None, COINIT_APARTMENTTHREADED) }
        .ok()
        .map_err(|e| e.to_string())?;
    let selection = processes().ok().and_then(|groups| {
        groups.into_iter().find_map(|(_, children)| {
            children
                .into_iter()
                .find_map(|hwnd| application(hwnd).ok())
                .and_then(|app| select_in(&app, target, sheet, cell).ok().flatten())
        })
    });
    unsafe { CoUninitialize() };
    Ok(selection.unwrap_or(crate::show::Selection::Missing))
}

// Use the sync provider's explicit URL-to-mount mapping. Never search by
// filename or download a URL. Reject paths that could escape the mount.
fn synced_file(url: &str) -> Option<PathBuf> {
    use winreg::{enums::HKEY_CURRENT_USER, RegKey};
    let roots = RegKey::predef(HKEY_CURRENT_USER)
        .open_subkey(r"Software\SyncEngines\Providers\OneDrive")
        .ok()?;
    let mounts = roots.enum_keys().flatten().filter_map(|key| {
        let root = roots.open_subkey(key).ok()?;
        Some((
            root.get_value("UrlNamespace").ok()?,
            root.get_value("MountPoint").ok()?,
        ))
    });
    resolve_mount(url, mounts)
}

fn resolve_mount(url: &str, mounts: impl IntoIterator<Item = (String, String)>) -> Option<PathBuf> {
    let url = percent_encoding::percent_decode_str(url)
        .decode_utf8()
        .ok()?;
    mounts
        .into_iter()
        .filter_map(|(prefix, mount)| {
            let decoded = percent_encoding::percent_decode_str(&prefix)
                .decode_utf8()
                .ok()?;
            let prefix = decoded.trim_end_matches('/');
            if prefix.is_empty() || !url.get(..prefix.len())?.eq_ignore_ascii_case(prefix) {
                return None;
            }
            let suffix = url[prefix.len()..].strip_prefix('/')?;
            let mut path = PathBuf::from(mount);
            if !path.is_absolute() {
                return None;
            }
            for part in suffix.split('/') {
                if matches!(part, "" | "." | "..") || part.contains(['\\', ':']) {
                    return None;
                }
                path.push(part);
            }
            // A rename-based save can briefly remove the path. Keep the
            // session and let the normal reader handle missing files.
            Some((prefix.len(), path))
        })
        .max_by_key(|(len, _)| *len)
        .map(|(_, path)| path)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn local_books_keep_their_full_paths() {
        let a = local_file(r"C:\Team A\Sales.xlsx").unwrap();
        let b = local_file(r"C:\Team B\Sales.xlsx").unwrap();
        assert_ne!(a, b);
        assert!(local_file("").is_err());
        assert!(local_file(r"C:\Sales.xls").is_err());
    }

    #[test]
    fn onedrive_uses_the_longest_registered_mount_and_stays_inside_it() {
        let resolve = |url: &str| {
            resolve_mount(
                url,
                [
                    ("https://example.org/docs".into(), r"C:\Docs".into()),
                    (
                        "https://example.org/docs/Team%20A/".into(),
                        r"D:\Team A".into(),
                    ),
                ],
            )
        };
        assert_eq!(
            resolve("https://example.org/docs/Team%20A/Q1%20Sales.xlsm"),
            Some(PathBuf::from(r"D:\Team A\Q1 Sales.xlsm"))
        );
        for path in [
            "docs-other/book.xlsx",
            "docs/%2e%2e/book.xlsx",
            "docs/a%5cb.xlsx",
            "docs/C:/book.xlsx",
        ] {
            assert!(resolve(&format!("https://example.org/{path}")).is_none());
        }
    }
}
