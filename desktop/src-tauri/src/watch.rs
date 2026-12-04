//! Deciding when a saved workbook is ready to check (#120).
//!
//! Excel, OneDrive and SharePoint write a workbook in several steps, and with
//! AutoSave they save every few seconds while someone is still editing. A
//! workbook is checked only once its saves have stopped for the quiet period,
//! or straight away when Excel closes it, and only when the file on disk is a
//! complete workbook. Everything here is plain logic with no app or window, so
//! it is tested on its own.

use std::collections::HashMap;
use std::fs;
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant, UNIX_EPOCH};

/// How long to wait before reading a file again when it was still being written.
pub const RETRY_DELAY: Duration = Duration::from_secs(2);
/// After this many incomplete reads in a row, a file is skipped until it changes again.
pub const MAX_ATTEMPTS: u32 = 15;

#[derive(Debug, Clone)]
struct Entry {
    last_event: Instant,
    due_now: bool,
    attempts: u32,
}

/// Collects file events and says which workbooks have gone quiet.
#[derive(Debug, Default)]
pub struct Debouncer {
    entries: HashMap<PathBuf, Entry>,
}

impl Debouncer {
    pub fn new() -> Self {
        Self::default()
    }

    /// A workbook was written to: start (or restart) its quiet period.
    pub fn record(&mut self, path: &Path, now: Instant) {
        let entry = self.entries.entry(path.to_path_buf()).or_insert(Entry {
            last_event: now,
            due_now: false,
            attempts: 0,
        });
        entry.last_event = now;
        entry.attempts = 0;
    }

    /// Check this workbook at the next tick without waiting for the quiet period:
    /// when Excel closed it, or when the app found it changed at start-up.
    pub fn force(&mut self, path: &Path, now: Instant) {
        self.record(path, now);
        if let Some(entry) = self.entries.get_mut(path) {
            entry.due_now = true;
        }
    }

    /// Excel removed its lock file `~$<name>`: the workbook it belongs to was
    /// closed, so a pending check need not wait. Excel shortens the lock file
    /// name of long workbook names by up to two characters, so the workbook's
    /// name only has to end with what follows `~$`.
    pub fn lock_removed(&mut self, lock: &Path, now: Instant) {
        let Some(rest) = lock
            .file_name()
            .and_then(|n| n.to_str())
            .and_then(|n| n.strip_prefix("~$"))
        else {
            return;
        };
        if rest.is_empty() {
            return;
        }
        let dir = lock.parent();
        for (path, entry) in self.entries.iter_mut() {
            let name = path.file_name().and_then(|n| n.to_str()).unwrap_or("");
            if path.parent() == dir && name.ends_with(rest) && name.len() - rest.len() <= 2 {
                entry.due_now = true;
                entry.last_event = entry.last_event.min(now);
            }
        }
    }

    /// The file was still being written: look again shortly, unless it has
    /// been incomplete too many times. Returns whether it will be retried.
    pub fn retry(&mut self, path: &Path, now: Instant, quiet: Duration, attempts: u32) -> bool {
        if attempts >= MAX_ATTEMPTS {
            return false;
        }
        // Due again RETRY_DELAY from now.
        let last_event = now.checked_sub(quiet.saturating_sub(RETRY_DELAY)).unwrap_or(now);
        self.entries.insert(
            path.to_path_buf(),
            Entry { last_event, due_now: false, attempts },
        );
        true
    }

    /// Workbooks ready to read, with how many reads each has had. They are
    /// removed: a later event adds them again.
    pub fn take_due(&mut self, now: Instant, quiet: Duration) -> Vec<(PathBuf, u32)> {
        let mut due: Vec<(PathBuf, u32)> = self
            .entries
            .iter()
            .filter(|(_, e)| e.due_now || now.saturating_duration_since(e.last_event) >= quiet)
            .map(|(p, e)| (p.clone(), e.attempts))
            .collect();
        due.sort();
        for (path, _) in &due {
            self.entries.remove(path);
        }
        due
    }

    pub fn forget(&mut self, path: &Path) {
        self.entries.remove(path);
    }

    pub fn clear(&mut self) {
        self.entries.clear();
    }

    pub fn is_empty(&self) -> bool {
        self.entries.is_empty()
    }
}

/// Size and modification time, to tell whether a file changed between two looks.
pub fn fingerprint(path: &Path) -> Option<(u64, u64)> {
    let meta = fs::metadata(path).ok()?;
    let modified = meta
        .modified()
        .ok()
        .and_then(|t| t.duration_since(UNIX_EPOCH).ok())
        .map(|d| d.as_millis() as u64)
        .unwrap_or(0);
    Some((meta.len(), modified))
}

