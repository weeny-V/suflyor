//! Picking what to solve: a region of the screen with the mouse, or the whole monitor.
//! The shell only finds the rectangle; the overlay asks the engine for the picture.
//!
//! While a selection is open, Esc is a global hotkey: it works in no other program. So the
//! selection owns the key ([`EscKey`]) and gives it back when it is dropped, and the only way
//! to end a selection is [`end`]. Nothing here depends on the page of the region window:
//! Esc, the hotkey and the idle limit work even if it never loads.

use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Mutex, MutexGuard, PoisonError};
use std::time::{Duration, Instant};

use serde::Deserialize;
use tauri::{AppHandle, Emitter, Manager, Monitor};
use tauri_plugin_global_shortcut::{Code, GlobalShortcutExt, Shortcut, ShortcutState};

use crate::windows::{self, Rect, OVERLAY};

pub const REGION: &str = "region";

/// To the overlay: a [`Rect`], what to take a picture of.
const CAPTURE_EVENT: &str = "capture";
/// To the region window, each time before it is shown.
const START_EVENT: &str = "region-start";

/// A smaller selection is a click, not a task.
const MIN_SIDE: u32 = 8;
const IDLE_LIMIT: Duration = Duration::from_secs(30);
const IDLE_CHECK: Duration = Duration::from_millis(500);

/// What the user has framed, in CSS pixels of the page, from its top-left corner.
#[derive(Deserialize, Clone, Copy, Debug, PartialEq)]
pub struct CssRect {
    pub x: f64,
    pub y: f64,
    pub width: f64,
    pub height: f64,
}

/// `css` in physical pixels of the virtual screen, cut to the monitor the page covers.
/// `None` for a click and for numbers that make no rectangle.
pub fn to_physical(css: CssRect, scale: f64, monitor: Rect) -> Option<Rect> {
    let numbers = [css.x, css.y, css.width, css.height, scale];
    if numbers.iter().any(|n| !n.is_finite()) || css.width < 0.0 || css.height < 0.0 || scale <= 0.0
    {
        return None;
    }
    // the edges are rounded, not the size: neighbouring rectangles then share an edge
    let side = |start: f64, len: f64, origin: i32, avail: u32| {
        let edge = |at: f64| (at * scale).round().clamp(0.0, f64::from(avail)) as u32;
        let (from, to) = (edge(start), edge(start + len));
        (to - from >= MIN_SIDE).then(|| (origin.saturating_add_unsigned(from), to - from))
    };
    let (x, width) = side(css.x, css.width, monitor.x, monitor.width)?;
    let (y, height) = side(css.y, css.height, monitor.y, monitor.height)?;
    Some(Rect {
        x,
        y,
        width,
        height,
    })
}

/// Tells when the mouse has rested for [`IDLE_LIMIT`]. Only its moves over the monitor of the
/// selection count: a user who went on working elsewhere needs their Esc back.
struct IdleWatch {
    monitor: Rect,
    last: Option<(i32, i32)>,
    since: Instant,
}

impl IdleWatch {
    fn new(now: Instant, cursor: Option<(i32, i32)>, monitor: Rect) -> Self {
        Self {
            monitor,
            last: cursor,
            since: now,
        }
    }

    fn is_idle(&mut self, now: Instant, cursor: Option<(i32, i32)>) -> bool {
        if cursor != self.last && cursor.is_some_and(|(x, y)| self.monitor.contains(x, y)) {
            self.last = cursor;
            self.since = now;
        }
        now.saturating_duration_since(self.since) >= IDLE_LIMIT
    }
}

/// Esc as a global hotkey for as long as this value lives.
struct EscKey {
    app: AppHandle,
    held: bool,
}

impl EscKey {
    fn shortcut() -> Shortcut {
        Shortcut::new(None, Code::Escape)
    }

