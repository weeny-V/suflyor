//! Window visibility and the tray icon. Windows themselves are declared in tauri.conf.json.

use tauri::menu::{Menu, MenuItem};
use tauri::tray::TrayIconBuilder;
use tauri::{App, AppHandle, Manager, Window, WindowEvent};

pub const OVERLAY: &str = "overlay";
pub const MAIN: &str = "main";

// Tray texts live here, not in app/ui/strings.ts: the tray is native, not web UI.
const TRAY_TOOLTIP: &str = "Суфлёр";
const MENU_OPEN: (&str, &str) = ("open", "Открыть Суфлёр");
const MENU_TOGGLE: (&str, &str) = ("toggle-overlay", "Показать/скрыть подсказки");
const MENU_QUIT: (&str, &str) = ("quit", "Выход");

pub fn setup_tray(app: &App) -> tauri::Result<()> {
    let item = |(id, text): (&str, &str)| MenuItem::with_id(app, id, text, true, None::<&str>);
    let menu = Menu::with_items(
        app,
        &[&item(MENU_OPEN)?, &item(MENU_TOGGLE)?, &item(MENU_QUIT)?],
    )?;
    let mut tray = TrayIconBuilder::with_id("tray")
        .tooltip(TRAY_TOOLTIP)
        .menu(&menu)
        .on_menu_event(|app, event| match event.id().as_ref() {
            id if id == MENU_OPEN.0 => show_main(app),
            id if id == MENU_TOGGLE.0 => toggle_overlay(app),
            id if id == MENU_QUIT.0 => app.exit(0),
            _ => {}
        });
    if let Some(icon) = app.default_window_icon() {
        tray = tray.icon(icon.clone());
    }
    tray.build(app)?;
    Ok(())
}

/// Closing a window only hides it; the app quits from the tray.
pub fn on_window_event(window: &Window, event: &WindowEvent) {
    if let WindowEvent::CloseRequested { api, .. } = event {
        api.prevent_close();
        if let Err(e) = window.hide() {
            log::warn!("could not hide window {}: {e}", window.label());
        }
    }
}

pub fn show_main(app: &AppHandle) {
    let Some(window) = app.get_webview_window(MAIN) else {
        return;
    };
    let result = window
        .show()
        .and_then(|()| window.unminimize())
        .and_then(|()| window.set_focus());
    if let Err(e) = result {
        log::warn!("could not show the main window: {e}");
    }
}

pub fn toggle_overlay(app: &AppHandle) {
    let Some(window) = app.get_webview_window(OVERLAY) else {
        return;
    };
    let result = match window.is_visible() {
        Ok(true) => window.hide(),
        Ok(false) => window.show(),
        Err(e) => Err(e),
    };
    if let Err(e) = result {
        log::warn!("could not toggle the overlay: {e}");
    }
}
