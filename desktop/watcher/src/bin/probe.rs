//! attestory-watch-probe FOLDER OUT_DIR [QUIET_MS]
//!
//! Watches FOLDER exactly as the desktop app does and prints one JSON line
//! for each thing the app would do: `ready` (the app would check the workbook;
//! its bytes are written to OUT_DIR), `retry` and `skip`. Prints `watching`
//! once the watch is set up. Stops when stdin closes. For tests only.

use std::io::{BufRead, Write};
use std::path::{Path, PathBuf};
use std::sync::mpsc::{channel, RecvTimeoutError};
use std::time::{Duration, Instant};

use attestory_watcher::{is_inside, Pipeline, Read};
use notify::{RecursiveMode, Watcher};

const TICK: Duration = Duration::from_millis(20);
const MAX_BYTES: u64 = 200 * 1024 * 1024;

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
    let mut watcher = notify::recommended_watcher(move |res: notify::Result<notify::Event>| {
        if let Ok(event) = res {
            let _ = tx.send(event);
        }
    })
    .expect("watcher");
    watcher.watch(&folder, RecursiveMode::Recursive).expect("watch");

    // Stop when the test closes stdin.
    let (stop_tx, stop_rx) = channel::<()>();
    std::thread::spawn(move || {
        for _ in std::io::stdin().lock().lines() {}
        let _ = stop_tx.send(());
    });

    say(format!("{{\"kind\":\"watching\",\"folder\":{}}}", json_str(&folder.to_string_lossy())));
    let tracked = |p: &Path| is_inside(&folder, p);
    let mut pipeline = Pipeline::new();
    let mut count = 0u32;
    // The same loop as the app's (desktop/src-tauri/src/checker.rs, `start`):
    // one event, then whatever has gone quiet.
    loop {
        if stop_rx.try_recv().is_ok() {
            break;
        }
        match rx.recv_timeout(TICK) {
            Ok(event) => {
                eprintln!("event {:?} {:?}", event.kind, event.paths);
                if let Some((from, _)) = pipeline.on_event(&event, tracked, Instant::now()) {
                    pipeline.debouncer.forget(&from);
                }
            }
            Err(RecvTimeoutError::Timeout) => {}
            Err(RecvTimeoutError::Disconnected) => break,
        }
        for read in pipeline.take_ready(Instant::now(), quiet, tracked, MAX_BYTES) {
            match read {
                Read::Ready { path, bytes, attempts } => {
                    count += 1;
                    let file = out_dir.join(format!("{count:04}.xlsx"));
                    std::fs::write(&file, &bytes).expect("write");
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
