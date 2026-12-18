//! Address and secret the UI uses to reach the engine's WebSocket.

use std::net::TcpListener;
use std::sync::{Mutex, PoisonError};

use serde::Serialize;

#[derive(Serialize, Clone, Debug)]
pub struct EngineConn {
    pub port: u16,
    pub token: String,
}

impl EngineConn {
    pub fn generate() -> Self {
        Self {
            port: pick_free_port(),
            token: generate_token(),
        }
    }
}

/// The connection of the engine process that runs now. The supervisor renews it
/// before every restart: the old port may be taken by then, and a fresh token
/// keeps a stale client of the dead engine from reaching the new one.
pub struct SharedConn(Mutex<EngineConn>);

impl SharedConn {
    pub fn new(conn: EngineConn) -> Self {
        Self(Mutex::new(conn))
    }

    pub fn current(&self) -> EngineConn {
        self.0
            .lock()
            .unwrap_or_else(PoisonError::into_inner)
            .clone()
    }

    /// Replace the connection with a fresh port and token and return it.
    pub fn renew(&self) -> EngineConn {
        let fresh = EngineConn::generate();
        *self.0.lock().unwrap_or_else(PoisonError::into_inner) = fresh.clone();
        fresh
    }
}

/// A loopback port that was free a moment ago (bind to :0, read it, release it).
pub fn pick_free_port() -> u16 {
    TcpListener::bind(("127.0.0.1", 0))
        .and_then(|listener| listener.local_addr())
        .map(|addr| addr.port())
        .expect("the OS gave no free port on 127.0.0.1")
}

/// 32 lowercase hex characters (128 random bits).
pub fn generate_token() -> String {
    format!("{:032x}", rand::random::<u128>())
}

/// Where and with what token the UI connects: `ws://127.0.0.1:{port}/?token={token}`.
/// The UI asks again before every reconnect, so it follows engine restarts.
#[tauri::command]
pub fn engine_connection(conn: tauri::State<'_, SharedConn>) -> EngineConn {
    conn.current()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn token_is_32_hex() {
        let t = generate_token();
        assert_eq!(t.len(), 32);
        assert!(t.chars().all(|c| c.is_ascii_hexdigit()));
    }

    #[test]
    fn tokens_differ() {
        assert_ne!(generate_token(), generate_token());
    }

    #[test]
    fn renew_replaces_port_and_token() {
        let shared = SharedConn::new(EngineConn {
            port: 1,
            token: "old".into(),
        });
        let fresh = shared.renew();
        assert_ne!(fresh.port, 1);
        assert_ne!(fresh.token, "old");
        let now = shared.current();
        assert_eq!((now.port, now.token), (fresh.port, fresh.token));
    }

    #[test]
    fn free_port_is_bindable() {
        let p = pick_free_port();
        assert!(std::net::TcpListener::bind(("127.0.0.1", p)).is_ok());
    }
}
