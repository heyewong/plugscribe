# PlugScribe

**Turn your ordinary USB voice recorder into a privacy-first AI note-taker.**<br>
*Zero monthly subscriptions. No cloud lock-in. Just plug it in and get clean Markdown.*

**English** | [简体中文](README.zh-CN.md)

[![CI](https://github.com/heyewong/plugscribe/actions/workflows/ci.yml/badge.svg)](https://github.com/heyewong/plugscribe/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/heyewong/plugscribe?include_prereleases&label=release)](https://github.com/heyewong/plugscribe/releases)
[![License](https://img.shields.io/github/license/heyewong/plugscribe.svg)](LICENSE)
[![Platform](https://img.shields.io/badge/platform-macOS%20%7C%20Windows-2d3339)](#download)

<p align="center">
  <a href="https://0ma.ai/plugscribe/download"><img src="https://img.shields.io/badge/Download-macOS-111827?style=for-the-badge&logo=apple&logoColor=white" alt="Download for macOS"></a>
  <a href="https://0ma.ai/plugscribe/download"><img src="https://img.shields.io/badge/Download-Windows-2563eb?style=for-the-badge&logo=windows&logoColor=white" alt="Download for Windows"></a>
</p>

![PlugScribe — turn your ordinary USB voice recorder into a privacy-first AI note-taker](assets/readme/hero-en.png)

## Why PlugScribe?

Dedicated digital voice recorders have great mics, multi-day battery life, and tactile buttons—yet transferring files, uploading audio, waiting for transcripts, and renaming notes is tedious enough that most recordings never get processed.

PlugScribe reduces that entire workflow to one step: **Plug in your recorder, and wait for the notes.**

## Key Features & Engineering Highlights

<p align="center">
  <img src="assets/readme/recording-library-preview-en.gif" width="1100" alt="PlugScribe recording library demo">
</p>

- **Zero-Click Auto-Sync:** Just plug in your recorder and wait—no import buttons to click, no manual tracking of what's already transcribed. Content-hash deduplication skips processed files automatically, while keeping verified local backups safe even if you later clear your recorder.
- **One-Click Speaker Memory:** Tag a speaker once in any transcript and click "Remember"—PlugScribe saves their local voiceprint and automatically labels them by name in all future recordings.
- **Local-First Privacy:** Run Whisper locally on macOS (`whisper.cpp`) so sensitive meetings never leave your machine, or connect to cloud APIs (MiniMax / self-hosted STT Hub) on macOS & Windows.
- **Built for Hours-Long Audio:** Smart silence skipping, pause-aware chunking, and cross-chunk speaker diarization (`SPEAKER_00` / voiceprint matching) keep 3-hour meetings accurate and consistent.
- **Plain Files You Own:** Outputs clean `Markdown`, `TXT`, and `SRT` straight into your local folder—ready for **Obsidian**, **Logseq**, or any PKM workflow.

## PlugScribe vs. Proprietary AI Voice Recorders

| **Feature** | **Ordinary Recorder + PlugScribe** | **Proprietary AI Voice Cards** |
| --- | --- | --- |
| **Hardware Cost** | **$0 extra** (Use any USB/OTG recorder you already own) | Requires buying dedicated proprietary hardware |
| **Ongoing Cost** | **Free & Open Source** (Pay only for optional API usage) | Typically relies on recurring SaaS subscriptions |
| **Privacy & Processing** | **100% Local option** (`whisper.cpp` on macOS) or your own API | Primarily cloud-dependent workflows |
| **Data Ownership** | Plain `Markdown`, `TXT`, `SRT` stored directly on your drive | Often tied to proprietary companion apps |
| **Import Flow** | **Zero-click auto-sync** with content-hash dedupe | Vendor-specific companion app workflows |

## How It Works

1. **Plug In:** Connect any voice recorder via USB mass storage, OTG, or point to a local folder.
2. **Automatic Import:** PlugScribe waits until file writes stabilize, copies files locally with SHA-256 verification, and deduplicates by content hash—so re-plugging never triggers duplicate jobs.
3. **Transcribe & Diarize:** Automatically chunks long recordings at natural pauses, skips silence, transcribes via local Whisper or cloud APIs, and aligns speakers (`SPEAKER_00` / voiceprints) across chunks.
4. **Own Your Notes:** Outputs clean local files ready for Obsidian, Logseq, or any PKM tool. Only after local verification passes does the UI tell you it's safe to unplug.

## What You Get

```text
<output_dir>/2026-09-03_<short_hash>/
├── original.wav       # Verified copy of your source audio
├── transcript.json    # Structured timestamps & speaker segments
└── transcript.md      # Clean Markdown ready for your knowledge base
```

## Under the Hood

- **Pause-Aware Chunking & Silence Skipping:** Multi-hour recordings are split by FFmpeg at natural pauses with context overlap (no mid-word cuts), while skipping >5s of low-volume silence to save processing time and API tokens.
- **Cross-Chunk Diarization & Local Voiceprints:** Keeps `SPEAKER_00` / `SPEAKER_01` consistent across multi-hour chunks (boosting consistency from **66.73% → 96.69%** on real Chinese test audio). On macOS, enrolled speakers are stored as local voiceprint profiles in Settings for automatic name matching—with zero biometric data leaving your Mac.
- **Atomic Crash Recovery:** Completed audio chunks are cached atomically—if your network drops mid-way, retrying resumes right where it left off without reprocessing.
- **Zero Plain-Text Secrets:** API keys and tokens are stored in your OS Keychain or local credential files—never written into plain-text configs.

![Cross-chunk speaker consistency: 66.73% to 96.69%](assets/readme/speaker-consistency.svg)

## Download

Grab the latest public beta (`0.1.0-beta.12`) from [GitHub Releases](https://github.com/heyewong/plugscribe/releases) or our [Official Download Mirror](https://0ma.ai/plugscribe/download) (identical SHA-256).

| **Platform** | **Architecture** | **Supported Engines** |
| --- | --- | --- |
| **macOS** | Apple Silicon (M1–M4) & Intel | Local Whisper (`whisper.cpp`), MiniMax, STT Hub |
| **Windows** | x64 | MiniMax, STT Hub *(Local Whisper is macOS-only)* |

> **Note:** Installers are not yet code-signed, so your OS may show a standard security prompt on first launch. In-app updates support switching between Stable and Beta channels with SHA-256 verification.

## Quick Start (CLI / Source)

Requires **Python 3.11+** and **FFmpeg** (desktop installers bundle everything out of the box).

```bash
git clone https://github.com/heyewong/plugscribe.git
cd plugscribe
python3 -m pip install -e .

python3 -m plugscribe init config.json
```

Edit `config.json` with at least your recorder source, output folder, and model path:

```json
{
  "source_dir": "/Volumes/Recorder/RECORD",
  "output_dir": "~/Documents/PlugScribe",
  "app_data_dir": "~/Library/Application Support/PlugScribe",
  "model_path": "~/Models/ggml-large-v3-turbo.bin",
  "language": "zh"
}
```

Launch the desktop GUI using the `app` subcommand, or run the headless background watcher via `run` while passing your config path:

```bash
python3 -m plugscribe app --config config.json
python3 -m plugscribe run --config config.json
```

Additional CLI utilities include `scan`, `status`, `retry`, and `benchmark`. Check [`config.example.json`](config.example.json) for all available fields.

## Development

```bash
python3 -m unittest discover -s tests -v

cd frontend
npm ci
npm run lint
npm run build
```

## Roadmap & Contributing

- **Completed:** USB auto-discovery & verified SHA-256 sync, local `whisper.cpp` / MiniMax / STT Hub engines, pause-aware chunking & cross-chunk speaker alignment, macOS local voiceprint profiles, and cross-platform desktop beta.
- **Up Next:** Custom domain dictionaries, structured meeting summary & action-item templates, PlugScribe Hub (NAS), and mobile OTG companion.

Tested PlugScribe with your voice recorder? **[Open an Issue to share your device model](https://github.com/heyewong/plugscribe/issues/new)** so we can build a community compatibility list! Contributions and bug reports are welcome—see [CONTRIBUTING.md](CONTRIBUTING.md). Security issues should follow [SECURITY.md](SECURITY.md) and be reported privately.

Released under the [Apache 2.0 License](LICENSE). Copyright belongs to `heyewong`; the project is maintained by PlugScribe contributors. See [NOTICE](NOTICE) for attribution and third-party notices.
