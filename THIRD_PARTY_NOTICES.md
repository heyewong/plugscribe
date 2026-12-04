# Third-Party Notices

PlugScribe's original source code is licensed under the Apache License 2.0.
The project also uses, invokes, or ships third-party software and assets.
Those components remain under their own licenses; the Apache License 2.0
does not replace them.

The installers under `release/` and the packaged runtimes are expected to
carry their own `LICENSES.txt` and `THIRD_PARTY_NOTICES.txt` files. The
notices below describe the main components and where their license text is
kept in this repository.

## Runtime and transcription

| Component | Role | License / notice |
| --- | --- | --- |
| Python | Embedded runtime on macOS and Windows | Python Software Foundation License; see the installer notices |
| FFmpeg / ffprobe | Audio decoding, probing, silence detection | LGPL-2.1-or-later in the macOS build; see `packaging/macos/prepare_local_runtime.py` and the installer `LICENSES.txt` |
| whisper.cpp / `whisper-cli` | Local Whisper inference | MIT; see `packaging/macos/prepare_local_runtime.py` and the installer `LICENSES.txt` |
| sherpa-onnx | Local speaker diarization runtime | Apache-2.0; see `packaging/macos/DIARIZATION_LICENSES.txt` |
| ONNX Runtime | Inference runtime used by sherpa-onnx | MIT; see `packaging/macos/DIARIZATION_LICENSES.txt` |
| pyannote segmentation model | Speaker segmentation model | MIT; see `packaging/macos/DIARIZATION_LICENSES.txt` |
| WeSpeaker | Speaker embedding model | Apache-2.0; see `packaging/macos/DIARIZATION_LICENSES.txt` |
| Microsoft Edge WebView2 Runtime | Windows desktop shell runtime | Microsoft terms; see `packaging/windows/dependency_manifest.json` and the installer notices |

## Frontend and Python dependencies

The frontend uses React, Radix UI, TanStack, Tailwind CSS, Lucide icons,
and related packages under their respective MIT, ISC, Apache-2.0, or
compatible licenses. The Python package uses the standard library; packaged
installers may include additional Python packages whose licenses are listed
in the generated installer notices.

## Assets

The PlugScribe name, application icon, product screenshots, and documentation
illustrations are part of the project. Third-party trademarks remain the
property of their respective owners.

## Reporting a notice gap

If you believe a component is missing attribution, open a GitHub issue or
contact the maintainers through the security reporting channel in
`SECURITY.md`. Do not include real recordings, API keys, or access tokens.
