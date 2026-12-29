# Measured results

Honest figures only. "Unseen" means the clips were made or fetched after the code was frozen and scored on the first try.
"After fixes" means the same clips again once their mistakes had been looked into, so those figures flatter the tool.
Machine: 4-core Linux cloud container, no graphics card.

## Version 2.2.0

**Read this first.** Test sessions use whichever Claude model is active, and until now I did not record which one. Two different models answered different sets:
a smaller one the sealed set of 2.1.0 (84%) and the last completeness tests of 2.1 (open3, the denser pictures, the stricter notes), a larger one everything else. Numbers from
different models must not be compared. Every score now prints the model.

### Questions, sealed, first attempt

| Set | Version | Model | Right |
|---|---|---|---|
| sealed1, 52 videos | 2.1.0 | smaller | 102 of 121 (84%) |
| **sealed2, 60 new videos** | **2.2.0** | larger | **123 of 128 (96%)**; 104 of 106 when 90% sure or more |
| 23 of the same 60 | 2.1.1 | larger | 43 of 44 |
| the same 23 | 2.2.0 | larger | 43 of 44, the same one wrong |

So 2.2.0 does **not** answer these questions better than 2.1.1; the model makes the difference. Of the five misses, two or three are arguable. This kind of test is close to its ceiling.

### Completeness, against facts written down by people

| Set | Facts covered |
|---|---|
| hdev, 10 videos (development) | 154 of 184 (84%) |
| **hseal, 20 videos, sealed, first attempt** | **287 of 355 (81%)**, 83% weighted by importance; actions 81%, events 81%, objects 77% |

CaReBench and TUNA-Bench, 6 to 48 seconds. 2.1.1 was not run on them, so this is a level, not a gain. The earlier 67-69% used machine-written references: in the weakest video,
about 10 of 22 "missing" facts were false (food that is never served, a shirt that never changes) and about 5 were in the answer in other words. People make mistakes as well: in
all three disputes I checked about left and right hands, the answer was right and the annotator wrong. What is really missed: small things (a watch, a bracelet), brief gestures, camera shake (now measured).
Two independent answers miss the same facts (86 and 93 of 143, together 96), so looking twice does not help. 60% more pictures did not either.

### Speech, on real recordings (meetings, calls, YouTube, accents, everyday microphones, books)

| | 2.1.1 | 2.2.0 |
|---|---|---|
| **240 untouched recordings, 4,258 words: word errors** | 11.0% | **9.6%** |
| accents / calls / everyday microphones | 14.1 / 12.7 / 14.3% | 11.4 / 11.5 / 9.3% |
| seven difficult recordings, words missed (accents, noise, crowd, phone, overlap, quiet, meeting) | 3.6% | 2.8% (better in noise, crowd, overlap, meeting, same in quiet and phone; worse on the small accents sample, 3.5 to 5.4%, although the larger one above improves) |
| planted speech in the synthetic videos: missed / wrong | 1.7 / 2.1% | 1.3 / 1.6% |

A first version of the new pipeline gained nothing on held-out data (11.11 against 11.13%): it cut the sound in the middle of sentences. Found, fixed, and measured again on new recordings.
Limit: where three different engines agree, 5% of the words still differ from the human transcript, mostly spelling ("$17 billion"), stutters and slips of the transcriber. The best choice among all engines would reach about 8%.

### Who speaks, on real YouTube recordings (VoxConverse)

| | 2.1.1 | 2.2.0 |
|---|---|---|
| **held-out, 20 clips: speaker error** | 19.4% | **10.1%** |
| right number of people | 10 of 20 | 18 of 20 |
| the same over a telephone: right person | 88% | 91% |
| artificial: ten strangers, one sentence each, by telephone | 71% | 71% (not improved) |

### Counting repetitions, 30 untouched clips, traces only, same model

2.1.1: 16 exact, 21 within one, 19 right options. 2.2.0: **20 exact, 25 within one, 23 right options**; when 80% sure or more, 13 of 13. An earlier attempt with enlarged lanes only
looked better in development (16 against 11 right options) and was worse on fresh clips (16 against 21); it was dropped.
Automatic counting stays below 50% exact even on clearly rhythmic movement and is not used.

### Regression, usage, speed

- Planted events 333 of 336, on-screen text 264 of 265, invented text 0, all 15 file formats, camera moves 13 of 13: unchanged.
- Usage: strips are one sheet by default. The same four videos cost 44% less with slightly better answers.
- Processing 5 / 15 / 30 / 60 / 90 / 120 / 180 s of video: 11 / 36 / 36 / 59 / 64 / 83 / 149 s, a little faster than before in spite of two more models.
- Camera steadiness: 35 of 36 videos that people called shaky measure above the threshold for steady.

### Privacy

Until 2.1.1 the package `openvino-telemetry`, installed with the text reader, reported a random number and version details to Google Analytics. The README said that nothing was sent; that was
wrong. 2.2.0 removes the package, also from existing installs. Nothing from a video was ever part of it.

---

# Earlier results (2.1 and before)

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
