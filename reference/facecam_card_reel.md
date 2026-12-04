# Facecam-card reel: edit breakdown

This is the reference edit for Januzz's "facecam card" style. The source is a 33-second GTA VI reaction reel (`GTA VI Accidents are crazy`): 576×1024, 30 fps, Hinglish captions.
Runnable recipe: [facecam_card_reel.py](facecam_card_reel.py).

## Why it works (in one line each)

1. **Cold-open hook.** The first 1.9 s is the loudest moment of the clip (the scream at 17 s), played early. Then the story starts from the beginning, so viewers stay to see how it happened.
2. **No dead air.** Pauses are cut to under ~0.5 s, so something is said or happens every second.
3. **Face and game both visible.** The reaction is the product, and it is never covered up.
4. **Captions you can read at a glance.** 1–3 words at a time, with the spoken word in yellow.
5. **A zoom on the climax.** The facecam punches in (about ×1.25) at 24.4 s and stays in until the end.
6. **A branded exit.** The last frame freezes and dims, the logo and handle appear with a sound hit, then silence.

## Timeline (reel time)

| Time | What's on screen | Edit |
|---|---|---|
| 0.00–1.93 | Burning NPC getting into the car, "ABY OO GENDU!", "GADDI MAI KHA" | **Hook**: the footage from ~16.6–18.6 s, played first |
| 1.93 | Driving behind the blue car; the facecam shot changes too | **Hard cut** to the start of the story |
| 4.5–6.9 | "ACCIDENT!", "AMBULANCE BULAO!" | |
| 6.7–8.3 | In-game camera swings round to the crash, "KYAA HUA?" | (game camera, not an editor zoom) |
| 8.4 | The car is on fire, "KHOLO KHOLO BHAI!" | **Jump cut** (time skipped) |
| 13.0 | Wider angle, no caption for ~1 s | Jump cut |
| 14.0–15.6 | Police-car GIF, "daniel_park20 redeemed pols aagyi" | A **stream alert** that was already in the VOD, left in as free context |
| 15.5–18.5 | Same scene as the hook, now in context; loudest point at 17.0 s | Jump cut |
| 18.5 / 20.0 / 22.4 | "BAITH RHA HAI?!", "ARE BHARR AA ISSE!", then the explosion: "ARE YE JAL GYA!" | Jump cuts every 1.5–2.5 s |
| 24.4 | Sidewalk argument, "CHUP!", "NIKAL IDHAR SE!", "BAIGAN!" | **Hard cut + facecam punch-in ×1.25** until the end |
| 29.17 | Last frame frozen, dimmed to ~25 %, logo in the middle | **End card**: SFX hit at 29.5 s, handle fades in at 29.6 s |
| 30.75–33.2 | Silent end card | Audio ends; the frame stays up |

## Layout (fractions of a 9:16 frame)

| Element | Position | Look |
|---|---|---|
| Background | full frame | The gameplay, blurred heavily and darkened; it shows above and beside the facecam |
| Facecam card | x 0.037, y 0.052, w 0.926, h 0.250 (aspect ≈ 2.1:1) | Cropped to fill, with a 3 px (6 px at 1080p) **gold border #F5C826** and square corners |
| Title strip | centred at y 0.337 | Persistent title in a white semibold sans (Open Sans / Segoe UI Semibold) with a soft shadow, ~90 % of the width |
| Gameplay | y 0.352 → bottom, full width | A tight centre crop of the 16:9 game (about 48 % of its width) |
| Captions | centred at y 0.752 | Bold uppercase (Montserrat ExtraBold-like), white with a black outline; **active word #FFE100**; no bounce or scale |
| Game subtitles | y ≈ 0.94 | The game's own subtitles, left as they are |
| Watermark | facecam bottom-right (0.894, 0.262) ↔ gameplay left (0.104, 0.574) | A small logo with the handle under it; **jumps between spots** (at 0→8.5 s, 8.5→24.4 s, then back). The logo colour cycles white ↔ gradient |
| End card | logo at (0.5, 0.557), handle under it | Black overlay at 75 % over the frozen frame; the title and facecam still show through, dimmed |

## Mapping to Januzz

| Reel technique | Januzz today | In the recipe |
|---|---|---|
| Facecam on top, game below | `layout: "split"` (full-width stacked panels) | **Card** with a border over a blurred background, plus a title strip |
| Word-highlight captions | `captions.style: "pop"` (adds a 114 % scale) | The same highlight with **no scale**, centred at 75 % |
| Hinglish words | `render/whisper.py` (`hinglish` mode) | `--whisper` uses the same hint trick |
| Hook | `hook.text` (a text banner) | **Video hook**: the loudest 2 s played first (`--hook auto`) |
| Jump cuts | – | `silencedetect` → cut pauses > 0.6 s (`--no-tighten` turns it off) |
| Facecam punch-in | – | A zoomed facecam copy shown at the peak (`--punch auto` or ranges) |
| Credit | Static `credit` text | A hopping watermark (logo + handle) |
| Outro | Text card over the moving video | Freeze frame + dim + logo + handle + SFX |
| Progress bar | On by default | Not used in this style |

To bring this into the app as a layout (`layout: "card"`), the pieces in the script map almost one to one:
- `compose()` → a new branch in `video_graph()`
- `write_main_ass()` → caption / title / handle events in `captions.build_ass()`
- the timeline pass (hook + tightened segments) → a step before compose in `render_clip()`, with word times remapped through `map_words()`

## Running it

```powershell
# from the januzz folder
python reference/facecam_card_reel.py --src C:\clips\source.mp4 --out C:\clips\reel.mp4 `
  --facecam 0.70,0.02,0.29,0.30 --title "GTA VI Accidents are crazy" `
  --whisper --logo C:\brand\logo.png --sfx C:\brand\whoosh.wav --end-text "Full stream on YouTube"
```

- `--facecam` / `--game`: x,y,w,h fractions of the source frame, the same format as `clip.edit.facecam` (auto-detect it with `app/render/facecam.py`).
- `--hook` / `--punch`: `auto` uses the loudest moment, `off` turns it off, or give source ranges like `16.6-18.6`.
- `--words`: `[[start, end, word], …]` in source seconds, or a Januzz `words.json`.
- `--focus-x`: slides the gameplay crop left or right (0–1).
- Style values (colours, positions, sizes, timings) are constants at the top of the script, taken from the measurements above.

Output: 1080×1920, 30 fps, H.264 CRF 18, AAC 256k, loudness −14 LUFS. The middle files (`timeline.mp4`, `main.ass`, `end.ass`, `words.json`) go in `<out>_work/`.
