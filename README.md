# Januzz 💤

Januzz finds the best moments in YouTube streams and turns them into high-quality Shorts, Reels and TikToks.
Its home channel is **Kaustehh** (https://www.youtube.com/@Kaustehh): his streams fill the home page and his handle and
logo brand the clips. **Any other YouTube stream or video link works too** (`watch?v=`, `/live/`, `/shorts/`, `youtu.be/`):
paste it under "Add a video by link". Those clips credit that channel's own @handle (credit, end card, post text and
hashtags), and they appear under **Other channels** on the home page. Make sure you have the creator's permission
before posting clips of someone else's stream.

It works **without AI**. Moments are found from loudness, on-screen action, chat replay, comments, the "Most replayed"
graph and what Kaustehh says. You can optionally connect any AI with an API key for titles, hooks and smarter ranking.

---

## How to run it (Windows)

| Step | What to do |
|---|---|
| **1. Set up (once)** | Double-click **`setup.bat`**. It creates the Python environment in `%USERPROFILE%\Januzz\venv` and installs everything. *(Already done on this PC.)* |
| **2. Start** | Double-click **`start.bat`**. Your browser opens **http://127.0.0.1:8766**. Keep the black window open while you use Januzz; close it to stop. |
| **3. Pick a stream** | The home page lists Kaustehh's past streams and videos. Click **✨ Find clips** on one. |
| **4. Make a clip** | Click a moment to preview it → **✂ Make clip** → pick a layout and look → **Render clip**. |
| **5. Fine-tune** | On the finished clip, click **✨ Fine-tune** to adjust anything, then **Re-render**. |
| **6. Post** | **⬇ MP4**, **Thumbnail**, and **Post text**: a title, description and hashtags that link back to the channel. |

Januzz uses port 8766, so it can run at the same time as ClipRadar (8765).

Check the install at any time (about 5 minutes; no internet or API key needed):

```
%USERPROFILE%\Januzz\venv\Scripts\python.exe tests\selftest.py
```

## The editor: manual controls for final touches

| Tab | What you can change |
|---|---|
| **✂ Trim** | Start and end (±0.5 / 1 / 5 s buttons) · after the first render, **frame-exact trimming** using the HD player · fade in / fade out |
| **⬒ Layout** | Blur · Gradient · **Split** (webcam + gameplay) · Crop · Fit · zoom · follow left↔right · background blur · webcam panel size · **webcam on top or at the bottom** · **webcam clarity** (Off / Normal / Strong) |
| **💬 Captions** | Style (Pop / Karaoke / Clean / Boxed) · words per line · size · move up/down · **timing sync** · **edit the caption text word by word** |
| **Aa Text** | Hook text (size, position, duration) · credit (top / bottom / hidden) · **end card** "Full stream on YouTube → @Kaustehh" · post title |
| **🎨 Look** | 8 themes plus your own colours and font · brightness · contrast · saturation · sharpness · vignette · progress bar |
| **🔊 Audio** | Stream volume · loudness evened out to −14 LUFS · optional voice-over (volume, start time, ducking) |
| **⬇ Export** | Quality **Standard / High / Maximum** · **720p / 1080p / 1440p / 4K** · 30 or 60 fps · 9:16, 4:5, 1:1 or 16:9 |

### Picture quality

- The HD section is always downloaded at the **best resolution the stream has** (up to 4K). It is kept **near-lossless** until
  the final export, so quality is only lost once.
- **Streamer webcam clarity:** the webcam is a small part of the stream, so in Split layout it gets enlarged 2–3×. Januzz
  removes the compression blocks, enlarges it with a high-quality (lanczos) scaler, and sharpens it with contrast-adaptive
  sharpening. Gameplay gets the same scaler with lighter sharpening.
- Tip: **Maximum + 1440p** looks best on YouTube Shorts, because YouTube gives higher-resolution uploads a better quality stream.
  Draw the webcam box **tight** around the camera: a smaller box means less enlarging and a sharper face.

## Where AI is used

