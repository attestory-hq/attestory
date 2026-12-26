# Attestory for Microsoft Store

Product `9MXXH541S3WL` uses the Partner Center identity in AppxManifest.xml.
The Tauri identifier and the portable executable stay unchanged. This package
targets x64 Windows 10 build 19041 and newer with the WebView2 runtime installed.

## Build

Run CI — Desktop with full_build enabled, or use a Windows x64 development
machine with the Tauri prerequisites, Windows SDK and PowerShell 7. From desktop:

```powershell
npm ci
npm run build -- --no-bundle
./msix/build.ps1 -OutputDirectory "$env:TEMP/attestory-store"
```

The Store version is (major + 1).minor.patch.0. Desktop 0.2.0 becomes 1.2.0.0.
Keep this mapping for future updates. The Store requires a positive first
component and reserves the last. Confirm the version is newer than any
previously uploaded package before submission.

The Windows packaging job builds and unpacks the MSIX with MakeAppx and
checks every staged file against the unpacked payload. Download the
`attestory-store-x64` artifact from the trusted build for the intended commit.
The MSIX is unsigned. Do not distribute it directly. The portable release job
only publishes the EXE and its checksums. No workflow submits to Partner Center.

## Before Store submission

The app requests runFullTrust for the existing Win32 tray process, Excel COM
discovery and local access to saved workbooks. It does not need elevation.
Confirm these behaviors on a test installation with a trusted signature.

- Start with no portable instance running. Verify the tray icon, window,
  notifications and workbook discovery with Excel open before and after launch.
- Open Sales.xlsx, correct its shifted ranges, save, then reintroduce the
  mistake. Check the resolved and new findings. Repeat with synced OneDrive.
- Confirm startup defaults to off. Enable it, sign out and back in, and verify
  a single background instance. Disable in Windows Startup settings and verify
  Attestory respects the override. Test the portable app separately.
- Check Python notify_app with the packaged app running. Verify settings and
  reports survive a package upgrade, and check startup cleanup after uninstall.
- Check a clean Windows installation for WebView2 availability, run the Windows
  App Certification Kit, and review the publisher and support details before
  publishing. These checks are separate from building an unsigned candidate.
