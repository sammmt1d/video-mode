# Measured results

Honest figures only. "Unseen" means the clips were made or fetched after the code was frozen and scored on the first try.
"After fixes" means the same clips again once their mistakes had been looked into, so those figures flatter the tool.
Machine: 4-core Linux cloud container, no graphics card.

## Test clips with known answers

`bench/make.py` builds clips of 5, 15, 30, 60, 90, 120 and 180 seconds at different sizes and frame rates, from real
speech, real sounds and real film, with things planted at known frames: one-frame flashes, small print, blips, fast and
slow movers, subtle changes, pop-ups, captions, cuts, camera moves. The answer key comes from the script, not from the tool.

### Unseen, first try

| Measure | Seed 6 | Seed 7, after what seed 6 taught |
|---|---|---|
| Planted things shown to Claude | 339 of 341 | 333 of 336 |
| On-screen lines read | 270 of 270 | 264 of 265 |
| Invented on-screen lines | 0 | 0 |
| Cuts | 89 of 91, 4 extra | 87 of 87, 5 extra |
| Speech, words missed / wrong or extra | 1.4% / 2.5% of 790 | 1.7% / 2.1% of 757 |
| Known sounds named | 13 of 15 | 26 of 26 |
| Wrong sound labels | 51 | 53, mostly "Clicking" |

Time on seed 7 with nothing else running (5, 15, 30, 60, 90, 120, 180 s clips): 8, 40, 44, 66, 73, 82, 163 seconds.

These figures say how well things are *found*. They say nothing about how well a video is *understood*; for that see "Real videos" below.


### Earlier unseen set (seed 5) and what it led to

| Measure | Unseen, first try | After fixes |
|---|---|---|
| Planted things shown to Claude | 329 of 336 | about 332 of 336 |
| On-screen lines read | 262 of 265 | 265 of 265 |
| Invented on-screen lines | 0 | 0 |
| Cuts | 82 of 82, 1 extra | same |
| Speech, 752 / 686 words | 2.4% missed, 4.1% wrong or extra | 0.3% missed, 1.7% wrong or extra (captions now settle unclear words) |
| Known sounds named | 28 of 33 | same |

## File formats

5-second clip with known answers in 15 versions: HEVC 4K, 120 fps, 60 fps MOV, AV1, VP9, sideways phone video, variable
frame rate, HDR10, silent, 360p at low quality, MKV with 5.1 sound, late-starting sound, AVI, sound only, and one second long.
All 15 worked: 67 of 67 planted things, 53 of 54 lines (the miss is tiny print in the 360p version), 0 invented lines, 0 word errors in 96.

## Speech and sounds, unseen samples

| Recording | Words missed | Words wrong or extra | Note |
|---|---|---|---|
| Two people at once | 3.3% | 3.3% | speakers told apart 100% |
| Quiet | 0.7% | 0.7% | |
| Accents (13 kinds) | 3.5% | 6.6% | |
| Telephone sound | 3.4% | 3.4% | speakers right 71% of the time: the weak spot |
| Loud noise | 6.2% | 5.5% | |
| Crowd talking behind | 6.2% | 6.9% | |
| Meeting room | 2.8% | 0.7% | |

Everyday sounds: 36 of 40 named correctly.

## Real videos

Videos and questions made by other people (Daily-Omni, Video-MME, Perception Test, TempCompass, WorldSense, MotionBench; English, 1 to 180 s).
A fresh Claude session gets the skill, the video and the questions, nothing else, and answers once. Scores are against the official answers as they are,
also where those look wrong. Sessions stopped by a usage limit before answering were not attempts and were run later.

### Questions with one right answer

| Set | Use | Version | Right |
|---|---|---|---|
| dev1, 26 videos | development | before this work | 54 of 58 (93%) |
| dev2, the first 11 of 40 videos (counting, order) | development | before / with motion trace | 8 of 12 / 8 of 12 |
| **sealed, first half, 26 videos** | never seen before | 2.1 except the last note checks | **48 of 58 (83%)** |
| **sealed, second half, 26 videos** | never seen before | **2.1 final** | **54 of 63 (86%)** |

Sealed together: **102 of 121 (84%)**; 85 of the 90 answers given with 90% certainty or more were right. The halves differ by less than chance would explain, so
this is not proof that the last changes helped. The set is now used up; a future version needs a new one.

### "What happens in this video?"

The answer is compared, fact by fact, with a description by the authors of the WorldSense set.

| Videos | Use | Version | Facts covered |
|---|---|---|---|
| open1, all 10 | unseen | motion trace, old answer rules | 162 of 338 (48%) |
| open1, 5 of them, same facts | development | old / with completeness check | 88 / 129 of 187 (47% / 69%) |
| **open2, 8** | unseen | with completeness check | **214 of 310 (69%)** |
| open2, 3 worst, same facts | development | same / stricter notes | 86 / 93 of 143 |
| **open3, 6** | unseen | **final**, but for one counting rule | **114 of 170 (67%)**, main facts 73 of 101 (72%) |

