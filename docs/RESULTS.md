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

## Real footage: does Claude answer correctly?

MotionBench questions (fine movement, counting, order, camera), drawn at random and answered from the tool's output before the official answers were opened.

| Set | Correct | What went wrong |
|---|---|---|
| First 12, all kinds | 9 | camera direction assumed instead of measured (camera lines were then added); one count that can be read two ways; one official answer that looks wrong |
| Second 12, all kinds | 9 | a whip pan the tool could not measure and did not mention (now reported); an order and a count misread by Claude although the strip showed them (rules added) |
| Third 9, only the kinds missed before: order, counting, camera | 7 | counting 3 of 3, camera 3 of 3, order 1 of 3. In one the official order runs against the clip (it starts lying down and ends standing); in the other two options differ only in "bat" or "stick" and in the order of two poses held at once. Both are counted as misses |

25 of 33 in all, a small sample. It shows that finding the moment is now rarely the problem; reading fine movement correctly still sometimes is.

## Known limits

- Claude looks at still pictures. Every frame is compared by the tool, but only the chosen ones are looked at. Very busy clips can still hide a blip or a fast object.
- Tiny print in low-resolution video, telephone-quality voices, strong accents in noise.
- Sound names are estimates; clicks and edits are often labelled as sounds.
- Camera lines follow the background. When the camera travels round something close, they can name the wrong sideways direction.
- YouTube, Instagram and Vimeo often refuse cloud machines. The file itself always works.
- Never tested on Windows.
- Each picture sheet costs Claude roughly 3,900 tokens: 4 sheets for a 5-second clip, about 15 for three minutes.

## Decisions, with the measurements behind them

- **Speech engine: NVIDIA Parakeet v2, English only, instead of Whisper Turbo.** Word errors of the bare engines, Parakeet against Whisper:
  clean 2.0% / 2.5%, crowd behind 17.6% / 45.9%, accents 6.0% / 6.0%, telephone 22.5% / 21.7%, two people at once 60.9% / 34.9%. Parakeet took
  4 to 5 times less time. Its two weak spots were closed by hearing unclear stretches again and pulling voices apart (table above).
- **Voiceprints: WeSpeaker instead of 3D-Speaker.** Meeting recording: 93% against 90% of the time given to the right person.
- **Sounds: CED-base instead of CED-small.** 56 against 53 of 60 sounds named, with about the same number of wrong labels.
- **One automatic mode.** Effort goes to unclear speech, brief changes and busy stretches by itself.
