//! Global hotkeys. Fixed for now; rebinding comes in stage 5.

use tauri::App;
use tauri_plugin_global_shortcut::{Code, GlobalShortcutExt, Modifiers, Shortcut, ShortcutState};

use crate::windows;

pub fn register(app: &App) -> tauri::Result<()> {
    let toggle_overlay = Shortcut::new(Some(Modifiers::CONTROL | Modifiers::SHIFT), Code::Space);
    app.handle().plugin(
        tauri_plugin_global_shortcut::Builder::new()
            .with_handler(move |app, shortcut, event| {
                if *shortcut == toggle_overlay && event.state() == ShortcutState::Pressed {
                    windows::toggle_overlay(app);
                }
            })
            .build(),
    )?;
    // Another app may own the combination already: run without it rather than fail.
    if let Err(e) = app.global_shortcut().register(toggle_overlay) {
        log::error!("could not register Ctrl+Shift+Space: {e}");
    }
    Ok(())
}
