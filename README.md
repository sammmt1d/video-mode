# Video Mode

A Claude Code plugin that lets Claude take in short English videos (1 second to 3 minutes) from an uploaded file or a link.

Say **"video mode on"**, give a video, ask anything about it. **"Video mode off"** stops it. There are no settings.

## What it does

Claude cannot play video, so this turns one into pictures, text and times:

| Part | How |
|---|---|
| Every frame | Decoded and compared region by region with camera movement removed, so a one-frame flash or a small moving object stands out |
| What Claude looks at | Whole frames (closer together when more happens) and enlarged close-ups of abrupt changes; any stretch can be opened frame by frame |
| Movement over time | A motion trace: thin lines from every single frame side by side, with loudness and speakers below, so repetitions can be counted and movement matched with sound |
| Nothing left out | The tool checks Claude's notes for shots, long stretches and lettering not described, and for movement not mentioned, and shows those moments again |
| On-screen text | Read in whole frames and in every change too brief for them, with exact start and end |
| Speech | English engine; unclear stretches are heard again with other cuts, people talking at once are pulled apart, unsure words are marked |
| Speakers | Voices grouped as S1, S2 ... |
| Sounds | About 500 everyday kinds, with start times |
| Camera | Measured direction, zoom and turning |
| Follow-ups | Everything is kept in one folder and reused |

Everything runs on the machine Claude Code runs on, with free tools. Nothing is sent to other services; a link is only downloaded.

## Install

In Claude Code:

```
/plugin marketplace add sammmt1d/video-mode
/plugin install video-mode@video-mode
```

or upload the file `video-mode.plugin` made by `bash build.sh`. The first video installs the tools into `~/.cache/video-mode`
(about 1.4 GB). Needs Linux or macOS, Python 3.10+, and ffmpeg.

## Folders

- `skills/video-mode/SKILL.md` instructions Claude follows
- `skills/video-mode/scripts/vx.py` the tool; `setup.sh` the installer
- `bench/` benchmark: `fetch.py` (samples), `make.py` (clips with known answers), `go.sh` (run), `score.py` (score), `formats.py` (file formats); on real videos: `real.py` (draw questions), `blind.py` (first-attempt answers by fresh sessions), `describe.py` (completeness), `counttest.py` (counting)
- `docs/RESULTS.md` measured results, known limits and decisions

## Versions

| Version | Commit | What changed |
|---|---|---|
| 2.1.1 | newest | Models are fetched by fixed revision; a missing speech model is reported, retried and filled in later |
| 2.1.0 | `045f01fc8a` | Motion trace, completeness and movement checks, tests on real videos. Its installer can no longer fetch the speech model since the publisher replaced the file on Dec 24, 2026 |
| 1.0.0 | `030ff2543e` | First complete version |

## Rebuild the plugin file

```bash
bash build.sh
```
