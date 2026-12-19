//! Global hotkeys. Fixed for now; rebinding comes in stage 5.
//! The labels shown to the user live in app/ui/strings.ts (`hotkeys`): keep them in step.

use tauri::{App, AppHandle, Emitter};
use tauri_plugin_global_shortcut::{Code, GlobalShortcutExt, Modifiers, Shortcut, ShortcutState};

use crate::windows;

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

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Action {
    ToggleOverlay,
    ToggleTray,
    OpenMain,
    AnswerLast,
    ToggleListening,
}

impl Action {
    /// The payload of the `hotkey` event for the overlay (app/lib/tauri/engine.ts, `onHotkey`);
    /// the actions that the shell does by itself send nothing.
    fn ui_payload(self) -> Option<&'static str> {
        match self {
            Self::AnswerLast => Some("answer-last"),
            Self::ToggleListening => Some("toggle-listening"),
            Self::ToggleOverlay | Self::ToggleTray | Self::OpenMain => None,
        }
    }
}

fn bindings() -> [(Shortcut, Action); 5] {
    [
        (toggle_overlay(), Action::ToggleOverlay),
        (toggle_tray(), Action::ToggleTray),
        (open_main(), Action::OpenMain),
        (answer_last(), Action::AnswerLast),
        (toggle_listening(), Action::ToggleListening),
    ]
}

fn action_for(shortcut: &Shortcut) -> Option<Action> {
    bindings()
        .into_iter()
        .find(|(s, _)| s == shortcut)
        .map(|(_, action)| action)
}

fn on_shortcut(app: &AppHandle, shortcut: &Shortcut) {
    let Some(action) = action_for(shortcut) else {
        return;
    };
    match action {
        Action::ToggleOverlay => windows::toggle_overlay(app),
        Action::ToggleTray => windows::toggle_tray(app),
        Action::OpenMain => windows::show_main(app),
        Action::AnswerLast => windows::show_overlay_without_focus(app),
        Action::ToggleListening => {}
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
    for (shortcut, _) in bindings() {
        if let Err(e) = app.global_shortcut().register(shortcut) {
            log::warn!("could not register hotkey {shortcut}: {e}");
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn hotkeys_are_distinct() {
        let all = bindings();
        assert_eq!(all.len(), 5);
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
    fn only_the_two_new_hotkeys_go_to_the_overlay() {
        assert_eq!(Action::AnswerLast.ui_payload(), Some("answer-last"));
        assert_eq!(
            Action::ToggleListening.ui_payload(),
            Some("toggle-listening")
        );
        assert_eq!(Action::ToggleOverlay.ui_payload(), None);
        assert_eq!(Action::ToggleTray.ui_payload(), None);
        assert_eq!(Action::OpenMain.ui_payload(), None);
    }
}
