//! The menu icon follows the system taskbar, independently of the app window.
use crate::checker::Light;
use std::time::{Duration, Instant};
use tauri::{image::Image, AppHandle};

macro_rules! asset {
    ($name:literal, $dark:expr) => {{
        #[cfg(target_os = "macos")]
        let data = include_bytes!(concat!("../icons/tray/mac-", $name, ".png"));
        #[cfg(target_os = "linux")]
        let data = include_bytes!(concat!("../icons/tray/", $name, ".png"));
        #[cfg(windows)]
        let data: &'static [u8] = if $dark {
            include_bytes!(concat!("../icons/tray/win-dark-", $name, ".png"))
        } else {
            include_bytes!(concat!("../icons/tray/win-", $name, ".png"))
        };
        data
    }};
}

#[cfg(windows)]
fn dark_taskbar() -> bool {
    use winreg::{enums::HKEY_CURRENT_USER, RegKey};
    RegKey::predef(HKEY_CURRENT_USER)
        .open_subkey(r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize")
        .and_then(|key| key.get_value::<u32, _>("SystemUsesLightTheme"))
        .unwrap_or(0)
        == 0
}

#[cfg(not(windows))]
fn dark_taskbar() -> bool {
    false
}

pub(crate) fn initial() -> &'static [u8] {
    asset!("idle", dark_taskbar())
}

#[derive(Clone, Copy, PartialEq, Debug)]
pub(crate) enum Symbol {
    Watching,
    Paused,
    Checking,
    Checked,
    Review,
}

impl Symbol {
    pub(crate) fn select(light: Light, interrupted: bool, checking: bool) -> Self {
        match light {
            Light::Fail => Self::Review,
            _ if interrupted => Self::Paused,
            Light::Busy if checking => Self::Checking,
            Light::Pass => Self::Checked,
            _ => Self::Watching,
        }
    }

    fn image(self, elapsed: Duration, _dark: bool) -> &'static [u8] {
        match self {
            Self::Paused => asset!("paused", _dark),
            Self::Checked => asset!("pass", _dark),
            Self::Review => asset!("fail", _dark),
            Self::Checking if elapsed >= Duration::from_secs(1) => {
                match ((elapsed.as_millis() - 1000) / 500) % 4 {
                    0 => asset!("pulse1", _dark),
                    1 => asset!("pulse2", _dark),
                    2 => asset!("pulse3", _dark),
                    _ => asset!("idle", _dark),
                }
            }
            _ => asset!("idle", _dark),
        }
    }
}

// Reuse the existing checker tick. No extra timer, status request or window
// refresh is needed to rotate the arrow or respond to a taskbar theme change.
pub(crate) struct TrayArt {
    symbol: Symbol,
    since: Instant,
    theme_read: Instant,
    dark: bool,
    last: &'static [u8],
}

impl TrayArt {
    pub(crate) fn new() -> Self {
        let now = Instant::now();
        Self {
            symbol: Symbol::Watching,
            since: now,
            theme_read: now,
            dark: dark_taskbar(),
            last: &[],
        }
    }

    pub(crate) fn set(&mut self, symbol: Symbol) {
        if self.symbol != symbol {
            self.symbol = symbol;
            self.since = Instant::now();
        }
    }

    pub(crate) fn tick(&mut self, app: &AppHandle) {
        if cfg!(windows) && self.theme_read.elapsed() >= Duration::from_secs(3) {
            self.theme_read = Instant::now();
            self.dark = dark_taskbar();
        }
        let bytes = self.symbol.image(self.since.elapsed(), self.dark);
        if std::ptr::eq(bytes, self.last) {
            return;
        }
        if let (Some(tray), Ok(icon)) = (app.tray_by_id("main"), Image::from_bytes(bytes)) {
            if tray.set_icon_templated(Some(icon)).is_ok() {
                self.last = bytes;
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn arrow_only_rotates_during_sustained_checks() {
        let normal = Symbol::Watching.image(Duration::ZERO, false);
        assert_eq!(
            Symbol::Checking.image(Duration::from_millis(999), false),
            normal
        );
        let mut previous = normal;
        for ms in [1000, 1500, 2000, 2500] {
            let next = Symbol::Checking.image(Duration::from_millis(ms), false);
            assert_ne!(next, previous);
            previous = next;
        }
        assert_eq!(Symbol::select(Light::Busy, false, false), Symbol::Watching);
        assert_eq!(Symbol::select(Light::Pass, true, false), Symbol::Paused);
        assert_eq!(Symbol::select(Light::Fail, true, false), Symbol::Review);
    }
}
