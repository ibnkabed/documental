//! The About dialog, and that Documental links to nothing on the web.

use documental_ui_egui::{Dialog, DocumentalApp};
use egui_kittest::Harness;
use egui_kittest::kittest::Queryable;

fn harness(setup: impl FnOnce(&mut DocumentalApp) + 'static) -> Harness<'static, DocumentalApp> {
    let mut h = Harness::builder().with_size(egui::vec2(1400.0, 900.0)).build_eframe(move |_cc| {
        let mut app = DocumentalApp::new();
        app.set_option("language", "en").unwrap();
        setup(&mut app);
        app
    });
    h.run_steps(4);
    h
}

#[test]
fn nothing_in_the_app_links_to_the_web() {
    let mut h = harness(|_| {});
    for label in ["Discord", "Join our Discord", "Join the ArtCraft community", "ArtCraft website"] {
        assert!(h.query_by_label(label).is_none(), "{label}");
    }
    h.state_mut().dialog = Some(Dialog::About);
    h.run_steps(4);
    assert!(h.query_by_label("ArtCraft").is_none());
    assert_eq!(h.state().last_opened_url, None);
}

/// The app carries its owner's name alone; the authors of the open-source parts are in NOTICE.
#[test]
fn the_about_dialog_names_only_the_owner() {
    let h = harness(|app| app.dialog = Some(Dialog::About));
    assert!(h.query_by_label_contains("IbnKabed").is_some());
    for label in ["Contributors", "Models", "PdfCraft", "open-source PDF application"] {
        assert!(h.query_by_label_contains(label).is_none(), "{label}");
    }
}
