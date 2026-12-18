//! Address and secret the UI uses to reach the engine's WebSocket.

use std::net::TcpListener;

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
#[tauri::command]
pub fn engine_connection(conn: tauri::State<'_, EngineConn>) -> EngineConn {
    conn.inner().clone()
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
    fn free_port_is_bindable() {
        let p = pick_free_port();
        assert!(std::net::TcpListener::bind(("127.0.0.1", p)).is_ok());
    }
}
