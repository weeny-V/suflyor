//! Engine supervisor: start, watch for READY, restart with backoff, stop on exit.
//!
//! Debug builds run the engine from source with `uv`; release builds run the
//! bundled `engine` sidecar. The engine stops by itself on `SHUTDOWN` or EOF on
//! its stdin, so an engine orphaned by a crashed shell exits too.

use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Mutex, MutexGuard, PoisonError};
use std::time::{Duration, Instant};

use tauri::{AppHandle, Emitter, Manager};
use tauri_plugin_shell::process::{Command, CommandChild, CommandEvent};
use tauri_plugin_shell::ShellExt;

use crate::capture;
use crate::engine_conn::{EngineConn, SharedConn};

/// Tauri event with payload `"starting" | "ready" | "restarting"`.
pub const STATUS_EVENT: &str = "engine://status";
const READY_LINE: &str = "READY";
const SHUTDOWN_LINE: &[u8] = b"SHUTDOWN\n";
/// After this much uptime a crash counts as the first one again.
const STABLE_RUN: Duration = Duration::from_secs(60);
const SHUTDOWN_GRACE: Duration = Duration::from_secs(2);

/// Delay before restart attempt `attempt` (0-based): 1, 2, 4, 8, then 10 s.
pub fn backoff_delay(attempt: u32) -> Duration {
    Duration::from_secs(2u64.saturating_pow(attempt).min(10))
}

/// The running engine process, shared by the supervisor and app exit.
#[derive(Default)]
struct EngineProcess {
    child: Mutex<Option<CommandChild>>,
    stopping: AtomicBool,
}

impl EngineProcess {
    fn child(&self) -> MutexGuard<'_, Option<CommandChild>> {
        self.child.lock().unwrap_or_else(PoisonError::into_inner)
    }

    fn is_stopping(&self) -> bool {
        self.stopping.load(Ordering::SeqCst)
    }
}

/// Start the engine and keep it running until [`stop_engine`].
/// Needs [`SharedConn`] in the app state.
pub fn spawn_engine(app: AppHandle) {
    app.manage(EngineProcess::default());
    tauri::async_runtime::spawn(supervise(app));
}

/// Ask the engine to stop gracefully, kill it after 2 s. On `SHUTDOWN` the engine
/// saves an active recording and sends `record.saved` before closing its sockets
/// (`EngineServer.shutdown`, flush bounded by 0.5 s to fit in this grace period).
pub fn stop_engine(app: &AppHandle) {
    let Some(engine) = app.try_state::<EngineProcess>() else {
        return;
    };
    {
        let mut slot = engine.child();
        engine.stopping.store(true, Ordering::SeqCst);
        let Some(child) = slot.as_mut() else {
            return;
        };
        if let Err(e) = child.write(SHUTDOWN_LINE) {
            log::warn!("could not send SHUTDOWN to the engine: {e}");
        }
    }
    let deadline = Instant::now() + SHUTDOWN_GRACE;
    while Instant::now() < deadline {
        if engine.child().is_none() {
            log::info!("engine stopped");
            return;
        }
        std::thread::sleep(Duration::from_millis(50));
    }
    let leftover = engine.child().take();
    if let Some(child) = leftover {
        log::warn!(
            "engine did not stop within {}s, killing it",
            SHUTDOWN_GRACE.as_secs()
        );
        if let Err(e) = child.kill() {
            log::error!("could not kill the engine: {e}");
        }
    }
}

async fn supervise(app: AppHandle) {
    let engine = app.state::<EngineProcess>();
    let shared = app.state::<SharedConn>();
    let mut attempt = 0;
    emit_status(&app, "starting");
    loop {
        let started = Instant::now();
        let conn = shared.current();
        if let Err(e) = run_once(&app, &engine, &conn).await {
            log::error!("engine could not start: {e}");
        }
        if engine.is_stopping() {
            break;
        }
        // nobody is left to take the picture
        capture::cancel(&app, "the engine has stopped");
        // renewed right away: UI reconnects during the backoff already get the new one
        shared.renew();
        if started.elapsed() >= STABLE_RUN {
            attempt = 0;
        }
        let delay = backoff_delay(attempt);
        attempt = attempt.saturating_add(1);
        emit_status(&app, "restarting");
        log::warn!("restarting the engine in {}s", delay.as_secs());
        tokio::time::sleep(delay).await;
        if engine.is_stopping() {
            break;
        }
    }
}