    /// Another program may own Esc already: the other ways to cancel remain.
    fn hold(app: &AppHandle) -> Self {
        // still ours after a release that failed: take it over, so that it is released now
        if app.global_shortcut().is_registered(Self::shortcut()) {
            return Self {
                app: app.clone(),
                held: true,
            };
        }
        let result = app
            .global_shortcut()
            .on_shortcut(Self::shortcut(), |app, _, event| {
                if event.state() == ShortcutState::Pressed {
                    on_main(app, |app| {
                        esc_pressed(|| end(app).is_some(), || Self::release(app));
                    });
                }
            });
        if let Err(e) = &result {
            log::warn!("region: Esc does not cancel this time: {e}");
        }
        Self {
            app: app.clone(),
            held: result.is_ok(),
        }
    }

    fn release(app: &AppHandle) {
        if let Err(e) = app.global_shortcut().unregister(Self::shortcut()) {
            log::error!("region: could not release Esc: {e}");
        }
    }
}

impl Drop for EscKey {
    fn drop(&mut self) {
        if self.held {
            Self::release(&self.app);
        }
    }
}

/// Ends the open selection, which releases Esc. With none open Esc should not have come to us:
/// an earlier release has failed, so it is tried again, or the key would stay taken for good.
fn esc_pressed(end_selection: impl FnOnce() -> bool, release: impl FnOnce()) {
    if end_selection() {
        log::info!("region: cancelled (Esc)");
    } else {
        log::warn!("region: Esc was still taken with nothing open, releasing it again");
        release();
    }
}

struct Selection {
    id: u64,
    monitor: Rect,
    _esc: EscKey,
}

/// The open selection. Changed on the main thread only, so its ends cannot race.
static SELECTION: Mutex<Option<Selection>> = Mutex::new(None);
static NEXT_ID: AtomicU64 = AtomicU64::new(0);

fn selection() -> MutexGuard<'static, Option<Selection>> {
    SELECTION.lock().unwrap_or_else(PoisonError::into_inner)
}

fn is_open(id: u64) -> bool {
    selection().as_ref().is_some_and(|s| s.id == id)
}

/// Runs `f` on the main thread, which owns the windows; at once when already there.
fn on_main(app: &AppHandle, f: impl FnOnce(&AppHandle) + Send + 'static) {
    let handle = app.clone();
    if let Err(e) = app.run_on_main_thread(move || f(&handle)) {
        log::warn!("region: could not reach the main thread: {e}");
    }
}

/// Ends the selection, whatever the reason: hides the window and releases Esc. Returns the
/// monitor it was on, or `None` when nothing was open. Main thread only.
fn end(app: &AppHandle) -> Option<Rect> {
    let ended = selection().take()?; // the lock is gone by the next line
    if let Some(window) = app.get_webview_window(REGION) {
        windows::hide_region(&window);
    }
    let monitor = ended.monitor;
    drop(ended); // releases Esc
    Some(monitor)
}

/// Ends the selection without a picture; does nothing when none is open.
pub fn cancel(app: &AppHandle, reason: &'static str) {
    on_main(app, move |app| {
        if end(app).is_some() {
            log::info!("region: cancelled ({reason})");
        }
    });
}

/// Ctrl+Shift+S: start a selection on the monitor under the mouse, or cancel the open one.
pub fn toggle_region(app: &AppHandle) {
    on_main(app, |app| {
        if end(app).is_some() {
            log::info!("region: cancelled (the hotkey)");
        } else {
            open(app);
        }
    });
}

fn open(app: &AppHandle) {
    let Some(window) = app.get_webview_window(REGION) else {
        log::error!("region: the window is missing");
        return;
    };
    let Some(monitor) = monitor_under_cursor(app) else {
        return;
    };
    if let Err(e) = app.emit_to(REGION, START_EVENT, ()) {
        log::warn!("region: could not tell the page about the start: {e}");
    }
    let id = NEXT_ID.fetch_add(1, Ordering::Relaxed);
    let opened = Selection {
        id,
        monitor,
        _esc: EscKey::hold(app),
    };
    *selection() = Some(opened);
    if !windows::show_region(&window, monitor) {
        end(app);
        return;
    }
    log::info!("region: opened ({}x{})", monitor.width, monitor.height);
    cancel_when_idle(app.clone(), id, monitor);
}