/// Whether the bytes end with a complete zip directory, as a fully written
/// `.xlsx` does. A file caught halfway through a save fails this.
pub fn is_complete_zip(bytes: &[u8]) -> bool {
    const EOCD: [u8; 4] = [0x50, 0x4b, 0x05, 0x06];
    const EOCD_LEN: usize = 22;
    if bytes.len() < EOCD_LEN || !bytes.starts_with(&[0x50, 0x4b, 0x03, 0x04]) {
        return false;
    }
    // The end record is the last 22 bytes plus a comment of at most 64 KiB.
    let start = bytes.len().saturating_sub(EOCD_LEN + 0xFFFF);
    let Some(at) = (start..=bytes.len() - EOCD_LEN)
        .rev()
        .find(|&i| bytes[i..i + 4] == EOCD)
    else {
        return false;
    };
    let u16_at = |i: usize| u16::from_le_bytes([bytes[i], bytes[i + 1]]) as usize;
    let u32_at = |i: usize| u32::from_le_bytes([bytes[i], bytes[i + 1], bytes[i + 2], bytes[i + 3]]) as u64;
    let comment = u16_at(at + 20);
    if at + EOCD_LEN + comment != bytes.len() {
        return false;
    }
    let size = u32_at(at + 12);
    let offset = u32_at(at + 16);
    if size == 0xFFFF_FFFF || offset == 0xFFFF_FFFF {
        return true; // zip64: the real values are in another record; the end record is there.
    }
    offset + size == at as u64
}

/// The workbook's bytes if it is completely written and didn't change while
/// being read; `None` if it should be read again shortly.
pub fn read_complete(path: &Path, max_bytes: u64) -> Result<Option<Vec<u8>>, String> {
    let Some(before) = fingerprint(path) else {
        return Err("The workbook is gone.".into());
    };
    if before.0 > max_bytes {
        return Err("This workbook is too large to check.".into());
    }
    let bytes = match fs::read(path) {
        Ok(bytes) => bytes,
        // Locked or mid-rename on Windows: try again.
        Err(_) => return Ok(None),
    };
    if fingerprint(path) != Some(before) || bytes.len() as u64 != before.0 || !is_complete_zip(&bytes) {
        return Ok(None);
    }
    Ok(Some(bytes))
}

/// FNV-1a: a stable 64-bit hash of a file's bytes, to notice a save that
/// didn't change anything. Not used for anything security-related.
pub fn content_hash(bytes: &[u8]) -> u64 {
    let mut hash: u64 = 0xcbf2_9ce4_8422_2325;
    for byte in bytes {
        hash ^= u64::from(*byte);
        hash = hash.wrapping_mul(0x0100_0000_01b3);
    }
    hash
}

#[cfg(test)]
mod tests {
    use super::*;

    const QUIET: Duration = Duration::from_secs(30);

    fn p(s: &str) -> PathBuf {
        PathBuf::from(s)
    }

    /// The smallest valid zip: one stored entry and its directory.
    pub fn tiny_zip() -> Vec<u8> {
        let name = b"a";
        let data = b"hi";
        let mut out = Vec::new();
        // local file header
        out.extend_from_slice(&[0x50, 0x4b, 0x03, 0x04, 20, 0, 0, 0, 0, 0, 0, 0, 0, 0]);
        out.extend_from_slice(&[0; 4]); // crc (not checked here)
        out.extend_from_slice(&(data.len() as u32).to_le_bytes());
        out.extend_from_slice(&(data.len() as u32).to_le_bytes());
        out.extend_from_slice(&(name.len() as u16).to_le_bytes());
        out.extend_from_slice(&0u16.to_le_bytes());
        out.extend_from_slice(name);
        out.extend_from_slice(data);
        let cd_start = out.len();
        out.extend_from_slice(&[0x50, 0x4b, 0x01, 0x02, 20, 0, 20, 0, 0, 0, 0, 0, 0, 0, 0, 0]);
        out.extend_from_slice(&[0; 4]);
        out.extend_from_slice(&(data.len() as u32).to_le_bytes());
        out.extend_from_slice(&(data.len() as u32).to_le_bytes());
        out.extend_from_slice(&(name.len() as u16).to_le_bytes());
        out.extend_from_slice(&[0; 12]);
        out.extend_from_slice(&0u32.to_le_bytes()); // local header offset
        out.extend_from_slice(name);
        let cd_size = out.len() - cd_start;
        out.extend_from_slice(&[0x50, 0x4b, 0x05, 0x06, 0, 0, 0, 0, 1, 0, 1, 0]);
        out.extend_from_slice(&(cd_size as u32).to_le_bytes());
        out.extend_from_slice(&(cd_start as u32).to_le_bytes());
        out.extend_from_slice(&0u16.to_le_bytes());
        out
    }

