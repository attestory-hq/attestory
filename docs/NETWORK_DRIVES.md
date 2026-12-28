# Network drives in the folder watcher

Not supported yet. This note explains why and what support would take.

## Why `\\?\UNC\` paths are refused today

When a folder is chosen, `Folder::prepare` in `desktop/src-tauri/src/folder.rs`
resolves it with `canonicalize`. A share (`\\server\share`) and a mapped drive
letter (`S:\`) both resolve to a `\\?\UNC\server\share\…` path, and those are
refused with "Choose a folder saved on this computer". The watcher relies on
four things that a local disk guarantees and a share doesn't:

- **Change notifications.** The watcher waits for file system events and only
  then rescans. Over SMB they can be dropped when the server's buffer
  overflows, stop after a reconnect, or never arrive from some NAS and Samba
  servers. A save could go unnoticed, silently.
- **Fresh file details.** A scan skips files whose size and modification time
  are unchanged. Windows caches those details for SMB files for several
  seconds, so a fresh save can look unchanged.
- **Knowing a file is gone.** A share that disconnects looks like files that
  were deleted. Since deleted files can now be removed from the list and
  renames are carried over, a brief outage must never be read as deletions.
- **Cheap reads.** Each changed file is read whole and hashed. Over a slow
  link, a folder of 500 workbooks can take minutes and compete with colleagues
  opening the same files.

## What reliable support would take

1. Treat a share as polled, not notified: a full rescan on a timer (with
   backoff), with events used only to start one sooner.
2. Read size and modification time from an open handle, not the cached
   directory listing, before deciding a file is unchanged.
3. Tell "share unreachable" from "file deleted": check the share root first,
   and treat the whole folder as offline, never its files as missing.
4. Keep reads gentle: one file at a time, share-mode reads that never lock a
   colleague out (Rust's default on Windows), and no reads while a file is
   being written (its size still changing).
5. Accept both spellings of the same share (mapped letter and UNC, and DFS
   links) as one folder, and never trigger a sign-in prompt.
6. Test against Windows Server, Samba and at least one NAS, including
   disconnects in the middle of a scan and saves made from another computer.
