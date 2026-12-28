fn main() {
    // When this version was built, for Settings' "This version is 4 months
    // old." A reproducible build sets SOURCE_DATE_EPOCH. The app itself never
    // asks the network for the latest version.
    let seconds = std::env::var("SOURCE_DATE_EPOCH")
        .ok()
        .and_then(|s| s.parse::<u64>().ok())
        .unwrap_or_else(|| {
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .map(|d| d.as_secs())
                .unwrap_or(0)
        });
    println!("cargo:rustc-env=ATTESTORY_BUILT_MS={}", seconds * 1000);
    tauri_build::build()
}
