//! Opt-in per-user startup. Only manage the entry for this executable.
use std::io::ErrorKind;
use winreg::{
    enums::{HKEY_CURRENT_USER, KEY_READ, KEY_SET_VALUE},
    RegKey,
};

const RUN: &str = r"Software\Microsoft\Windows\CurrentVersion\Run";
const ITEM: &str = "Attestory";

fn configure(key: &RegKey, exe: &str, enabled: Option<bool>) -> Result<bool, String> {
    let command = format!(r#""{exe}" --background"#);
    let present = match key.get_value::<String, _>(ITEM) {
        Ok(value) if value == command => true,
        Ok(_) => return Err("Another installation already uses this startup entry.".into()),
        Err(e) if e.kind() == ErrorKind::NotFound => false,
        Err(e) => return Err(e.to_string()),
    };
    match enabled {
        Some(true) if !present => {
            if command.encode_utf16().count() > 260 {
                return Err("The installation path is too long for Windows startup.".into());
            }
            key.set_value(ITEM, &command).map_err(|e| e.to_string())?;
        }
        Some(false) if present => key.delete_value(ITEM).map_err(|e| e.to_string())?,
        _ => {}
    }
    Ok(enabled.unwrap_or(present))
}

/// The Run key works wherever the executable is.
#[tauri::command]
pub fn can_launch_at_login() -> bool {
    true
}

#[tauri::command]
pub fn launch_at_login(enabled: Option<bool>) -> Result<bool, String> {
    let user = RegKey::predef(HKEY_CURRENT_USER);
    let key = match enabled {
        Some(true) => user.create_subkey(RUN).map(|(key, _)| key),
        _ => user.open_subkey_with_flags(
            RUN,
            KEY_READ | if enabled.is_some() { KEY_SET_VALUE } else { 0 },
        ),
    };
    let key = match key {
        Ok(key) => key,
        Err(e) if e.kind() == ErrorKind::NotFound => return Ok(false),
        Err(e) => return Err(e.to_string()),
    };
    let exe = std::env::current_exe().map_err(|e| e.to_string())?;
    configure(
        &key,
        exe.to_str().ok_or("Unsupported installation path")?,
        enabled,
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn startup_is_quoted_reversible_and_preserves_other_entries() {
        let user = RegKey::predef(HKEY_CURRENT_USER);
        let path = format!(r"Software\AttestoryTest-{}", std::process::id());
        let (key, disposition) = user.create_subkey(&path).unwrap();
        assert_eq!(disposition, winreg::enums::REG_CREATED_NEW_KEY);
        let set = |value| configure(&key, r"C:\Program Files\Attestory.exe", value);
        assert!(!set(None).unwrap());
        assert!(set(Some(true)).unwrap());
        assert_eq!(
            key.get_value::<String, _>(ITEM).unwrap(),
            r#""C:\Program Files\Attestory.exe" --background"#
        );
        assert!(set(None).unwrap());
        assert!(!set(Some(false)).unwrap());
        key.set_value(ITEM, &"unrelated").unwrap();
        assert!(set(Some(false)).is_err());
        assert!(set(Some(true)).is_err());
        assert_eq!(key.get_value::<String, _>(ITEM).unwrap(), "unrelated");
        drop(key);
        user.delete_subkey(path).unwrap();
    }
}
