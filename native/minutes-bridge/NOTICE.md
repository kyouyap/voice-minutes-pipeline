# Third-party components

This adapter links Minutes core v0.30.10, commit
8f4aa2fbeea7e7563341c334949d016053403d33 (MIT),
Copyright (c) 2026 Mat Silverstein.
The complete upstream license is retained in `LICENSE-Minutes`.
Rust dependency licenses remain recorded by the pinned Cargo.lock and upstream packages.

Model weights are downloaded separately by Minutes and are not included in this repository.
Do not remove their upstream notices when moving or distributing model files.

- Community-1: pyannote team, CC BY 4.0. Original model and attribution:
  https://huggingface.co/pyannote/speaker-diarization-community-1
  License: https://creativecommons.org/licenses/by/4.0/
  ONNX conversion by altunenes:
  https://huggingface.co/altunenes/speaker-diarization-community-1-onnx
- Legacy models: original models and notices linked by pyannote-rs:
  https://github.com/thewh1teagle/pyannote-rs
  Minutes selects the filenames and URLs; model identity is never interchangeable across sets.

No model weights are modified by this adapter.
