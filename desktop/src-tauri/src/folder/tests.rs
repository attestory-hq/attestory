use super::*;
use std::io::Write;

fn book(path: &Path, n: usize) {
    let mut w = zip::ZipWriter::new(fs::File::create(path).unwrap());
    w.start_file("xl/workbook.xml", zip::write::FileOptions::default())
        .unwrap();
    write!(
        w,
        r#"<workbook><sheets><sheet name="Plan" sheetId="1"/></sheets><!--{n}--></workbook>"#
    )
    .unwrap();
    w.finish().unwrap();
}

fn setup(tag: &str) -> (PathBuf, Folder) {
    let base = std::env::temp_dir().join(format!("att-folder-{tag}-{}", clock()));
    let root = base.join("shared");
    fs::create_dir_all(&root).unwrap();
    (
        root.clone(),
        Folder::create(base.join("watched"), root).unwrap(),
    )
}

#[test]
fn first_scan_repeated_saves_restore_and_restart() {
    let (root, mut f) = setup("saves");
    let path = root.join("Plan.xlsx");
    book(&path, 0);
    f.scan(1, true).unwrap();
    assert!(f.rows().is_empty());
    for n in 1..=10 {
        book(&path, n);
        f.scan(n as u64 * 100, true).unwrap();
    }
    assert!(f.next(QUIET + 999).is_none());
    let job = f.next(QUIET + 1000).unwrap();
    let mut reopened = Folder::load(f.dir.clone()).unwrap();
    reopened.scan(QUIET + 2000, true).unwrap();
    assert_eq!(reopened.rows().len(), 1);
    assert_eq!(reopened.next(QUIET + 2000).unwrap().hash, job.hash);
    book(&path, 11);
    assert!(reopened.mark(&job).is_err());
    book(&path, 0);
    reopened.scan(QUIET + 3000, true).unwrap();
    assert!(reopened.rows().is_empty());
    let dir = reopened.dir.clone();
    reopened.stop().unwrap();
    assert!(!dir.exists());
    assert!(path.exists());
}

#[test]
fn missing_duplicates_and_discovery() {
    let (root, mut f) = setup("copies");
    for p in ["East", "West"] {
        fs::create_dir(root.join(p)).unwrap();
        book(&root.join(p).join("Budget v3.xlsx"), 0);
    }
    book(&root.join("~$Temp.xlsx"), 0);
    f.scan(100, true).unwrap();
    assert_eq!(f.books.len(), 2);
    book(&root.join("East/Budget v4 FINAL.xlsx"), 1);
    f.scan(200, true).unwrap();
    let row = f.rows().remove(0);
    assert!(row.suggested.is_some());
    f.pair(&row.job, row.suggested.as_deref()).unwrap();
    let job = f.next(QUIET + 200).unwrap();
    f.finish(&job, blocking(), QUIET + 201, false).unwrap();
    assert!(f.alerts(QUIET + 5000, false, |_| false).is_empty());
    fs::rename(&root, root.with_extension("offline")).unwrap();
    assert!(f.scan(300, true).is_err());
    fs::rename(root.with_extension("offline"), &root).unwrap();
    fs::remove_file(root.join("West/Budget v3.xlsx")).unwrap();
    f.scan(400, true).unwrap();
    assert!(f.rows().iter().any(|r| r.message.contains("moved")));
    assert!(f.bytes("not-an-id", true).is_err());
    f.stop().unwrap();
}

#[test]
fn change_storm() {
    let (root, mut f) = setup("storm");
    for n in 0..500 {
        book(&root.join(format!("{n}.xlsx")), 0);
    }
    f.scan(0, true).unwrap();
    assert_eq!(f.books.len(), 500);
    for n in 0..200 {
        book(&root.join(format!("{n}.xlsx")), 1);
    }
    f.scan(100, true).unwrap();
    assert_eq!(f.rows().len(), 200);
    assert!(f.next(QUIET).is_none());
    assert!(f.next(QUIET + 100).is_some());
    // A 501st file is newer than the quiet ones: it takes the place of one
    // of them. The 200 unreviewed changes all keep theirs.
    book(&root.join("extra.xlsx"), 2);
    f.scan(101, false).unwrap();
    assert!(f
        .rows()
        .iter()
        .any(|row| row.name == "extra.xlsx" && row.new_file));
    assert_eq!(f.rows().len(), 201);
    assert_eq!(f.coverage().unwatched, 1);
    let dir = f.dir.clone();
    f.stop().unwrap();
    assert!(!dir.exists());
    assert_eq!(fs::read_dir(&root).unwrap().count(), 501);
}

fn blocking() -> Summary {
    Summary {
        pattern: None,
        text: "A formula changed".into(),
        blocking: true,
        complete: true,
        unchanged: false,
        alerts: vec![Alert {
            key: "typed@Plan!B3".into(),
            open_key: None,
            place: None,
            location: "Plan!B3".into(),
            title: "Formula replaced".into(),
        }],
        mistakes: vec![],
    }
}

#[test]
fn batch_alerts_once_even_after_reopening() {
    let (root, mut f) = setup("batch");
    for name in ["A.xlsx", "B.xlsx"] {
        book(&root.join(name), 0);
    }
    f.scan(0, true).unwrap();
    for n in 1..=2 {
        for name in ["A.xlsx", "B.xlsx"] {
            book(&root.join(name), n);
        }
        let start = n as u64 * 2 * QUIET;
        f.scan(start, true).unwrap();
        let now = start + QUIET;
        assert!(f.view(true).next.is_none());
        for _ in 0..2 {
            let job = f.next(now).unwrap();
            assert_eq!(digest(&f.bytes(&job.id, true).unwrap()), job.base);
            f.finish(&job, blocking(), now, false).unwrap();
            assert!(f.alerts(now, false, |_| false).is_empty());
        }
        assert!(f.rows().iter().all(|r| r.needs && !r.bulk));
        let batch = f.alerts(now + 3001, false, |_| false);
        if n == 1 {
            assert_eq!(
                notification(&batch, false).unwrap().1,
                "2 spreadsheets to check."
            );
            let single = notification(&batch[..1], false).unwrap();
            assert!(!single.0.contains(".xlsx") && single.1.contains("Plan!B3"), "{single:?}");
            assert_eq!(
                notification(&batch[..1], true).unwrap().1,
                "1 spreadsheet to check."
            );
        } else {
            assert!(batch.is_empty());
        }
        assert!(f.alerts(now + 5000, false, |_| false).is_empty());
        f = Folder::load(f.dir.clone()).unwrap();
        assert!(f.next(now).is_none());
    }
    f.stop().unwrap();
}

#[test]
fn suppressed_and_incomplete_checks_stay_quiet() {
    for mode in [
        "muted",
        "excel",
        "paused",
        "incomplete",
        "warning",
        "restored",
    ] {
        let (root, mut f) = setup(mode);
        let path = root.join("Plan.xlsx");
        book(&path, 0);
        f.scan(0, true).unwrap();
        book(&path, 1);
        f.scan(10, true).unwrap();
        let job = f.next(QUIET + 10).unwrap();
        let mut summary = blocking();
        summary.complete = mode != "incomplete";
        summary.blocking = !matches!(mode, "warning" | "restored");
        summary.unchanged = mode == "restored";
        f.finish(&job, summary, QUIET + 10, mode == "paused")
            .unwrap();
        assert!(f
            .alerts(2 * QUIET, mode == "muted", |_| mode == "excel")
            .is_empty());
        assert!(f.alerts(3 * QUIET, false, |_| false).is_empty());
        if mode == "restored" {
            assert!(f.rows().is_empty());
        }
        if mode == "incomplete" {
            assert!(f.coverage().limited());
            f.retry();
            assert_eq!(f.next(3 * QUIET), Some(job.clone()));
        }
        if mode == "warning" {
            assert!(f.rows()[0].bulk);
            f.mark(&job).unwrap();
            assert!(f.rows().is_empty());
            assert_eq!(fs::read_dir(&f.dir).unwrap().count(), 2);
        }
        f.stop().unwrap();
    }
}

#[test]
fn no_and_ambiguous_pairing_are_explicit() {
    let (root, mut f) = setup("choice");
    book(&root.join("Budget v3.xlsx"), 0);
    f.scan(0, true).unwrap();
    book(&root.join("Budget v4 FINAL.xlsx"), 1);
    f.scan(10, true).unwrap();
    let row = f.rows().remove(0);
    assert!(row.suggested.is_some());
    f.pair(&row.job, None).unwrap();
    assert!(f.rows().is_empty());
    book(&root.join("Budget v5.xlsx"), 2);
    f.scan(20, true).unwrap();
    let row = f.rows().remove(0);
    // Two earlier versions: the most recently changed one is suggested.
    let v4 = f
        .books
        .iter()
        .find(|(_, b)| b.relative == Path::new("Budget v4 FINAL.xlsx"))
        .map(|(id, b)| b.choice(id));
    assert!(row.new_file && row.suggested == v4);
    assert!(f.next(2 * QUIET).is_none());
    assert!(f.pair(&row.job, Some("../../elsewhere")).is_err());
    f.pair(&row.job, None).unwrap();
    assert_ne!(
        stem(Path::new("Budget 2026.xlsx")),
        stem(Path::new("Budget 2027.xlsx"))
    );
    f.stop().unwrap();
}

#[test]
fn partial_saves_and_limits_are_visible() {
    assert!(online(0x1000) && online(0x40000) && online(0x400000) && !online(0x20));
    let (root, mut f) = setup("partial");
    let path = root.join("Plan.xlsx");
    book(&path, 0);
    f.scan(0, true).unwrap();
    fs::write(&path, b"PK").unwrap();
    f.scan(2, true).unwrap();
    assert_eq!(f.rows()[0].message, UNREADABLE);
    fs::File::create(&path)
        .unwrap()
        .set_len(stream::FULL_FILE + 1)
        .unwrap();
    f.scan(3, true).unwrap();
    assert_eq!(f.rows()[0].message, LARGE_CHANGED);
    let temp = root.join("tmp.tmp");
    book(&temp, 123);
    fs::rename(temp, &path).unwrap();
    f.scan(4, true).unwrap();
    assert!(f.rows()[0].comparable);
    f.stop().unwrap();
}

// Optional local measurement. Supply a synthetic workbook, never a user file.
#[test]
#[ignore = "requires ATTESTORY_FOLDER_BENCH and a 32-second idle sample"]
fn measure_folder_if_requested() {
    let Some(file) = std::env::var_os("ATTESTORY_FOLDER_BENCH") else {
        return;
    };
    let (root, mut f) = setup("measure");
    for i in 0..500 {
        fs::copy(&file, root.join(format!("Plan {i}.xlsx"))).unwrap();
    }
    f.scan(1, true).unwrap();
    assert_eq!(f.books.len(), 500);
    eprintln!(
        "copies per 100: {} bytes; PID {}",
        f.total() / 5,
        std::process::id()
    );
    let mut watcher = notify::recommended_watcher(|_: notify::Result<notify::Event>| {}).unwrap();
    let mut tracking = watch::Folders::new();
    tracking.set(&mut watcher, vec![root.clone()]);
    for i in 1..=32 {
        std::thread::sleep(std::time::Duration::from_secs(1));
        if i == 30 {
            tracking.refresh(&mut watcher);
            f.scan(30001, false).unwrap();
        }
        assert!(f.next(i * 1000).is_none());
        assert!(f.alerts(i * 1000, false, |_| false).is_empty());
    }
    let dir = f.dir.clone();
    f.stop().unwrap();
    assert!(!dir.exists());
    assert_eq!(fs::read_dir(&root).unwrap().count(), 500);
    drop(watcher);
    fs::remove_dir_all(root.parent().unwrap()).unwrap();
}

#[test]
fn restart_between_comparison_and_notification_does_not_lose_the_alert() {
    let (root, mut f) = setup("pending");
    let path = root.join("Report.xlsx");
    book(&path, 0);
    f.scan(0, true).unwrap();
    book(&path, 1);
    f.scan(10, true).unwrap();
    for i in 0..3 {
        let now = QUIET + 10 + i * 10000;
        let job = f.next(now).unwrap();
        f.finish(&job, blocking(), now, false).unwrap();
        if i > 0 {
            assert_eq!(
                f.alerts(now + 4000, false, |_| false).len(),
                usize::from(i == 1)
            );
        }
        f = Folder::load(f.dir.clone()).unwrap();
        f.scan(now + 5000, true).unwrap();
    }
    f.stop().unwrap();
}

