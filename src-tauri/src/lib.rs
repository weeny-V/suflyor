//! Thin shell: windows, tray, hotkey and the engine process. No business logic.

pub mod capture;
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
                // always as large as the monitor it is opened on
                .with_denylist(&[capture::REGION])
                .build(),
        )
        .plugin(tauri_plugin_shell::init())
        .manage(SharedConn::new(EngineConn::generate()))
        .invoke_handler(tauri::generate_handler![
            engine_conn::engine_connection,
            windows::quit_app,
            windows::open_main_window,
            windows::set_overlay_size,
            capture::finish_region,
            capture::cancel_region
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
            RunEvent::Exit => {
                // first: stopping the engine may take 2 s, and Esc must not wait for it
                capture::cancel(app, "the app quits");
                sidecar::stop_engine(app);
            }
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

#[cfg(test)]
mod tests {
    use std::collections::BTreeSet;

    use serde_json::Value;

    const OVERLAY_CAPABILITY: &str = include_str!("../capabilities/overlay.json");
    const MAIN_CAPABILITY: &str = include_str!("../capabilities/main.json");
    const REGION_CAPABILITY: &str = include_str!("../capabilities/region.json");
    const TAURI_CONF: &str = include_str!("../tauri.conf.json");
    const BUILD_RS: &str = include_str!("../build.rs");
    const LIB_RS: &str = include_str!("lib.rs");

    /// (windows, permissions) of one capability file.
    fn grants(json: &str) -> (Vec<String>, BTreeSet<String>) {
        let value: Value = serde_json::from_str(json).expect("capability is JSON");
        let strings = |key: &str| -> Vec<String> {
            value[key]
                .as_array()
                .unwrap_or_else(|| panic!("{key} is a list"))
                .iter()
                .map(|v| v.as_str().expect("a string").to_owned())
                .collect()
        };
        (
            strings("windows"),
            strings("permissions").into_iter().collect(),
        )
    }

    fn set(items: &[&str]) -> BTreeSet<String> {
        items.iter().map(|s| (*s).to_owned()).collect()
    }

    // What each window really calls (app/lib/tauri/engine.ts, app/features/engine/start.ts,
    // the drag strip of the overlay): update this list together with the code.
    #[test]
    fn overlay_may_only_call_what_it_uses() {
        let (windows, permissions) = grants(OVERLAY_CAPABILITY);
        assert_eq!(windows, ["overlay"]);
        assert_eq!(
            permissions,
            set(&[
                "core:event:allow-listen",
                "core:event:allow-unlisten",
                "core:window:allow-start-dragging",
                "allow-engine-connection",
                "allow-open-main-window",
                "allow-set-overlay-size",
            ])
        );
    }

    #[test]
    fn main_window_may_only_call_what_it_uses() {
        let (windows, permissions) = grants(MAIN_CAPABILITY);
        assert_eq!(windows, ["main"]);
        assert_eq!(
            permissions,
            set(&[
                "core:event:allow-listen",
                "core:event:allow-unlisten",
                "allow-engine-connection",
                "allow-quit-app",
            ])
        );
    }

    #[test]
    fn region_window_may_only_call_what_it_uses() {
        let (windows, permissions) = grants(REGION_CAPABILITY);
        assert_eq!(windows, ["region"]);
        assert_eq!(
            permissions,
            set(&[
                "core:event:allow-listen",
                "core:event:allow-unlisten",
                "allow-finish-region",
                "allow-cancel-region",
            ])
        );
    }

    /// What keeps a window out of a screen share, the taskbar and the way of the focus.
    #[test]
    fn every_window_is_declared_hidden_from_the_share() {
        let conf: Value = serde_json::from_str(TAURI_CONF).expect("the config is JSON");
        let windows = conf["app"]["windows"].as_array().expect("windows");
        let labels: Vec<_> = windows.iter().filter_map(|w| w["label"].as_str()).collect();
        assert_eq!(labels, ["overlay", "main", "region"]);
        for window in windows {
            assert_eq!(window["contentProtected"], true, "{window}");
            assert_eq!(window["skipTaskbar"], true, "{window}");
            assert_eq!(window["title"], "", "{window}");
        }
        let region = &windows[2];
        for (key, value) in [
            ("visible", false),
            ("focus", false),
            ("shadow", false),
            ("decorations", false),
            ("transparent", true),
            ("alwaysOnTop", true),
        ] {
            assert_eq!(region[key], value, "{key}");
        }
    }

    /// Every command of the app is declared in build.rs, so that it needs a permission,
    /// and every declared one is granted to some window.
    #[test]
    fn declared_commands_are_the_granted_ones() {
        let list = BUILD_RS
            .split("const COMMANDS: &[&str] = &[")
            .nth(1)
            .and_then(|rest| rest.split("];").next())
            .expect("build.rs lists COMMANDS");
        let declared: BTreeSet<String> = list
            .split('"')
            .skip(1)
            .step_by(2)
            .map(|name| format!("allow-{}", name.replace('_', "-")))
            .collect();
        let granted: BTreeSet<String> = [OVERLAY_CAPABILITY, MAIN_CAPABILITY, REGION_CAPABILITY]
            .iter()
            .flat_map(|json| grants(json).1)
            .filter(|p| !p.starts_with("core:"))
            .collect();
        assert_eq!(declared, granted);
    }

    fn declared_commands() -> BTreeSet<String> {
        let list = BUILD_RS
            .split("const COMMANDS: &[&str] = &[")
            .nth(1)
            .and_then(|rest| rest.split("];").next())
            .expect("build.rs lists COMMANDS");
        list.split('"')
            .skip(1)
            .step_by(2)
            .map(str::to_owned)
            .collect()
    }

    /// A command that is registered but missing from build.rs has no permission to need,
    /// so every window could call it.
    #[test]
    fn registered_commands_are_the_declared_ones() {
        let handler = LIB_RS
            .split("generate_handler![")
            .nth(1)
            .and_then(|rest| rest.split(']').next())
            .expect("lib.rs registers commands");
        let registered: BTreeSet<String> = handler
            .split(',')
            .map(|path| path.trim().rsplit("::").next().unwrap_or("").to_owned())
            .filter(|name| !name.is_empty())
            .collect();
        assert_eq!(registered, declared_commands());
    }

    #[test]
    fn no_stale_generated_permission_files() {
        let dir =
            std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("permissions/autogenerated");
        let files: BTreeSet<String> = std::fs::read_dir(dir)
            .expect("permissions/autogenerated exists")
            .map(|e| e.expect("entry").file_name().to_string_lossy().into_owned())
            .filter(|name| name.ends_with(".toml"))
            .map(|name| name.trim_end_matches(".toml").to_owned())
            .collect();
        assert_eq!(files, declared_commands());
    }
}
