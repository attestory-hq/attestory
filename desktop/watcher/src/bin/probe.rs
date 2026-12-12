//! attestory-watch-probe FOLDER OUT_DIR [QUIET_MS]
//!
//! Watches FOLDER exactly as the desktop app does and prints one JSON line
//! for each thing the app would do: `ready` (the app would check the workbook;
//! its bytes are written to OUT_DIR), `retry`, `skip`, `rescan` (it looked
//! again after lost events or a folder coming back), `missing` and
//! `watching` (the folder went away or is watched). Prints `watching` once
//! the watch is set up. For tests only.
//!
//! Commands on stdin, one per line: `drop on` / `drop off` ignore file events
//! or stop ignoring them, as when the system's queue overflows; `rescan`
//! acts as if the system said events were lost. Stops when stdin closes.

use std::collections::HashMap;
use std::io::{BufRead, Write};
use std::path::{Path, PathBuf};
use std::sync::mpsc::{channel, RecvTimeoutError};
use std::time::{Duration, Instant};

use attestory_watcher::{fingerprint, is_inside, lost_events, workbooks_in, Folders, Pipeline, Read};

const TICK: Duration = Duration::from_millis(20);
/// How often folders are checked for having gone or come back (5 s in the app).
const REFRESH: Duration = Duration::from_millis(200);
const MAX_BYTES: u64 = 200 * 1024 * 1024;

enum Msg {
    Event(notify::Event),
    Lost,
    Command(String),
    Stop,
}

fn json_str(s: &str) -> String {
    let mut out = String::from("\"");
    for c in s.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            c if (c as u32) < 0x20 => out.push_str(&format!("\\u{:04x}", c as u32)),
            c => out.push(c),
        }
    }
    out.push('"');
    out
}

fn say(line: String) {
    let mut out = std::io::stdout().lock();
    let _ = writeln!(out, "{line}");
    let _ = out.flush();
}

fn path_line(kind: &str, path: &Path) -> String {
    format!("{{\"kind\":\"{kind}\",\"path\":{}}}", json_str(&path.to_string_lossy()))
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    if args.len() < 3 {
        eprintln!("usage: attestory-watch-probe FOLDER OUT_DIR [QUIET_MS]");
        std::process::exit(2);
    }
    let folder = std::fs::canonicalize(&args[1]).expect("folder");
    let out_dir = PathBuf::from(&args[2]);
    let quiet = Duration::from_millis(args.get(3).and_then(|q| q.parse().ok()).unwrap_or(500));

    let (tx, rx) = channel();
    let events = tx.clone();
    let mut watcher = notify::recommended_watcher(move |res: notify::Result<notify::Event>| {
        let lost = lost_events(&res);
        let _ = match res {
            _ if lost => events.send(Msg::Lost),
            Ok(event) => events.send(Msg::Event(event)),
            Err(_) => Ok(()),
        };
    })
    .expect("watcher");
    let mut folders = Folders::new();
    folders.set(&mut watcher, vec![folder.clone()]);

    std::thread::spawn(move || {
        for line in std::io::stdin().lock().lines() {
            let Ok(line) = line else { break };
            let _ = tx.send(Msg::Command(line.trim().to_string()));
        }
        let _ = tx.send(Msg::Stop);
    });

    // What the app's store would know: the version of each workbook last seen.
    let mut seen: HashMap<PathBuf, Option<(u64, u64)>> =
        workbooks_in(&folder).into_iter().map(|p| (p.clone(), fingerprint(&p))).collect();
    say(format!("{{\"kind\":\"watching\",\"folder\":{}}}", json_str(&folder.to_string_lossy())));
    let tracked = |p: &Path| is_inside(&folder, p);
    let mut pipeline = Pipeline::new();
    let mut dropping = false;
    let mut count = 0u32;
    let mut last_refresh = Instant::now();
    let mut reported_missing = false;

    let rescan = |pipeline: &mut Pipeline, seen: &HashMap<PathBuf, Option<(u64, u64)>>| {
        say("{\"kind\":\"rescan\"}".into());
        for path in workbooks_in(&folder) {
            let now = fingerprint(&path);
            if seen.get(&path) != Some(&now) {
                pipeline.debouncer.force(&path, Instant::now());
            }
        }
    };

    // The same loop as the app's (desktop/src-tauri/src/checker.rs, `start`):
    // one message, then whatever has gone quiet.
    loop {
        match rx.recv_timeout(TICK) {
            Ok(Msg::Event(event)) if !dropping => {
                eprintln!("event {:?} {:?}", event.kind, event.paths);
                folders.on_event(&mut watcher, &event);
                if let Some((from, _)) = pipeline.on_event(&event, tracked, Instant::now()) {
                    pipeline.debouncer.forget(&from);
                }
            }
            Ok(Msg::Event(_)) => {}
            Ok(Msg::Lost) => rescan(&mut pipeline, &seen),
            Ok(Msg::Command(command)) => match command.as_str() {
                "drop on" => dropping = true,
                "drop off" => dropping = false,
                "rescan" => rescan(&mut pipeline, &seen),
                _ => eprintln!("unknown command {command}"),
            },
            Ok(Msg::Stop) | Err(RecvTimeoutError::Disconnected) => break,
            Err(RecvTimeoutError::Timeout) => {}
        }
        if last_refresh.elapsed() >= REFRESH {
            last_refresh = Instant::now();
            let added = folders.refresh(&mut watcher);
            let missing = !folders.missing().is_empty();
            if missing && !reported_missing {
                say(path_line("missing", &folder));
            }
            reported_missing = missing;
            if !added.is_empty() {
                say(path_line("watching", &folder));
                rescan(&mut pipeline, &seen);
            }
        }
        for read in pipeline.take_ready(Instant::now(), quiet, tracked, MAX_BYTES) {
            match read {
                Read::Ready { path, bytes, attempts } => {
                    count += 1;
                    let file = out_dir.join(format!("{count:04}.xlsx"));
                    std::fs::write(&file, &bytes).expect("write");
                    seen.insert(path.clone(), fingerprint(&path));
                    say(format!(
                        "{{\"kind\":\"ready\",\"path\":{},\"attempts\":{attempts},\"file\":{}}}",
                        json_str(&path.to_string_lossy()),
                        json_str(&file.to_string_lossy())
                    ));
                }
                Read::Retrying { path, attempts } => say(format!(
                    "{{\"kind\":\"retry\",\"path\":{},\"attempts\":{attempts}}}",
                    json_str(&path.to_string_lossy())
                )),
                Read::Skipped { path, reason } => say(format!(
                    "{{\"kind\":\"skip\",\"path\":{},\"reason\":{}}}",
                    json_str(&path.to_string_lossy()),
                    json_str(&reason)
                )),
            }
        }
    }
}
