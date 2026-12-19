//! Window visibility and the tray icon. Windows themselves are declared in tauri.conf.json.

use std::sync::atomic::{AtomicBool, Ordering};
use tauri::menu::{Menu, MenuItem};
use tauri::tray::TrayIconBuilder;

use serde::{Deserialize, Serialize};
use tauri::{App, AppHandle, LogicalSize, Manager, PhysicalPosition, Size, Window, WindowEvent};

use crate::capture::{self, REGION};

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
const WS_EX_NOACTIVATE: u32 = 0x0800_0000;

/// Extended style that keeps a window out of "choose a window to share" lists
/// (Discord, Zoom, Teams, browsers, OBS) and Alt+Tab: a tool window that is not an app window.
pub fn share_picker_hidden_exstyle(exstyle: u32) -> u32 {
    (exstyle | WS_EX_TOOLWINDOW) & !WS_EX_APPWINDOW
}

/// What a window needs on top of [`share_picker_hidden_exstyle`]. The region window is clicked
/// and dragged on while the user stays in the call: it must never become the active one.
fn extra_exstyle(label: &str) -> u32 {
    if label == REGION {
        WS_EX_NOACTIVATE
    } else {
        0
    }
}

fn kept_exstyle(exstyle: u32, extra: u32) -> u32 {
    share_picker_hidden_exstyle(exstyle) | extra
}

