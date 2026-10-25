use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::{fs, io::Read, path::{Component, Path, PathBuf}};

pub type Result<T> = std::result::Result<T, Box<dyn std::error::Error>>;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Request {
    pub protocol: u32, pub op: String, pub root: PathBuf, pub scope: String,
    pub database: PathBuf, pub config: PathBuf, pub model: String, pub ffmpeg: String,
    #[serde(default = "default_ffprobe")]
    pub ffprobe: String,
    pub audio: Option<PathBuf>, pub audio_hash: Option<String>,
    pub analysis: Option<AnalysisRef>, pub evidence: Option<AudioEvidence>,
    pub source: Option<SourceRef>, pub person_id: Option<String>, pub name: Option<String>,
    pub feedback_id: Option<String>, pub policy: Option<Policy>, pub sample_id: Option<i64>,
}

#[derive(Serialize, Deserialize, Clone)]
pub struct AnalysisRef {
    pub recording_id: String, pub analysis_hash: String, pub model_id: String, pub relative_path: PathBuf,
}
#[derive(Deserialize)]
pub struct SourceRef { pub recording_id: String, pub asr_hash: String, pub source_ids: Vec<String> }
#[derive(Deserialize)]
pub struct AudioEvidence { pub analysis: AnalysisRef, pub track_id: String, pub spans: Vec<(f64, f64)> }
#[derive(Deserialize)]
pub struct Policy { pub threshold: f32, pub min_margin: f32, pub version: String }

fn default_ffprobe() -> String { "ffprobe".into() }

pub fn hash_file(path: &Path) -> Result<String> {
    let mut f = fs::File::open(path)?;
    let mut hasher = Sha256::new();
    let mut buffer = [0u8; 65536];
    loop { let size = f.read(&mut buffer)?; if size == 0 { break; } hasher.update(&buffer[..size]); }
    Ok(format!("{:x}", hasher.finalize()))
}
pub fn hash_bytes(bytes: &[u8]) -> String { format!("{:x}", Sha256::digest(bytes)) }

pub fn confined(root: &Path, path: &Path) -> Result<PathBuf> {
    if path.components().any(|p| p == Component::ParentDir) || !path.starts_with(root) {
        return Err("path_outside_private_root".into());
    }
    let mut current = root.to_owned();
    for part in path.strip_prefix(root)?.components() {
        current.push(part);
        if fs::symlink_metadata(&current).is_ok_and(|m| m.file_type().is_symlink()) {
            return Err("symlink_outside_private_root".into());
        }
    }
    Ok(path.to_owned())
}

impl Request {
    pub fn validate(&self) -> Result<()> {
        if self.protocol != 1 || !["normal", "local"].contains(&self.scope.as_str())
            || self.root.file_name().and_then(|v| v.to_str()) != Some(&self.scope)
            || !self.root.is_absolute() || !["community-1", "legacy"].contains(&self.model.as_str()) {
            return Err("invalid_bridge_contract".into());
        }
        if self.database != self.root.join("voices.db") { return Err("invalid_voice_db".into()); }
        for ancestor in self.root.ancestors().take(3) {
            if fs::symlink_metadata(ancestor).is_ok_and(|m| m.file_type().is_symlink()) {
                return Err("symlink_outside_private_root".into());
            }
        }
        Ok(())
    }
    pub fn data_root(&self) -> Result<&Path> {
        self.root.parent().and_then(Path::parent).ok_or_else(|| "invalid_data_root".into())
    }
    pub fn validate_audio(&self, audio: &Path, hash: &str) -> Result<()> {
        confined(&self.data_root()?.join("audio"), audio)?;
        if hash.len() != 64 || hash_file(audio)? != hash { return Err("changed_audio_hash".into()); }
        Ok(())
    }
}
