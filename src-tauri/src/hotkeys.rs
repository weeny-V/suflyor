//! Global hotkeys. Fixed for now; rebinding comes in stage 5.
//! The labels shown to the user live in app/ui/strings.ts (`hotkeys`): keep them in step.

use tauri::{App, AppHandle, Emitter};
use tauri_plugin_global_shortcut::{Code, GlobalShortcutExt, Modifiers, Shortcut, ShortcutState};

use crate::{capture, windows};

/// Ctrl+Shift+Space: show/hide the overlay.
fn toggle_overlay() -> Shortcut {
    Shortcut::new(Some(Modifiers::CONTROL | Modifiers::SHIFT), Code::Space)
}

/// Ctrl+Shift+Alt+S: show/hide the tray icon, e.g. before sharing the whole screen.
fn toggle_tray() -> Shortcut {
    Shortcut::new(
        Some(Modifiers::CONTROL | Modifiers::SHIFT | Modifiers::ALT),
        Code::KeyS,
    )
}

/// Ctrl+Shift+Alt+O: open the main window, which also has «Выход».
fn open_main() -> Shortcut {
    Shortcut::new(
        Some(Modifiers::CONTROL | Modifiers::SHIFT | Modifiers::ALT),
        Code::KeyO,
    )
}

/// Ctrl+Shift+A: answer the last phrase of the other side; also shows a hidden overlay.
fn answer_last() -> Shortcut {
    Shortcut::new(Some(Modifiers::CONTROL | Modifiers::SHIFT), Code::KeyA)
}

/// Ctrl+Shift+L: turn «Слушать» on or off.
fn toggle_listening() -> Shortcut {
    Shortcut::new(Some(Modifiers::CONTROL | Modifiers::SHIFT), Code::KeyL)
}

/// Ctrl+Shift+S: frame a task on the screen with the mouse; once more cancels.
fn capture_region() -> Shortcut {
    Shortcut::new(Some(Modifiers::CONTROL | Modifiers::SHIFT), Code::KeyS)
}

/// Ctrl+Shift+F: the whole monitor under the mouse.
fn capture_screen() -> Shortcut {
    Shortcut::new(Some(Modifiers::CONTROL | Modifiers::SHIFT), Code::KeyF)
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Action {
    ToggleOverlay,
    ToggleTray,
    OpenMain,
    AnswerLast,
    ToggleListening,
    CaptureRegion,
    CaptureScreen,
}

impl Action {
    /// The payload of the `hotkey` event for the overlay (app/lib/tauri/engine.ts, `onHotkey`);
    /// the actions that the shell does by itself send nothing.
    fn ui_payload(self) -> Option<&'static str> {
        match self {
            Self::AnswerLast => Some("answer-last"),
            Self::ToggleListening => Some("toggle-listening"),
            Self::ToggleOverlay
            | Self::ToggleTray
            | Self::OpenMain
            | Self::CaptureRegion
            | Self::CaptureScreen => None,
        }
    }
}

fn bindings() -> [(Shortcut, Action); 7] {
    [
        (toggle_overlay(), Action::ToggleOverlay),
        (toggle_tray(), Action::ToggleTray),
        (open_main(), Action::OpenMain),
        (answer_last(), Action::AnswerLast),
        (toggle_listening(), Action::ToggleListening),
        (capture_region(), Action::CaptureRegion),
        (capture_screen(), Action::CaptureScreen),
    ]
}

fn action_for(shortcut: &Shortcut) -> Option<Action> {
    bindings()
        .into_iter()
        .find(|(s, _)| s == shortcut)
        .map(|(_, action)| action)
}

/// For the log: whether a press has reached the app, and which. Only the action's name.
fn pressed_line(action: Action) -> String {
    format!("hotkey: {action:?}")
}

fn registered_line(count: usize) -> String {
    format!("hotkeys: {count} of {} registered", bindings().len())
}

fn on_shortcut(app: &AppHandle, shortcut: &Shortcut) {
    let Some(action) = action_for(shortcut) else {
        return;
    };
    log::info!("{}", pressed_line(action));
    match action {
        Action::ToggleOverlay => windows::toggle_overlay(app),
        Action::ToggleTray => windows::toggle_tray(app),
        Action::OpenMain => windows::show_main(app),
        Action::AnswerLast => windows::show_overlay(app),
        Action::ToggleListening => {}
        Action::CaptureRegion => capture::toggle_region(app),
        Action::CaptureScreen => capture::capture_screen(app),
    }
    // Only the overlay gets these: the main window has no use for them.
    if let Some(payload) = action.ui_payload() {
        if let Err(e) = app.emit_to(windows::OVERLAY, "hotkey", payload) {
            log::warn!("could not pass the hotkey to the overlay: {e}");
        }
    }
}

