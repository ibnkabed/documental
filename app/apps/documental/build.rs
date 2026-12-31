//! Windows only: embed the app icon and version info (VERSIONINFO) into `documental.exe`, so it
//! shows in Explorer, the taskbar, the Start menu and Alt-Tab. A separate PDF document icon
//! uses resource ID 2; the installer references it as `documental.exe,-2`.
//!
//! On every other target this does nothing. A missing resource compiler is a warning, so a
//! cross-compile from macOS or Linux still links, unless `DOCUMENTAL_REQUIRE_WINRES=1` turns it
//! into an error (for release builds).

#[path = "src/windows_manifest.rs"]
mod windows_manifest;

fn main() {
    if std::env::var("CARGO_CFG_TARGET_OS").as_deref() == Ok("macos") {
        // Python's library lies in the bundle's Resources, or in the project's own folder while it is developed.
        let own = std::env::var("CARGO_MANIFEST_DIR").unwrap_or_default();
        println!("cargo:rustc-link-arg=-Wl,-rpath,@executable_path/../Resources/runtime/python/lib");
        println!("cargo:rustc-link-search=native={own}/../../../runtime/python/lib");
        println!("cargo:rustc-link-arg=-Wl,-rpath,{own}/../../../runtime/python/lib");
    }
    println!("cargo:rerun-if-changed=build.rs");
    println!("cargo:rerun-if-changed=../../assets/app-icon/ibnkabed/documental.ico");
    println!("cargo:rerun-if-changed=../../assets/app-icon/documental-document.ico");
    println!("cargo:rerun-if-changed=src/windows_manifest.rs");
    println!("cargo:rerun-if-env-changed=DOCUMENTAL_REQUIRE_WINRES");
    if std::env::var("CARGO_CFG_TARGET_OS").as_deref() != Ok("windows") {
        return;
    }
    let mut res = winresource::WindowsResource::new();
    res.set_icon("../../assets/app-icon/ibnkabed/documental.ico")
        .set_icon_with_id("../../assets/app-icon/documental-document.ico", "2")
        .set_manifest(windows_manifest::WINDOWS_MANIFEST)
        .set("ProductName", "Documental")
        .set("FileDescription", "Documental PDF workbench")
        .set("CompanyName", "IbnKabed")
        .set("LegalCopyright", "Copyright (c) 2026 IbnKabed. Open-source parts: see NOTICE.")
        .set("OriginalFilename", "documental.exe")
        .set("InternalName", "documental");
    if let Err(e) = res.compile() {
        if std::env::var_os("DOCUMENTAL_REQUIRE_WINRES").is_some() {
            println!("cargo::error=embedding Windows resources failed: {e}");
            return;
        }
        println!("cargo:warning=documental.exe built without icon/version resources: {e}");
    }
}
