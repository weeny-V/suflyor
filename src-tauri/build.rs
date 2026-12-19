/// Every `#[tauri::command]` of the app. Declared here, each one needs its own permission
/// (`allow-<name with dashes>`) in a file of capabilities/, so a window can call only the
/// commands it was given. A command missing from this list would be open to every window.
const COMMANDS: &[&str] = &[
    "engine_connection",
    "quit_app",
    "open_main_window",
    "set_overlay_size",
    "finish_region",
    "cancel_region",
];

fn main() {
    tauri_build::try_build(
        tauri_build::Attributes::new()
            .app_manifest(tauri_build::AppManifest::new().commands(COMMANDS)),
    )
    .expect("failed to run the Tauri build script");
}
