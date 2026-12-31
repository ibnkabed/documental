//! A paper scanner connected to this machine, through Windows' own scanning.

use std::path::Path;

/// Scan what lies in the scanner into picture files in `folder`; their paths, in order. `source` is
/// "flatbed", "feeder" or "auto" (the glass when it has one, else the feeder).
///
/// # Errors
/// "no scanner" when none is connected, or Windows' own message.
#[cfg(windows)]
pub fn scan(folder: &Path, source: &str) -> Result<Vec<String>, String> {
    use windows::Devices::Enumeration::DeviceInformation;
    use windows::Devices::Scanners::{ImageScanner, ImageScannerFormat, ImageScannerResolution, ImageScannerScanSource};
    use windows::Storage::StorageFolder;
    use windows::core::HSTRING;

    let say = |e: windows::core::Error| e.to_string();
    let selector = ImageScanner::GetDeviceSelector().map_err(say)?;
    let found = DeviceInformation::FindAllAsyncAqsFilter(&selector).and_then(|o| o.join()).map_err(say)?;
    if found.Size().map_err(say)? == 0 {
        return Err("no scanner".to_string());
    }
    let id = found.GetAt(0).and_then(|d| d.Id()).map_err(say)?;
    let scanner = ImageScanner::FromIdAsync(&id).and_then(|o| o.join()).map_err(say)?;
    let has = |s: ImageScannerScanSource| scanner.IsScanSourceSupported(s).unwrap_or(false);
    let from = match source {
        "feeder" if has(ImageScannerScanSource::Feeder) => ImageScannerScanSource::Feeder,
        "flatbed" | "auto" if has(ImageScannerScanSource::Flatbed) => ImageScannerScanSource::Flatbed,
        _ if has(ImageScannerScanSource::Feeder) => ImageScannerScanSource::Feeder,
        _ if has(ImageScannerScanSource::Flatbed) => ImageScannerScanSource::Flatbed,
        _ => ImageScannerScanSource::AutoConfigured,
    };
    // 300 dots an inch and a PNG where the scanner can; what it refuses stays at its own setting.
    let fine = ImageScannerResolution { DpiX: 300.0, DpiY: 300.0 };
    if from == ImageScannerScanSource::Flatbed
        && let Ok(glass) = scanner.FlatbedConfiguration()
    {
        let _ = glass.SetDesiredResolution(fine);
        if glass.IsFormatSupported(ImageScannerFormat::Png).unwrap_or(false) {
            let _ = glass.SetFormat(ImageScannerFormat::Png);
        }
    }
    if from == ImageScannerScanSource::Feeder
        && let Ok(tray) = scanner.FeederConfiguration()
    {
        let _ = tray.SetDesiredResolution(fine);
        let _ = tray.SetMaxNumberOfPages(0);
        if tray.IsFormatSupported(ImageScannerFormat::Png).unwrap_or(false) {
            let _ = tray.SetFormat(ImageScannerFormat::Png);
        }
    }
    let folder = std::path::absolute(folder).map_err(|e| e.to_string())?;
    let into = StorageFolder::GetFolderFromPathAsync(&HSTRING::from(folder.as_path())).and_then(|o| o.join()).map_err(say)?;
    let done = scanner.ScanFilesToFolderAsync(from, &into).and_then(|o| o.join()).map_err(say)?;
    let mut files = Vec::new();
    for file in done.ScannedFiles().map_err(say)? {
        files.push(file.Path().map_err(say)?.to_string());
    }
    Ok(files)
}

/// Only Windows scans here.
///
/// # Errors
/// Always.
#[cfg(not(windows))]
pub fn scan(_folder: &Path, _source: &str) -> Result<Vec<String>, String> {
    Err("no scanner".to_string())
}
