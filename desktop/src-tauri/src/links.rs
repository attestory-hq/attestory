//! The few places outside the app that the window may open: the website,
//! its downloads (for "Check for updates"), what's new, and a feedback email to Attestory. The window builds the email
//! (feedbackEmail in the shared core); here only its address and these pages
//! are allowed, so no other link, file or program can be opened.

pub const WEBSITE: &str = "https://getattestory.com/";
pub const DOWNLOADS: &str = "https://getattestory.com/#downloads";
pub const WHATS_NEW: &str = "https://github.com/attestory-hq/attestory/blob/main/CHANGELOG.md";
const FEEDBACK: &str = "mailto:hello@getattestory.com";

pub fn allowed(url: &str) -> bool {
    url == WEBSITE
        || url == DOWNLOADS
        || url == WHATS_NEW
        || url == FEEDBACK
        || url.strip_prefix(FEEDBACK).and_then(|rest| rest.strip_prefix('?')).is_some_and(|query| {
            // Only a subject and a body: no other recipient (to, cc, bcc).
            !query.contains(['\r', '\n'])
                && query.split('&').all(|pair| {
                    let key = pair.split('=').next().unwrap_or("");
                    key.eq_ignore_ascii_case("subject") || key.eq_ignore_ascii_case("body")
                })
        })
}

#[tauri::command]
pub fn open_link(url: String) -> Result<(), String> {
    if !allowed(&url) {
        return Err("Attestory only opens its website and feedback email.".into());
    }
    tauri_plugin_opener::open_url(url, None::<&str>).map_err(|e| e.to_string())
}

#[cfg(test)]
mod tests {
    use super::allowed;

    #[test]
    fn only_the_website_whats_new_and_feedback_email_open() {
        assert!(allowed("https://getattestory.com/"));
        assert!(allowed("https://getattestory.com/#downloads"));
        assert!(allowed("https://github.com/attestory-hq/attestory/blob/main/CHANGELOG.md"));
        assert!(allowed("mailto:hello@getattestory.com?subject=Attestory%20feedback&body=Version%3A%200.2.0"));
        for url in [
            "https://getattestory.com.example.org/",
            "https://example.org/",
            "https://getattestory.com/#downloads/../x",
            "mailto:hello@getattestory.com.example.org?subject=x",
            "mailto:hello@getattestory.com,someone@example.org?subject=x",
            "mailto:someone@example.org?cc=hello@getattestory.com",
            "file:///etc/passwd",
            "/Applications/Calculator.app",
            "mailto:hello@getattestory.com?subject=x\nbcc=someone@example.org",
            "mailto:hello@getattestory.com?subject=x&cc=someone@example.org",
            "mailto:hello@getattestory.com?BCC=someone@example.org",
            "mailto:hello@getattestory.com?to=someone@example.org",
        ] {
            assert!(!allowed(url), "{url}");
        }
    }
}
