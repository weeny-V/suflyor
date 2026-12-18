//! Thin shell: windows, tray, hotkey and the engine process. No business logic.

pub mod engine_conn;
pub mod hotkeys;
pub mod sidecar;
pub mod windows;

use std::path::PathBuf;

use tauri::RunEvent;
use tauri_plugin_log::{Target, TargetKind, TimezoneStrategy};
use tauri_plugin_window_state::StateFlags;

use crate::engine_conn::{EngineConn, SharedConn};

pub fn run() {
    tauri::Builder::default()
        // must be the first plugin: a second launch exits at once and wakes this instance
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            windows::on_second_launch(app)
        }))
        .plugin(log_plugin())
        .plugin(
            tauri_plugin_window_state::Builder::default()
                .with_state_flags(StateFlags::POSITION | StateFlags::SIZE)
                .build(),
        )
        .plugin(tauri_plugin_shell::init())
        .manage(SharedConn::new(EngineConn::generate()))
        .invoke_handler(tauri::generate_handler![
            engine_conn::engine_connection,
            windows::quit_app,
            windows::open_main_window
        ])
        .setup(move |app| {
            windows::hide_all_from_share_pickers(app.handle());
            windows::setup_tray(app)?;
            hotkeys::register(app)?;
            sidecar::spawn_engine(app.handle().clone());
            Ok(())
        })
        .on_window_event(windows::on_window_event)
        .build(tauri::generate_context!())
        .expect("error while building the tauri application")
        .run(|app, event| match event {
            // closing every window must not quit a tray app; only the tray's «Выход» does
            RunEvent::ExitRequested {
                code: None, api, ..
            } => api.prevent_exit(),
            RunEvent::Exit => sidecar::stop_engine(app),
            _ => {}
        });
}

/// Shell log: stdout plus `%APPDATA%\Suflyor\logs\shell.log` next to engine.log.
fn log_plugin() -> tauri::plugin::TauriPlugin<tauri::Wry> {
    let file = match std::env::var_os("APPDATA") {
        Some(appdata) => TargetKind::Folder {
            path: PathBuf::from(appdata).join("Suflyor").join("logs"),
            file_name: Some("shell".into()),
        },
        None => TargetKind::LogDir {
            file_name: Some("shell".into()),
        },
    };
    tauri_plugin_log::Builder::new()
        .clear_targets()
        .targets([Target::new(TargetKind::Stdout), Target::new(file)])
        .level(log::LevelFilter::Info)
        .timezone_strategy(TimezoneStrategy::UseLocal) // same clock as engine.log
        .max_file_size(1_000_000)
        .build()
}
