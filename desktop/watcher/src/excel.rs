//! Desktop Excel snapshots. Only readable candidates enter the path-based
//! checking pipeline. The UI also sees unsaved and cloud-only workbooks.
use crate::sources::{Baseline, Claim, Signal, WorkbookSource};
use std::{
    collections::{BTreeMap, BTreeSet},
    path::PathBuf,
    sync::{Arc, Mutex},
    time::Instant,
};

#[derive(Clone, Debug, PartialEq)]
pub struct Workbook {
    pub name: String,
    pub location: String,
    pub file: Result<PathBuf, &'static str>,
    pub active: bool,
    pub read_only: bool,
}

#[derive(Default, Clone, Debug, PartialEq)]
pub struct Snapshot {
    pub books: Vec<Workbook>,
    pub disconnected: bool,
}

// Adapters supply the most recently active Excel process first, even
// when Attestory has since become the foreground application.
#[derive(Default)]
pub struct Instances(BTreeMap<u32, Vec<Workbook>>);

impl Instances {
    pub fn merge(&mut self, instances: Vec<(u32, Option<Vec<Workbook>>)>) -> Snapshot {
        let mut snapshot = Snapshot::default();
        let mut previous = std::mem::take(&mut self.0);
        for (pid, result) in instances {
            let mut books = result.unwrap_or_else(|| {
                snapshot.disconnected = true;
                previous.remove(&pid).unwrap_or_default()
            });
            // Excel can temporarily report no ActiveWorkbook while focus
            // moves to another app. Retain it only while it is still open.
            if !books.iter().any(|b| b.active) {
                let last = previous
                    .get(&pid)
                    .and_then(|rows| rows.iter().find(|b| b.active));
                if let Some(book) = books.iter_mut().find(|b| {
                    last.is_some_and(|old| old.location == b.location && old.name == b.name)
                }) {
                    book.active = true;
                }
            }
            let first = snapshot.books.is_empty();
            snapshot.books.extend(books.iter().cloned().map(|mut book| {
                book.active &= first;
                book
            }));
            self.0.insert(pid, books);
        }
        snapshot.books.sort_by_key(|b| !b.active);
        snapshot
    }
}

#[derive(Default)]
pub struct Excel {
    pub snapshot: Arc<Mutex<Snapshot>>,
    held: BTreeSet<PathBuf>,
}

pub const OPENED: &str = if cfg!(target_os = "linux") {
    "first seen in Calc"
} else {
    "first seen in Excel"
};

impl WorkbookSource for Excel {
    fn name(&self) -> &'static str {
        "Excel automation"
    }

    fn tick(&mut self, _: Instant) -> Vec<Signal> {
        let paths: BTreeSet<_> = self
            .snapshot
            .lock()
            .unwrap()
            .books
            .iter()
            .filter_map(|b| b.file.as_ref().ok().cloned())
            .collect();
        let mut changes: Vec<_> = self
            .held
            .difference(&paths)
            .cloned()
            .map(Signal::Release)
            .collect();
        for path in paths.difference(&self.held) {
            changes.push(Signal::Claim(Claim {
                path: path.clone(),
                label: if cfg!(target_os = "linux") {
                    "Open in Calc"
                } else {
                    "Open in Excel"
                }
                .into(),
                baseline: Baseline::CopyNow { when: OPENED },
                // Lint the very bytes captured for the session baseline.
                check_now: false,
            }));
        }
        self.held = paths;
        changes
    }
}

/// Poll only paths in the current snapshot. Opening lint handles new files.
#[derive(Default)]
pub struct SavedFiles(BTreeMap<PathBuf, Option<(u64, u64)>>);

impl SavedFiles {
    /// Consume the last observation only once, on a confirmed close.
    pub fn take_closed(&mut self, snapshot: &Snapshot) -> BTreeMap<PathBuf, Option<(u64, u64)>> {
        if snapshot.disconnected { return BTreeMap::new(); }
        let open: BTreeSet<_> = snapshot.books.iter().filter_map(|b| b.file.as_ref().ok()).collect();
        let mut closed = BTreeMap::new();
        self.0.retain(|path, stamp| {
            if open.contains(path) { return true; }
            closed.insert(path.clone(), *stamp);
            false
        });
        closed
    }

    /// A manual check can precede the next inventory poll.
    pub fn record_manual(&mut self, path: PathBuf, stamp: Option<(u64, u64)>) {
        self.0.insert(path, stamp);
    }

