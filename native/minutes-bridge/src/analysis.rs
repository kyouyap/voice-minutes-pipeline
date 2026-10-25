use crate::protocol::*;
use crate::voices;
use minutes_core::{config::Config, diarize, voice};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::{fs, io::Write, os::unix::fs::PermissionsExt, path::{Path, PathBuf}, process::{Command, Stdio}};

#[derive(Serialize, Deserialize)]
pub struct Segment {
    pub track_id: String, pub start: f64, pub end: f64, pub overlap: bool,
    pub embedding: Option<Vec<f32>>,
}
#[derive(Serialize, Deserialize)]
pub struct Analysis {
    pub version: u32, pub audio: PathBuf, pub audio_hash: String, pub model_id: String,
    pub model_fingerprint: String, pub segments: Vec<Segment>,
}

fn config(req: &Request) -> Result<Config> {
    let mut cfg = Config::load_strict_from(&req.config)?;
    cfg.diarization.model = req.model.clone();
    cfg.diarization.engine = "pyannote-rs".into();
    cfg.diarization.model_path = req.data_root()?.join("minutes/models/diarization");
    if !diarize::models_installed(&cfg) { return Err("diarization_models_missing".into()); }
    Ok(cfg)
}

fn wav(req: &Request, audio: &Path, spans: Option<&[(f64, f64)]>) -> Result<tempfile::NamedTempFile> {
    let output = tempfile::Builder::new().suffix(".wav").tempfile_in(&req.root)?;
    let mut command = Command::new(&req.ffmpeg);
    command.args(["-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-i"]).arg(audio);
    if let Some(spans) = spans {
        let mut filter = String::new();
        let mut inputs = String::new();
        for (i, (start, end)) in spans.iter().enumerate() {
            filter.push_str(&format!("[0:a]atrim=start={start}:end={end},asetpts=PTS-STARTPTS[a{i}];"));
            inputs.push_str(&format!("[a{i}]"));
        }
        filter.push_str(&format!("{inputs}concat=n={}:v=0:a=1[out]", spans.len()));
        command.args(["-filter_complex", &filter, "-map", "[out]"]);
    }
    let status = command.args(["-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le"])
        .arg(output.path()).stdout(Stdio::null()).stderr(Stdio::null()).status()?;
    if !status.success() { return Err("audio_decode_failed".into()); }
    Ok(output)
}

fn chunk_plan(duration: f64) -> Result<Vec<(usize, f64, f64)>> {
    if !duration.is_finite() || duration <= 0.0 || duration > 86400.0 {
        return Err("unsupported_audio_duration".into());
    }
    let mut parts = Vec::new();
    let mut offset = 0.0;
    while offset < duration {
        parts.push((parts.len(), offset, (duration - offset).min(1800.0)));
        offset += 1800.0;
    }
    Ok(parts)
}

fn chunk_track(index: usize, track: &str) -> String { format!("chunk-{index}:{track}") }

fn decoded_chunk(req: &Request, audio: &Path, start: f64, duration: f64) -> Result<tempfile::NamedTempFile> {
    let output = tempfile::Builder::new().suffix(".wav").tempfile_in(&req.root)?;
    let status = Command::new(&req.ffmpeg).args(["-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-ss"])
        .arg(start.to_string()).arg("-i").arg(audio).arg("-t").arg(duration.to_string())
        .args(["-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le"]).arg(output.path())
        .stdout(Stdio::null()).stderr(Stdio::null()).status()?;
    if !status.success() { return Err("audio_decode_failed".into()); }
    Ok(output)
}

