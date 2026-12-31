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

/// The app's own name and copyright, its licence and what its editor is built on; the rest is in NOTICE.
#[test]
fn the_about_dialog_names_the_owner_and_the_licence() {
    let h = harness(|app| app.dialog = Some(Dialog::About));
    assert!(h.query_by_label_contains("IbnKabed").is_some());
    assert!(h.query_by_label_contains("GNU AGPL 3.0").is_some_and(|n| n.label().or(n.value()).is_some_and(|t| t.contains("PdfCraft"))));
    for label in ["Contributors", "Models", "open-source PDF application"] {
        assert!(h.query_by_label_contains(label).is_none(), "{label}");
    }
}
