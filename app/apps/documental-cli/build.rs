//! Windows only: embed version info (VERSIONINFO) into `documental-cli.exe`, so Explorer's
//! Details tab, `(Get-Item documental-cli.exe).VersionInfo` and inventory tools can read the version
//! and publisher, as they can for `documental.exe` (`apps/documental/build.rs`).
//!
//! On every other target this does nothing. A missing resource compiler is a warning, so a
//! cross-compile from macOS or Linux still links, unless `DOCUMENTAL_REQUIRE_WINRES=1` turns it
//! into an error (for release builds).

fn main() {
    if std::env::var("CARGO_CFG_TARGET_OS").as_deref() == Ok("macos") {
        // Python's library lies in the bundle's Resources, or in the project's own folder while it is developed.
        let own = std::env::var("CARGO_MANIFEST_DIR").unwrap_or_default();
        println!("cargo:rustc-link-arg=-Wl,-rpath,@executable_path/../Resources/runtime/python/lib");
        println!("cargo:rustc-link-search=native={own}/../../../runtime/python/lib");
        println!("cargo:rustc-link-arg=-Wl,-rpath,{own}/../../../runtime/python/lib");
    }
    println!("cargo:rerun-if-changed=build.rs");
    println!("cargo:rerun-if-env-changed=DOCUMENTAL_REQUIRE_WINRES");
    if std::env::var("CARGO_CFG_TARGET_OS").as_deref() != Ok("windows") {
        return;
    }
    let mut res = winresource::WindowsResource::new();
    res.set("ProductName", "Documental")
        .set("FileDescription", "Documental command-line tool")
        .set("CompanyName", "IbnKabed")
        .set("LegalCopyright", "Copyright (c) 2026 IbnKabed. Open-source parts: see NOTICE.")
        .set("OriginalFilename", "documental-cli.exe")
        .set("InternalName", "documental-cli");
    if let Err(e) = res.compile() {
        if std::env::var_os("DOCUMENTAL_REQUIRE_WINRES").is_some() {
            println!("cargo::error=embedding Windows resources failed: {e}");
            return;
        }
        println!("cargo:warning=documental-cli.exe built without version resources: {e}");
    }
}