| Part | Is it AI? | Needs a key / internet? |
|---|---|---|
| Finding moments (loudness, action, chat, comments, replays, speech) | **No.** These are measurements and maths. | No |
| Titles and hooks without AI | No. A short phrase is taken from what Kaustehh says at the peak. | No |
| **AI review** (optional): scores, titles, hooks, hashtags, voice-over lines, spoiler flags | **Yes.** A large language model looks at 8 frames, the chat and the transcript. | Your API key: Claude, OpenAI, Gemini, Groq, OpenRouter, DeepSeek, Mistral, xAI, or a **local Ollama / LM Studio** model (free, no key) |
| Word-by-word captions | **Yes.** Whisper, a speech-recognition model, runs **on your PC**. | No (one-time model download) |
| Facecam auto-detect | **Yes.** A small face-detection model (YuNet) runs on your PC. | No |
| Voice-over | **Yes.** Neural text-to-speech: Edge (free, online), ElevenLabs (key), or Windows voices (offline). | Depends on the engine |
| "Unique / first seen" across streams | No. Text similarity maths. | No |
| **Whose voice is it** (streamer vs game characters) | **Yes.** A voice-fingerprint model (WeSpeaker ResNet34, ~27 MB) runs **on your PC**: the streamer is the one voice that keeps coming back; cutscene dialogue is ignored. | No (one-time download) |
| **Laughing / screaming / shouting / gasping** | **Yes.** A sound-recognition model (Google YAMNet, ~16 MB) runs **on your PC** and only counts reactions around the streamer's own voice. | No (one-time download) |
| **Streamer voice** (shouting, hype) | Partly: a small voice detector (Silero, ships with Whisper) finds when he talks; loudness, pitch and strain are measured against **his own normal voice**. | No |
| **Romance / spicy & emotional scenes on screen** | **Yes.** A small image model (CLIP, ~150 MB, downloaded once) runs **on your PC**. Turn it off in Settings → Captions. | No (one-time download) |

## How moments are ranked

The streamer comes first, because his reactions are what make a reel go viral:

- **😂 He laughs / 😱 He screams**: recognised sounds (laughing, screaming, shouting, yelling, gasping) — the strongest signals.
- Single big spikes win over "a bit above normal everywhere", and a sudden jump from calm to exploding counts extra.
- Clips start a few seconds before the reaction (not 20 s of build-up) and stay for the aftermath.
- If a stream has almost no laughing or screaming, the stream page says it's a **calm stream**.

- **Streamer shouting / Streamer hype**: his own voice (not the game) getting louder, higher and more intense than his normal voice.
- **Webcam reaction**: movement inside his webcam box (jumping, hands up, leaning in).
- **Crowd**: chat speed and reactions, YouTube "most replayed", comments with timestamps.
- **Game sound and game action** count only a little.
- **💕 Romance / spicy** and **🥺 Emotional** moments are found from the screen, from what he says, and from how chat reacts. They are ranked high, and spicy ones are tagged **⚠ may be age-restricted** so you can decide before posting. Words alone never decide it: captions also contain game characters' lines, so the screen or chat must agree.

You can change every weight in **Settings → Signal weights**, then press **↻ Re-rank** on a stream. Streams analyzed before this change need **Re-analyze** to get the new signals.

## 📖 Story cut — the whole story in one reel

One loud second followed by nothing loses viewers. The reels people watch to the end are tiny stories: *where are we → what's about to happen → the big moment → his reaction → a closing beat*. Reels of **45–60 s** get the most engagement on Instagram as long as every second earns its place, so that's the target.

- **Moments that belong together become one story.** Moments less than a minute apart (one strip-club visit, one boss fight; at most 5 minutes in total) share a story. The moment list shows it as one card, "📖 Story · 3 highlights in 3:36 of stream", with the other highlights inside it.
- **Make clip** on a story takes the whole stretch, plus ~35 s before it for the setup. Januzz cuts it into beats (each of his sentences, each game line, each burst of action) and keeps the ones that tell the story:
  - every big reaction, together with what caused it and what he says right after;
  - a setup line at the start;
  - his lines around the big moment;
  - the best of the rest, until the reel is **25–60 s**. You can also pick 30 / 45 / 60 / 90 s.
- **It never cuts mid-sentence.** A kept line that stops mid-thought gets the line after it. A cutscene line out of context isn't kept unless he reacts to it.
- **Big time jumps** get a "2 MINUTES LATER" card and a whoosh. After the cold-open hook, a rewind sound plus "20 SECONDS EARLIER" takes the viewer back to the start.
- **Manual control (⚡ Reel tab):** a colour-coded timeline of every beat (setup, big moment, reaction, what happened, cut). Click a block to cut or keep it, ▶ previews a part, ✕ removes it, "↺ Automatic picks" undoes your changes.
- Only the kept parts are downloaded in HD, so a 4-minute story downloads less than a minute of video. Captions are transcribed only for what's in the reel.
- The plan uses the analysis data (his voice fingerprint, reactions, chat, captions), so it is instant and free. Hindi lines in YouTube's captions are shown in English letters.