fn cancel_when_idle(app: AppHandle, id: u64, monitor: Rect) {
    tauri::async_runtime::spawn(async move {
        let mut watch = IdleWatch::new(Instant::now(), cursor(&app), monitor);
        while is_open(id) {
            tokio::time::sleep(IDLE_CHECK).await;
            if watch.is_idle(Instant::now(), cursor(&app)) {
                on_main(&app, move |app| {
                    // by now it may be another selection
                    if is_open(id) {
                        cancel(app, "the mouse was resting");
                    }
                });
                return;
            }
        }
    });
}

/// The region page: the user has framed a task. `scale` is how many physical pixels the page
/// draws one CSS pixel with; the page knows it better than the monitor does, because the text
/// size set in Windows enlarges a page too.
#[tauri::command]
pub fn finish_region(app: AppHandle, rect: CssRect, scale: f64) {
    on_main(&app, move |app| {
        let Some(monitor) = end(app) else {
            return; // cancelled a moment before
        };
        match to_physical(rect, scale, monitor) {
            Some(area) => hand_over(app, area),
            None => log::info!("region: cancelled (only a click)"),
        }
    });
}

/// The region page: the right button, or a rectangle it could not hand over.
#[tauri::command]
pub fn cancel_region(app: AppHandle) {
    cancel(&app, "the page");
}

/// Ctrl+Shift+F: the whole monitor under the mouse.
pub fn capture_screen(app: &AppHandle) {
    on_main(app, |app| {
        end(app);
        if let Some(monitor) = monitor_under_cursor(app) {
            hand_over(app, monitor);
        }
    });
}

/// Only the overlay gets this: it has the connection to the engine.
fn hand_over(app: &AppHandle, area: Rect) {
    windows::show_overlay(app);
    log::info!("capture: {}x{}", area.width, area.height);
    if let Err(e) = app.emit_to(OVERLAY, CAPTURE_EVENT, area) {
        log::warn!("capture: could not tell the overlay: {e}");
    }
}

fn cursor(app: &AppHandle) -> Option<(i32, i32)> {
    let at = app.cursor_position().ok()?;
    Some((at.x as i32, at.y as i32))
}

/// The bounds of the monitor under the mouse, of the primary one when that is unknown.
fn monitor_under_cursor(app: &AppHandle) -> Option<Rect> {
    let bounds = |m: Monitor| Rect {
        x: m.position().x,
        y: m.position().y,
        width: m.size().width,
        height: m.size().height,
    };
    let found = cursor(app)
        .and_then(|(x, y)| app.monitor_from_point(x.into(), y.into()).ok().flatten())
        .or_else(|| app.primary_monitor().ok().flatten())
        .map(bounds);
    if found.is_none() {
        log::warn!("capture: no monitor was found");
    }
    found
}

#[cfg(test)]
mod tests {
    use super::*;

