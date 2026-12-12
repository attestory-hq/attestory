//! Read-only automation on a dedicated apartment. The running object table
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
        loop {
            match poll(&mut instances) {
                Ok(next) => snapshot = next,
                Err(_) => snapshot.disconnected = true,
            }
            if !send(snapshot.clone()) {
                break;
            }
            std::thread::sleep(Duration::from_millis(650));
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

fn poll(instances: &mut Instances) -> Result<Snapshot> {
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
    let mut results = Vec::new();
    for (pid, children) in processes {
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
        let wide: Vec<_> = name.encode_utf16().chain([0]).collect();
        let mut id = 0;
        let mut args = DISPPARAMS::default();
        let mut value = index.map(VARIANT::from);
        if let Some(arg) = &mut value {
            args.rgvarg = arg;
            args.cArgs = 1;
        }
        let mut out = VARIANT::default();
        // Arguments and output remain alive until Invoke returns. Only
        // property gets are allowed, including Workbooks.Item(index).
        unsafe {
            self.0
                .GetIDsOfNames(&GUID::zeroed(), &PCWSTR(wide.as_ptr()), 1, 0x400, &mut id)?;
            self.0.Invoke(
                id,
                &GUID::zeroed(),
                0x400,
                DISPATCH_PROPERTYGET,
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

fn workbooks(hwnd: HWND) -> Result<Vec<Workbook>> {
    let mut raw = std::ptr::null_mut();
    let window = unsafe {
        AccessibleObjectFromWindow(hwnd, OBJID_NATIVEOM.0 as u32, &IDispatch::IID, &mut raw)?;
        Object(IDispatch::from_raw(raw))
    };
    let app = window.object("Application")?;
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
        let file = if location.is_empty() {
            Err("Waiting for first save")
        } else if !crate::is_workbook(std::path::Path::new(&location)) {
            Err("Only .xlsx and .xlsm files can be checked")
        } else if location.contains("://") {
            synced_file(&location).ok_or("Excel reported a cloud URL with no readable local copy")
        } else {
            Ok(PathBuf::from(&location))
        };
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

// Use the sync provider's explicit URL-to-mount mapping. Never search by
// filename or download a URL. Reject paths that could escape the mount.
fn synced_file(url: &str) -> Option<PathBuf> {
    use winreg::{enums::HKEY_CURRENT_USER, RegKey};
    let roots = RegKey::predef(HKEY_CURRENT_USER)
        .open_subkey(r"Software\SyncEngines\Providers\OneDrive")
        .ok()?;
    let url = percent_encoding::percent_decode_str(url)
        .decode_utf8()
        .ok()?;
    roots
        .enum_keys()
        .flatten()
        .filter_map(|key| {
            let root = roots.open_subkey(key).ok()?;
            let prefix: String = root.get_value("UrlNamespace").ok()?;
            let mount: String = root.get_value("MountPoint").ok()?;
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
