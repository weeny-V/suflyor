//! Window visibility and the tray icon. Windows themselves are declared in tauri.conf.json.

use std::sync::atomic::{AtomicBool, Ordering};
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

const TRAY_ID: &str = "tray";

/// Whether the tray icon is shown. The tray API has no getter, so the state lives here.
static TRAY_VISIBLE: AtomicBool = AtomicBool::new(true);

pub fn set_tray_visible(app: &AppHandle, visible: bool) {
    let Some(tray) = app.tray_by_id(TRAY_ID) else {
        return;
    };
    match tray.set_visible(visible) {
        Ok(()) => TRAY_VISIBLE.store(visible, Ordering::Relaxed),
        Err(e) => log::warn!("could not change the tray icon: {e}"),
    }
}

pub fn toggle_tray(app: &AppHandle) {
    set_tray_visible(app, !TRAY_VISIBLE.load(Ordering::Relaxed));
}

/// A second launch of the app (e.g. from the Start menu) brings everything back into reach,
/// for when the tray icon is hidden and the hotkeys are forgotten.
pub fn on_second_launch(app: &AppHandle) {
    set_tray_visible(app, true);
    show_main(app);
}

/// «Выход» in the main window: the same as the tray's «Выход».
#[tauri::command]
pub fn quit_app(app: AppHandle) {
    app.exit(0);
}

pub fn setup_tray(app: &App) -> tauri::Result<()> {
    let item = |(id, text): (&str, &str)| MenuItem::with_id(app, id, text, true, None::<&str>);
    let menu = Menu::with_items(
        app,
        &[&item(MENU_OPEN)?, &item(MENU_TOGGLE)?, &item(MENU_QUIT)?],
    )?;
    let mut tray = TrayIconBuilder::with_id(TRAY_ID)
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

const WS_EX_TOOLWINDOW: u32 = 0x0000_0080;
const WS_EX_APPWINDOW: u32 = 0x0004_0000;

/// Extended style that keeps a window out of "choose a window to share" lists
/// (Discord, Zoom, Teams, browsers, OBS) and Alt+Tab: a tool window that is not an app window.
pub fn share_picker_hidden_exstyle(exstyle: u32) -> u32 {
    (exstyle | WS_EX_TOOLWINDOW) & !WS_EX_APPWINDOW
}

/// Marks every window as a tool window for its whole life. Must run on the main thread
/// (Tauri's setup does): a window can only be subclassed from the thread that owns it.
pub fn hide_all_from_share_pickers(app: &AppHandle) {
    for label in [OVERLAY, MAIN] {
        if let Some(window) = app.get_webview_window(label) {
            hide_from_share_pickers(&window);
        }
    }
}

#[cfg(windows)]
mod picker_hook {
    use windows_sys::Win32::Foundation::{HWND, LPARAM, LRESULT, WPARAM};
    use windows_sys::Win32::UI::Shell::{DefSubclassProc, SetWindowSubclass};
    use windows_sys::Win32::UI::WindowsAndMessaging::{
        GetWindowLongPtrW, SetWindowLongPtrW, SetWindowPos, GWL_EXSTYLE, STYLESTRUCT,
        SWP_FRAMECHANGED, SWP_NOACTIVATE, SWP_NOMOVE, SWP_NOSIZE, SWP_NOZORDER, WM_STYLECHANGING,
    };

    const SUBCLASS_ID: usize = 0x5355_464C; // "SUFL"

    /// The window library rewrites the extended style whenever a window is shown, hidden,
    /// minimized or restored. Every such rewrite passes through WM_STYLECHANGING, so the
    /// tool-window bit is forced there and can never be lost.
    unsafe extern "system" fn keep_tool_window(
        hwnd: HWND,
        msg: u32,
        wparam: WPARAM,
        lparam: LPARAM,
        _id: usize,
        _data: usize,
    ) -> LRESULT {
        if msg == WM_STYLECHANGING && wparam as i32 == GWL_EXSTYLE && lparam != 0 {
            // SAFETY: for WM_STYLECHANGING, lparam points to a STYLESTRUCT the system owns
            // for the duration of this call.
            let style = unsafe { &mut *(lparam as *mut STYLESTRUCT) };
            style.styleNew = super::share_picker_hidden_exstyle(style.styleNew);
        }
        // SAFETY: forwards the message unchanged down the subclass chain.
        unsafe { DefSubclassProc(hwnd, msg, wparam, lparam) }
    }

    /// SAFETY: hwnd must be a live window created on the calling thread.
    pub unsafe fn install(hwnd: HWND) -> bool {
        // SAFETY: guaranteed by the caller; these calls only subclass the window and rewrite
        // its extended style (the rewrite itself goes through keep_tool_window).
        unsafe {
            if SetWindowSubclass(hwnd, Some(keep_tool_window), SUBCLASS_ID, 0) == 0 {
                return false;
            }
            let style = GetWindowLongPtrW(hwnd, GWL_EXSTYLE);
            SetWindowLongPtrW(hwnd, GWL_EXSTYLE, style);
            SetWindowPos(
                hwnd,
                std::ptr::null_mut(),
                0,
                0,
                0,
                0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED,
            );
        }
        true
    }
}

#[cfg(windows)]
fn hide_from_share_pickers(window: &tauri::WebviewWindow) {
    let hwnd = match window.hwnd() {
        Ok(hwnd) => hwnd.0,
        Err(e) => {
            log::warn!("no window handle for {}: {e}", window.label());
            return;
        }
    };
    // SAFETY: Tauri creates its windows on the main thread, and setup runs there.
    if !unsafe { picker_hook::install(hwnd) } {
        log::warn!(
            "could not hide window {} from share pickers",
            window.label()
        );
    }
}

#[cfg(not(windows))]
fn hide_from_share_pickers(_window: &tauri::WebviewWindow) {}

/// Closing a window only hides it; the app quits from the tray.
pub fn on_window_event(window: &Window, event: &WindowEvent) {
    if let WindowEvent::CloseRequested { api, .. } = event {
        api.prevent_close();
        if let Err(e) = window.hide() {
            log::warn!("could not hide window {}: {e}", window.label());
        }
    }
}

/// «Настроить» in the overlay: bring the main window forward.
#[tauri::command]
pub fn open_main_window(app: AppHandle) {
    show_main(&app);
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

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn share_picker_style_adds_tool_window_and_drops_app_window() {
        let style = share_picker_hidden_exstyle(WS_EX_APPWINDOW | 0x0008_0000);
        assert_eq!(style & WS_EX_TOOLWINDOW, WS_EX_TOOLWINDOW);
        assert_eq!(style & WS_EX_APPWINDOW, 0);
        assert_eq!(style & 0x0008_0000, 0x0008_0000, "other styles are kept");
    }

    #[test]
    fn share_picker_style_is_idempotent() {
        let once = share_picker_hidden_exstyle(0);
        assert_eq!(share_picker_hidden_exstyle(once), once);
    }
}