    pub fn poll(
        &mut self,
        snapshot: &Snapshot,
        stamp: impl Fn(&std::path::Path) -> Option<(u64, u64)>,
    ) -> Vec<(PathBuf, bool)> {
        let mut next = BTreeMap::new();
        let mut changes = Vec::new();
        for path in snapshot.books.iter().filter_map(|b| b.file.as_ref().ok()) {
            let current = stamp(path);
            if self.0.remove(path).is_some_and(|old| old != current) {
                changes.push((path.clone(), current.is_some()));
            }
            next.insert(path.clone(), current);
        }
        self.0 = next;
        changes
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn book(location: &str) -> Workbook {
        Workbook {
            name: location.split('/').next_back().unwrap().into(),
            location: location.into(),
            active: true,
            read_only: true,
            file: Ok(location.into()),
        }
    }

    #[test]
    fn switching_away_keeps_the_last_active_book_until_it_closes() {
        let mut instances = Instances::default();
        let mut a = book("dir/A.xlsx");
        let mut b = book("dir/B.xlsx");
        a.active = false;
        let open = instances.merge(vec![(7, Some(vec![a.clone(), b.clone()]))]);
        assert_eq!(open.books[0], b);
        b.active = false;
        assert_eq!(instances.merge(vec![(7, Some(vec![a.clone(), b]))]), open);
        let closed = instances.merge(vec![(7, Some(vec![a]))]);
        assert_eq!(closed.books.len(), 1);
        assert_eq!(closed.books[0].name, "A.xlsx");
    }

    #[test]
    fn close_only_consumes_the_last_stamp_once_after_reconnect() {
        let mut files = SavedFiles::default();
        files.record_manual("test.xlsx".into(), Some((42, 1)));
        assert!(files.take_closed(&Snapshot { disconnected: true, books: vec![] }).is_empty());
        assert_eq!(files.take_closed(&Snapshot::default())[&PathBuf::from("test.xlsx")], Some((42, 1)));
        assert!(files.take_closed(&Snapshot::default()).is_empty());
    }

    #[test]
    fn manual_check_consumes_only_the_version_it_read() {
        let mut files = SavedFiles::default();
        let view = Snapshot {
            books: vec![book("test.xlsx")],
            disconnected: false,
        };
        files.record_manual("test.xlsx".into(), Some((100, 2)));
        assert!(files.poll(&view, |_| Some((100, 2))).is_empty());
        assert_eq!(files.poll(&view, |_| Some((100, 3))), vec![("test.xlsx".into(), true)]);
    }

    #[test]
    fn autosave_settles_once_and_close_stops_all_reads() {
        use std::time::Duration;
        let mut files = SavedFiles::default();
        let mut saves = crate::Debouncer::new();
        let view = Snapshot {
            books: vec![book("synced/test.xlsx")],
            disconnected: false,
        };
        let start = Instant::now();
        let quiet = Duration::from_secs(3);
        for (second, stamp) in [1, 1, 2, 3, 3, 3, 3].into_iter().enumerate() {
            let now = start + Duration::from_secs(second as u64);
            for (path, readable) in files.poll(&view, |_| Some((100, stamp))) {
                assert!(readable);
                saves.record(&path, now);
            }
            assert_eq!(saves.take_due(now, quiet).len(), usize::from(second == 6));
        }
        assert!(files
            .poll(&Snapshot::default(), |_| panic!("closed workbook"))
            .is_empty());
    }

    #[test]
    fn duplicate_names_focus_busy_restart_and_close() {
        let mut excel = Excel::default();
        let mut instances = Instances::default();
        let a = book("a/budget.xlsx");
        let b = book("b/budget.xlsx");
        let now = Instant::now();
        let mut poll = |input| {
            let view = instances.merge(input);
            *excel.snapshot.lock().unwrap() = view.clone();
            (view, excel.tick(now))
        };
        assert_eq!(poll(vec![]).0, Snapshot::default());
        let (view, changes) = poll(vec![(1, Some(vec![a.clone()])), (2, Some(vec![b.clone()]))]);
        assert_eq!(changes.len(), 2);
        assert!(view.books[0].active && !view.books[1].active);
        let (view, changes) = poll(vec![(2, Some(vec![b.clone()])), (1, None)]);
        assert!(changes.is_empty() && view.disconnected);
        assert_eq!(view.books[0], b);
        let (view, changes) = poll(vec![(3, Some(vec![a]))]);
        assert!(!view.disconnected);
        assert!(
            matches!(&changes[..], [Signal::Release(p)] if p.to_str() == Some("b/budget.xlsx"))
        );
        assert_eq!(poll(vec![]).1.len(), 1);
    }

    #[test]
    fn first_save_replaces_placeholder_and_claims_once() {
        let mut excel = Excel::default();
        let now = Instant::now();
        for reason in ["Waiting for first save", "No local copy"] {
            excel.snapshot.lock().unwrap().books = vec![Workbook {
                file: Err(reason),
                ..book("Book1")
            }];
            assert!(excel.tick(now).is_empty());
        }
        excel.snapshot.lock().unwrap().books = vec![book("anywhere/data.xlsx")];
        assert!(
            matches!(&excel.tick(now)[..], [Signal::Claim(c)] if c.baseline == Baseline::CopyNow { when: OPENED })
        );
        assert!(excel.tick(now).is_empty());
    }
}