## 🔊 Trending sounds, music and ✨ highlights (automatic, no AI)

**🎵 Sounds page:** the catalog in `app/sounds.json` lists **33 trending meme sounds** and **27 background tracks** from Indian Reels, each tagged with when it fits. Januzz ships no copyrighted audio, so you add each file once:

1. **🔍 Find** it.
2. Download it.
3. Drop it on the page.

Files are matched by name ("fahh.mp3" → Fahh, "Shararat.mp3" → Shararat). Anything else becomes your own sound that you tag. Files are kept in `%USERPROFILE%\Januzz\sfx\library\`.

- **Meme sounds:** Fahh, Are Baap Re, Shabash Beta, Aayein, Le Beta, Baingan, Moye Moye, "Kuch toh gadbad hai Daya", "Bhai kya kar raha hai tu", Ammi Bachalo, Utha le re Baba, Baburao, "Ek dum se waqt badal diya", "Bas kar pagle", Vine Boom, Bruh, Emotional Damage, Oh No, Sad Violin, GTA Wasted, GTA Mission Passed, Among Us, Careless Whisper sax, Anime Wow, Ohmagaa, Rizz, Sheesh, Metal Pipe, To Be Continued, Curb Your Enthusiasm, Airhorn, Crickets, Dun dun dunnn.
- **Tracks:**
  - Phonk for gaming edits: Murder In My Mind, Metamorphosis, Close Eyes, Rave, Sahara, Passo Bem Solto, Luna Bala, Can You Feel My Heart, Sigma Boy.
  - Trending Indian: Shararat, Gehra Hua, Saiyaara, Jhol, Bairan, Barsaat, Vaaroon Forever, Chikni Chameli, Tera Mera Rishta, Tum Hi Ho.
  - Meme classics: Careless Whisper, Pink Panther, Kevin MacLeod's Monkeys Spinning Monkeys / Sneaky Snitch / Fluffing a Duck / Investigations (CC BY, credit added to the post text automatically), Moye Moye (Dzanum), GTA San Andreas theme.

**How the auto-editor decides (rules, no AI):**

- **It listens to what he says** (Hinglish and English) and **watches what he does** (scream, laugh, hype):
  - "mar gaya / wasted / khatam" → **fail** (Wasted, Fahh, Moye Moye, Emotional Damage…);
  - "let's go / ho gaya / jeet" → **win** (Mission Passed, Shabash Beta, Sheesh…);
  - "risky / fishy / gadbad / hide" → **sus** ("Kuch toh gadbad hai Daya", Among Us, Aayein…);
  - "kyaaa / no way / oh my god" → **shock** (Fahh, Are Baap Re, Ohmagaa…);
  - "guys… is it risky?" followed by silence → **awkward** (Aayein, Crickets…);
  - his laugh → **funny**;
  - the last beat → **ending** (Bruh, To Be Continued…).
- **The big moment gets its type from his words there.** A hit sound lands exactly on the moment; a voice meme goes in the next pause.
- **Voice memes never cover his words.** They go in a pause after the line and duck the stream audio so they're heard. About one meme per 15 s of reel, never two within 4 s, nothing crowding the big moment.
- **No file yet?** The closest built-in sound plays instead (dun-dun-dunnn, crickets, sad trombone, airhorn, ta-daa, metal clang, bonk, slide whistle…). Your file replaces it the moment you add it.
- **Music by the story's mood:** hype (phonk) · funny · sneaky · spicy · romantic · sad · chill · suspense.
  - It uses one of your tracks for that mood, else a **Januzz beat**: 7 original beats made by Januzz, free to use anywhere.
  - It starts after the hook, drops its beat on the big moment when the timing allows, ducks under his voice and memes, and rings out under the end card.
- **post.txt suggests a trending track** that matches the mood, for adding inside Instagram when you upload. That's what puts the reel on the song's page; music baked into the video doesn't count for the trend. If Instagram mutes a reel for copyrighted music, re-render it with Music: Off.

**Structural hits:**
- whoosh on time skips;
- rewind after the hook;
- riser into the big moment.

**Highlighting the big moment:**
- a white flash and camera shake on the hit (a softer flash on time skips);
- an emoji pop next to the facecam (😂 😱 🔥 😳 🥺 …);
- bigger captions;
- the facecam punch-in;
- **zoom cuts**: the gameplay steps a little closer on every other part.
- Calm moments (romance, emotional) get no flash or shake.

**Manual control (⚡ Reel tab):**
- After a render, every sound is listed with its time and the reason it was chosen. Move, swap (your trending sounds or built-ins), remove or ➕ add sounds.
- Pick the music: Auto, Off, one of your tracks or a Januzz beat.

**Captions:**
- Only **his** words: game characters are left out, since the game shows its own subtitles.
- Written by Whisper **medium**, which handles Hinglish much better than small at the same speed on a typical CPU.

## Automatic reel editing (⚡ Reel tab in the editor)

Every clip gets these by default; each one can be switched off or set by hand:

- **Cold-open hook**: his biggest reaction (~2 s) plays first, then the story starts from the beginning.
- **No dead air**: gaps where nobody talks *and* nothing loud happens are cut (jump cuts). Never near the reaction, never more than a third of the clip.
- **Punch-in**: the facecam zooms in (×1.25) on the reaction (the whole picture in layouts without a facecam).
- **Hopping credit**: @handle jumps between two spots every 7 s, so it's hard to crop out when reposted.
- **End card**: the last frame freezes and dims, the logo and @handle appear with a "boom" (generated by FFmpeg — no copyrighted sound).
- **Card layout**: facecam card with a gold border, title strip, gameplay below, blurred gameplay behind.
- **Highlight captions**: 1–3 words, the spoken word turns yellow, no bounce.

Trending Instagram/TikTok music is best added inside the app when you post (it's licensed there and counts toward the trend); Januzz exports without music.
Edit style based on the breakdown in `reference/facecam_card_reel.md`.

## Look and feel

- **Tile water**: hovering a stream / moment / clip card sends a water ring across it, so you always see which tile you're on. The background turns to water only while a page is loading.
- **Liquid glass**: panels, tab bars and pop-ups are glass that bends the background (Chrome / Edge). The tab bars have a glass "lens" that slides to the tab you pick. Cards turn into glass when you hover them. While you scroll, the glass switches to a lighter frosted look so scrolling stays smooth.
- **Like iOS glass**: clear in the middle, the background bends in a curved rim with a faint colour fringe, colours behind are slightly boosted, and one light follows your mouse so the bright edge of every glass piece moves together (on an iPhone it follows the tilt).
- **Water while loading**: when something is loading (placeholders on screen, a slow request, or a job's progress bar), the background photo turns into still water that gets disturbed — waves spread and fade, and moving the mouse leaves small ripples. When loading ends the water calms and stops completely (no GPU work while idle). It runs on the GPU (WebGL2) and is skipped if "reduce motion" is on.
- **Background**: a photo of the streaming setup (`web/assets/room-wide-bg.jpg`, `room-tall-bg.jpg` on phones).
- **Logo**: made from the streamer's photo (`web/assets/logo-face.png`). An opening animation plays when the app opens (click or press any key to skip), and the logo moves when you hover it.
- The personal photos and the face logo are listed in `.gitignore`, so they are **not** uploaded to the public GitHub repo. Without them, Januzz falls back to the kitsune logo and a plain night background.

Audio models: [YAMNet](https://www.kaggle.com/models/google/yamnet) by Google (Apache-2.0, ONNX conversion by zeropointnine); [WeSpeaker ResNet34-LM](https://huggingface.co/Wespeaker/wespeaker-voxceleb-resnet34-LM) by the WeNet community (CC-BY-4.0).

Liquid glass refraction technique adapted from [Liquid Glass by Archis Vaze](https://github.com/archisvaze/liquid-glass) (MIT License).

## Where things are saved

- **Code:** this folder.
- **Everything else:** `%USERPROFILE%\Januzz\`. It is deliberately outside OneDrive, because videos are big.
  - `settings.json` holds your settings and API keys (stored only on this PC).
  - `data\projects\<stream>\clips\<clip>\final.mp4` (plus `thumb.jpg` and `post.txt`) are your finished clips.
  - `sfx\` holds your own sound effects and music (see above); `data\sfx_builtin\` holds the built-in ones.

## Troubleshooting

| Problem | Fix |
|---|---|
| A stream says "LIVE now" | Wait until it has ended and YouTube has processed it. |
| "Couldn't load the channel" | Check the internet connection and press ↻ Refresh list. |
| "YouTube's video list couldn't be downloaded" | This PC's security software (Seqrite) may be blocking `manifest.googlevideo.com`. Ask IT to allow it, or use another network. |
| "Sign in to confirm you're not a bot" | Settings → *Cookies from browser*: pick the browser where you're signed in to YouTube. |
| The first caption render is slow | Whisper downloads its model once (*small* ≈ 460 MB). |
| Something failed | Open the stream → *Details* under the progress bar shows the full log. |
