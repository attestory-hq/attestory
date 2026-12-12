//! Query LibreOffice's AT-SPI document tree over the session accessibility
//! bus. Calc exposes the document URI even when the window title is only a
//! filename. No UNO listener, office process or accessibility setting is created.
use crate::watch::excel::{Instances, Snapshot, Workbook};
use gio::{
    glib::{variant::ObjectPath, Variant},
    prelude::*,
    BusType, Cancellable, DBusCallFlags, DBusConnection, DBusConnectionFlags,
};
use std::{collections::BTreeMap, time::Duration};

type Node = (String, ObjectPath);
type Result<T> = std::result::Result<T, String>;
const ACCESSIBLE: &str = "org.a11y.atspi.Accessible";
const FRAME: u32 = 23;
const DOCUMENT_SPREADSHEET: u32 = 92;
const ACTIVE: u32 = 1 << 1;

fn call(
    bus: &DBusConnection,
    dest: &str,
    path: &str,
    interface: &str,
    method: &str,
    args: Option<Variant>,
) -> Result<Variant> {
    bus.call_sync(
        Some(dest),
        path,
        interface,
        method,
        args.as_ref(),
        None,
        DBusCallFlags::NONE,
        1200,
        None::<&Cancellable>,
    )
    .map_err(|e| e.to_string())
}

fn connect() -> Result<DBusConnection> {
    let session =
        gio::bus_get_sync(BusType::Session, None::<&Cancellable>).map_err(|e| e.to_string())?;
    let address = call(
        &session,
        "org.a11y.Bus",
        "/org/a11y/bus",
        "org.a11y.Bus",
        "GetAddress",
        None,
    )?;
    let (address,) = address
        .get::<(String,)>()
        .ok_or("Missing accessibility bus address")?;
    DBusConnection::for_address_sync(
        &address,
        DBusConnectionFlags::AUTHENTICATION_CLIENT | DBusConnectionFlags::MESSAGE_BUS_CONNECTION,
        None,
        None::<&Cancellable>,
    )
    .map_err(|e| e.to_string())
}

fn children(bus: &DBusConnection, node: &Node) -> Result<Vec<Node>> {
    call(bus, &node.0, &node.1, ACCESSIBLE, "GetChildren", None)?
        .get::<(Vec<Node>,)>()
        .map(|v| v.0)
        .ok_or_else(|| "Invalid child list".into())
}

fn role(bus: &DBusConnection, node: &Node) -> Result<u32> {
    call(bus, &node.0, &node.1, ACCESSIBLE, "GetRole", None)?
        .get::<(u32,)>()
        .map(|v| v.0)
        .ok_or_else(|| "Invalid role".into())
}

fn name(bus: &DBusConnection, node: &Node) -> Result<String> {
    let value = call(
        bus,
        &node.0,
        &node.1,
        "org.freedesktop.DBus.Properties",
        "Get",
        Some((ACCESSIBLE, "Name").to_variant()),
    )?;
    value
        .get::<(Variant,)>()
        .and_then(|v| v.0.get::<String>())
        .ok_or_else(|| "Missing name".into())
}

// Restrict traversal to layout containers. Never enumerate a sheet's cells,
// toolbars, menus or the contents of other document types.
fn document(bus: &DBusConnection, frame: &Node, depth: u8) -> Result<Option<Node>> {
    if depth == 0 {
        return Ok(None);
    }
    for child in children(bus, frame)? {
        match role(bus, &child)? {
            DOCUMENT_SPREADSHEET => return Ok(Some(child)),
            // filler, panel, root pane, scroll pane, split pane, viewport
            20 | 39 | 46 | 49 | 53 | 68 => {
                if let Some(found) = document(bus, &child, depth - 1)? {
                    return Ok(Some(found));
                }
            }
            _ => {}
        }
    }
    Ok(None)
}

