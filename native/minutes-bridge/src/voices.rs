use fs2::FileExt;
use minutes_core::voice::{self, TrustClass, VoiceSampleInput};
use rusqlite::{params, OptionalExtension};
use serde_json::{json, Value};
use std::{fs::OpenOptions, path::Path};

type Result<T> = std::result::Result<T, Box<dyn std::error::Error>>;

pub fn insert_confirmed(db: &Path, mut sample: VoiceSampleInput, key: &str) -> Result<Value> {
    if sample.trust_class != TrustClass::ManuallyConfirmed || sample.embedding.is_empty()
        || sample.embedding.iter().any(|v| !v.is_finite()) {
        return Err("invalid_confirmed_sample".into());
    }
    let lock = OpenOptions::new().create(true).truncate(false).read(true).write(true)
        .open(db.with_extension("lock"))?;
    lock.lock_exclusive()?;
    let conn = voice::open_db_at(db)?;
    // This read is intentional. Native owns sample INSERT/UPDATE and its own transaction.
    let existing: Option<(i64, String, String, Option<String>, Option<String>, Option<String>)> = conn
        .query_row("SELECT id, person_slug, model_id, meeting_path, sidecar_speaker, revoked_at
                    FROM voice_samples WHERE capture_source=?1 ORDER BY id LIMIT 1", [key],
                   |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?, r.get(4)?, r.get(5)?)))
        .optional()?;
    if let Some((id, person, model, meeting, track, revoked)) = existing {
        if person != sample.person_slug || model != sample.model_id || meeting != sample.meeting_path
            || track != sample.sidecar_speaker {
            return Err("idempotency_payload_conflict".into());
        }
        return Ok(json!({"sample_id": id, "reused": true, "revoked": revoked.is_some()}));
    }
    sample.capture_source = Some(key.to_owned());
    let id = voice::insert_voice_sample(&conn, &sample)?;
    Ok(json!({"sample_id": id, "reused": false, "revoked": false}))
}

pub fn match_profiles(db: &Path, embedding: &[f32], model: &str, threshold: f32, min_margin: f32) -> Result<Value> {
    if embedding.is_empty() || embedding.iter().any(|v| !v.is_finite())
        || !(0.0..=1.0).contains(&threshold) || !(0.0..=2.0).contains(&min_margin) {
        return Err("invalid_match_input".into());
    }
    let conn = voice::open_db_at(db)?;
    let profiles = voice::list_active_profiles(&conn, model)?;
    let mut evidence = voice::match_active_profiles(embedding, model, &profiles, threshold);
    // A sole profile still must clear the absolute threshold; no competing profile has margin 2.
    evidence.accepted &= evidence.margin.unwrap_or(2.0) >= min_margin;
    let refs = if let Some(person) = &evidence.winner_slug {
        let mut query = conn.prepare("SELECT id FROM voice_samples WHERE person_slug=?1 AND model_id=?2
            AND revoked_at IS NULL AND trust_class IN ('manual','manually_confirmed') ORDER BY id")?;
        let ids = query.query_map(params![person, model], |r| r.get::<_, i64>(0))?
            .collect::<std::result::Result<Vec<_>, _>>()?;
        ids
    } else { vec![] };
    let mut result = serde_json::to_value(evidence)?;
    result["sample_ids"] = json!(refs);
    Ok(result)
}

pub fn revoke(db: &Path, id: i64) -> Result<Value> {
    let lock = OpenOptions::new().create(true).truncate(false).read(true).write(true)
        .open(db.with_extension("lock"))?;
    lock.lock_exclusive()?;
    let conn = voice::open_db_at(db)?;
    voice::revoke_voice_sample(&conn, id)?;
    Ok(json!({"sample_id": id, "revoked": true}))
}

pub fn revoke_key(db: &Path, key: &str) -> Result<Value> {
    if !db.exists() { return Ok(json!({"sample_ids": []})); }
    let lock = OpenOptions::new().create(true).truncate(false).read(true).write(true)
        .open(db.with_extension("lock"))?;
    lock.lock_exclusive()?;
    let conn = voice::open_db_at(db)?;
    let mut query = conn.prepare("SELECT id FROM voice_samples WHERE capture_source=?1 ORDER BY id")?;
    let ids = query.query_map([key], |r| r.get::<_, i64>(0))?
        .collect::<std::result::Result<Vec<_>, _>>()?;
    for id in &ids { voice::revoke_voice_sample(&conn, *id)?; }
    Ok(json!({"sample_ids": ids}))
}