pub fn analyze(req: &Request) -> Result<Value> {
    let audio = req.audio.as_ref().ok_or("missing_audio")?;
    let audio_hash = req.audio_hash.as_deref().ok_or("missing_audio_hash")?;
    req.validate_audio(audio, audio_hash)?;
    let cfg = config(req)?;
    let model_id = voice::model_version(&cfg);
    let seg_info = diarize::diarization_model_for_config(&cfg);
    let emb_info = diarize::embedding_model_for_config(&cfg);
    let fingerprint = hash_bytes(format!("bridge-v2-chunks1800:{}:{}:{}", cfg.diarization.threshold,
        hash_file(&cfg.diarization.model_path.join(seg_info.segmentation_filename))?,
        hash_file(&cfg.diarization.model_path.join(emb_info.filename))?).as_bytes());
    let relative = PathBuf::from("analysis").join(format!("{audio_hash}-{fingerprint}.json"));
    let target = confined(&req.root, &req.root.join(&relative))?;
    if !target.exists() {
        let probe = Command::new(&req.ffprobe).args(["-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1"])
            .arg(audio).stderr(Stdio::null()).output()?;
        if !probe.status.success() || probe.stdout.len() > 100 { return Err("audio_probe_failed".into()); }
        let duration: f64 = String::from_utf8(probe.stdout)?.trim().parse()?;
        let mut segments = vec![];
        for (chunk_index, offset, seconds) in chunk_plan(duration)? {
        let decoded = decoded_chunk(req, audio, offset, seconds)?;
        let result = diarize::diarize(decoded.path(), &cfg).ok_or("diarization_unavailable")?;
        let mut reader = hound::WavReader::open(decoded.path())?;
        let samples: Vec<i16> = reader.samples::<i16>().collect::<std::result::Result<_, _>>()?;
        let mut windows = vec![];
        let mut window_indices = vec![];
        for seg in &result.segments {
            let overlap = result.segments.iter().any(|other| other.speaker != seg.speaker
                && other.start < seg.end && seg.start < other.end);
            let index = segments.len();
            segments.push(Segment { track_id: chunk_track(chunk_index, &seg.speaker), start: seg.start + offset, end: seg.end + offset,
                overlap, embedding: None });
            // Each clean turn gets its own evidence; never use a whole-cluster centroid as proof.
            if !overlap && seg.end - seg.start >= 3.0 {
                let begin = (seg.start * 16000.0) as usize;
                let end = ((seg.end.min(seg.start + 10.0) * 16000.0) as usize).min(samples.len());
                if begin < end { windows.push(samples[begin..end].to_vec()); window_indices.push(index); }
            }
        }
        if !windows.is_empty() {
            let embeddings = diarize::extract_speaker_embeddings(&windows, &cfg).map_err(|_| "segment_embedding_failed")?;
            for (index, embedding) in window_indices.into_iter().zip(embeddings) {
                segments[index].embedding = Some(embedding);
            }
        }
        }
        let artifact = Analysis { version: 1, audio: audio.clone(), audio_hash: audio_hash.into(),
            model_id: model_id.into(), model_fingerprint: fingerprint, segments };
        fs::create_dir_all(target.parent().ok_or("missing_parent")?)?;
        fs::set_permissions(target.parent().unwrap(), fs::Permissions::from_mode(0o700))?;
        let mut temp = tempfile::NamedTempFile::new_in(target.parent().unwrap())?;
        temp.write_all(&serde_json::to_vec(&artifact)?)?;
        temp.as_file().sync_all()?;
        temp.persist(&target)?;
    }
    Ok(json!({"relative_path": relative, "analysis_hash": hash_file(&target)?, "model_id": model_id}))
}

pub fn load(req: &Request, reference: &AnalysisRef) -> Result<Analysis> {
    let path = confined(&req.root, &req.root.join(&reference.relative_path))?;
    if hash_file(&path)? != reference.analysis_hash { return Err("changed_analysis_hash".into()); }
    let analysis: Analysis = serde_json::from_slice(&fs::read(path)?)?;
    if analysis.model_id != reference.model_id || analysis.audio_hash != reference.recording_id {
        return Err("analysis_model_or_recording_mismatch".into());
    }
    req.validate_audio(&analysis.audio, &analysis.audio_hash)?;
    Ok(analysis)
}

fn enrollment_key(req: &Request) -> Result<String> {
    let evidence = req.evidence.as_ref().ok_or("missing_evidence")?;
    let source = req.source.as_ref().ok_or("missing_source")?;
    let feedback = req.feedback_id.as_ref().ok_or("missing_feedback")?;
    if source.recording_id != evidence.analysis.recording_id { return Err("invalid_confirmation_source".into()); }
    let fingerprint = hash_bytes(&serde_json::to_vec(&json!({"scope": req.scope, "feedback": feedback,
        "source": source.recording_id, "asr": source.asr_hash, "source_ids": source.source_ids,
        "spans": evidence.spans, "analysis": evidence.analysis.analysis_hash, "model": evidence.analysis.model_id}))?);
    Ok(format!("vmp:{fingerprint}"))
}

pub fn revoke_enrollment(req: &Request) -> Result<Value> {
    voices::revoke_key(&req.database, &enrollment_key(req)?)
}

