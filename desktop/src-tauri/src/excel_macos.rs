//! Apple Events via the system JavaScript for Automation interpreter.
//! Only a fixed script is executed. Workbook names and paths are JSON data.
use crate::watch::excel::{Instances, Snapshot, Workbook};
use serde::Deserialize;
use std::{path::PathBuf, process::Command, time::Duration};

#[derive(Deserialize)]
struct Process {
    pid: u32,
    front: bool,
    books: Option<Vec<Book>>,
}

#[derive(Deserialize)]
struct Book {
    name: String,
    location: String,
    active: bool,
    read_only: bool,
}

impl From<Book> for Workbook {
    fn from(book: Book) -> Self {
        let Book {
            name,
            location,
            active,
            read_only,
        } = book;
        let path = PathBuf::from(&location);
        let file = if location.is_empty() {
            Err("Waiting for first save")
        } else if !path.is_absolute() {
            Err("Excel did not provide a local saved path")
        } else if !crate::is_workbook(&path) {
            Err("Only .xlsx and .xlsm files can be checked")
        } else {
            Ok(path)
        };
        Workbook {
            name,
            location,
            active,
            read_only,
            file,
        }
    }
}

#[derive(Default)]
struct Discovery {
    instances: Instances,
    front: Option<u32>,
}

impl Discovery {
    fn update(&mut self, mut processes: Vec<Process>) -> Snapshot {
        if let Some(app) = processes.iter().find(|p| p.front) {
            self.front = Some(app.pid);
        }
        processes.sort_by_key(|p| Some(p.pid) != self.front);
        self.instances.merge(
            processes
                .into_iter()
                .map(|p| {
                    (
                        p.pid,
                        p.books
                            .map(|books| books.into_iter().map(Workbook::from).collect()),
                    )
                })
                .collect(),
        )
    }
}

pub fn start(send: impl Fn(Snapshot) -> bool + Send + 'static) {
    std::thread::spawn(move || {
        let mut discovery = Discovery::default();
        let mut snapshot = Snapshot::default();
        let mut first_poll = true;
        loop {
            let started = std::time::Instant::now();
            let result = Command::new("/usr/bin/osascript")
                .args(["-l", "JavaScript", "-e", include_str!("excel_macos.js")])
                .output()
                .ok()
                .filter(|out| out.status.success())
                .and_then(|out| serde_json::from_slice(&out.stdout).ok());
            match result {
                Some(processes) => snapshot = discovery.update(processes),
                None => snapshot.disconnected = true,
            }
            if !send(snapshot.clone()) {
                break;
            }
            // Slow or busy Excel instances need breathing room between queries.
            let base = Duration::from_millis(850);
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
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn focus_survives_switching_to_attestory_and_permission_failure() {
        let mut discovery = Discovery::default();
        let poll = |front| {
            serde_json::from_value(serde_json::json!([
            {"pid":1,"front":false,"books":[{"name":"Book1","location":"","active":true,"read_only":false}]},
            {"pid":2,"front":front,"books":[{"name":"A.xlsx","location":"/tmp/Å/A.xlsx","active":true,"read_only":true}]}
        ])).unwrap()
        };
        let open = discovery.update(poll(true));
        assert_eq!(open.books[0].file, Ok("/tmp/Å/A.xlsx".into()));
        assert_eq!(open.books[1].file, Err("Waiting for first save"));
        assert_eq!(discovery.update(poll(false)), open);
        let denied = discovery.update(vec![Process {
            pid: 2,
            front: false,
            books: None,
        }]);
        assert!(denied.disconnected);
        assert_eq!(denied.books, open.books[..1]);
        assert_eq!(discovery.update(vec![]), Snapshot::default());
    }
}
