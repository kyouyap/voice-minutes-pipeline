mod protocol;
mod analysis;
use std::io::{self, Read};
use serde_json::json;
use vmp_minutes_bridge::voices;

fn run() -> protocol::Result<serde_json::Value> {
    let mut input = String::new();
    io::stdin().take(1024 * 1024 + 1).read_to_string(&mut input)?;
    if input.len() > 1024 * 1024 { return Err("request_too_large".into()); }
    let req: protocol::Request = serde_json::from_str(&input).map_err(|_| "invalid_request_json")?;
    req.validate()?;
    match req.op.as_str() {
        "analyze" => analysis::analyze(&req),
        "enroll" => analysis::enroll(&req),
        "revoke_enrollment" => analysis::revoke_enrollment(&req),
        "matches" => analysis::matches(&req),
        "revoke" => voices::revoke(&req.database, req.sample_id.ok_or("missing_sample_id")?),
        _ => Err("unknown_bridge_operation".into()),
    }
}

fn main() {
    if let Some(code) = minutes_core::audio_decode_worker::maybe_run_audio_decode_worker() {
        std::process::exit(code);
    }
    let result = match run() {
        Ok(mut value) => { value["ok"] = json!(true); value },
        Err(error) => {
            // Only stable codes are returned. Foreign diagnostics can contain private source paths.
            let code = error.to_string();
            let public = if code.chars().all(|c| c.is_ascii_lowercase() || c == '_') { &code }
                else { "minutes_bridge_operation_failed" };
            json!({"ok": false, "error": public})
        }
    };
    println!("{}", result);
}