pub fn enroll(req: &Request) -> Result<Value> {
    let evidence = req.evidence.as_ref().ok_or("missing_evidence")?;
    let source = req.source.as_ref().ok_or("missing_source")?;
    let analysis = load(req, &evidence.analysis)?;
    if source.recording_id != analysis.audio_hash || source.asr_hash.len() != 64 || source.source_ids.is_empty()
        || evidence.spans.is_empty() || evidence.spans.len() > 12 { return Err("invalid_confirmation_source".into()); }
    let cfg = config(req)?;
    if voice::model_version(&cfg) != analysis.model_id { return Err("embedding_model_changed".into()); }
    let mut previous_end = 0.0;
    for &(start, end) in &evidence.spans {
        if !start.is_finite() || !end.is_finite() || start < previous_end || end <= start || end - start > 60.0
            || !analysis.segments.iter().any(|s| !s.overlap && s.track_id == evidence.track_id
                && s.start <= start && end <= s.end)
            || analysis.segments.iter().any(|s| s.track_id != evidence.track_id && s.start < end && start < s.end) {
            return Err("mixed_or_unconfirmed_audio_span".into());
        }
        previous_end = end;
    }
    let clip = wav(req, &analysis.audio, Some(&evidence.spans))?;
    let solo = match voice::embed_solo_clip(clip.path(), &cfg) {
        Ok(value) => value,
        Err(voice::VoiceError::LowQuality { reason }) => return Ok(json!({"accepted": false, "reason": reason})),
        Err(error) => return Err(error.into()),
    };
    let person = req.person_id.clone().ok_or("missing_person")?;
    if solo.model_id != analysis.model_id { return Err("embedding_model_changed".into()); }
    let key = enrollment_key(req)?;
    let input = voice::VoiceSampleInput {
        person_slug: person, name: req.name.clone().ok_or("missing_name")?, embedding: solo.embedding,
        model_id: solo.model_id, trust_class: voice::TrustClass::ManuallyConfirmed,
        meeting_path: Some(analysis.audio_hash), sidecar_speaker: Some(evidence.track_id.clone()),
        capture_source: None, speech_seconds: solo.speech_seconds, segment_count: solo.segment_count,
        quality_json: Some(serde_json::to_string(&solo.quality)?), similarity: None, top2_margin: None,
        threshold_version: None, sensitivity: req.scope.clone(), created_at: None,
    };
    let mut result = voices::insert_confirmed(&req.database, input, &key)?;
    result["accepted"] = json!(!result["revoked"].as_bool().unwrap_or(true));
    Ok(result)
}

pub fn matches(req: &Request) -> Result<Value> {
    let reference = req.analysis.as_ref().ok_or("missing_analysis")?;
    let analysis = load(req, reference)?;
    let policy = req.policy.as_ref().ok_or("missing_policy")?;
    if policy.version.is_empty() { return Err("missing_policy_version".into()); }
    let mut matches = vec![];
    for segment in analysis.segments.iter().filter(|s| !s.overlap && s.embedding.is_some()) {
        let mut matched = voices::match_profiles(&req.database, segment.embedding.as_ref().unwrap(),
            &analysis.model_id, policy.threshold, policy.min_margin)?;
        matched["track_id"] = json!(segment.track_id);
        matched["start"] = json!(segment.start);
        matched["end"] = json!(segment.end.min(segment.start + 10.0));
        matched["analysis_hash"] = json!(reference.analysis_hash);
        matched["policy_version"] = json!(policy.version);
        matches.push(matched);
    }
    Ok(json!({"matches": matches}))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn long_recordings_are_bounded_and_chunk_tracks_never_share_an_identity() {
        let parts = chunk_plan(7254.229333).unwrap();
        assert_eq!(parts.len(), 5);
        assert_eq!(parts[4].1, 7200.0);
        assert!((parts[4].2 - 54.229333).abs() < 0.001);
        assert!(parts.iter().all(|(_,_,duration)| *duration <= 1800.0));
        assert_ne!(chunk_track(0, "A"), chunk_track(1, "A"));
        assert!(chunk_plan(f64::NAN).is_err());
    }
    #[test]
    fn a_ten_second_probe_does_not_identify_the_rest_of_a_long_turn() {
        let temp = tempfile::tempdir().unwrap();
        let data = temp.path();
        let root = data.join("memory/normal");
        fs::create_dir_all(&root).unwrap(); fs::create_dir(data.join("audio")).unwrap();
        let audio = data.join("audio/fixture.wav"); fs::write(&audio, b"test audio").unwrap();
        let audio_hash = hash_file(&audio).unwrap();
        let artifact = Analysis { version: 1, audio, audio_hash: audio_hash.clone(), model_id: "test".into(),
            model_fingerprint: "fixture".into(), segments: vec![Segment { track_id: "A".into(), start: 5.0,
                end: 65.0, overlap: false, embedding: Some(vec![1.0, 0.0]) }] };
        let path = root.join("fixture.json"); fs::write(&path, serde_json::to_vec(&artifact).unwrap()).unwrap();
        let request = json!({"protocol":1,"op":"matches","root":root,"scope":"normal",
            "database":root.join("voices.db"),"config":data.join("minutes-config.toml"),
            "model":"community-1","ffmpeg":"ffmpeg","analysis":{"recording_id":audio_hash,
            "analysis_hash":hash_file(&path).unwrap(),"model_id":"test","relative_path":"fixture.json"},
            "policy":{"threshold":0.8,"min_margin":0.1,"version":"fixture"}});
        let req: Request = serde_json::from_value(request).unwrap();
        let value = matches(&req).unwrap();
        assert_eq!(value["matches"][0]["start"], 5.0);
        assert_eq!(value["matches"][0]["end"], 15.0);
    }
}