#[test]
fn version_choice_cannot_silently_switch_to_a_newer_baseline() {
    let (root, mut f) = setup("pair-race");
    let path = root.join("Budget v3.xlsx");
    book(&path, 0);
    f.scan(0, true).unwrap();
    book(&root.join("Budget v4.xlsx"), 1);
    f.scan(1, true).unwrap();
    let row = f.rows().remove(0);
    let token = row.suggested.unwrap();
    book(&path, 2);
    f.scan(2, true).unwrap();
    let previous = f.rows().into_iter().find(|r| !r.new_file).unwrap();
    f.mark(&previous.job).unwrap();
    assert!(f.pair(&row.job, Some(&token)).is_err());
    let updated = f.rows().remove(0);
    f.pair(&updated.job, updated.suggested.as_deref()).unwrap();
    assert_eq!(f.rows()[0].job.base, previous.job.hash);
    f.stop().unwrap();
}

#[test]
fn coverage_separates_saved_copies_from_live_workbooks_and_recovers() {
    let (root, mut f) = setup("coverage");
    let path = root.join("Old.xlsx");
    book(&path, 1);
    book(&root.join("Other.xlsx"), 2);
    let mut steps = vec![];
    f.scan_with_progress(10, true, |done, total| steps.push((done, total)))
        .unwrap();
    assert_eq!(steps, [(0, 2), (1, 2), (2, 2)]);
    assert_eq!(f.coverage().covered, 2);
    fs::remove_file(&path).unwrap();
    book(&root.join("New.xlsx"), 3);
    f.scan(20, true).unwrap();
    let view = f.view(false);
    assert_eq!(view.count, 2);
    let c = view.coverage.unwrap();
    // A deleted file is counted on its own, not as a failed check.
    assert_eq!(
        (c.covered, c.missing, c.unavailable, c.pending),
        (1, 1, 0, 1)
    );
    assert!(!c.limited());
    f.interrupted = true;
    assert_eq!(f.coverage().covered, 0);
    book(&path, 1);
    f.scan(30, true).unwrap();
    assert_eq!(f.coverage().covered, 2);
    assert!(!f.coverage().limited());
    f.stop().unwrap();
}

#[test]
fn switch_is_quiet_and_rejects_jobs_from_the_previous_folder() {
    let (root, mut f) = setup("switch");
    let other = root.with_extension("new");
    fs::create_dir(&other).unwrap();
    let source = root.join("Report.xlsx");
    book(&source, 1);
    f.scan(1, true).unwrap();
    let id = f.books.keys().next().unwrap().clone();
    let copy = f.copy(&id, &f.books[&id].seen);
    book(&source, 2);
    f.scan(2, true).unwrap();
    let old_job = f.rows()[0].job.clone();
    let target = other.join("Report.xlsx");
    book(&target, 1);
    let candidate = Folder::prepare(f.dir.clone(), other.clone()).unwrap();
    f.switch_to(candidate, |_, _| {}).unwrap();
    assert!(!copy.exists());
    assert!(source.exists() && target.exists());
    assert!(f.rows().is_empty());
    assert!(f.next(QUIET + 100).is_none());
    let mut reopened = Folder::load(f.dir.clone()).unwrap();
    assert_eq!(reopened.root, other.canonicalize().unwrap());
    book(&target, 2);
    reopened.scan(100, true).unwrap();
    assert!(reopened.mark(&old_job).is_err());
    assert_eq!(reopened.rows().len(), 1);
    reopened.stop().unwrap();
}

#[test]
fn invalid_switch_preserves_index_and_copies() {
    let (root, mut f) = setup("switch-failure");
    book(&root.join("Report.xlsx"), 1);
    f.scan(1, true).unwrap();
    let index = || fs::read(f.dir.join("index.json")).unwrap();
    let saved = index();
    let other = root.with_extension("other");
    fs::create_dir(&other).unwrap();
    let candidate = Folder::prepare(f.dir.clone(), other.clone()).unwrap();
    fs::remove_dir(&other).unwrap();
    assert!(f.switch_to(candidate, |_, _| {}).is_err());
    assert_eq!(fs::read(f.dir.join("index.json")).unwrap(), saved);
    let original = Folder::load(f.dir.clone()).unwrap();
    assert!(original
        .bytes(original.books.keys().next().unwrap(), true)
        .is_ok());
    let same = Folder::prepare(f.dir.clone(), root).unwrap();
    assert!(f.switch_to(same, |_, _| {}).is_err());
    assert_eq!(fs::read(f.dir.join("index.json")).unwrap(), saved);
    f.stop().unwrap();
}

#[test]
fn switching_from_an_older_installation_to_an_empty_folder() {
    let (root, mut f) = setup("legacy-switch");
    f.scoped_ids = false;
    book(&root.join("Original.xlsx"), 1);
    f.scan(1, true).unwrap();
    let mut f = Folder::load(f.dir.clone()).unwrap();
    let sub = root.join("Archive");
    fs::create_dir(&sub).unwrap();
    fs::write(sub.join("Broken.xlsx"), b"partial").unwrap();
    let candidate = Folder::prepare(f.dir.clone(), sub.clone()).unwrap();
    assert!(f.switch_to(candidate, |_, _| {}).is_err());
    assert_eq!(Folder::load(f.dir.clone()).unwrap().root, f.root);
    fs::remove_file(sub.join("Broken.xlsx")).unwrap();
    let candidate = Folder::prepare(f.dir.clone(), sub.clone()).unwrap();
    f.switch_to(candidate, |_, _| {}).unwrap();
    assert!(f.books.is_empty());
    assert_eq!(fs::read_dir(&f.dir).unwrap().count(), 1);
    assert_eq!(
        Folder::load(f.dir.clone()).unwrap().root,
        sub.canonicalize().unwrap()
    );
    let question = switch_message(Path::new("West/Budget"), Path::new("East/Budget"));
    assert!(question.contains("West") && question.contains("East"));
    assert!(question.contains("Your spreadsheets stay where they are.") && !question.contains("change list"));
    f.stop().unwrap();
}

#[test]
fn possible_mistakes_require_intent_and_cannot_be_bulk_reviewed() {
    let (root, mut f) = setup("intent");
    let path = root.join("Forecast.xlsx");
    book(&path, 0);
    f.scan(1, true).unwrap();
    book(&path, 1);
    f.scan(2, true).unwrap();
    let job = f.rows()[0].job.clone();
    let mut result = blocking();
    assert!(f.acknowledge(&job, &result, false).is_err());
    f.finish(&job, result.clone(), QUIET + 3, true).unwrap();
    assert!(!f.rows()[0].bulk);
    f.mark_all(&[job.clone()]).unwrap();
    assert_eq!(f.rows()[0].job, job);
    // The window can't make a possible mistake one click by leaving it out.
    assert!(f.acknowledge(&job, &worth_reviewing(), false).is_err());
    result.complete = false;
    assert!(f.acknowledge(&job, &result, true).is_err());
    result.complete = true;
    f.acknowledge(&job, &result, true).unwrap();
    assert!(f.rows().is_empty());
    fs::remove_dir_all(root.parent().unwrap()).unwrap();
}

fn worth_reviewing() -> Summary {
    Summary {
        pattern: None,
        text: "Formula changed · Plan!B3".into(),
        blocking: false,
        complete: true,
        unchanged: false,
        alerts: vec![],
        mistakes: vec![],
    }
}

#[test]
fn changes_worth_reviewing_take_one_click_and_join_bulk_review() {
    let (root, mut f) = setup("reviewed");
    for name in [
        "A.xlsx",
        "B.xlsx",
        "Partial.xlsx",
        "Waiting.xlsx",
        "Mistake.xlsx",
    ] {
        book(&root.join(name), 0);
    }
    f.scan(1, true).unwrap();
    for name in [
        "A.xlsx",
        "B.xlsx",
        "Partial.xlsx",
        "Waiting.xlsx",
        "Mistake.xlsx",
    ] {
        book(&root.join(name), 1);
    }
    f.scan(2, true).unwrap();
    let job = |name: &str| f.rows().into_iter().find(|r| r.name == name).unwrap().job;
    let (a, b, partial, waiting, mistake) = (
        job("A.xlsx"),
        job("B.xlsx"),
        job("Partial.xlsx"),
        job("Waiting.xlsx"),
        job("Mistake.xlsx"),
    );
    // One click, no confirmation, with or without the background result.
    f.acknowledge(&a, &worth_reviewing(), false).unwrap();
    let mut incomplete = worth_reviewing();
    incomplete.complete = false;
    for (item, summary) in [
        (&b, worth_reviewing()),
        (&partial, incomplete),
        (&mistake, blocking()),
    ] {
        f.finish(item, summary, QUIET + 3, true).unwrap();
    }
    let bulk: Vec<_> = f
        .rows()
        .into_iter()
        .filter(|r| r.bulk)
        .map(|r| r.name)
        .collect();
    assert_eq!(bulk, ["B.xlsx"]);
    f.mark_all(&[b.clone(), partial.clone(), waiting.clone(), mistake.clone()])
        .unwrap();
    let left: BTreeSet<_> = f.rows().into_iter().map(|r| r.name).collect();
    assert_eq!(
        left,
        BTreeSet::from([
            "Partial.xlsx".into(),
            "Waiting.xlsx".into(),
            "Mistake.xlsx".into()
        ])
    );
    let mut window = worth_reviewing();
    window.complete = false;
    assert!(f.acknowledge(&partial, &window, false).is_err());
    fs::remove_dir_all(root.parent().unwrap()).unwrap();
}

fn problem(key: &str, location: &str, open_key: &str) -> Summary {
    Summary {
        pattern: None,
        text: "A formula changed".into(),
        blocking: true,
        complete: true,
        unchanged: false,
        alerts: vec![Alert {
            key: key.into(),
            open_key: Some(open_key.into()),
            place: None,
            location: location.into(),
            title: "Formula replaced".into(),
        }],
        mistakes: vec![open_key.into()],
    }
}