fn workbook(description: &str, active: bool) -> Workbook {
    // The localized product suffix follows the URI. Spaces inside the URI
    // are percent encoded. A read-only marker follows the filename.
    let title = description
        .rsplit_once(" - ")
        .map_or(description, |(s, _)| s);
    let (location, read_only) = match title.rsplit_once('(') {
        Some((path, _)) if title.ends_with(')') && path.contains("://") => (path.trim_end(), true),
        _ => (title, false),
    };
    let (name, file) = if !location.contains("://") {
        (location.to_owned(), Err("Waiting for first save"))
    } else {
        let uri = gio::File::for_uri(location);
        let name = uri
            .basename()
            .map(|p| p.to_string_lossy().into_owned())
            .unwrap_or_else(|| location.into());
        let file = match uri.path() {
            None => Err("Calc did not provide a local saved path"),
            Some(path) if !crate::is_workbook(&path) => {
                Err("Only .xlsx and .xlsm files can be checked")
            }
            Some(path) => Ok(path),
        };
        (name, file)
    };
    Workbook {
        name,
        file,
        location: location.into(),
        active,
        read_only,
    }
}

#[derive(Default)]
struct Discovery {
    // Cache only the document object, never its URI. Save As can change it
    // in place. Discard retired frames and retry stale objects on next poll.
    documents: BTreeMap<Node, Node>,
    instances: Instances,
    front: Option<u32>,
}

impl Discovery {
    fn poll(&mut self, bus: &DBusConnection) -> Result<Snapshot> {
        let root = (
            "org.a11y.atspi.Registry".into(),
            ObjectPath::try_from("/org/a11y/atspi/accessible/root").unwrap(),
        );
        let mut docs = BTreeMap::new();
        let mut results = Vec::new();
        for app in children(bus, &root)? {
            let pid = call(
                bus,
                "org.freedesktop.DBus",
                "/org/freedesktop/DBus",
                "org.freedesktop.DBus",
                "GetConnectionUnixProcessID",
                Some((&app.0,).to_variant()),
            )?
            .get::<(u32,)>()
            .ok_or("Missing process ID")?
            .0;
            // Identify the process via the bus, without asking unrelated
            // apps for accessible names. A busy Calc must not look closed.
            let office = match std::fs::read_to_string(format!("/proc/{pid}/comm")) {
                Ok(comm) => comm.trim() == "soffice.bin",
                Err(_) => name(bus, &app)? == "soffice",
            };
            if !office {
                continue;
            }
            let mut books = Vec::new();
            for frame in children(bus, &app)? {
                if role(bus, &frame)? != FRAME {
                    continue;
                }
                let doc = match self.documents.remove(&frame) {
                    Some(node) => node,
                    None => match document(bus, &frame, 9)? {
                        Some(node) => node,
                        None => continue,
                    },
                };
                let states = call(bus, &frame.0, &frame.1, ACCESSIBLE, "GetState", None)?
                    .get::<(Vec<u32>,)>()
                    .ok_or("Missing frame state")?
                    .0;
                let active = states.first().is_some_and(|bits| bits & ACTIVE != 0);
                if active {
                    self.front = Some(pid);
                }
                let description = name(bus, &doc)?;
                if description.is_empty() {
                    return Err("Calc document is still loading".into());
                }
                books.push(workbook(&description, active));
                docs.insert(frame, doc);
            }
            results.push((pid, Some(books)));
        }
        self.documents = docs;
        results.sort_by_key(|(pid, _)| Some(*pid) != self.front);
        Ok(self.instances.merge(results))
    }
}

pub fn start(send: impl Fn(Snapshot) -> bool + Send + 'static) {
    std::thread::spawn(move || {
        let mut discovery = Discovery::default();
        let mut bus = None;
        let mut snapshot = Snapshot::default();
        loop {
            let result = (|| {
                if bus.is_none() {
                    bus = Some(connect()?);
                }
                discovery.poll(bus.as_ref().unwrap())
            })();
            match result {
                Ok(next) => snapshot = next,
                Err(_) => {
                    snapshot.disconnected = true;
                    discovery.documents.clear();
                    bus = None;
                }
            }
            if !send(snapshot.clone()) {
                break;
            }
            std::thread::sleep(Duration::from_millis(750));
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn calc_document_uris_include_location_and_read_only_state() {
        let book = workbook(
            "file:///tmp/a/%C3%85%20test.xlsx(read-only) - LibreOffice Spreadsheets",
            true,
        );
        assert_eq!(book.name, "Å test.xlsx");
        assert_eq!(book.file, Ok("/tmp/a/Å test.xlsx".into()));
        assert!(book.read_only && book.active);
        let new = workbook("Untitled 1 - LibreOffice Spreadsheets", false);
        assert_eq!(new.name, "Untitled 1");
        assert_eq!(new.file, Err("Waiting for first save"));
    }
}