    fn css(x: f64, y: f64, width: f64, height: f64) -> CssRect {
        CssRect {
            x,
            y,
            width,
            height,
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

    const SCREEN: Rect = Rect {
        x: 0,
        y: 0,
        width: 1920,
        height: 1080,
    };

    #[test]
    fn to_physical_scales_and_offsets() {
        let left = rect(-1920, -200, 1920, 1080);
        assert_eq!(
            to_physical(css(10.0, 20.0, 100.0, 50.0), 1.5, left),
            Some(rect(-1905, -170, 150, 75))
        );
    }

    #[test]
    fn to_physical_is_cut_to_the_monitor() {
        let left = rect(-1920, -200, 1920, 1080);
        assert_eq!(
            to_physical(css(-30.0, -10.0, 100.0, 50.0), 1.0, left),
            Some(rect(-1920, -200, 70, 40))
        );
        assert_eq!(
            to_physical(css(1900.0, 1000.0, 500.0, 500.0), 1.0, left),
            Some(rect(-20, 800, 20, 80))
        );
        // past the edge: nothing of the monitor is inside
        assert_eq!(to_physical(css(2000.0, 0.0, 100.0, 100.0), 1.0, left), None);
    }

    #[test]
    fn to_physical_rejects_a_click() {
        assert_eq!(to_physical(css(5.0, 5.0, 7.0, 50.0), 1.0, SCREEN), None);
        assert_eq!(to_physical(css(5.0, 5.0, 50.0, 7.0), 1.0, SCREEN), None);
        assert_eq!(to_physical(css(5.0, 5.0, 0.0, 0.0), 2.0, SCREEN), None);
        assert_eq!(
            to_physical(css(5.0, 5.0, 8.0, 8.0), 1.0, SCREEN),
            Some(rect(5, 5, 8, 8))
        );
    }

    #[test]
    fn to_physical_rejects_nan_and_negative_size() {
        let good = css(5.0, 5.0, 50.0, 50.0);
        for bad in [f64::NAN, f64::INFINITY, f64::NEG_INFINITY] {
            assert_eq!(to_physical(css(bad, 5.0, 50.0, 50.0), 1.0, SCREEN), None);
            assert_eq!(to_physical(css(5.0, bad, 50.0, 50.0), 1.0, SCREEN), None);
            assert_eq!(to_physical(css(5.0, 5.0, bad, 50.0), 1.0, SCREEN), None);
            assert_eq!(to_physical(css(5.0, 5.0, 50.0, bad), 1.0, SCREEN), None);
            assert_eq!(to_physical(good, bad, SCREEN), None);
        }
        assert_eq!(to_physical(css(90.0, 5.0, -50.0, 50.0), 1.0, SCREEN), None);
        assert_eq!(to_physical(css(5.0, 90.0, 50.0, -50.0), 1.0, SCREEN), None);
        assert_eq!(to_physical(good, 0.0, SCREEN), None);
        assert_eq!(to_physical(good, -1.0, SCREEN), None);
    }

    #[test]
    fn to_physical_survives_huge_numbers() {
        assert_eq!(
            to_physical(css(0.0, 0.0, f64::MAX, f64::MAX), 4.0, SCREEN),
            Some(SCREEN)
        );
    }

    #[test]
    fn a_resting_mouse_ends_the_selection_after_30_seconds() {
        let start = Instant::now();
        let after = |s| start + Duration::from_secs(s);
        let mut watch = IdleWatch::new(start, Some((10, 10)), SCREEN);
        assert!(!watch.is_idle(after(29), Some((10, 10))));
        assert!(watch.is_idle(after(30), Some((10, 10))));
    }

    #[test]
    fn a_moving_mouse_keeps_the_selection_open() {
        let start = Instant::now();
        let after = |s| start + Duration::from_secs(s);
        let mut watch = IdleWatch::new(start, Some((10, 10)), SCREEN);
        assert!(!watch.is_idle(after(29), Some((11, 10))));
        assert!(!watch.is_idle(after(58), Some((11, 10))));
        assert!(watch.is_idle(after(59), Some((11, 10))));
    }

    #[test]
    fn work_on_another_monitor_does_not_keep_the_selection_open() {
        let start = Instant::now();
        let after = |s| start + Duration::from_secs(s);
        let mut watch = IdleWatch::new(start, Some((10, 10)), SCREEN);
        assert!(!watch.is_idle(after(15), Some((-500, 10))));
        assert!(watch.is_idle(after(30), Some((-600, 10))));
        // the position is unknown, e.g. while the computer is locked
        let mut watch = IdleWatch::new(start, None, SCREEN);
        assert!(watch.is_idle(after(30), None));
    }

    #[test]
    fn esc_cancels_an_open_selection_and_is_released_again_when_there_is_none() {
        let released = std::cell::Cell::new(0);
        let release = || released.set(released.get() + 1);
        esc_pressed(|| true, release);
        assert_eq!(released.get(), 0, "ending the selection has released it");
        // nothing is open and yet Esc came to us: an earlier release has failed
        esc_pressed(|| false, release);
        assert_eq!(released.get(), 1);
    }

    #[test]
    fn the_capture_event_carries_whole_pixels() {
        assert_eq!(
            serde_json::to_value(rect(-1905, -170, 150, 75)).unwrap(),
            serde_json::json!({ "x": -1905, "y": -170, "width": 150, "height": 75 })
        );
    }
}
