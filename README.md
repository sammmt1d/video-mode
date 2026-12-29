# Video Mode

A Claude Code plugin that lets Claude take in short English videos (1 second to 3 minutes) from an uploaded file or a link.

Say **"video mode on"**, give a video, ask anything about it. **"Video mode off"** stops it. There are no settings.

## What it does

Claude cannot play video, so this turns one into pictures, text and times:

| Part | How |
|---|---|
| Every frame | Decoded and compared region by region with camera movement removed, so a one-frame flash or a small moving object stands out |
| What Claude looks at | Whole frames (closer together when more happens) and enlarged close-ups of abrupt changes; any stretch can be opened frame by frame |
| Movement over time | A motion trace: thin lines from every single frame side by side, across the whole picture and enlarged where something small keeps moving, with loudness and speakers below |
| Nothing left out | The tool checks Claude's notes for shots, long stretches and lettering not described, and for movement not mentioned, and shows those moments again |
| On-screen text | Read in whole frames and in every change too brief for them, with exact start and end |
| Speech | Two English engines of different kinds: one gives exact times, the other the words; where they differ and are unsure, both readings are shown. People talking at once are pulled apart |
| Speakers | A model that follows up to eight voices, with voiceprints for telephone sound and for many short voices |
| Sounds | About 500 everyday kinds, with start times |
| Camera | Measured direction, zoom, turning, and how steadily it is held |
| Follow-ups | Everything is kept in one folder and reused |

Everything runs on the machine Claude Code runs on, with free tools. Nothing about your videos is sent anywhere; a link is only downloaded, and
the first use downloads the models. (Up to 2.1.1 a helper package, `openvino-telemetry`, reported its own version and a random number to Google
Analytics, never anything from a video. 2.2.0 removes it.)

## Install

In Claude Code:

```
/plugin marketplace add sammmt1d/video-mode
/plugin install video-mode@video-mode
```

or upload the file `video-mode.plugin` made by `bash build.sh`. The first video installs the tools into `~/.cache/video-mode`
(about 3 GB). Needs Linux or macOS, Python 3.10+, and ffmpeg.

## Folders

- `skills/video-mode/SKILL.md` instructions Claude follows
- `skills/video-mode/scripts/vx.py` the tool; `setup.sh` the installer
- `bench/` benchmark: `fetch.py` (samples), `make.py` (clips with known answers), `go.sh` (run), `score.py` (score), `formats.py` (file formats); on real videos: `real.py` (draw questions), `blind.py` (first-attempt answers by fresh sessions), `describe.py` (completeness), `counttest.py` and `countset.py` (counting), `human.py` (descriptions written by people), `realspeech.py`, `tracks.py`, `voices.py` (real speech and speakers), `shake.py` (camera)
- `docs/RESULTS.md` measured results, known limits and decisions

## Versions

| Version | Commit | What changed |
|---|---|---|
| 2.2.0 | newest | Second speech engine, new speaker model, enlarged movement lanes, camera steadiness, one-sheet strips (less usage), usage-reporting package removed |
| 2.1.1 | `f19dce2a66` | Models are fetched by fixed revision; a missing speech model is reported, retried and filled in later |
| 2.1.0 | `045f01fc8a` | Motion trace, completeness and movement checks, tests on real videos. Its installer can no longer fetch the speech model since the publisher replaced the file on Dec 24, 2026 |
| 1.0.0 | `030ff2543e` | First complete version |

## Rebuild the plugin file

```bash
bash build.sh
```
