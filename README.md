# Januzz 💤

Januzz finds the best moments in **Kaustehh's** YouTube streams (https://www.youtube.com/@Kaustehh) and turns them into
high-quality Shorts, Reels and TikToks to grow the channel. It only works with that one channel: links from other
channels are refused.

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

## Where things are saved

- **Code:** this folder.
- **Everything else:** `%USERPROFILE%\Januzz\`. It is deliberately outside OneDrive, because videos are big.
  - `settings.json` holds your settings and API keys (stored only on this PC).
  - `data\projects\<stream>\clips\<clip>\final.mp4` (plus `thumb.jpg` and `post.txt`) are your finished clips.

## Troubleshooting

| Problem | Fix |
|---|---|
| A stream says "LIVE now" | Wait until it has ended and YouTube has processed it. |
| "Couldn't load the channel" | Check the internet connection and press ↻ Refresh list. |
| "YouTube's video list couldn't be downloaded" | This PC's security software (Seqrite) may be blocking `manifest.googlevideo.com`. Ask IT to allow it, or use another network. |
| "Sign in to confirm you're not a bot" | Settings → *Cookies from browser*: pick the browser where you're signed in to YouTube. |
| The first caption render is slow | Whisper downloads its model once (*small* ≈ 460 MB). |
| Something failed | Open the stream → *Details* under the progress bar shows the full log. |