pub fn register(app: &App) -> tauri::Result<()> {
    app.handle().plugin(
        tauri_plugin_global_shortcut::Builder::new()
            .with_handler(|app, shortcut, event| {
                // MOD_NOREPEAT: holding the keys down delivers one press; the release is ignored.
                if event.state() == ShortcutState::Pressed {
                    on_shortcut(app, shortcut);
                }
            })
            .build(),
    )?;
    // Another app may own a combination already: run without it, and with the others.
    let mut registered = 0;
    for (shortcut, _) in bindings() {
        match app.global_shortcut().register(shortcut) {
            Ok(()) => registered += 1,
            Err(e) => log::warn!("could not register hotkey {shortcut}: {e}"),
        }
    }
    log::info!("{}", registered_line(registered));
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn hotkeys_are_distinct() {
        let all = bindings();
        assert_eq!(all.len(), 7);
        for (i, (a, _)) in all.iter().enumerate() {
            for (b, _) in &all[i + 1..] {
                assert_ne!(a, b);
            }
        }
    }

    #[test]
    fn new_hotkeys_are_ctrl_shift_a_and_l() {
        let ctrl_shift = Some(Modifiers::CONTROL | Modifiers::SHIFT);
        assert_eq!(
            action_for(&Shortcut::new(ctrl_shift, Code::KeyA)),
            Some(Action::AnswerLast)
        );
        assert_eq!(
            action_for(&Shortcut::new(ctrl_shift, Code::KeyL)),
            Some(Action::ToggleListening)
        );
        assert_eq!(action_for(&Shortcut::new(ctrl_shift, Code::KeyB)), None);
    }

    #[test]
    fn screen_hotkeys_are_ctrl_shift_s_and_f() {
        let ctrl_shift = Some(Modifiers::CONTROL | Modifiers::SHIFT);
        let with_alt = Some(Modifiers::CONTROL | Modifiers::SHIFT | Modifiers::ALT);
        assert_eq!(
            action_for(&Shortcut::new(ctrl_shift, Code::KeyS)),
            Some(Action::CaptureRegion)
        );
        assert_eq!(
            action_for(&Shortcut::new(ctrl_shift, Code::KeyF)),
            Some(Action::CaptureScreen)
        );
        // one Alt apart from the tray icon
        assert_ne!(
            action_for(&Shortcut::new(with_alt, Code::KeyS)),
            Some(Action::CaptureRegion)
        );
    }

    #[test]
    fn old_hotkeys_keep_their_actions() {
        let ctrl_shift = Some(Modifiers::CONTROL | Modifiers::SHIFT);
        let with_alt = Some(Modifiers::CONTROL | Modifiers::SHIFT | Modifiers::ALT);
        assert_eq!(
            action_for(&Shortcut::new(ctrl_shift, Code::Space)),
            Some(Action::ToggleOverlay)
        );
        assert_eq!(
            action_for(&Shortcut::new(with_alt, Code::KeyS)),
            Some(Action::ToggleTray)
        );
        assert_eq!(
            action_for(&Shortcut::new(with_alt, Code::KeyO)),
            Some(Action::OpenMain)
        );
    }

    #[test]
    fn the_log_tells_how_many_hotkeys_work() {
        assert_eq!(registered_line(7), "hotkeys: 7 of 7 registered");
        assert_eq!(registered_line(3), "hotkeys: 3 of 7 registered");
    }

    #[test]
    fn a_press_is_logged_by_the_name_of_its_action() {
        let names = bindings().map(|(_, action)| pressed_line(action));
        assert_eq!(
            names,
            [
                "hotkey: ToggleOverlay",
                "hotkey: ToggleTray",
                "hotkey: OpenMain",
                "hotkey: AnswerLast",
                "hotkey: ToggleListening",
                "hotkey: CaptureRegion",
                "hotkey: CaptureScreen",
            ]
        );
    }

    #[test]
    fn only_answering_and_listening_go_to_the_overlay_as_hotkeys() {
        assert_eq!(Action::AnswerLast.ui_payload(), Some("answer-last"));
        assert_eq!(
            Action::ToggleListening.ui_payload(),
            Some("toggle-listening")
        );
        assert_eq!(Action::ToggleOverlay.ui_payload(), None);
        assert_eq!(Action::ToggleTray.ui_payload(), None);
        assert_eq!(Action::OpenMain.ui_payload(), None);
        // the overlay hears of these by the `capture` event
        assert_eq!(Action::CaptureRegion.ui_payload(), None);
        assert_eq!(Action::CaptureScreen.ui_payload(), None);
    }
}