#[test]
fn a_possible_mistake_marked_as_reviewed_stays_quiet_while_it_stays() {
    // "Mark as reviewed? The possible mistake stays in this version.": the
    // next saves that keep it don't alert again. Once a save is checked
    // without it, bringing it back does.
    let (root, mut f) = setup("reviewed-quiet");
    let path = root.join("Forecast.xlsx");
    book(&path, 0);
    f.scan(1, true).unwrap();
    let open = r#"["stale_result","Sheet1!E11"]"#;
    let stale = |n: usize| problem(&format!(r#"["stale_result","Sheet1!E11",{n}]"#), "Sheet1!E11", open);
    let mut at = QUIET;
    let mut save = |f: &mut Folder, n: usize, summary: Summary| {
        book(&path, n);
        f.scan(at, true).unwrap();
        let job = f.next(at + QUIET).unwrap();
        f.finish(&job, summary, at + QUIET, false).unwrap();
        let alerts = f.alerts(at + 2 * QUIET, false, |_| false).len();
        at += 3 * QUIET;
        (job, alerts)
    };
    let (job, alerts) = save(&mut f, 1, stale(1));
    assert_eq!(alerts, 1);
    f.mark(&job).unwrap();
    assert_eq!(save(&mut f, 2, stale(2)).1, 0);
    let (job, _) = save(&mut f, 3, stale(3));
    f.mark(&job).unwrap();
    let (job, _) = save(&mut f, 4, worth_reviewing());
    f.mark(&job).unwrap();
    assert_eq!(save(&mut f, 5, stale(5)).1, 1);
    f.stop().unwrap();
}

#[test]
fn a_possible_mistake_set_aside_in_excel_is_set_aside_in_the_folder() {
    // "It’s intentional" on Excel's row: the folder's comparison of the same
    // save no longer counts the file as to check, or alerts for it, also
    // after a restart and once Excel has closed it. "Restore finding" undoes
    // it; so does a comparison that no longer finds the mistake.
    let (root, mut f) = setup("aside");
    let path = root.join("Forecast.xlsx");
    book(&path, 0);
    f.scan(1, true).unwrap();
    book(&path, 1);
    f.scan(2, true).unwrap();
    let open = r#"["formula_replaced","Sheet1!E11"]"#;
    let folder = r#"["formula_replaced","Sheet1!E11",0,0,"=E10/D10"]"#;
    let path = f.root.join("Forecast.xlsx");
    let keys = |k: &[&str]| k.iter().map(|k| k.to_string()).collect::<BTreeSet<_>>();
    assert!(f.set_aside_in_excel(&path, keys(&[open]), &keys(&[open])));
    assert!(!f.set_aside_in_excel(&path, keys(&[open]), &keys(&[open])));
    let job = f.next(2 * QUIET).unwrap();
    f.finish(&job, problem(folder, "Sheet1!E11", open), 2 * QUIET, false).unwrap();
    assert!(f.alerts(3 * QUIET, false, |_| false).is_empty());
    let quiet = |f: &Folder| {
        let row = f.rows().into_iter().find(|r| r.name == "Forecast.xlsx").unwrap();
        let c = f.coverage();
        !row.needs && row.message == "Changed. Marked intentional in Excel." && c.needs == 0 && c.findings.is_empty()
    };
    assert!(quiet(&f));
    // A restart: kept, and Excel's fresh check, which sees no change, says
    // nothing about it.
    let mut f = Folder::load(f.dir.clone()).unwrap();
    f.scan(3 * QUIET, true).unwrap();
    assert!(!f.set_aside_in_excel(&path, keys(&[]), &keys(&[])));
    let job = f.next(3 * QUIET).unwrap();
    f.finish(&job, problem(folder, "Sheet1!E11", open), 3 * QUIET, false).unwrap();
    assert!(quiet(&f));
    // Another possible mistake in the same save still counts.
    let mut two = problem(folder, "Sheet1!E11", open);
    two.mistakes.push(r#"["formula_replaced","Sheet1!F11"]"#.into());
    f.finish(&job, two, 3 * QUIET, false).unwrap();
    assert!(f.rows().into_iter().any(|r| r.needs));
    f.finish(&job, problem(folder, "Sheet1!E11", open), 3 * QUIET, false).unwrap();
    assert!(quiet(&f));
    // "Restore finding": to check again.
    assert!(f.set_aside_in_excel(&path, keys(&[]), &keys(&[open])));
    assert!(f.rows().into_iter().any(|r| r.needs) && f.coverage().needs == 1);
    // Set aside again, then fixed: once it comes back, it counts.
    assert!(f.set_aside_in_excel(&path, keys(&[open]), &keys(&[open])));
    assert!(quiet(&f));
    f.finish(&job, worth_reviewing(), 3 * QUIET, false).unwrap();
    f.finish(&job, problem(folder, "Sheet1!E11", open), 3 * QUIET, false).unwrap();
    assert!(f.rows().into_iter().any(|r| r.needs));
    f.stop().unwrap();
}

#[test]
fn an_alert_for_an_open_workbook_is_not_repeated_after_a_restart() {
    let (root, mut f) = setup("open");
    let path = root.join("Forecast.xlsx");
    book(&path, 0);
    f.scan(1, true).unwrap();
    // Saved in Excel: the open-workbook check alerted with its own key.
    book(&path, 1);
    f.scan(2, true).unwrap();
    let open = r#"["formula_replaced","Plan!B4"]"#;
    let folder = r#"["formula_replaced","Plan!B4",0,0,"=B2*2"]"#;
    f.remember(&f.root.join("Forecast.xlsx"), [open.to_string()]);
    // Restart before the folder comparison of that save.
    let mut f = Folder::load(f.dir.clone()).unwrap();
    f.scan(QUIET, true).unwrap();
    let job = f.next(2 * QUIET).unwrap();
    f.finish(&job, problem(folder, "Plan!B4", open), 2 * QUIET, false)
        .unwrap();
    assert!(f.alerts(3 * QUIET, false, |_| false).is_empty());
    // A row inserted above it: the folder key holds, the address doesn't.
    book(&path, 2);
    f.scan(4 * QUIET, true).unwrap();
    let job = f.next(5 * QUIET).unwrap();
    let moved = problem(folder, "Plan!B5", r#"["formula_replaced","Plan!B5"]"#);
    f.finish(&job, moved.clone(), 5 * QUIET, false).unwrap();
    assert!(f.alerts(6 * QUIET, false, |_| false).is_empty());
    // A different problem still alerts.
    book(&path, 3);
    f.scan(7 * QUIET, true).unwrap();
    let job = f.next(8 * QUIET).unwrap();
    let mut second = moved;
    second.alerts.push(Alert {
        key: r#"["formula_removed","Plan!C9",0,0,"=C8*2"]"#.into(),
        open_key: Some(r#"["formula_removed","Plan!C10"]"#.into()),
        place: None,
        location: "Plan!C10".into(),
        title: "Formula removed".into(),
    });
    f.finish(&job, second, 8 * QUIET, false).unwrap();
    let batch = f.alerts(9 * QUIET, false, |_| false);
    assert_eq!(batch.len(), 1);
    assert_eq!(batch[0].1.location, "Plan!C10");
    f.stop().unwrap();
}

#[test]
fn an_index_and_a_summary_from_the_earlier_version_still_load() {
    let (root, mut f) = setup("earlier");
    book(&root.join("Plan.xlsx"), 0);
    f.scan(1, true).unwrap();
    // The earlier version's alerts had no open-workbook key.
    let summary: Summary = serde_json::from_str(
        r#"{"text":"x","complete":true,"blocking":true,"review":false,
            "alerts":[{"key":"[\"formula_replaced\",\"Plan!B3\"]","title":"t","location":"Plan!B3"}]}"#,
    )
    .unwrap();
    assert!(summary.alerts[0].open_key.is_none());
    let mut index: serde_json::Value =
        serde_json::from_slice(&fs::read(f.dir.join("index.json")).unwrap()).unwrap();
    for book in index["books"].as_object_mut().unwrap().values_mut() {
        book["known"] = serde_json::json!([r#"["formula_replaced","Plan!B3"]"#]);
    }
    fs::write(
        f.dir.join("index.json"),
        serde_json::to_vec(&index).unwrap(),
    )
    .unwrap();
    let loaded = Folder::load(f.dir.clone()).unwrap();
    assert_eq!(loaded.books.len(), 1);
    assert!(loaded.books.values().all(|b| b.known.len() == 1));
    f.stop().unwrap();
}

// ---------------------------------------------------------------- testers

fn workbook(path: &Path, sheets: &[&str], n: usize, age_days: u64) {
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent).unwrap();
    }
    let mut w = zip::ZipWriter::new(fs::File::create(path).unwrap());
    w.start_file("xl/workbook.xml", zip::write::FileOptions::default())
        .unwrap();
    let list: String = sheets
        .iter()
        .enumerate()
        .map(|(i, s)| format!(r#"<sheet name="{s}" sheetId="{}"/>"#, i + 1))
        .collect();
    write!(w, "<workbook><sheets>{list}</sheets><!--{n}--></workbook>").unwrap();
    w.finish().unwrap();
    let when = SystemTime::now() - std::time::Duration::from_secs(age_days * 86_400 + 60);
    fs::File::options()
        .write(true)
        .open(path)
        .unwrap()
        .set_modified(when)
        .unwrap();
}

fn named<'a>(rows: &'a [Row], name: &str) -> &'a Row {
    rows.iter().find(|r| r.name == name).unwrap()
}

fn choice_of(f: &Folder, relative: &str) -> String {
    let (id, b) = f
        .books
        .iter()
        .find(|(_, b)| b.relative == Path::new(relative))
        .unwrap();
    b.choice(id)
}

#[test]
fn names_of_the_same_spreadsheet_share_a_stem() {
    let same = [
        ("Budget v3.xlsx", "Budget v4.xlsx"),
        ("Budget.xlsx", "Budget (1).xlsx"),
        ("Budget.xlsx", "Budget - Copy.xlsx"),
        ("Budget.xlsx", "Budget copy 2.xlsx"),
        ("Budget.xlsx", "Budget - Copy (2).xlsx"),
        ("Close Nov 2026.xlsx", "Close Dec 2026.xlsx"),
        ("Cash forecast 12.21.26.xlsx", "Cash forecast 12.28.26.xlsx"),
        ("Cash 2026-12-21.xlsx", "Cash 2026-12-28.xlsx"),
        ("Cash 12-21-2026.xlsx", "Cash 12-28-2026.xlsx"),
        ("Cash 21 Dec 2026.xlsx", "Cash 28 Dec 2026.xlsx"),
        ("Cash 21.12.2026.xlsx", "Cash 12.28.2026.xlsx"),
        ("Close Nov.xlsx", "Close Dec.xlsx"),
        ("Close November 2026.xlsx", "Close Dec. 2026.xlsx"),
        ("2026-11-30 Close.xlsx", "2026-12-31 Close.xlsx"),
        ("Budget 2026 v2.xlsx", "Budget 2026 FINAL.xlsx"),
        ("Budget 2026 Nov.xlsx", "Budget 2026 Dec.xlsx"),
    ];
    for (a, b) in same {
        let (a, b) = (stem(Path::new(a)), stem(Path::new(b)));
        assert!(!a.is_empty());
        assert_eq!(a, b);
    }
    let different = [
        ("Budget 2026.xlsx", "Budget 2027.xlsx"),
        ("Budget 2026.xlsx", "Budget.xlsx"),
        ("Budget.xlsx", "Forecast.xlsx"),
        ("Plan 12.xlsx", "Plan 13.xlsx"),
    ];
    for (a, b) in different {
        assert_ne!(stem(Path::new(a)), stem(Path::new(b)), "{a} {b}");
    }
    assert_eq!(stem(Path::new("Budget 2026.xlsx")), "budget 2026");
}

#[test]
fn each_next_version_is_suggested() {
    let pairs = [
        ("Budget.xlsx", "Budget (1).xlsx"),
        ("Budget.xlsx", "Budget - Copy.xlsx"),
        ("Close Nov 2026.xlsx", "Close Dec 2026.xlsx"),
        ("Cash forecast 12.21.26.xlsx", "Cash forecast 12.28.26.xlsx"),
    ];
    for (n, (earlier, next)) in pairs.into_iter().enumerate() {
        let (root, mut f) = setup(&format!("pair{n}"));
        workbook(&root.join(earlier), &["Plan"], 0, 7);
        f.scan(clock(), true).unwrap();
        workbook(&root.join(next), &["Plan"], 1, 0);
        f.scan(clock(), true).unwrap();
        let rows = f.rows();
        let row = named(&rows, next);
        assert_eq!(row.suggested, Some(choice_of(&f, earlier)), "{next}");
        f.stop().unwrap();
    }
}

#[test]
fn the_most_recent_of_several_earlier_versions_is_suggested() {
    let (root, mut f) = setup("latest");
    workbook(&root.join("Budget v2.xlsx"), &["Plan", "Inputs"], 0, 9);
    workbook(
        &root.join("Budget v3.xlsx"),
        &["Plan", "Inputs", "Old"],
        1,
        2,
    );
    workbook(&root.join("Forecast.xlsx"), &["Plan"], 2, 1);
    workbook(&root.join("Budget 2027.xlsx"), &["Plan", "Inputs"], 3, 0);
    f.scan(clock(), true).unwrap();
    // A sheet added and one removed: still at least half shared.
    workbook(
        &root.join("Budget v4.xlsx"),
        &["Plan", "Inputs", "Notes"],
        4,
        0,
    );
    f.scan(clock(), true).unwrap();
    let rows = f.rows();
    let row = named(&rows, "Budget v4.xlsx");
    let (v2, v3) = (
        choice_of(&f, "Budget v2.xlsx"),
        choice_of(&f, "Budget v3.xlsx"),
    );
    assert_eq!(row.suggested.as_ref(), Some(&v3));
    assert_eq!(row.likely[..2], [v3, v2]);
    assert!(!row.likely.contains(&choice_of(&f, "Budget 2027.xlsx")));
    f.stop().unwrap();
}

#[test]
fn too_few_shared_sheets_means_no_suggestion_but_still_a_likely_choice() {
    let (root, mut f) = setup("sheets");
    workbook(&root.join("Budget v3.xlsx"), &["Plan", "Inputs"], 0, 2);
    f.scan(clock(), true).unwrap();
    workbook(&root.join("Budget v4.xlsx"), &["Plan", "A", "B", "C"], 1, 0);
    f.scan(clock(), true).unwrap();
    let rows = f.rows();
    let row = named(&rows, "Budget v4.xlsx");
    assert!(row.suggested.is_none());
    assert_eq!(row.likely, [choice_of(&f, "Budget v3.xlsx")]);
    f.stop().unwrap();
}

#[test]
fn a_missing_file_can_be_removed_and_is_not_a_failed_check() {
    let (root, mut f) = setup("removed");
    let path = root.join("Plan.xlsx");
    book(&path, 0);
    book(&root.join("Other.xlsx"), 5);
    f.scan(1, true).unwrap();
    fs::remove_file(&path).unwrap();
    f.scan(2, true).unwrap();
    let rows = f.rows();
    assert_eq!(rows.len(), 1);
    assert!(rows[0].missing && rows[0].message == MISSING);
    let c = f.coverage();
    assert!(!c.limited());
    assert_eq!((c.missing, c.unavailable, c.covered), (1, 0, 1));
    let dir = f.dir.clone();
    let copies = || fs::read_dir(&dir).unwrap().count();
    assert_eq!(copies(), 3);
    f.remove(&rows[0].job).unwrap();
    assert!(f.rows().is_empty());
    assert_eq!(f.books.len(), 1);
    assert_eq!(copies(), 2);
    // A present file can't be removed this way.
    let other = f.books.iter().map(|(id, b)| b.job(id)).next().unwrap();
    assert!(f.remove(&other).is_err());
    // Back again: a new file.
    book(&path, 0);
    f.scan(3, true).unwrap();
    assert!(f.rows()[0].new_file);
    f.stop().unwrap();
}

#[test]
fn a_renamed_or_moved_file_keeps_its_saved_copy_quietly() {
    let (root, mut f) = setup("renamed");
    book(&root.join("Plan.xlsx"), 0);
    book(&root.join("Twin A.xlsx"), 7);
    book(&root.join("Twin B.xlsx"), 7);
    f.scan(1, true).unwrap();
    let seen = f
        .books
        .values()
        .find(|b| b.relative == Path::new("Plan.xlsx"))
        .unwrap()
        .seen
        .clone();
    fs::rename(root.join("Plan.xlsx"), root.join("Plan final.xlsx")).unwrap();
    f.scan(2, true).unwrap();
    assert!(f.rows().is_empty());
    fs::create_dir(root.join("Archive")).unwrap();
    fs::rename(
        root.join("Plan final.xlsx"),
        root.join("Archive/Plan final.xlsx"),
    )
    .unwrap();
    f.scan(3, true).unwrap();
    assert!(f.rows().is_empty());
    let (id, b) = f.books.iter().find(|(_, b)| b.seen == seen).unwrap();
    assert_eq!(b.relative, Path::new("Archive/Plan final.xlsx"));
    assert!(f.copy(id, &seen).exists());
    assert_eq!(f.books.len(), 3);
    assert_eq!(fs::read_dir(&f.dir).unwrap().count(), 4);
    // Two files with the same contents: which one moved can't be told.
    fs::rename(root.join("Twin A.xlsx"), root.join("Twin C.xlsx")).unwrap();
    fs::rename(root.join("Twin B.xlsx"), root.join("Twin D.xlsx")).unwrap();
    f.scan(4, true).unwrap();
    let rows = f.rows();
    assert_eq!(rows.iter().filter(|r| r.missing).count(), 2);
    assert_eq!(rows.iter().filter(|r| r.new_file).count(), 2);
    // Survives a restart.
    let reopened = Folder::load(f.dir.clone()).unwrap();
    assert_eq!(reopened.books.len(), 5);
    f.stop().unwrap();
}

#[test]
fn online_only_files_are_grouped_and_become_a_quiet_starting_point() {
    let (root, mut f) = setup("online");
    book(&root.join("Plan.xlsx"), 0);
    f.scan(1, true).unwrap();
    // A new file arrives online only.
    book(&root.join("Client.xlsx"), 1);
    f.scan(2, true).unwrap();
    for b in f.books.values_mut().filter(|b| b.seen.is_empty()) {
        b.issue = ONLINE.into();
        b.current.clear();
    }
    assert!(f.rows().is_empty());
    let c = f.coverage();
    assert_eq!((c.online, c.total, c.unavailable), (1, 2, 0));
    assert!(!c.limited());
    // Downloaded: its first copy is the starting point, with no question.
    f.scan(3, true).unwrap();
    assert!(f.rows().is_empty());
    assert!(f.books.values().all(|b| !b.seen.is_empty()));
    assert!(f.next(QUIET * 3).is_none());
    assert!(f.alerts(QUIET * 3, false, |_| false).is_empty());
    f.stop().unwrap();
}

#[test]
fn password_protected_workbooks_are_recognized_without_reading_them() {
    let (root, mut f) = setup("locked");
    // An encrypted workbook is an OLE compound file holding an
    // EncryptedPackage stream, not a ZIP.
    let mut locked = vec![0xD0, 0xCF, 0x11, 0xE0, 0xA1, 0xB1, 0x1A, 0xE1];
    locked.resize(1024, 0);
    locked.extend("EncryptedPackage".encode_utf16().flat_map(u16::to_le_bytes));
    locked.resize(4096, 0);
    fs::write(root.join("Locked.xlsx"), &locked).unwrap();
    // The same signature without that stream is just unreadable.
    let mut other = locked.clone();
    other.truncate(1024);
    other.resize(4096, 0);
    fs::write(root.join("Odd.xlsx"), &other).unwrap();
    book(&root.join("Plan.xlsx"), 0);
    f.scan(1, true).unwrap();
    let issue = |name: &str| {
        f.books
            .values()
            .find(|b| b.relative == Path::new(name))
            .unwrap()
            .issue
            .clone()
    };
    assert_eq!(issue("Locked.xlsx"), PROTECTED);
    assert_eq!(issue("Odd.xlsx"), UNREADABLE);
    let rows = f.rows();
    assert_eq!(rows.len(), 1);
    assert_eq!(rows[0].name, "Odd.xlsx");
    let c = f.coverage();
    assert_eq!((c.protected, c.unavailable, c.total), (1, 1, 3));
    f.stop().unwrap();
}

#[test]
fn notifications_name_the_cell_unless_details_are_hidden() {
    let alert = Alert {
        key: "k".into(),
        open_key: None,
        place: Some("Line 12, Total (Revenue!F13)".into()),
        location: "Revenue!F13".into(),
        title: "A formula was replaced by a number".into(),
    };
    let batch = [("Forecast.xlsx".to_string(), alert)];
    assert_eq!(
        notification(&batch, false).unwrap(),
        ("Forecast".to_string(), "A formula was replaced by a number at Line 12, Total (Revenue!F13).".to_string())
    );
    assert_eq!(
        notification(&batch, true).unwrap(),
        ("Attestory".to_string(), "1 spreadsheet to check.".to_string())
    );
}

// ---------------------------------------------------------------- first look

fn look(f: &Folder) -> FirstLook {
    f.first_look(|_| false).unwrap()
}

fn found(blocking: usize, complete: bool, text: &str) -> Found {
    Found {
        complete,
        blocking,
        text: text.into(),
        ..Default::default()
    }
}

#[test]
fn the_newest_of_three_versions_is_compared_with_the_one_before_it() {
    let (root, mut f) = setup("first-family");
    workbook(&root.join("Budget v1.xlsx"), &["Plan", "Costs"], 1, 3);
    workbook(&root.join("Budget v2.xlsx"), &["Plan", "Costs"], 2, 2);
    workbook(&root.join("Budget v3.xlsx"), &["Plan", "Costs"], 3, 1);
    f.scan(clock(), true).unwrap();
    let l = look(&f);
    assert_eq!(l.earlier.len(), 1);
    let pair = &l.earlier[0];
    assert_eq!(
        (pair.name.as_str(), pair.older_name.as_str()),
        ("Budget v3.xlsx", "Budget v2.xlsx")
    );
    assert_eq!(pair.newer, choice_of(&f, "Budget v3.xlsx"));
    assert_eq!(pair.older, choice_of(&f, "Budget v2.xlsx"));
    assert!(pair.text.is_none());
    // The comparison runs in the background, then the lint of each file.
    assert_eq!(
        l.next,
        Some(FirstJob {
            token: pair.newer.clone(),
            older: Some(pair.older.clone())
        })
    );
    f.first_compared(&pair.newer, &pair.older, "2 inputs changed.")
        .unwrap();
    let l = look(&f);
    assert_eq!(l.earlier[0].text.as_deref(), Some("2 inputs changed."));
    assert!(l.next.as_ref().is_some_and(|j| j.older.is_none()));
    f.stop().unwrap();
}

#[test]
fn unrelated_files_and_different_years_have_no_earlier_version() {
    let (root, mut f) = setup("first-unrelated");
    workbook(&root.join("Plan.xlsx"), &["Plan"], 1, 2);
    workbook(&root.join("Forecast.xlsx"), &["Plan"], 2, 1);
    workbook(&root.join("Budget 2026.xlsx"), &["Plan"], 3, 2);
    workbook(&root.join("Budget 2027.xlsx"), &["Plan"], 4, 1);
    f.scan(clock(), true).unwrap();
    assert!(look(&f).earlier.is_empty());
    f.stop().unwrap();
}

#[test]
fn earlier_versions_are_listed_newest_first() {
    let (root, mut f) = setup("first-order");
    workbook(&root.join("Budget v3.xlsx"), &["Plan"], 1, 4);
    workbook(&root.join("Budget v4.xlsx"), &["Plan"], 2, 2);
    workbook(&root.join("Close Nov.xlsx"), &["Close"], 3, 3);
    workbook(&root.join("Close Dec.xlsx"), &["Close"], 4, 1);
    // Too few shared sheets: not the same spreadsheet.
    workbook(&root.join("Cash v1.xlsx"), &["A", "B", "C"], 5, 3);
    workbook(&root.join("Cash v2.xlsx"), &["D"], 6, 1);
    f.scan(clock(), true).unwrap();
    let names: Vec<_> = look(&f).earlier.into_iter().map(|p| p.name).collect();
    assert_eq!(names, ["Close Dec.xlsx", "Budget v4.xlsx"]);
    f.stop().unwrap();
}

#[test]
fn not_the_same_file_is_remembered_after_a_restart() {
    let (root, mut f) = setup("first-not-same");
    workbook(&root.join("Budget v1.xlsx"), &["Plan"], 1, 2);
    workbook(&root.join("Budget v2.xlsx"), &["Plan"], 2, 1);
    f.scan(clock(), true).unwrap();
    let key = look(&f).earlier[0].key.clone();
    f.not_same(&key).unwrap();
    assert!(look(&f).earlier.is_empty());
    let mut again = Folder::load(f.dir.clone()).unwrap();
    again.scan(clock(), true).unwrap();
    assert!(look(&again).earlier.is_empty());
    assert!(again.not_same("not a pair").is_err());
    again.stop().unwrap();
}

#[test]
fn an_existing_ref_error_is_listed_and_never_alerts() {
    let (root, mut f) = setup("first-ref");
    let path = root.join("Plan.xlsx");
    workbook(&path, &["Plan"], 1, 1);
    f.scan(clock(), true).unwrap();
    let token = choice_of(&f, "Plan.xlsx");
    assert_eq!(
        look(&f).next,
        Some(FirstJob {
            token: token.clone(),
            older: None
        })
    );
    f.first_found(&token, found(1, true, "14 cells show #REF!"))
        .unwrap();
    let l = look(&f);
    assert_eq!(l.mistakes.len(), 1);
    assert_eq!(l.mistakes[0].name, "Plan.xlsx");
    assert_eq!(l.mistakes[0].text, "14 cells show #REF!");
    assert!(l.next.is_none());
    assert_eq!(l.unchecked, 0);
    assert!(f.rows().is_empty());
    assert!(f
        .books
        .values()
        .all(|b| b.known.is_empty() && b.pending.is_none()));
    assert!(f.alerts(clock() + 3 * QUIET, false, |_| false).is_empty());
    // An unrelated save: its comparison with the starting copy has no new
    // problem, so still no alert.
    workbook(&path, &["Plan"], 2, 0);
    let now = clock();
    f.scan(now, true).unwrap();
    let job = f.next(now + QUIET + 1).unwrap();
    let quiet = Summary {
        pattern: None,
        text: "1 cell changed.".into(),
        complete: true,
        blocking: false,
        unchanged: false,
        alerts: vec![],
        mistakes: vec![],
    };
    f.finish(&job, quiet, now + QUIET + 2, false).unwrap();
    assert!(f.alerts(now + 3 * QUIET, false, |_| false).is_empty());
    // A stale token is refused.
    assert!(f.first_found("x.y", found(1, true, "x")).is_err());
    f.stop().unwrap();
}

#[test]
fn a_file_with_only_warnings_is_not_mentioned() {
    let (root, mut f) = setup("first-warnings");
    workbook(&root.join("Plan.xlsx"), &["Plan"], 1, 1);
    f.scan(clock(), true).unwrap();
    f.first_found(&choice_of(&f, "Plan.xlsx"), found(0, true, ""))
        .unwrap();
    let l = look(&f);
    assert!(l.mistakes.is_empty() && l.earlier.is_empty());
    assert_eq!((l.unchecked, l.waiting), (0, 0));
    assert!(l.next.is_none());
    f.stop().unwrap();
}

#[test]
fn incomplete_checks_and_online_files_are_counted_as_not_checked() {
    let (root, mut f) = setup("first-unchecked");
    workbook(&root.join("Large.xlsx"), &["Plan"], 1, 1);
    workbook(&root.join("Client.xlsx"), &["Plan"], 2, 1);
    workbook(&root.join("Plan.xlsx"), &["Plan"], 3, 1);
    f.scan(clock(), true).unwrap();
    // Client.xlsx was only online at the first scan: no copy, never read.
    let client = choice_of(&f, "Client.xlsx");
    for b in f.books.values_mut() {
        if b.relative == Path::new("Client.xlsx") {
            b.issue = ONLINE.into();
            b.seen.clear();
            b.current.clear();
        }
    }
    assert!(f.saved(&client).is_err());
    f.first_found(&choice_of(&f, "Large.xlsx"), found(0, false, ""))
        .unwrap();
    let view = f.view(false);
    assert_eq!(view.watched.len(), 2);
    assert!(view.watched.iter().all(|(name, ms, _)| name != "Client.xlsx" && *ms == 0));
    assert_eq!(f.coverage().latest_check_ms, 0);
    let l = look(&f);
    assert_eq!(l.unchecked, 2);
    assert_eq!(l.waiting, 1);
    assert_eq!(l.next.unwrap().token, choice_of(&f, "Plan.xlsx"));
    f.stop().unwrap();
}

#[test]
fn files_open_in_excel_are_checked_first() {
    let (root, mut f) = setup("first-open");
    workbook(&root.join("A.xlsx"), &["Plan"], 1, 1);
    workbook(&root.join("B.xlsx"), &["Plan"], 2, 1);
    f.scan(clock(), true).unwrap();
    let open = f.root.join("B.xlsx");
    let l = f.first_look(|p| p == open).unwrap();
    assert_eq!(l.next.unwrap().token, choice_of(&f, "B.xlsx"));
    f.stop().unwrap();
}

#[test]
fn done_ends_the_summary_for_good_until_another_folder() {
    let (root, mut f) = setup("first-done");
    workbook(&root.join("Plan.xlsx"), &["Plan"], 1, 1);
    // Not before the first scan has finished.
    assert!(f.first_look(|_| false).is_none());
    f.scan(clock(), true).unwrap();
    assert!(f.first_look(|_| false).is_some());
    // Closing or restarting before "Done" keeps it, with its results.
    f.first_found(
        &choice_of(&f, "Plan.xlsx"),
        found(1, true, "1 cell shows #REF!"),
    )
    .unwrap();
    let mut again = Folder::load(f.dir.clone()).unwrap();
    assert!(again.first_look(|_| false).is_none());
    again.scan(clock(), true).unwrap();
    assert_eq!(look(&again).mistakes.len(), 1);
    again.first_done().unwrap();
    // What it found stays listed after "Done", also after a restart, until
    // the file changes; there is no summary any more.
    assert!(look(&again).done);
    assert_eq!(look(&again).mistakes.len(), 1);
    let mut third = Folder::load(again.dir.clone()).unwrap();
    third.scan(clock(), true).unwrap();
    assert!(look(&third).done && look(&third).earlier.is_empty());
    assert_eq!(look(&third).mistakes.len(), 1);
    workbook(&root.join("Plan.xlsx"), &["Plan"], 2, 1);
    third.scan(clock(), true).unwrap();
    let id = third.books.keys().next().unwrap().clone();
    let b = third.books.get_mut(&id).unwrap();
    b.seen = b.current.clone();
    assert!(third.first_look(|_| false).is_none());
    // Another folder starts over.
    let other = root.parent().unwrap().join("other");
    fs::create_dir_all(&other).unwrap();
    workbook(&other.join("Plan.xlsx"), &["Plan"], 1, 1);
    let next = Folder::prepare(third.dir.clone(), other).unwrap();
    third.switch_to(next, |_, _| {}).unwrap();
    let l = look(&third);
    assert!(l.mistakes.is_empty());
    assert_eq!(l.waiting, 1);
    third.stop().unwrap();
}

#[test]
fn a_folder_watched_with_the_earlier_version_gets_no_summary() {
    let (root, mut f) = setup("first-old-index");
    workbook(&root.join("Plan.xlsx"), &["Plan"], 1, 1);
    f.scan(clock(), true).unwrap();
    let mut index: serde_json::Value =
        serde_json::from_slice(&fs::read(f.dir.join("index.json")).unwrap()).unwrap();
    index.as_object_mut().unwrap().remove("first");
    fs::write(
        f.dir.join("index.json"),
        serde_json::to_vec(&index).unwrap(),
    )
    .unwrap();
    let mut loaded = Folder::load(f.dir.clone()).unwrap();
    loaded.scan(clock(), true).unwrap();
    assert!(loaded.first_look(|_| false).is_none());
    loaded.stop().unwrap();
}

#[test]
fn looking_at_the_summary_leaves_the_starting_copies_unchanged() {
    let (root, mut f) = setup("first-copies");
    workbook(&root.join("Budget v1.xlsx"), &["Plan"], 1, 2);
    workbook(&root.join("Budget v2.xlsx"), &["Plan"], 2, 1);
    workbook(&root.join("Plan.xlsx"), &["Plan"], 3, 1);
    f.scan(clock(), true).unwrap();
    let state = |f: &Folder| {
        let mut files: Vec<_> = fs::read_dir(&f.dir)
            .unwrap()
            .flatten()
            .filter(|e| e.path().extension().is_some_and(|x| x == "copy"))
            .map(|e| (e.file_name(), fs::read(e.path()).unwrap()))
            .collect();
        files.sort();
        let originals: Vec<_> = ["Budget v1.xlsx", "Budget v2.xlsx", "Plan.xlsx"]
            .iter()
            .map(|n| {
                let p = root.join(n);
                (
                    fs::read(&p).unwrap(),
                    fs::metadata(&p).unwrap().modified().unwrap(),
                )
            })
            .collect();
        let seen: Vec<_> = f.books.values().map(|b| b.seen.clone()).collect();
        (files, originals, seen)
    };
    let before = state(&f);
    let pair = look(&f).earlier.remove(0);
    let newer = f.saved(&pair.newer).unwrap();
    let older = f.saved(&pair.older).unwrap();
    assert_eq!(digest(&newer), pair.newer.split_once('.').unwrap().1);
    assert_eq!(digest(&older), pair.older.split_once('.').unwrap().1);
    f.first_compared(&pair.newer, &pair.older, "1 cell changed.")
        .unwrap();
    for name in ["Budget v1.xlsx", "Budget v2.xlsx", "Plan.xlsx"] {
        f.first_found(&choice_of(&f, name), found(1, true, "1 cell shows #REF!"))
            .unwrap();
    }
    f.not_same(&pair.key).unwrap();
    assert_eq!(state(&f), before);
    f.first_done().unwrap();
    assert_eq!(state(&f), before);
    f.stop().unwrap();
}

#[test]
fn the_first_look_at_500_files() {
    let (root, mut f) = setup("first-500");
    for n in 0..250 {
        workbook(&root.join(format!("Report {n} v1.xlsx")), &["Plan"], n, 2);
        workbook(&root.join(format!("Report {n} v2.xlsx")), &["Plan"], n, 1);
    }
    let start = Instant::now();
    f.scan(clock(), true).unwrap();
    let scanned = start.elapsed();
    let start = Instant::now();
    let l = look(&f);
    let looked = start.elapsed();
    assert_eq!(l.earlier.len(), 250);
    assert_eq!(l.waiting, 500);
    eprintln!("first scan of 500 files: {scanned:?}; summary: {looked:?}");
    assert!(looked < Duration::from_secs(1));
    f.stop().unwrap();
}

#[test]
fn the_window_can_only_show_a_spreadsheet_of_the_folder() {
    let (root, mut f) = setup("show");
    book(&root.join("Plan.xlsx"), 0);
    let path = f.root.join("Plan.xlsx");
    f.scan(1, true).unwrap();
    let (id, current) = f.books.iter().map(|(id, b)| (id.clone(), b.current.clone())).next().unwrap();
    assert_eq!(f.source(&id, Some(&current)).unwrap(), (path.clone(), false));
    assert_eq!(f.source(&id, Some("an older version")).unwrap(), (path.clone(), true));
    let outside = root.parent().unwrap().join("Other.xlsx");
    book(&outside, 0);
    for made_up in [path.to_string_lossy().to_string(), outside.to_string_lossy().to_string(),
                    "../Other.xlsx".to_string(), String::new()] {
        assert!(f.source(&made_up, None).is_err(), "{made_up}");
    }
    // A book whose stored place leaves the folder is refused too.
    f.books.get_mut(&id).unwrap().relative = PathBuf::from("../Other.xlsx");
    assert!(f.source(&id, None).is_err());
    fs::remove_file(outside).unwrap();
}

#[test]
fn a_possible_mistake_of_the_first_scan_can_be_shown_in_excel() {
    let (root, mut f) = setup("first-show");
    let path = root.join("Plan.xlsx");
    workbook(&path, &["Plan"], 1, 1);
    f.scan(clock(), true).unwrap();
    let token = choice_of(&f, "Plan.xlsx");
    let (id, hash) = token.split_once('.').unwrap();
    let mut first = found(1, true, "14 cells show #REF!");
    first.location = Some("Plan!B2".into());
    f.first_found(&token, first).unwrap();
    let l = look(&f);
    // The row names the spreadsheet by its ID and the starting copy that was
    // checked, never by a path, and the first cell with a possible mistake.
    assert_eq!((l.mistakes[0].id.as_str(), l.mistakes[0].hash.as_str()), (id, hash));
    assert_eq!(l.mistakes[0].location.as_deref(), Some("Plan!B2"));
    assert_eq!(f.source(id, Some(hash)).unwrap(), (f.root.join("Plan.xlsx"), false));
    // Anything but one sheet and one cell is dropped, not shown.
    for bad in ["Plan!B2:C3", "B2", "Plan!", "C:\\Plan.xlsx", "Plan!B0"] {
        let mut odd = found(1, true, "x");
        odd.location = Some(bad.into());
        f.first_found(&token, odd).unwrap();
        assert_eq!(look(&f).mistakes[0].location, None, "{bad}");
    }
    f.stop().unwrap();
}

#[test]
fn manual_preview_keeps_background_check_and_expires_on_save() {
    let (root, mut f) = setup("manual-preview");
    let path = root.join("Plan.xlsx");
    book(&path, 0);
    f.scan(1, true).unwrap();
    book(&path, 1);
    f.scan(2, true).unwrap();
    assert_eq!(f.coverage().awaiting_comparison, 1);
    assert!(f.coverage().findings.is_empty());
    let job = f.rows()[0].job.clone();
    f.books.get_mut(&job.id).unwrap().preview = Some((job.clone(), blocking()));
    assert_eq!(f.coverage().awaiting_comparison, 0);
    assert_eq!(f.coverage().findings[0].job, job);
    assert!(!f.coverage().findings[0].first);
    assert!(f.rows()[0].needs);
    assert_eq!(f.coverage().needs, 1);
    assert!(f.next(3).is_none());
    assert_eq!(f.next(QUIET + 3), Some(job));
    book(&path, 2);
    f.scan(4, true).unwrap();
    assert!(!f.rows()[0].needs);
    assert_eq!(f.coverage().needs, 0);
    assert_eq!(f.coverage().awaiting_comparison, 1);
    assert!(f.coverage().findings.is_empty());
    let latest = f.rows()[0].job.clone();
    f.finish(&latest, blocking(), QUIET + 5, true).unwrap();
    let c = f.coverage();
    assert_eq!(c.findings.len(), 1);
    assert_eq!(c.findings[0].job, latest);
    assert_eq!(c.findings[0].checked_ms, QUIET + 5);
    assert_eq!(f.coverage().awaiting_comparison, 0);
    fs::remove_dir_all(root.parent().unwrap()).unwrap();
}

// A workbook last changed `secs` seconds ago.
fn aged(path: &Path, n: usize, secs: u64) {
    book(path, n);
    let when = SystemTime::now() - Duration::from_secs(secs);
    fs::File::options()
        .write(true)
        .open(path)
        .unwrap()
        .set_modified(when)
        .unwrap();
}
fn issue_of<'a>(f: &'a Folder, relative: &str) -> &'a str {
    &f.books
        .values()
        .find(|b| b.relative == Path::new(relative))
        .unwrap()
        .issue
}
fn watched(f: &Folder) -> usize {
    f.books.values().filter(|b| !b.seen.is_empty()).count()
}

#[test]
fn the_500_most_recently_changed_of_530_are_watched() {
    let (root, mut f) = setup("newest-500");
    // File 0 changed longest ago, file 529 most recently.
    for n in 0..530 {
        aged(&root.join(format!("{n}.xlsx")), n, 10_000 - n as u64 * 10);
    }
    f.scan(clock(), true).unwrap();
    assert_eq!(watched(&f), 500);
    for n in 0..30 {
        assert_eq!(issue_of(&f, &format!("{n}.xlsx")), UNWATCHED);
    }
    assert!(issue_of(&f, "30.xlsx").is_empty());
    // They can be read: there are just too many. Said once, never per row,
    // and not as a possible-mistake summary line.
    let c = f.coverage();
    assert_eq!((c.unwatched, c.unavailable, c.covered), (30, 0, 500));
    assert!(!c.limited());
    assert!(f.rows().is_empty());
    assert_eq!(look(&f).unchecked, 0);
    assert_eq!(
        fs::read_dir(&f.dir)
            .unwrap()
            .filter(|e| e
                .as_ref()
                .unwrap()
                .path()
                .extension()
                .is_some_and(|x| x == "copy"))
            .count(),
        500
    );
    f.stop().unwrap();
}

#[test]
fn a_file_that_changes_takes_the_place_of_the_quietest_one() {
    let (root, mut f) = setup("newest-place");
    for n in 0..502 {
        aged(&root.join(format!("{n}.xlsx")), n, 10_000 - n as u64 * 10);
    }
    f.scan(1, true).unwrap();
    assert_eq!(issue_of(&f, "0.xlsx"), UNWATCHED);
    assert_eq!(issue_of(&f, "1.xlsx"), UNWATCHED);
    // Two quiet files change: one has an unreviewed change, one a possible
    // mistake. Neither loses its place, even when a sync tool later puts
    // back a timestamp older than any other.
    let (changed, mistaken) = (root.join("2.xlsx"), root.join("3.xlsx"));
    aged(&changed, 1000, 5);
    aged(&mistaken, 1000, 5);
    f.scan(2, true).unwrap();
    let id = f.id(Path::new("3.xlsx"));
    f.finish(&f.books[&id].job(&id), blocking(), QUIET + 2, true)
        .unwrap();
    let when = SystemTime::now() - Duration::from_secs(20_000);
    for path in [&changed, &mistaken] {
        fs::File::options()
            .write(true)
            .open(path)
            .unwrap()
            .set_modified(when)
            .unwrap();
    }
    // File 0 changes: it takes the place of the quietest file that has
    // nothing waiting, 4.xlsx, whose saved copy goes.
    let quiet = f.id(Path::new("4.xlsx"));
    let quiet_copy = f.copy(&quiet, &f.books[&quiet].seen);
    assert!(quiet_copy.exists());
    aged(&root.join("0.xlsx"), 7, 0);
    f.scan(3, false).unwrap();
    assert!(issue_of(&f, "0.xlsx").is_empty());
    assert!(issue_of(&f, "2.xlsx").is_empty() && f.books[&f.id(Path::new("2.xlsx"))].ready());
    assert!(issue_of(&f, "3.xlsx").is_empty() && f.books[&id].needs());
    assert_eq!(issue_of(&f, "4.xlsx"), UNWATCHED);
    assert!(f.books[&quiet].seen.is_empty() && !quiet_copy.exists());
    assert_eq!(watched(&f), 500);
    assert_eq!(f.coverage().unwatched, 2);
    // Its first version is a quiet starting point: nothing to compare with.
    let zero = &f.books[&f.id(Path::new("0.xlsx"))];
    assert!(!zero.seen.is_empty() && !zero.ready());
    // The same after a restart.
    let mut again = Folder::load(f.dir.clone()).unwrap();
    again.scan(4, true).unwrap();
    assert_eq!(issue_of(&again, "4.xlsx"), UNWATCHED);
    assert_eq!(watched(&again), 500);
    again.stop().unwrap();
}

#[test]
fn a_large_file_says_whether_it_changed() {
    let (root, mut f) = setup("large");
    let big = root.join("Big.xlsx");
    fs::File::create(&big)
        .unwrap()
        .set_len(stream::FULL_FILE + 1)
        .unwrap();
    let grown = root.join("Grown.xlsx");
    book(&grown, 0);
    f.scan(1, true).unwrap();
    let row = |f: &Folder, name: &str| {
        let rows = f.rows();
        let r = named(&rows, name);
        (r.message.clone(), r.large)
    };
    // First seen: too large to check. Not "changed", not "couldn't be read".
    assert_eq!(row(&f, "Big.xlsx"), (TOO_LARGE.to_string(), true));
    let c = f.coverage();
    assert_eq!((c.large, c.unavailable), (1, 0));
    // Unchanged, also after a restart.
    f.scan(2, true).unwrap();
    assert_eq!(row(&f, "Big.xlsx").0, TOO_LARGE);
    let mut f = Folder::load(f.dir.clone()).unwrap();
    f.scan(3, true).unwrap();
    assert_eq!(row(&f, "Big.xlsx").0, TOO_LARGE);
    // Changed, and from then on.
    fs::File::options()
        .write(true)
        .open(&big)
        .unwrap()
        .set_len(stream::FULL_FILE + 2)
        .unwrap();
    f.scan(4, true).unwrap();
    assert_eq!(row(&f, "Big.xlsx").0, LARGE_CHANGED);
    f.scan(5, true).unwrap();
    assert_eq!(row(&f, "Big.xlsx").0, LARGE_CHANGED);
    // A watched file that grew too large did change.
    fs::File::create(&grown)
        .unwrap()
        .set_len(stream::FULL_FILE + 1)
        .unwrap();
    f.scan(6, true).unwrap();
    assert_eq!(row(&f, "Grown.xlsx"), (LARGE_CHANGED.to_string(), true));
    let c = f.coverage();
    assert_eq!((c.large, c.unavailable), (2, 0));
    f.stop().unwrap();
}

#[test]
fn the_first_look_is_counted_until_it_is_done() {
    let (root, mut f) = setup("first-progress");
    for n in 0..3 {
        book(&root.join(format!("{n}.xlsx")), n);
    }
    // Before the folder is read, after choosing it or a restart: checking.
    assert!(f.coverage().scanning);
    f.scan(1, true).unwrap();
    let progress = |f: &Folder| f.coverage().first.map(|p| (p.total, p.left, p.compares));
    assert_eq!(progress(&f), Some((3, 3, 0)));
    assert_eq!(f.coverage().latest_check_ms, 0);
    let token = choice_of(&f, "0.xlsx");
    f.first_found(&token, found(2, true, "2 cells show #REF!")).unwrap();
    assert_eq!(progress(&f), Some((3, 2, 0)));
    // Found so far, for setup; too few checks yet to tell the pace.
    let first = f.coverage().first.unwrap();
    assert_eq!((first.mistakes, first.eta_ms), (1, None));
    let checked = f.coverage().latest_check_ms;
    assert!(checked > 0);
    let files = f.view(false).watched;
    assert!(files.contains(&("0.xlsx".into(), checked, false)));
    assert!(files.contains(&("1.xlsx".into(), 0, false)));
    // A restart in the middle: still checking, the same two left.
    let mut f = Folder::load(f.dir.clone()).unwrap();
    assert!(f.coverage().scanning);
    f.scan(2, true).unwrap();
    assert_eq!(progress(&f), Some((3, 2, 0)));
    assert!(f.coverage().checking());
    for name in ["1.xlsx", "2.xlsx"] {
        let token = choice_of(&f, name);
        f.first_found(&token, found(0, true, "")).unwrap();
    }
    // Done: nothing left, so "You’re up to date" is true now.
    assert_eq!(progress(&f), None);
    assert!(!f.coverage().checking());
    f.stop().unwrap();
}

#[test]
fn comparisons_of_earlier_versions_are_part_of_the_first_look() {
    let (root, mut f) = setup("first-compares");
    workbook(&root.join("Budget v1.xlsx"), &["Plan"], 1, 2);
    workbook(&root.join("Budget v2.xlsx"), &["Plan"], 2, 1);
    f.scan(1, true).unwrap();
    for name in ["Budget v1.xlsx", "Budget v2.xlsx"] {
        let token = choice_of(&f, name);
        f.first_found(&token, found(0, true, "")).unwrap();
    }
    let p = f.coverage().first.unwrap();
    assert_eq!((p.total, p.left, p.compares), (2, 0, 1));
    let (newer, older) = (
        choice_of(&f, "Budget v2.xlsx"),
        choice_of(&f, "Budget v1.xlsx"),
    );
    f.first_compared(&newer, &older, "2 inputs changed.")
        .unwrap();
    assert!(f.coverage().first.is_none());
    f.stop().unwrap();
}

#[test]
fn files_only_online_or_protected_are_not_a_failed_check() {
    let (root, mut f) = setup("calm-online");
    workbook(&root.join("Plan.xlsx"), &["Plan"], 1, 1);
    workbook(&root.join("Client.xlsx"), &["Plan"], 2, 1);
    workbook(&root.join("Locked.xlsx"), &["Plan"], 3, 1);
    f.scan(clock(), true).unwrap();
    for b in f.books.values_mut() {
        let issue = match b.relative.to_str() {
            Some("Client.xlsx") => ONLINE,
            Some("Locked.xlsx") => PROTECTED,
            _ => continue,
        };
        b.issue = issue.into();
        b.seen.clear();
        b.current.clear();
    }
    f.first_found(&choice_of(&f, "Plan.xlsx"), found(0, true, ""))
        .unwrap();
    let c = f.coverage();
    assert_eq!((c.online, c.protected, c.stopped), (1, 1, 0));
    assert!(!c.limited());
    // The first look still says they weren't read.
    assert_eq!(look(&f).unchecked, 2);
    f.stop().unwrap();
}

#[test]
fn a_first_look_that_stopped_halfway_is_a_failed_check() {
    let (root, mut f) = setup("calm-stopped");
    workbook(&root.join("Budget v1.xlsx"), &["Plan"], 1, 2);
    workbook(&root.join("Budget v2.xlsx"), &["Plan"], 2, 1);
    f.scan(clock(), true).unwrap();
    let (newer, older) = (
        choice_of(&f, "Budget v2.xlsx"),
        choice_of(&f, "Budget v1.xlsx"),
    );
    f.first_found(&older, found(0, true, "")).unwrap();
    // The check of one starting copy stopped halfway.
    f.first_found(&newer, found(0, false, "")).unwrap();
    assert_eq!(f.coverage().stopped, 1);
    assert!(f.coverage().limited());
    // The comparison with the earlier version failed: it isn't tried again
    // by itself, and it is counted until the first look is done.
    f.first_compare_failed(&newer, &older).unwrap();
    assert!(look(&f).next.is_none());
    assert_eq!(f.coverage().stopped, 2);
    assert!(f.coverage().first.is_none());
    // A comparison that worked, with nothing to say, isn't a failure.
    f.first_compared(&newer, &older, "").unwrap();
    assert_eq!(f.coverage().stopped, 1);
    f.first_done().unwrap();
    assert_eq!(f.coverage().stopped, 0);
    f.stop().unwrap();
}

#[test]
fn closing_in_excel_ends_the_quiet_wait() {
    // Closing a spreadsheet in Excel means its edits are done: its review
    // needn't wait the quiet period, whether the folder saw the save before
    // the close or only after it. Another file still waits.
    let (root, mut f) = setup("closed");
    let (plan, other, late) = (root.join("Plan.xlsx"), root.join("Other.xlsx"), root.join("Late.xlsx"));
    for p in [&plan, &other, &late] {
        book(p, 0);
    }
    f.scan(100, true).unwrap();
    book(&plan, 1);
    book(&other, 1);
    f.scan(200, true).unwrap();
    assert!(f.next(300).is_none());
    f.closed_in_excel(&plan, 300);
    let job = f.next(300).unwrap();
    assert_eq!(f.books[&job.id].relative, Path::new("Plan.xlsx"));
    f.finish(&job, blocking(), 300, true).unwrap();
    assert!(f.next(300).is_none());
    // Closed before the folder saw its last save.
    f.closed_in_excel(&late, 400);
    book(&late, 1);
    f.scan(500, true).unwrap();
    let job = f.next(500).unwrap();
    assert_eq!(f.books[&job.id].relative, Path::new("Late.xlsx"));
    // The close is used once: a later save waits again.
    f.finish(&job, blocking(), 500, true).unwrap();
    book(&late, 2);
    f.scan(600, true).unwrap();
    assert!(f.next(700).is_none());
    // A close long before a save doesn't count.
    f.closed_in_excel(&plan, 1000);
    book(&plan, 2);
    f.scan(1000 + CLOSED + 1, true).unwrap();
    let due = |f: &Folder, name: &str| f.books.values().find(|b| b.relative == Path::new(name)).unwrap().due;
    assert_eq!(due(&f, "Plan.xlsx"), 1000 + CLOSED + 1 + QUIET);
    f.stop().unwrap();
}

#[test]
fn the_first_looks_files_are_known_for_counting_once() {
    let (root, mut f) = setup("first-flagged");
    workbook(&root.join("Plan.xlsx"), &["Plan"], 1, 1);
    workbook(&root.join("Budget.xlsx"), &["Plan"], 9, 1);
    f.scan(clock(), true).unwrap();
    f.first_found(&choice_of(&f, "Plan.xlsx"), found(1, true, "A sum adds some cells twice")).unwrap();
    f.first_found(&choice_of(&f, "Budget.xlsx"), found(0, true, "")).unwrap();
    let c = f.coverage();
    let plan = f.root.join("Plan.xlsx").to_string_lossy().into_owned();
    let budget = f.root.join("Budget.xlsx").to_string_lossy().into_owned();
    assert!(first_flags(Some(&c), &plan) && !first_flags(Some(&c), &budget));
    assert_eq!(c.findings.len(), 1);
    assert!(c.findings[0].first);
    assert_eq!(c.findings[0].path, plan);
    assert!(c.findings[0].checked_ms > 0);
    // After "Done" the first look counts nothing.
    f.first_done().unwrap();
    assert!(!first_flags(Some(&f.coverage()), &plan));
    assert!(f.coverage().findings.is_empty());
    f.stop().unwrap();
}

#[test]
fn hidden_mistakes_come_first_in_the_first_look() {
    // A mistake nobody sees on opening the file comes before error cells
    // everybody sees. Otherwise rows keep the order they arrived in.
    let (root, mut f) = setup("first-hidden");
    for (n, name) in ["A.xlsx", "B.xlsx", "C.xlsx", "D.xlsx"].iter().enumerate() {
        workbook(&root.join(name), &["Plan"], n * 7 + 1, 2);
    }
    f.scan(clock(), true).unwrap();
    let shows = |text: &str| Found { visible: true, ..found(1, true, text) };
    f.first_found(&choice_of(&f, "A.xlsx"), shows("3 cells show #REF!")).unwrap();
    f.first_found(&choice_of(&f, "B.xlsx"), found(1, true, "A sum adds some cells twice")).unwrap();
    f.first_found(&choice_of(&f, "C.xlsx"), shows("1 cell shows #DIV/0!")).unwrap();
    f.first_found(&choice_of(&f, "D.xlsx"), found(1, true, "A formula’s range got shorter")).unwrap();
    let names: Vec<_> = look(&f).mistakes.into_iter().map(|m| m.name).collect();
    assert_eq!(names, ["B.xlsx", "D.xlsx", "A.xlsx", "C.xlsx"]);
    f.stop().unwrap();
}

#[test]
fn the_first_looks_results_stay_while_the_folder_is_away() {
    // The files didn't change: their possible mistakes are still there.
    // Nothing is checked until the folder is back.
    let (root, mut f) = setup("first-away");
    workbook(&root.join("Plan.xlsx"), &["Plan"], 1, 1);
    workbook(&root.join("Budget.xlsx"), &["Plan"], 9, 1);
    f.scan(clock(), true).unwrap();
    f.first_found(&choice_of(&f, "Plan.xlsx"), found(1, true, "1 cell shows #REF!")).unwrap();
    let away = root.with_extension("away");
    fs::rename(&root, &away).unwrap();
    assert!(f.scan(clock(), true).is_err());
    f.offline = true;
    f.interrupted = true;
    let l = look(&f);
    assert_eq!(l.mistakes.len(), 1);
    assert!(l.next.is_none());
    assert_eq!(l.waiting, 0);
    fs::rename(&away, &root).unwrap();
    f.stop().unwrap();
}

#[test]
fn the_watched_folder_holds_its_subfolders_files_only() {
    let root = Path::new("/Users/me/Reports");
    assert!(inside(root, Path::new("/Users/me/Reports/Q3/Plan.xlsx")));
    assert!(inside(root, Path::new("/Users/me/reports/Plan.xlsx")), "case as Windows and macOS");
    assert!(!inside(root, Path::new("/Users/me/Reports old/Plan.xlsx")));
    assert!(!inside(root, Path::new("/Users/me/Plan.xlsx")));
    assert!(!inside(Path::new(""), Path::new("/Users/me/Plan.xlsx")), "no folder");
}

#[test]
fn an_open_files_subfolder_is_shown_as_the_folders_rows_show_it() {
    let root = Path::new("/Users/me/Reports");
    let sub = |p: &str| subfolder_of(root, Path::new(p));
    assert_eq!(sub("/Users/me/Reports/Plan.xlsx").as_deref(), Some(""));
    assert_eq!(sub("/Users/me/Reports/2024/Plan.xlsx").as_deref(), Some("2024"));
    // With the system's separator, as the folder's own rows show it.
    assert_eq!(sub("/Users/me/Reports/Archive/Q3/Plan.xlsx"), Some(Path::new("Archive").join("Q3").display().to_string()));
    assert_eq!(sub("/Users/me/Downloads/Plan.xlsx"), None);
}

#[test]
fn a_save_waits_to_be_checked_only_once_the_quiet_period_is_over() {
    // While someone is still editing, the folder isn't behind: a changed
    // file counts as waiting once it's due, or when it's closed in Excel.
    let (root, mut f) = setup("awaiting");
    let plan = root.join("Plan.xlsx");
    book(&plan, 0);
    f.scan(clock(), true).unwrap();
    book(&plan, 1);
    let now = clock();
    f.scan(now, true).unwrap();
    assert_eq!(f.coverage().changed, 1);
    assert_eq!(f.coverage().awaiting_comparison, 0, "in its quiet period");
    f.closed_in_excel(&plan, now);
    assert_eq!(f.coverage().awaiting_comparison, 1, "closed: due now");
    f.stop().unwrap();
}

#[test]
fn the_tray_lists_the_first_looks_mistakes_in_the_windows_order() {
    let (root, mut f) = setup("tray-order");
    for (n, name) in ["A.xlsx", "B.xlsx", "C.xlsx", "D.xlsx"].iter().enumerate() {
        workbook(&root.join(name), &["Plan"], n * 7 + 1, 2);
    }
    f.scan(clock(), true).unwrap();
    let shows = |text: &str| Found { visible: true, ..found(1, true, text) };
    f.first_found(&choice_of(&f, "A.xlsx"), shows("3 cells show #REF!")).unwrap();
    f.first_found(&choice_of(&f, "B.xlsx"), found(1, true, "A sum adds some cells twice")).unwrap();
    f.first_found(&choice_of(&f, "C.xlsx"), shows("1 cell shows #DIV/0!")).unwrap();
    f.first_found(&choice_of(&f, "D.xlsx"), found(1, true, "A formula’s range got shorter")).unwrap();
    let window: Vec<_> = look(&f).mistakes.into_iter().map(|m| m.name).collect();
    let tray: Vec<_> = f.coverage().findings.iter()
        .map(|t| Path::new(&t.path).file_name().unwrap().to_string_lossy().into_owned()).collect();
    assert_eq!(tray, window);
    assert_eq!(tray, ["B.xlsx", "D.xlsx", "A.xlsx", "C.xlsx"]);
    f.stop().unwrap();
}

#[test]
fn the_tray_says_the_quiet_headings_in_the_window_s_words() {
    let words = |c: &Coverage| c.quiet_words();
    let mut c = Coverage { name: "Clients".into(), ..Default::default() };
    assert_eq!(words(&c).as_deref(), Some("Waiting for spreadsheets"));
    c.total = 10;
    assert_eq!(words(&c), None);
    c.covered = 10;
    assert_eq!(words(&c).as_deref(), Some("You’re up to date"));
    c.missing = 1;
    assert_eq!(words(&c).as_deref(), Some("Some spreadsheets are missing"));
    // Saves still settling come first, as in the window.
    c.settling = true;
    assert_eq!(words(&c).as_deref(), Some("Checking saved spreadsheets soon"));
    c.settling_count = 1;
    assert_eq!(words(&c).as_deref(), Some("1 spreadsheet saved"));
    c.settling_count = 2;
    assert_eq!(words(&c).as_deref(), Some("2 spreadsheets saved"));
    c.online = 2;
    assert_eq!(words(&c).as_deref(), Some("Watching 10 spreadsheets"));
    c.covered = 1;
    assert_eq!(words(&c).as_deref(), Some("Watching 1 spreadsheet"));
    assert_eq!(c.limited_words(), "Some checks couldn’t finish");
    c.offline = true;
    assert_eq!(c.limited_words(), "Can’t reach Clients");
    let heading = include_str!("../../../ui/coverage.js");
    for words in ["Waiting for spreadsheets", "Checking saved spreadsheets soon", "Some spreadsheets are missing",
        "You’re up to date", "Some checks couldn’t finish", "\"Can’t reach \"", "\"Watching \""] {
        assert!(heading.contains(words), "{words}");
    }
}

#[test]
fn the_time_left_follows_this_run_s_pace_per_byte() {
    let started = 1_000_000;
    // Every 2 s a check of 1000 bytes: 2 ms a byte.
    let even = |n: u64| (0..n).map(|i| (started + i * 2000, 1000)).collect::<Vec<_>>();
    // Fewer than 10 checks, or less than 15 s: not yet.
    assert_eq!(eta(even(9), started, 50_000), None);
    assert_eq!(eta((0..12).map(|i| (started + i * 100, 1000)).collect(), started, 50_000), None);
    assert_eq!(eta(even(10), started, 50_000), Some(100_000));
    // Nothing left: no estimate.
    assert_eq!(eta(even(10), started, 0), None);
    // Large files first: the pace per byte holds where a count would be off.
    // Ten checks of 10 kB, 20 s apart: 2 ms a byte, so 100 small files of
    // 1 kB left take 200 s, not the 2000 s ten-per-200-s would say.
    let large: Vec<_> = (0..10).map(|i| (started + i * 20_000, 10_000)).collect();
    assert_eq!(eta(large, started, 100 * 1000), Some(200_000));
    // Checks before this run started, such as before a restart, don't count.
    let mut checks = (0..10).map(|i| (i, 1000)).collect::<Vec<_>>();
    checks.extend(even(3));
    assert_eq!(eta(checks, started, 5000), None);
}

#[test]
fn the_time_left_is_between_the_pace_per_byte_and_per_file() {
    let started = 1_000_000;
    // Every 2 s a check of 1000 bytes: both paces agree, 50 files take 100 s.
    let even: Vec<_> = (0..10).map(|i| (started + i * 2000, 1000)).collect();
    assert_eq!(time_left(even.clone(), started, 50_000, 50), Some(100_000));
    // Not yet, or nothing left: no estimate, as by the pace per byte.
    assert_eq!(time_left(even[..9].to_vec(), started, 50_000, 50), None);
    assert_eq!(time_left(even, started, 0, 0), None);
    // Large files first: 200 s per byte, 2000 s per file, said as 632 s.
    let large: Vec<_> = (0..10).map(|i| (started + i * 20_000, 10_000)).collect();
    assert_eq!(time_left(large, started, 100 * 1000, 100), Some(632_455));
}

#[test]
fn after_hide_the_first_look_finishes_quietly() {
    // "Hide" while checking: no summary and nothing counted as to check,
    // but the files left are still checked and their possible mistakes
    // listed. Earlier versions are no longer compared.
    let (root, mut f) = setup("first-hide");
    workbook(&root.join("Budget v1.xlsx"), &["Plan"], 1, 2);
    workbook(&root.join("Budget v2.xlsx"), &["Plan"], 1, 1);
    workbook(&root.join("Plan.xlsx"), &["Plan"], 1, 1);
    f.scan(clock(), true).unwrap();
    assert_eq!(look(&f).earlier.len(), 1);
    f.first_done().unwrap();
    let after = look(&f);
    assert!(after.done && after.earlier.is_empty());
    assert!(after.next.as_ref().is_some_and(|j| j.older.is_none()));
    assert_eq!(f.coverage().first.unwrap().compares, 0);
    f.first_found(&choice_of(&f, "Plan.xlsx"), found(1, true, "1 cell shows #REF!")).unwrap();
    assert_eq!(look(&f).mistakes.len(), 1);
    let c = f.coverage();
    assert!(c.findings.is_empty());
    assert!(!first_flags(Some(&c), &f.root.join("Plan.xlsx").to_string_lossy()));
    f.stop().unwrap();
}

#[test]
fn a_wrong_earlier_file_can_be_undone() {
    // Compared with the wrong earlier file: "Not the same file" makes it new
    // again, with its choices, and removes the copy taken from the other.
    let (root, mut f) = setup("unpair");
    book(&root.join("Budget v3.xlsx"), 0);
    f.scan(100, true).unwrap();
    book(&root.join("Budget v4.xlsx"), 1);
    f.scan(200, true).unwrap();
    let row = f.rows().remove(0);
    assert!(!row.paired);
    f.pair(&row.job, row.suggested.as_deref()).unwrap();
    let row = f.rows().into_iter().find(|r| r.name == "Budget v4.xlsx").unwrap();
    assert!(row.paired && row.comparable);
    let copy = f.copy(&row.job.id, &row.job.base);
    assert!(copy.exists());
    // Checked since: the choice can still be undone.
    f.finish(&row.job, blocking(), QUIET + 300, false).unwrap();
    let row = f.rows().into_iter().find(|r| r.name == "Budget v4.xlsx").unwrap();
    assert!(row.paired);
    // A restart keeps it.
    let mut f = Folder::load(f.dir.clone()).unwrap();
    f.scan(QUIET + 400, true).unwrap();
    let row = f.rows().into_iter().find(|r| r.name == "Budget v4.xlsx").unwrap();
    assert!(row.paired);
    let before = f.total();
    f.unpair(&row.job).unwrap();
    assert!(!copy.exists());
    assert!(f.total() < before);
    let again = f.rows().into_iter().find(|r| r.name == "Budget v4.xlsx").unwrap();
    assert!(again.new_file && !again.paired && !again.comparable);
    assert!(again.suggested.is_some());
    // Twice, or for a file that wasn't paired, it's refused.
    assert!(f.unpair(&row.job).is_err());
    f.pair(&again.job, None).unwrap();
    let plain = f.rows().into_iter().find(|r| r.name == "Budget v4.xlsx");
    assert!(plain.is_none_or(|r| !r.paired));
    f.stop().unwrap();
}

#[test]
fn marking_a_chosen_earlier_file_as_reviewed_ends_the_choice() {
    let (root, mut f) = setup("unpair-reviewed");
    book(&root.join("Budget v3.xlsx"), 0);
    f.scan(100, true).unwrap();
    book(&root.join("Budget v4.xlsx"), 1);
    f.scan(200, true).unwrap();
    let row = f.rows().remove(0);
    f.pair(&row.job, row.suggested.as_deref()).unwrap();
    let row = f.rows().into_iter().find(|r| r.name == "Budget v4.xlsx").unwrap();
    assert!(row.paired);
    f.mark(&row.job).unwrap();
    assert!(f.rows().into_iter().all(|r| !r.paired));
    assert!(f.unpair(&row.job).is_err());
    f.stop().unwrap();
}

#[test]
fn a_first_look_file_changed_with_a_possible_mistake_is_one_row() {
    // Found by the first look, then changed with a possible mistake: the
    // change's row speaks for it, before "Done" and after, as in the tray.
    let (root, mut f) = setup("first-changed");
    let path = root.join("Plan.xlsx");
    workbook(&path, &["Plan"], 1, 1);
    let now = clock();
    f.scan(now, true).unwrap();
    f.first_found(&choice_of(&f, "Plan.xlsx"), found(1, true, "1 cell shows #REF!")).unwrap();
    workbook(&path, &["Plan"], 2, 1);
    f.scan(now + 1000, true).unwrap();
    // Changed, not checked yet: still the first look's.
    assert_eq!(look(&f).mistakes.len(), 1);
    let job = f.next(now + 3 * QUIET).unwrap();
    f.finish(&job, blocking(), now + 3 * QUIET, false).unwrap();
    assert!(look(&f).mistakes.is_empty());
    let c = f.coverage();
    assert_eq!(c.findings.len(), 1);
    assert!(!c.findings[0].first);
    f.first_done().unwrap();
    assert!(f.first_look(|_| false).is_none_or(|l| l.mistakes.is_empty()));
    f.stop().unwrap();
}

#[test]
fn a_version_reviewed_during_the_first_look_is_not_listed_again() {
    let (root, mut f) = setup("first-reviewed");
    workbook(&root.join("Plan.xlsx"), &["Plan"], 1, 1);
    f.scan(clock(), true).unwrap();
    f.first_found(&choice_of(&f, "Plan.xlsx"), found(1, true, "1 cell shows #REF!")).unwrap();
    assert_eq!(look(&f).mistakes.len(), 1);
    // A new version, reviewed: no longer the first look's, not checked again
    // by it, and not counted as a file that couldn't be checked.
    let id = f.books.keys().next().unwrap().clone();
    let b = f.books.get_mut(&id).unwrap();
    b.seen = "reviewed".into();
    let after = look(&f);
    assert!(after.mistakes.is_empty() && after.next.is_none());
    assert_eq!(after.unchecked, 0);
    assert!(f.coverage().first.is_none());
    f.stop().unwrap();
}

#[test]
fn a_version_marked_as_reviewed_keeps_its_check_time() {
    // Reviewing doesn't check the file again, and doesn't undo its check:
    // Recent activity and "Last checked" still show when this version was
    // checked, also after a restart. A later save has no time until it's
    // checked.
    let (root, mut f) = setup("reviewed-time");
    let path = root.join("Plan.xlsx");
    book(&path, 0);
    let now = clock();
    f.scan(now, true).unwrap();
    book(&path, 1);
    f.scan(now + 1, true).unwrap();
    let job = f.next(now + 1 + QUIET).unwrap();
    f.finish(&job, worth_reviewing(), now + 2 + QUIET, false).unwrap();
    let checked = now + 2 + QUIET;
    let shown = |f: &Folder| (f.view(false).watched, f.coverage().latest_check_ms);
    assert_eq!(shown(&f), (vec![("Plan.xlsx".into(), checked, false)], checked));
    f.mark(&job).unwrap();
    assert_eq!(shown(&f), (vec![("Plan.xlsx".into(), checked, false)], checked));
    let mut f = Folder::load(f.dir.clone()).unwrap();
    f.scan(checked + 1, true).unwrap();
    assert_eq!(shown(&f), (vec![("Plan.xlsx".into(), checked, false)], checked));
    book(&f.root.join("Plan.xlsx"), 2);
    f.scan(checked + 2, true).unwrap();
    assert_eq!(shown(&f), (vec![("Plan.xlsx".into(), 0, false)], 0));
    f.stop().unwrap();
}

#[test]
fn a_save_open_in_excel_waits_until_it_closes() {
    // Excel checks each save while the workbook is open: the folder doesn't
    // compare it 15 s later too, or say "Checking saved spreadsheets soon" for it.
    // Closed, it's compared right away.
    let (root, mut f) = setup("open-in-excel");
    let path = root.join("Plan.xlsx");
    book(&path, 0);
    f.scan(1, true).unwrap();
    book(&path, 1);
    f.scan(2, true).unwrap();
    let path = f.root.join("Plan.xlsx");
    f.open = [key(&path)].into();
    assert!(f.next(2 + 10 * QUIET).is_none());
    let c = f.coverage();
    assert!(!c.settling && c.awaiting_comparison == 0 && c.next_check_ms.is_none());
    f.open.clear();
    f.closed_in_excel(&path, 3);
    assert!(f.next(4).is_some());
    f.stop().unwrap();
}

#[test]
fn check_now_obeys_the_version_and_ignores_metadata_only_saves() {
    let (root, mut f) = setup("check-now");
    let path = root.join("Plan.xlsx");
    book(&path, 0);
    let now = clock();
    f.scan(now, true).unwrap();
    book(&path, 1);
    f.scan(now + 1, true).unwrap();
    let stale = f.rows().remove(0).job;
    book(&path, 2);
    f.scan(now + 2, true).unwrap();
    assert!(f.check_now(&[stale], now + 3).is_err());
    assert!(f.next(now + 3).is_none());
    let row = f.rows().remove(0);
    assert_eq!(row.waiting_until, Some(now + 2 + QUIET));
    assert_eq!(f.coverage().next_check_ms, row.waiting_until);
    f.check_now(std::slice::from_ref(&row.job), now + 4).unwrap();
    let job = f.next(now + 4).unwrap();
    let same = Summary { unchanged: true, blocking: false, alerts: vec![], ..blocking() };
    f.books.get_mut(&job.id).unwrap().preview = Some((job.clone(), same.clone()));
    assert!(f.rows().is_empty());
    f.finish(&job, same, now + 5, false).unwrap();
    assert!(f.rows().is_empty());
    assert_eq!(f.coverage().changed, 0);
    assert!(!f.coverage().settling);
    assert_eq!(f.view(false).watched, vec![("Plan.xlsx".into(), now + 5, true)]);
    f.stop().unwrap();
}
