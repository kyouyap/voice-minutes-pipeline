use minutes_core::voice::{self, TrustClass, VoiceSampleInput};
use vmp_minutes_bridge::voices::{insert_confirmed, match_profiles};

fn sample() -> VoiceSampleInput {
    VoiceSampleInput {
        person_slug: "person-a".into(), name: "確認した人".into(),
        embedding: vec![1.0, 0.0, 0.0], model_id: "test-model".into(),
        trust_class: TrustClass::ManuallyConfirmed, meeting_path: Some("recording-a".into()),
        sidecar_speaker: Some("track-a".into()), capture_source: None,
        speech_seconds: 18.0, segment_count: 3, quality_json: Some("{}".into()),
        similarity: None, top2_margin: None, threshold_version: None,
        sensitivity: "normal".into(), created_at: None,
    }
}

#[test]
fn enroll_retry_reuses_sample_and_changed_person_is_rejected() {
    let temp = tempfile::tempdir().unwrap();
    let db = temp.path().join("voices.db");
    let a = insert_confirmed(&db, sample(), "confirmation-v1").unwrap();
    let b = insert_confirmed(&db, sample(), "confirmation-v1").unwrap();
    assert_eq!(a["sample_id"], b["sample_id"]);
    let conn = voice::open_db_at(&db).unwrap();
    let count: i64 = conn.query_row("SELECT COUNT(*) FROM voice_samples", [], |r| r.get(0)).unwrap();
    assert_eq!(count, 1);
    let mut changed = sample();
    changed.person_slug = "person-b".into();
    assert!(insert_confirmed(&db, changed, "confirmation-v1").is_err());
}

#[test]
fn wrong_model_cannot_match() {
    let temp = tempfile::tempdir().unwrap();
    let db = temp.path().join("voices.db");
    insert_confirmed(&db, sample(), "confirmation-v1").unwrap();
    let result = match_profiles(&db, &[1.0, 0.0, 0.0], "different-model", 0.8, 0.1).unwrap();
    assert_eq!(result["accepted"], false);
    assert!(result["winner_slug"].is_null());
}

#[test]
fn revoke_removes_sample_from_active_profile_and_retry_does_not_resurrect() {
    let temp = tempfile::tempdir().unwrap();
    let db = temp.path().join("voices.db");
    let result = insert_confirmed(&db, sample(), "confirmation-v1").unwrap();
    let conn = voice::open_db_at(&db).unwrap();
    voice::revoke_voice_sample(&conn, result["sample_id"].as_i64().unwrap()).unwrap();
    let retry = insert_confirmed(&db, sample(), "confirmation-v1").unwrap();
    assert_eq!(retry["revoked"], true);
    let matched = match_profiles(&db, &[1.0, 0.0, 0.0], "test-model", 0.8, 0.1).unwrap();
    assert_eq!(matched["accepted"], false);
}

#[test]
fn revoke_by_durable_key_recovers_an_insert_without_a_python_link() {
    let temp = tempfile::tempdir().unwrap();
    let db = temp.path().join("voices.db");
    let sample = insert_confirmed(&db, sample(), "vmp:orphaned-confirmation").unwrap();
    let revoked = vmp_minutes_bridge::voices::revoke_key(&db, "vmp:orphaned-confirmation").unwrap();
    assert_eq!(revoked["sample_ids"][0], sample["sample_id"]);
    let matched = match_profiles(&db, &[1.0, 0.0, 0.0], "test-model", 0.8, 0.1).unwrap();
    assert_eq!(matched["accepted"], false);
    assert_eq!(vmp_minutes_bridge::voices::revoke_key(&db, "vmp:missing").unwrap()["sample_ids"], serde_json::json!([]));
    assert_eq!(vmp_minutes_bridge::voices::revoke_key(&db, "vmp:orphaned-confirmation").unwrap()["sample_ids"][0], sample["sample_id"]);
}