/// Marks every window as a tool window for its whole life. Must run on the main thread
/// (Tauri's setup does): a window can only be subclassed from the thread that owns it.
pub fn hide_all_from_share_pickers(app: &AppHandle) {
    for label in [OVERLAY, MAIN, REGION] {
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
    /// tool-window bit and `extra` are forced there and can never be lost.
    unsafe extern "system" fn keep_exstyle(
        hwnd: HWND,
        msg: u32,
        wparam: WPARAM,
        lparam: LPARAM,
        _id: usize,
        extra: usize,
    ) -> LRESULT {
        if msg == WM_STYLECHANGING && wparam as i32 == GWL_EXSTYLE && lparam != 0 {
            // SAFETY: for WM_STYLECHANGING, lparam points to a STYLESTRUCT the system owns
            // for the duration of this call.
            let style = unsafe { &mut *(lparam as *mut STYLESTRUCT) };
            style.styleNew = super::kept_exstyle(style.styleNew, extra as u32);
        }
        // SAFETY: forwards the message unchanged down the subclass chain.
        unsafe { DefSubclassProc(hwnd, msg, wparam, lparam) }
    }

    /// SAFETY: hwnd must be a live window created on the calling thread.
    pub unsafe fn install(hwnd: HWND, extra: u32) -> bool {
        // SAFETY: guaranteed by the caller; these calls only subclass the window and rewrite
        // its extended style (the rewrite itself goes through keep_exstyle).
        unsafe {
            if SetWindowSubclass(hwnd, Some(keep_exstyle), SUBCLASS_ID, extra as usize) == 0 {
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
    if !unsafe { picker_hook::install(hwnd, extra_exstyle(window.label())) } {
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
        if window.label() == OVERLAY {
            hide_overlay(window.app_handle());
        } else if window.label() == REGION {
            capture::cancel(window.app_handle(), "the window was closed");
        } else if let Err(e) = window.hide() {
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

/// Overlay sizes the user can choose in the main window (names as in the protocol).
#[derive(Deserialize, Clone, Copy, Debug, PartialEq, Eq)]
#[serde(rename_all = "lowercase")]
pub enum OverlaySize {
    Small,
    Medium,
    Large,
}

impl OverlaySize {
    /// Width and height in logical pixels.
    pub fn logical(self) -> (f64, f64) {
        match self {
            Self::Small => (360.0, 420.0),
            Self::Medium => (420.0, 600.0),
            Self::Large => (520.0, 780.0),
        }
    }

    /// The same in physical pixels on a screen with the given scale factor.
    pub fn physical(self, scale: f64) -> (u32, u32) {
        let (w, h) = self.logical();
        ((w * scale).round() as u32, (h * scale).round() as u32)
    }
}

/// A rectangle in physical pixels (a window, a monitor or its work area).
#[derive(Serialize, Clone, Copy, Debug, PartialEq, Eq)]
pub struct Rect {
    pub x: i32,
    pub y: i32,
    pub width: u32,
    pub height: u32,
}

impl Rect {
    pub fn contains(self, x: i32, y: i32) -> bool {
        let inside = |at: i32, start: i32, len: u32| {
            let offset = i64::from(at) - i64::from(start);
            (0..i64::from(len)).contains(&offset)
        };
        inside(x, self.x, self.width) && inside(y, self.y, self.height)
    }
}

/// Where the top-left corner of `window` must be so that the window lies inside `area`.
/// A window that already fits keeps its corner; one that is larger than the area keeps
/// its top-left corner visible.
pub fn fit_position(window: Rect, area: Rect) -> (i32, i32) {
    let fit = |pos: i32, len: u32, start: i32, avail: u32| {
        let end = i64::from(start) + i64::from(avail) - i64::from(len);
        let pos = i64::from(pos).min(end).max(i64::from(start));
        i32::try_from(pos).unwrap_or(start)
    };
    (
        fit(window.x, window.width, area.x, area.width),
        fit(window.y, window.height, area.y, area.height),
    )
}

/// The overlay size chosen in the main window. The top-left corner stays where it is,
/// unless the new size would push the window off its monitor.
#[tauri::command]
pub fn set_overlay_size(app: AppHandle, size: OverlaySize) -> Result<(), String> {
    let Some(window) = app.get_webview_window(OVERLAY) else {
        return Err("overlay window is missing".into());
    };
    let fail = |what: &str, e: tauri::Error| {
        log::warn!("could not {what}: {e}");
        format!("could not {what}")
    };
    let scale = window
        .scale_factor()
        .map_err(|e| fail("read the overlay scale", e))?;
    let (width, height) = size.physical(scale);
    let corner = window
        .outer_position()
        .map_err(|e| fail("read the overlay position", e))?;
    let monitor = window
        .current_monitor()
        .map_err(|e| fail("find the overlay monitor", e))?;
    let (logical_w, logical_h) = size.logical();
    window
        .set_size(Size::Logical(LogicalSize::new(logical_w, logical_h)))
        .map_err(|e| fail("resize the overlay", e))?;
    let Some(monitor) = monitor else {
        log::warn!("the overlay's monitor was not found: the position is not checked");
        return Ok(());
    };
    let area = monitor.work_area();
    let wanted = Rect {
        x: corner.x,
        y: corner.y,
        width,
        height,
    };
    let area = Rect {
        x: area.position.x,
        y: area.position.y,
        width: area.size.width,
        height: area.size.height,
    };
    let (x, y) = fit_position(wanted, area);
    if (x, y) != (corner.x, corner.y) {
        window
            .set_position(PhysicalPosition::new(x, y))
            .map_err(|e| fail("move the overlay", e))?;
    }
    Ok(())
}

// The overlay is shown and hidden only by the functions below, never by tao's
// `show()`/`hide()`. tao activates a window it shows (its "don't focus" marker is cleared once
// the window exists), and the overlay must never take the focus from the call. So the window
// is shown with `SW_SHOWNOACTIVATE`, which tao does not see: its cached VISIBLE flag stays
// `true` from the window's creation (`visible: true` in tauri.conf.json) and nothing may
// change it, because any later flag change makes tao call `ShowWindow(SW_SHOW)` and
// activate the window. Hence: no `show()`, `hide()`, `set_focusable()`, `set_always_on_top()`
// and the like on the overlay anywhere else; closing it goes through `hide_overlay` too.

/// What a toggle of the overlay should do: show it when it is hidden or minimised.
/// `IsWindowVisible` is true for a minimised window, which nobody can see.
pub fn overlay_should_show(visible: bool, minimized: bool) -> bool {
    !visible || minimized
}

#[cfg(windows)]
fn overlay_state(window: &tauri::WebviewWindow) -> Option<(bool, bool)> {
    use windows_sys::Win32::UI::WindowsAndMessaging::{IsIconic, IsWindowVisible};
    let hwnd = window.hwnd().ok()?.0;
    // SAFETY: hwnd is the live overlay window; both calls only read its state and are
    // allowed from any thread.
    Some(unsafe { (IsWindowVisible(hwnd) != 0, IsIconic(hwnd) != 0) })
}

#[cfg(windows)]
fn show_without_focus(window: &tauri::WebviewWindow, show: bool) {
    use windows_sys::Win32::UI::WindowsAndMessaging::{ShowWindow, SW_HIDE, SW_SHOWNOACTIVATE};
    let hwnd = match window.hwnd() {
        Ok(hwnd) => hwnd.0,
        Err(e) => {
            log::warn!("no window handle for {}: {e}", window.label());
            return;
        }
    };
    // SAFETY: hwnd is the live window and this runs on the thread that owns it
    // (see `on_main_thread` and capture.rs). SW_SHOWNOACTIVATE shows the window in its last
    // size and position, restores it when it is minimised, and does not activate it.
    unsafe {
        ShowWindow(hwnd, if show { SW_SHOWNOACTIVATE } else { SW_HIDE });
    }
}

#[cfg(not(windows))]
fn overlay_state(window: &tauri::WebviewWindow) -> Option<(bool, bool)> {
    Some((window.is_visible().ok()?, window.is_minimized().ok()?))
}

#[cfg(not(windows))]
fn show_without_focus(window: &tauri::WebviewWindow, show: bool) {
    let result = if show { window.show() } else { window.hide() };
    if let Err(e) = result {
        log::warn!("could not show or hide {}: {e}", window.label());
    }
}

/// Runs `f` on the main thread, which owns the windows, and so in the order of the calls.
fn on_main_thread(app: &AppHandle, f: impl FnOnce(&tauri::WebviewWindow) + Send + 'static) {
    let handle = app.clone();
    if let Err(e) = app.run_on_main_thread(move || {
        if let Some(window) = handle.get_webview_window(OVERLAY) {
            f(&window);
        }
    }) {
        log::warn!("could not reach the main thread: {e}");
    }
}

/// Shows the overlay (restoring it when minimised) without taking the focus.
pub fn show_overlay(app: &AppHandle) {
    on_main_thread(app, |window| show_without_focus(window, true));
}

pub fn hide_overlay(app: &AppHandle) {
    on_main_thread(app, |window| show_without_focus(window, false));
}

/// Ctrl+Shift+Space and the tray's «Показать/скрыть подсказки».
pub fn toggle_overlay(app: &AppHandle) {
    on_main_thread(app, |window| {
        let Some((visible, minimized)) = overlay_state(window) else {
            log::warn!("could not read the overlay state");
            return;
        };
        show_without_focus(window, overlay_should_show(visible, minimized));
    });
}

// The region window is under the same rule as the overlay: tao never shows or hides it
// (`visible: false` in tauri.conf.json stays its cached state). Both functions are called by
// capture.rs on the main thread; `hide_region` only by `capture::end`, which releases Esc.

/// Covers `monitor` with the region window, above everything and without taking the focus.
/// Returns false when it could not be put there; the caller then ends the selection, which
/// hides the window.
pub fn show_region(window: &tauri::WebviewWindow, monitor: Rect) -> bool {
    if !settle(monitor, |to| place(window, to)) {
        log::error!("region: the window does not fit the monitor");
        return false;
    }
    show_without_focus(window, true);
    // a hidden window may learn the scale of its new monitor, and be resized, only now
    if !settle(monitor, |to| place(window, to)) {
        log::error!("region: the window does not fit the monitor once it is shown");
        return false;
    }
    true
}

const PLACE_ATTEMPTS: u32 = 4;

/// Puts a window exactly on `area` with `place`, which returns where the window really is.
///
/// On its way to a monitor of another scale a window is resized by WM_DPICHANGED. From 100 %
/// to 225 % the new size can spill back to the first monitor, and the same step would do the
/// same again. So every further attempt goes through a small window in the middle of `area`:
/// it stays on that monitor at any scale, and there the last step changes no scale.
fn settle(area: Rect, mut place: impl FnMut(Rect) -> Option<Rect>) -> bool {
    for attempt in 0..PLACE_ATTEMPTS {
        if attempt > 0 {
            place(middle_of(area));
        }
        if place(area) == Some(area) {
            return true;
        }
    }
    false
}

/// An eighth of each side: Windows scales by up to 500 %, and that still fits.
fn middle_of(area: Rect) -> Rect {
    let (width, height) = (area.width / 8, area.height / 8);
    Rect {
        x: area.x.saturating_add_unsigned((area.width - width) / 2),
        y: area.y.saturating_add_unsigned((area.height - height) / 2),
        width,
        height,
    }
}

pub fn hide_region(window: &tauri::WebviewWindow) {
    show_without_focus(window, false);
}

/// Moves the window without activating it, to the top of the topmost ones. Returns where it
/// is afterwards.
#[cfg(windows)]
fn place(window: &tauri::WebviewWindow, to: Rect) -> Option<Rect> {
    use windows_sys::Win32::Foundation::RECT;
    use windows_sys::Win32::UI::WindowsAndMessaging::{
        GetWindowRect, SetWindowPos, HWND_TOPMOST, SWP_NOACTIVATE,
    };
    let hwnd = window.hwnd().ok()?.0;
    let (width, height) = (
        i32::try_from(to.width).ok()?,
        i32::try_from(to.height).ok()?,
    );
    let mut now = RECT::default();
    // SAFETY: hwnd is the live region window and this runs on the thread that owns it;
    // `now` outlives the call that fills it.
    let placed = unsafe {
        SetWindowPos(
            hwnd,
            HWND_TOPMOST,
            to.x,
            to.y,
            width,
            height,
            SWP_NOACTIVATE,
        ) != 0
            && GetWindowRect(hwnd, &mut now) != 0
    };
    placed.then_some(Rect {
        x: now.left,
        y: now.top,
        width: now.right.abs_diff(now.left),
        height: now.bottom.abs_diff(now.top),
    })
}

#[cfg(not(windows))]
fn place(window: &tauri::WebviewWindow, to: Rect) -> Option<Rect> {
    window
        .set_position(PhysicalPosition::new(to.x, to.y))
        .and_then(|()| window.set_size(tauri::PhysicalSize::new(to.width, to.height)))
        .ok()?;
    Some(to)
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

    #[test]
    fn region_style_never_activates() {
        let style = kept_exstyle(WS_EX_APPWINDOW | 0x0008_0000, extra_exstyle(REGION));
        assert_eq!(style & WS_EX_NOACTIVATE, WS_EX_NOACTIVATE);
        assert_eq!(style & WS_EX_TOOLWINDOW, WS_EX_TOOLWINDOW);
        assert_eq!(style & WS_EX_APPWINDOW, 0);
        assert_eq!(style & 0x0008_0000, 0x0008_0000, "other styles are kept");
        for label in [OVERLAY, MAIN] {
            let style = kept_exstyle(WS_EX_APPWINDOW, extra_exstyle(label));
            assert_eq!(style, WS_EX_TOOLWINDOW, "{label}");
        }
    }

    fn rect(x: i32, y: i32, width: u32, height: u32) -> Rect {
        Rect {
            x,
            y,
            width,
            height,
        }
    }

    #[test]
    fn a_rectangle_contains_its_first_pixel_and_not_the_one_past_the_end() {
        let left = rect(-1920, -200, 1920, 1080);
        assert!(left.contains(-1920, -200));
        assert!(left.contains(-1, 879));
        assert!(!left.contains(0, 0));
        assert!(!left.contains(-1, 880));
        assert!(!left.contains(-1921, 0));
    }

    /// Two monitors side by side, the right one at 225 %. Like Windows with tao: a window whose
    /// larger part comes to a monitor of another scale is resized by the ratio of the scales,
    /// and if that makes it spill over, it ends up on the first monitor again.
    struct TwoMonitors {
        scale: f64,
        calls: usize,
    }

    const FIRST: Rect = Rect {
        x: 0,
        y: 0,
        width: 1920,
        height: 1080,
    };
    const SECOND: Rect = Rect {
        x: 1920,
        y: 0,
        width: 3840,
        height: 2160,
    };

    impl TwoMonitors {
        fn place(&mut self, to: Rect) -> Option<Rect> {
            self.calls += 1;
            let middle = to.x + to.width as i32 / 2;
            let scale = if middle >= SECOND.x { 2.25 } else { 1.0 };
            if scale == self.scale {
                return Some(to);
            }
            let ratio = scale / self.scale;
            let grown = Rect {
                width: (f64::from(to.width) * ratio) as u32,
                height: (f64::from(to.height) * ratio) as u32,
                ..to
            };
            if grown.width > SECOND.width {
                return Some(FIRST); // spilled back, with its old scale
            }
            self.scale = scale;
            Some(grown)
        }
    }

    #[test]
    fn a_window_settles_on_a_monitor_of_another_scale() {
        let mut screens = TwoMonitors {
            scale: 1.0,
            calls: 0,
        };
        assert!(settle(SECOND, |r| screens.place(r)));
        assert!(settle(FIRST, |r| screens.place(r)));
    }

    #[test]
    fn a_window_that_fits_at_once_is_placed_once() {
        let mut screens = TwoMonitors {
            scale: 1.0,
            calls: 0,
        };
        assert!(settle(FIRST, |r| screens.place(r)));
        assert_eq!(screens.calls, 1);
    }

    #[test]
    fn placing_gives_up_after_a_few_attempts() {
        let mut calls = 0;
        let nowhere = |_| {
            calls += 1;
            None
        };
        assert!(!settle(SECOND, nowhere));
        assert!((2..=20).contains(&calls), "{calls}");
    }

    #[test]
    fn overlay_sizes() {
        assert_eq!(OverlaySize::Small.logical(), (360.0, 420.0));
        assert_eq!(OverlaySize::Medium.logical(), (420.0, 600.0));
        assert_eq!(OverlaySize::Large.logical(), (520.0, 780.0));
    }

    #[test]
    fn overlay_size_names_match_the_protocol() {
        for (name, size) in [
            ("small", OverlaySize::Small),
            ("medium", OverlaySize::Medium),
            ("large", OverlaySize::Large),
        ] {
            let parsed: OverlaySize = serde_json::from_str(&format!("\"{name}\"")).unwrap();
            assert_eq!(parsed, size);
        }
        assert!(serde_json::from_str::<OverlaySize>("\"huge\"").is_err());
    }

    #[test]
    fn fit_position_keeps_a_window_that_fits() {
        let area = rect(0, 0, 1920, 1040);
        assert_eq!(fit_position(rect(100, 50, 420, 600), area), (100, 50));
    }

    #[test]
    fn fit_position_moves_window_back_on_screen() {
        let area = rect(0, 0, 1920, 1040);
        // bottom and right edges beyond the screen
        assert_eq!(
            fit_position(rect(1700, 800, 520, 780), area),
            (1920 - 520, 1040 - 780)
        );
    }

    #[test]
    fn fit_position_handles_monitor_left_of_the_primary_one() {
        let area = rect(-1920, -200, 1920, 1040);
        assert_eq!(
            fit_position(rect(-300, 500, 520, 780), area),
            (-520, 840 - 780)
        );
        // already inside: untouched
        assert_eq!(
            fit_position(rect(-1900, -150, 360, 420), area),
            (-1900, -150)
        );
    }

    #[test]
    fn fit_position_taller_than_the_area_keeps_the_top_visible() {
        let area = rect(0, 0, 1280, 700);
        assert_eq!(fit_position(rect(10, 40, 520, 780), area), (10, 0));
        let area = rect(0, 30, 300, 700);
        assert_eq!(fit_position(rect(10, 40, 520, 780), area), (0, 30));
    }

    #[test]
    fn fit_position_pulls_in_a_window_that_starts_off_screen() {
        let area = rect(0, 0, 1920, 1040);
        assert_eq!(fit_position(rect(-50, -20, 420, 600), area), (0, 0));
    }

    #[test]
    fn physical_size_follows_the_scale() {
        assert_eq!(OverlaySize::Medium.physical(1.0), (420, 600));
        assert_eq!(OverlaySize::Medium.physical(1.5), (630, 900));
        assert_eq!(OverlaySize::Small.physical(1.25), (450, 525));
    }

    #[test]
    fn toggling_a_hidden_overlay_shows_it() {
        assert!(overlay_should_show(false, false));
    }

    #[test]
    fn toggling_a_shown_overlay_hides_it() {
        assert!(!overlay_should_show(true, false));
    }

    #[test]
    fn toggling_a_minimised_overlay_brings_it_back() {
        // IsWindowVisible is true for a minimised window, but nobody can see it
        assert!(overlay_should_show(true, true));
    }
}