    #[test]
    fn rapid_saves_produce_one_check_after_the_quiet_period() {
        let t0 = Instant::now();
        let mut d = Debouncer::new();
        for i in 0..10 {
            d.record(&p("/f/Model.xlsx"), t0 + Duration::from_secs(i * 3));
        }
        let last = t0 + Duration::from_secs(27);
        assert!(d.take_due(last + Duration::from_secs(29), QUIET).is_empty());
        assert_eq!(d.take_due(last + QUIET, QUIET), vec![(p("/f/Model.xlsx"), 0)]);
        assert!(d.take_due(last + QUIET * 3, QUIET).is_empty());
        assert!(d.is_empty());
    }

    #[test]
    fn closing_the_workbook_checks_it_at_once() {
        let t0 = Instant::now();
        let mut d = Debouncer::new();
        d.record(&p("/f/Model.xlsx"), t0);
        d.record(&p("/f/Other.xlsx"), t0);
        d.record(&p("/g/Model.xlsx"), t0);
        d.lock_removed(&p("/f/~$Model.xlsx"), t0);
        assert_eq!(d.take_due(t0, QUIET), vec![(p("/f/Model.xlsx"), 0)]);
        // A shortened lock file name still matches.
        d.record(&p("/f/Quarterly.xlsx"), t0);
        d.lock_removed(&p("/f/~$arterly.xlsx"), t0);
        assert_eq!(d.take_due(t0, QUIET), vec![(p("/f/Quarterly.xlsx"), 0)]);
    }

    #[test]
    fn incomplete_files_are_retried_then_given_up() {
        let t0 = Instant::now();
        let mut d = Debouncer::new();
        assert!(d.retry(&p("/f/M.xlsx"), t0, QUIET, 1));
        assert!(d.take_due(t0 + Duration::from_secs(1), QUIET).is_empty());
        assert_eq!(d.take_due(t0 + RETRY_DELAY, QUIET), vec![(p("/f/M.xlsx"), 1)]);
        assert!(!d.retry(&p("/f/M.xlsx"), t0, QUIET, MAX_ATTEMPTS));
        assert!(d.is_empty());
    }

    #[test]
    fn force_skips_the_wait() {
        let t0 = Instant::now();
        let mut d = Debouncer::new();
        d.force(&p("/f/M.xlsx"), t0);
        assert_eq!(d.take_due(t0, QUIET).len(), 1);
    }

    #[test]
    fn only_complete_zips_pass() {
        let zip = tiny_zip();
        assert!(is_complete_zip(&zip));
        for cut in [1, 5, 22, zip.len() - 10] {
            assert!(!is_complete_zip(&zip[..zip.len() - cut]), "cut {cut}");
        }
        let mut padded = zip.clone();
        padded.extend_from_slice(b"junk");
        assert!(!is_complete_zip(&padded));
        assert!(!is_complete_zip(b"not a zip at all, just text....."));
    }

    #[test]
    fn read_complete_reads_whole_workbooks_only() {
        let dir = std::env::temp_dir().join(format!("attestory-watch-{}", std::process::id()));
        fs::create_dir_all(&dir).unwrap();
        let good = dir.join("Good.xlsx");
        let half = dir.join("Half.xlsx");
        let zip = tiny_zip();
        fs::write(&good, &zip).unwrap();
        fs::write(&half, &zip[..zip.len() / 2]).unwrap();
        assert_eq!(read_complete(&good, 1 << 20).unwrap(), Some(zip.clone()));
        assert_eq!(read_complete(&half, 1 << 20).unwrap(), None);
        assert!(read_complete(&good, 4).is_err());
        assert!(read_complete(&dir.join("Missing.xlsx"), 1 << 20).is_err());
    }

    #[test]
    fn content_hash_is_stable() {
        assert_eq!(content_hash(b""), 0xcbf2_9ce4_8422_2325);
        assert_eq!(content_hash(b"a"), 0xaf63_dc4c_8601_ec8c);
        assert_ne!(content_hash(b"ab"), content_hash(b"ba"));
    }
}