/// Run one engine process until it exits.
async fn run_once(
    app: &AppHandle,
    engine: &EngineProcess,
    conn: &EngineConn,
) -> Result<(), String> {
    let (mut events, child) = engine_command(app, conn)?
        .set_process_group(true) // kill() takes down uv's python child too
        .spawn()
        .map_err(|e| format!("spawn failed: {e}"))?;
    let pid = child.pid();
    {
        let mut slot = engine.child();
        if engine.is_stopping() {
            drop(slot);
            let _ = child.kill();
            return Ok(());
        }
        *slot = Some(child);
    }
    log::info!("engine process started (pid {pid}, port {})", conn.port);

    while let Some(event) = events.recv().await {
        match event {
            CommandEvent::Stdout(line) => {
                let line = String::from_utf8_lossy(&line);
                if line.trim() == READY_LINE {
                    log::info!("engine ready (pid {pid}, port {})", conn.port);
                    emit_status(app, "ready");
                } else {
                    log::info!("engine stdout: {}", line.trim_end());
                }
            }
            CommandEvent::Stderr(line) => {
                log::warn!(
                    "engine stderr: {}",
                    String::from_utf8_lossy(&line).trim_end()
                );
            }
            CommandEvent::Error(e) => log::error!("engine process error: {e}"),
            CommandEvent::Terminated(payload) => {
                log::warn!("engine exited (pid {pid}, code {:?})", payload.code);
                break;
            }
            _ => {}
        }
    }
    engine.child().take();
    Ok(())
}

fn engine_command(app: &AppHandle, conn: &EngineConn) -> Result<Command, String> {
    let args = [
        "--port".to_owned(),
        conn.port.to_string(),
        "--token".to_owned(),
        conn.token.clone(),
    ];
    if cfg!(debug_assertions) {
        let uv = find_in_path("uv").ok_or_else(|| {
            "uv is missing from PATH: install uv (https://docs.astral.sh/uv/) to run the engine from source"
                .to_owned()
        })?;
        let engine_dir = Path::new(env!("CARGO_MANIFEST_DIR"))
            .parent()
            .ok_or("src-tauri has no parent directory")?
            .join("engine");
        Ok(app
            .shell()
            .command(uv)
            .arg("run")
            .arg("--directory")
            .arg(engine_dir)
            .args(["python", "-m", "suflyor_engine"])
            .args(args))
    } else {
        app.shell()
            .sidecar("engine")
            .map(|cmd| cmd.args(args))
            .map_err(|e| format!("engine sidecar is missing: {e}"))
    }
}

fn find_in_path(program: &str) -> Option<PathBuf> {
    let file = format!("{program}{}", std::env::consts::EXE_SUFFIX);
    std::env::split_paths(&std::env::var_os("PATH")?)
        .map(|dir| dir.join(&file))
        .find(|path| path.is_file())
}

fn emit_status(app: &AppHandle, status: &str) {
    if let Err(e) = app.emit(STATUS_EVENT, status) {
        log::warn!("could not emit {STATUS_EVENT}: {e}");
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn backoff_sequence() {
        let s: Vec<u64> = (0..7).map(|a| backoff_delay(a).as_secs()).collect();
        assert_eq!(s, vec![1, 2, 4, 8, 10, 10, 10]);
    }

    #[test]
    fn backoff_huge_attempt_is_capped() {
        assert_eq!(backoff_delay(u32::MAX), Duration::from_secs(10));
    }

    #[test]
    fn find_in_path_misses_unknown_program() {
        assert_eq!(find_in_path("suflyor-no-such-program"), None);
    }
}
