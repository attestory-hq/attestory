//! Mac-specific actions exposed only through explicit controls in the window.
use std::{
    fs,
    path::{Path, PathBuf},
};

const LABEL: &str = "io.github.attestory-hq.attestory.login";
const MARK: &str = "<!-- Managed by Attestory -->";

fn login_file() -> Result<PathBuf, String> {
    let home = std::env::var_os("HOME").ok_or("No home directory")?;
    Ok(PathBuf::from(home)
        .join("Library/LaunchAgents")
        .join(format!("{LABEL}.plist")))
}

fn login_xml(executable: &Path) -> Result<String, String> {
    let exe = executable.to_str().ok_or("Unsupported installation path")?;
    let exe = exe
        .replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;");
    Ok(format!(
        r#"<?xml version="1.0" encoding="UTF-8"?>
{MARK}
<plist version="1.0"><dict>
<key>Label</key><string>{LABEL}</string>
<key>ProgramArguments</key><array><string>{exe}</string><string>--background</string></array>
<key>RunAtLoad</key><true/>
</dict></plist>
"#
    ))
}

fn configure(file: &Path, executable: &Path, enabled: Option<bool>) -> Result<bool, String> {
    let contents = login_xml(executable)?;
    let existing = match fs::symlink_metadata(file) {
        Ok(meta) if meta.is_file() => Some(fs::read_to_string(file).map_err(|e| e.to_string())?),
        Ok(_) => return Err("Unexpected login item type".into()),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => None,
        Err(e) => return Err(e.to_string()),
    };
    if existing.as_ref().is_some_and(|s| !s.contains(MARK)) {
        return Err("A different login item already uses this name.".into());
    }
    // A mounted DMG or Gatekeeper's translocated copy disappears after launch.
    let installed = executable.starts_with("/Applications")
        || std::env::var_os("HOME").is_some_and(|home| {
            executable.starts_with(PathBuf::from(home).join("Applications"))
        });
    let stable = installed && executable.ancestors().nth(3).is_some_and(|bundle| {
        bundle.extension().is_some_and(|ext| ext == "app")
            && executable.parent() == Some(bundle.join("Contents/MacOS").as_path())
    });
    match enabled {
        None => Ok(stable && existing.as_ref() == Some(&contents)),
        Some(true) if !stable => Err("To start at sign-in, move Attestory to Applications, open it there and turn this on in Settings.".into()),
        Some(false) => {
            if existing.is_some() {
                fs::remove_file(file).map_err(|e| e.to_string())?;
            }
            Ok(false)
        }
        Some(true) => {
            if existing.as_ref() != Some(&contents) {
                let parent = file.parent().ok_or("Invalid login path")?;
                fs::create_dir_all(parent).map_err(|e| e.to_string())?;
                let temp = file.with_extension(format!("{}.tmp", std::process::id()));
                use std::io::Write;
                let mut out = fs::File::create_new(&temp).map_err(|e| e.to_string())?;
                if let Err(e) = out
                    .write_all(contents.as_bytes())
                    .and_then(|_| fs::rename(&temp, file))
                {
                    let _ = fs::remove_file(temp);
                    return Err(e.to_string());
                }
            }
            Ok(true)
        }
    }
}

#[tauri::command]
pub fn launch_at_login(enabled: Option<bool>) -> Result<bool, String> {
    configure(
        &login_file()?,
        &std::env::current_exe().map_err(|e| e.to_string())?,
        enabled,
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn opt_in_and_out_only_manage_our_own_file() {
        let path =
            std::env::temp_dir().join(format!("attestory-login-{}.plist", std::process::id()));
        let set = |enabled| configure(&path, Path::new("/Applications/A & B.app/Contents/MacOS/Attestory"), enabled);
        assert!(!set(None).unwrap());
        assert!(set(Some(true)).unwrap());
        let xml = fs::read_to_string(&path).unwrap();
        assert!(xml.contains("A &amp; B") && xml.contains("--background"));
        assert!(set(None).unwrap());
        for exe in [
            "/Volumes/Attestory/Attestory.app/Contents/MacOS/Attestory",
            "/private/var/AppTranslocation/id/d/Attestory.app/Contents/MacOS/Attestory",
        ] {
            assert!(configure(&path, Path::new(exe), Some(true)).is_err());
            assert_eq!(fs::read_to_string(&path).unwrap(), xml);
        }
        let moved = Path::new("/Applications/Attestory.app/Contents/MacOS/Attestory");
        assert!(!configure(&path, moved, None).unwrap());
        assert!(configure(&path, moved, Some(true)).unwrap());
        assert!(configure(&path, moved, None).unwrap());
        assert!(!set(Some(false)).unwrap());
        fs::write(&path, "unrelated").unwrap();
        assert!(set(Some(false)).is_err());
        assert_eq!(fs::read_to_string(&path).unwrap(), "unrelated");
        fs::remove_file(path).unwrap();
    }
}
