# How viral streamer reels are edited — study notes

Five reference reels (CaseOh "Light Mode Incident", NickEh30 "felt true fear" / "Karma", NickEh30 "Is The Devil",
two Indian GTA 6 reels "Kya Dostoo Issue Driving" and "We Are Proud of Youuuuu"), 17–58 s each. Studied frame by
frame (2 fps), with cut detection, YAMNet sound classes per half second and Whisper transcripts.

## Structure — what the viewer sees, start to end

| Reel | Length | Shape |
|---|---|---|
| CaseOh light mode | 20 s | Title promises it ("The 'Light Mode' Incident 😭"). 16 s of calm build-up in one take — no cuts. Alarm beeps rise. Payoff in the last 3 s: screen flashes white, he screams. Ends on the scream → loops perfectly. |
| NickEh30 fear | 34 s | Title "Time when NickEh30 felt true fear 😨". Calm → "OH!" → the whole video turns black & white for the scary part, tense music under it, two reaction-meme cutaways (cat stare, dark face) of half a second each. |
| NickEh30 devil | 17 s | Short: setup line → explosion boom → punchline line → out. |
| GTA "issue driving" | 58 s | He talks confidently over a Bollywood track → crash: music cuts out, B&W freeze of his face + a meme picture (man covering mouth) → he laughs behind his hand for 5 s → "one last try" → a rap line plays as the outro. |
| GTA "proud of you" | 42 s | Talk + plane flying under bridges; gameplay takes over the full screen when the stunt happens; facecam zooms in when he hypes himself; B&W on "uh-oh"; music swells for the ending with a meme voice line ("Your mama will be so proud of you"). |

Patterns:
- **A promise up front** — either a title strip that promises the moment, or a cold open. Short single-moment reels
  (≤ 25 s) use the title and keep the payoff for the end (no spoiler).
- **Build-up is allowed to be slow** if the viewer knows something is coming (title / rising sounds).
- **The payoff is short and loud, the reaction is held** (2–5 s of his face reacting).
- **They end fast** — within 1–3 s of the payoff, often on a meme line or music swell. No long end screens.

## Sound
- **Music bed most of the time** (25–80 % of the runtime) — playful under confident talk, tense under fear.
- **Music cuts out on the punchline** (the crash, the fail) so the reaction lands in silence, then comes back.
- **Meme voice lines at the end** as the outro ("so proud of you", "kya kar raha hai yaar, let's go").
- **Few, synced hits**: boom on the explosion, alarm beeps before the payoff. Nothing random.

## Picture
- Split layout: facecam on top (~40–50 %), gameplay below; a title strip or white title bar with an emoji.
- **Gameplay full screen** while the stunt / action plays, then back to the split.
- **Black & white** for "uh-oh" / scared beats (a freeze of his face, or the whole tense part).
- **Reaction-meme cutaways**: a famous meme picture full screen for ~0.5 s.
- **Punch-in on his face** when he hypes himself / reacts; gameplay zooms on the crash.
- Captions: short Hinglish/English phrases at the seam between facecam and gameplay (lowercase with a colored
  outline, or sentence case), or none when the game already has subtitles.

## What Januzz does with this (render/compose.py, render/autosound.py, render/reel.py)
- music drops out for ~2 s on the big moment (`reel.music_drop`)
- action takeover: kept pure-action parts go full screen (`reel.takeover`)
- black & white on fail / awkward beats, the whole tense part in a suspense story (`reel.mood_grade`)
- reaction-meme cutaways from your pictures on the Sounds page (`reel.cutaways`)
- short slow-burn clips play straight through, no cold open
- end card shortened to 2 s; music rings out under it
