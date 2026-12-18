//! Global hotkeys. Fixed for now; rebinding comes in stage 5.
//! The labels shown to the user live in app/ui/strings.ts (`hotkeys`): keep them in step.

use tauri::{App, AppHandle};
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

fn on_shortcut(app: &AppHandle, shortcut: &Shortcut) {
    if *shortcut == toggle_overlay() {
        windows::toggle_overlay(app);
    } else if *shortcut == toggle_tray() {
        windows::toggle_tray(app);
    } else if *shortcut == open_main() {
        windows::show_main(app);
    }
}

pub fn register(app: &App) -> tauri::Result<()> {
    app.handle().plugin(
        tauri_plugin_global_shortcut::Builder::new()
            .with_handler(|app, shortcut, event| {
                if event.state() == ShortcutState::Pressed {
                    on_shortcut(app, shortcut);
                }
            })
            .build(),
    )?;
    // Another app may own a combination already: run without it rather than fail.
    for shortcut in [toggle_overlay(), toggle_tray(), open_main()] {
        if let Err(e) = app.global_shortcut().register(shortcut) {
            log::error!("could not register hotkey {shortcut}: {e}");
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn hotkeys_are_distinct() {
        let all = [toggle_overlay(), toggle_tray(), open_main()];
        for (i, a) in all.iter().enumerate() {
            for b in &all[i + 1..] {
                assert_ne!(a, b);
            }
        }
    }
}