Verified: the completeness check and the fuller answer (48% to 67-69% on new videos). Not verified: the stricter note rules (a small gain in development, none on new videos).

Where the 74 facts missing in open2 were lost, by my own reading: 40 visible in the pictures but never written down, 19 written down but left out of the answer,
14 wrong or untestable in the reference, 1 unreadable (a signature). None through wrong order. Most contradictions that could be checked against the video were errors
in the reference; ours were an elk "standing" that walks and a man "sorting" an antler he is striking. Both kinds now trigger a second look.

### Counting repetitions

20 clips with official counts, two fresh sessions that saw nothing else: motion trace alone 10 exact, 15 within one; 20 stills per clip 9 exact, 12 within one, at three times the usage.
Answers given with 80% certainty or more were all right (6 of 6 and 3 of 3). Fast small repeats (a screwdriver turned 15 times) still fail.

### Tried and dropped

- Counting by calculation from the movement: 36-40% exact. Too unreliable to state.
- Movement written out as text ("moves left 6%"): wrong when the camera moves. Kept only as a trigger for a second look.
- Trace lines on steady instead of strongest movement: 8 instead of 10 of 20 exact.
- 60% more pictures: 38 instead of 35 of 69 facts, within chance, for about a fifth more usage.

### Usage and speed

A question set per video took about 10 pictures and half a minute. Processing: 910 s for 1,042 s of real video. Clean install plus a first 16-second video: 42 s.

## Earlier: MotionBench only, answered in the development chat

MotionBench questions (fine movement, counting, order, camera), drawn at random and answered from the tool's output before the official answers were opened.

| Set | Correct | What went wrong |
|---|---|---|
| First 12, all kinds | 9 | camera direction assumed instead of measured (camera lines were then added); one count that can be read two ways; one official answer that looks wrong |
| Second 12, all kinds | 9 | a whip pan the tool could not measure and did not mention (now reported); an order and a count misread by Claude although the strip showed them (rules added) |
| Third 9, only the kinds missed before: order, counting, camera | 7 | counting 3 of 3, camera 3 of 3, order 1 of 3. In one the official order runs against the clip (it starts lying down and ends standing); in the other two options differ only in "bat" or "stick" and in the order of two poses held at once. Both are counted as misses |

25 of 33 in all, a small sample. It shows that finding the moment is now rarely the problem; reading fine movement correctly still sometimes is.

## Installing on a new machine (2.1.1)

On Dec 24, 2026 the publisher of the speech model replaced its file. The installer of 2.1.0 asked for the newest file, found it was not the tested one, refused it, and
left a new machine without speech transcription. The clean-install test of 2.1.0 had not noticed, because its clip had no speech. 2.1.1 asks for the tested revision of every model.
Checked: clean install with all models in 8 s; four hard speech recordings give the same results as in the table above (3.5/6.6, 6.2/5.5, 3.4/3.4, 3.3/3.3); with the speech
model made unreachable, the gap is reported, sounds are still analysed, and the next run adds the speech.

## Known limits

- Claude looks at still pictures. Every frame is compared by the tool, but only the chosen ones are looked at. Very busy clips can still hide a blip or a fast object.
- Tiny print in low-resolution video, telephone-quality voices, strong accents in noise.
- Sound names are estimates; clicks and edits are often labelled as sounds.
- Camera lines follow the background. When the camera travels round something close, they can name the wrong sideways direction.
- YouTube, Instagram and Vimeo often refuse cloud machines. The file itself always works.
- Open answers leave out about a third of what a detailed description holds, mostly small actions in busy scenes and background details.
- Counting fast, small repeats; far-off objects; which way a vehicle moves when seen from inside.
- Never tested on Windows.
- Each picture sheet costs Claude roughly 3,900 tokens: 4 sheets for a 5-second clip, about 15 for three minutes.

## Decisions, with the measurements behind them

- **Speech engine: NVIDIA Parakeet v2, English only, instead of Whisper Turbo.** Word errors of the bare engines, Parakeet against Whisper:
  clean 2.0% / 2.5%, crowd behind 17.6% / 45.9%, accents 6.0% / 6.0%, telephone 22.5% / 21.7%, two people at once 60.9% / 34.9%. Parakeet took
  4 to 5 times less time. Its two weak spots were closed by hearing unclear stretches again and pulling voices apart (table above).
- **Voiceprints: WeSpeaker instead of 3D-Speaker.** Meeting recording: 93% against 90% of the time given to the right person.
- **Sounds: CED-base instead of CED-small.** 56 against 53 of 60 sounds named, with about the same number of wrong labels.
- **One automatic mode.** Effort goes to unclear speech, brief changes and busy stretches by itself.
