//! Python's own library stands beside every program built here: Windows looks for it there before the
//! program's first line runs, and the private runtime is found only later.

use std::path::{Path, PathBuf};

fn main() {
    println!("cargo:rerun-if-changed=build.rs");
    if std::env::var("CARGO_CFG_TARGET_OS").as_deref() == Ok("macos") {
        // Python lies in the bundle's Resources, or in the project's own folder while it is developed.
        let own = std::env::var("CARGO_MANIFEST_DIR").unwrap_or_default();
        println!("cargo:rustc-link-arg=-Wl,-rpath,@executable_path/../Resources/runtime/python/lib");
        println!("cargo:rustc-link-search=native={own}/../../../runtime/python/lib");
        println!("cargo:rustc-link-arg=-Wl,-rpath,{own}/../../../runtime/python/lib");
        return;
    }
    let (Some(here), Some(out)) = (std::env::var_os("CARGO_MANIFEST_DIR"), std::env::var_os("OUT_DIR")) else {
        return;
    };
    let runtime = Path::new(&here).join("../../../runtime/python");
    // OUT_DIR is <target>/<profile>/build/<crate>/out
    let Some(profile) = PathBuf::from(out).ancestors().nth(3).map(Path::to_path_buf) else {
        return;
    };
    for name in ["python312.dll", "python3.dll", "vcruntime140.dll", "vcruntime140_1.dll"] {
        let from = runtime.join(name);
        println!("cargo:rerun-if-changed={}", from.display());
        for place in [profile.clone(), profile.join("deps")] {
            if let Err(e) = std::fs::copy(&from, place.join(name)) {
                println!("cargo:warning={name} was not copied to {}: {e}", place.display());
            }
        }
    }
}
