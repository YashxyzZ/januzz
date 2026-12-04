"""Builds an .ass subtitle file: word-by-word captions, hook title, streamer credit and end card."""
from __future__ import annotations

import re
from pathlib import Path

from .themes import luminance

_EMOJI = re.compile("[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U00002B00-\U00002BFF️‍⃣]")


def ass_color(hex_color: str, alpha: int = 0) -> str:
    h = (hex_color or "#FFFFFF").lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    r, g, b = h[0:2], h[2:4], h[4:6]
    return f"&H{alpha:02X}{b}{g}{r}".upper()


def clean_text(text: str) -> str:
    text = _EMOJI.sub("", text or "")
    text = text.replace("\\", "/").replace("{", "(").replace("}", ")").replace("\n", " ")
    return " ".join(text.split())


def _t(sec: float) -> str:
    sec = max(0.0, sec)
    cs = int(round(sec * 100))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def group_words(words: list[list], per_line: int, max_gap: float = 0.7) -> list[list[list]]:
    groups: list[list[list]] = []
    cur: list[list] = []
    for w in words:
        if cur and (len(cur) >= per_line or w[0] - cur[-1][1] > max_gap or re.search(r"[.!?]$", cur[-1][2])):
            groups.append(cur)
            cur = []
        cur.append(w)
    if cur:
        groups.append(cur)
    return groups


def layout_margins(fmt_wh: tuple[int, int], layout: str, position: str, seam_y: int | None, font_size: int,
                   video_bottom: int | None = None) -> tuple[int, int]:
    """(alignment, margin_v) for captions. Alignment 2 = anchored at the bottom, 8 = anchored at the top."""
    w, h = fmt_wh
    vertical = h > w
    if position == "top":
        return 8, int(h * (0.20 if vertical else 0.08))
    if position == "middle":
        return 8, int(h * 0.46 - font_size / 2)
    if position == "bottom":
        return 2, int(h * (0.24 if vertical else 0.08))
    if layout == "card":                     # reaction-reel card: captions over the gameplay, ~75 % down
        return 2, max(0, int(h * (1 - 0.752) - font_size * 0.5))
    # auto: just under the gameplay when the layout leaves room there (blur / gradient / fit)
    if video_bottom and (h - video_bottom) >= font_size * 2.4:
        return 8, int(video_bottom + font_size * 0.35)
    if layout == "split" and seam_y:
        return 2, max(0, int(h - seam_y - font_size * 0.55))
    if vertical:
        return 2, int(h * 0.29)
    return 2, int(h * (0.12 if w == h or h / w > 1.1 else 0.08))


def build_ass(path: Path, size: tuple[int, int], duration: float, words: list[list], cap: dict, theme: dict,
              hook: dict | None, credit: str, layout: str, seam_y: int | None = None,
              video_bottom: int | None = None, credit_position: str = "top", outro: dict | None = None,
              title: str = "", hop: bool = False, end_card: dict | None = None, labels: list | None = None,
              emphasis: list | None = None) -> bool:
    """end_card: {"start": s, "end": s, "handle": "@x", "text": "...", "logo": bool} — text for the freeze-frame
    end card (the dim + logo are video filters). hop: the credit jumps between two spots every 7 s.
    labels: [{"t", "text"}] — "2 MINUTES LATER" style cards on time skips.
    emphasis: [[a, b]] — seconds of the big moment: captions there are bigger (the key moment stands out)."""
    """Writes the file and returns True if it has anything to draw."""
    W, H = size
    vertical = H > W
    scale = {"s": 0.82, "m": 1.0, "l": 1.22}.get(cap.get("size", "m"), 1.0) * float(cap.get("scale") or 1.0)
    font = theme.get("font", "Impact")
    fs = max(12, int((H * 0.043 if vertical else H * 0.062) * scale))
    align, margin_v = layout_margins(size, layout, cap.get("position", "auto"), seam_y, fs, video_bottom)
    shift = int(float(cap.get("y") or 0) / 100.0 * H)        # + moves the captions up
    margin_v = max(0, margin_v + shift if align == 2 else margin_v - shift)
    primary, text_c, outline = theme["primary"], theme["text"], theme["outline"]
    box_text = "#000000" if luminance(primary) > 0.55 else "#FFFFFF"
    style = cap.get("style", "pop")
    border, outline_w, shadow, back = 1, max(3, fs // 13), 2, ass_color("#000000", 0x60)
    cap_outline = ass_color(outline)
    if style == "boxed":
        border, outline_w, shadow, cap_outline = 3, max(8, fs // 6), 0, ass_color("#000000", 0x50)
    if style == "clean":
        outline_w, shadow = max(2, fs // 22), 3
    hook = hook or {}
    hook_fs = int((H * 0.040 if vertical else H * 0.055) * float(hook.get("size") or 1.0))
    hook_pos = hook.get("position", "top")
    hook_align, hook_mv = {"top": (8, int(H * (0.11 if vertical else 0.06))),
                           "middle": (8, int(H * 0.42)),
                           "bottom": (2, int(H * (0.22 if vertical else 0.10)))}.get(hook_pos, (8, int(H * 0.11)))
    credit_fs = int(H * 0.019 if vertical else H * 0.03)
    credit_align, credit_mv = (2, int(H * 0.2)) if credit_position == "bottom" else (8, int(H * (0.065 if vertical else 0.025)))
    outro_fs = int(H * 0.036 if vertical else H * 0.05)
    secondary = ass_color(text_c)
    karaoke_primary = ass_color(primary)

    lines = [
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {W}", f"PlayResY: {H}", "WrapStyle: 0",
        "ScaledBorderAndShadow: yes", "YCbCr Matrix: TV.709", "", "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
        "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
        "MarginR, MarginV, Encoding",
        f"Style: Cap,{font},{fs},{karaoke_primary if style == 'karaoke' else ass_color(text_c)},{secondary},{cap_outline},"
        f"{back},-1,0,0,0,100,100,1,0,{border},{outline_w},{shadow},{align},{int(W * 0.07)},{int(W * 0.07)},{margin_v},1",
        f"Style: Hook,{font},{hook_fs},{ass_color(box_text)},{ass_color(box_text)},{ass_color(primary)},"
        f"{ass_color('#000000', 0x80)},-1,0,0,0,100,100,1,0,3,{max(10, hook_fs // 4)},0,{hook_align},{int(W * 0.08)},"
        f"{int(W * 0.08)},{hook_mv},1",
        f"Style: Credit,Arial Black,{credit_fs},{ass_color('#FFFFFF', 0x10)},{ass_color('#FFFFFF')},{ass_color('#000000', 0x30)},"
        f"{ass_color('#000000', 0x80)},-1,0,0,0,100,100,0,0,1,{max(2, credit_fs // 10)},0,{credit_align},40,40,{credit_mv},1",
        f"Style: Outro,{font},{outro_fs},{ass_color(box_text)},{ass_color(box_text)},{ass_color(primary)},"
        f"{ass_color('#000000', 0x80)},-1,0,0,0,100,100,1,0,3,{max(12, outro_fs // 3)},0,8,{int(W * 0.08)},{int(W * 0.08)},"
        f"{int(H * 0.44)},1",
        f"Style: Title,Segoe UI Semibold,{int(H * 0.034)},{ass_color('#FFFFFF')},{ass_color('#FFFFFF')},"
        f"{ass_color('#000000', 0x40)},{ass_color('#000000', 0x60)},0,0,0,0,100,100,0,0,1,1.5,3,5,20,20,0,1",
        f"Style: End,Arial Black,{int(H * 0.03)},{ass_color('#FFFFFF')},{ass_color('#FFFFFF')},{ass_color('#000000', 0x40)},"
        f"{ass_color('#000000', 0x80)},0,0,0,0,100,100,1,0,1,2,0,5,40,40,0,1",
        f"Style: Label,{font},{int(H * 0.026)},{ass_color(box_text)},{ass_color(box_text)},{ass_color(primary)},"
        f"{ass_color('#000000', 0x80)},-1,0,0,0,100,100,2,0,3,{max(8, int(H * 0.009))},0,5,40,40,0,1",
        "", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    events = 0
    if layout == "card" and clean_text(title):
        t = clean_text(title)
        tfs = int(min(H * 0.036, W * 0.9 / max(1, 0.5 * len(t))))
        lines.append(f"Dialogue: 1,{_t(0)},{_t(duration)},Title,,0,0,0,,{{\\an5\\pos({W // 2},{int(H * 0.337)})\\fs{tfs}}}{t}")
        events += 1
    if clean_text(hook.get("text", "")):
        hd = min(duration, max(1.0, float(hook.get("duration") or 3.0)))
        lines.append(f"Dialogue: 2,{_t(0)},{_t(hd)},Hook,,0,0,0,,{{\\fad(150,220)}}{clean_text(hook['text'])}")
        events += 1
    if credit and clean_text(credit) and credit_position != "off":
        if hop:   # jumps between two spots every 7 s — much harder to crop out when someone reposts it
            spots = ([(0.86, 0.285), (0.14, 0.375)] if layout == "card" else
                     [(0.80, 0.07), (0.20, 0.80)] if vertical else [(0.85, 0.08), (0.15, 0.90)])
            t0, i = 0.0, 0
            while t0 < duration:
                x, y = spots[i % 2]
                lines.append(f"Dialogue: 1,{_t(t0)},{_t(min(duration, t0 + 7.0))},Credit,,0,0,0,,"
                             f"{{\\an5\\pos({int(W * x)},{int(H * y)})\\fad(120,120)}}{clean_text(credit)}")
                t0 += 7.0
                i += 1
        else:
            lines.append(f"Dialogue: 1,{_t(0)},{_t(duration)},Credit,,0,0,0,,{clean_text(credit)}")
        events += 1
    if end_card:
        y = int(H * (0.557 + 0.075)) if end_card.get("logo") else int(H * 0.557)
        a, b = _t(end_card["start"] + 0.35), _t(end_card["end"])
        if clean_text(end_card.get("handle", "")):
            lines.append(f"Dialogue: 4,{a},{b},End,,0,0,0,,{{\\an5\\pos({W // 2},{y})\\fad(300,0)}}{clean_text(end_card['handle'])}")
        if clean_text(end_card.get("text", "")):
            lines.append(f"Dialogue: 4,{a},{b},End,,0,0,0,,{{\\an5\\pos({W // 2},{y + int(H * 0.048)})\\fad(300,0)"
                         f"\\fs{int(H * 0.022)}}}{clean_text(end_card['text'])}")
        events += 1
    elif outro and outro.get("enabled") and clean_text(outro.get("text", "")):
        od = min(duration, max(1.0, float(outro.get("duration") or 2.5)))
        lines.append(f"Dialogue: 3,{_t(duration - od)},{_t(duration)},Outro,,0,0,0,,"
                     f"{{\\fad(250,0)\\fscx85\\fscy85\\t(0,250,\\fscx100\\fscy100)}}{clean_text(outro['text'])}")
        events += 1
    label_y = int(H * (0.40 if layout == "card" else 0.30 if vertical else 0.18))
    for lb in labels or []:
        txt = clean_text(lb.get("text", ""))
        t0 = float(lb.get("t") or 0)
        if txt and t0 < duration:
            lines.append(f"Dialogue: 5,{_t(t0)},{_t(min(duration, t0 + 1.5))},Label,,0,0,0,,"
                         f"{{\\an5\\pos({W // 2},{label_y})\\fad(120,200)\\fscx70\\fscy70\\t(0,140,\\fscx100\\fscy100)}}{txt}")
            events += 1
    emph = [(float(a), float(b)) for a, b in (emphasis or [])]
    if cap.get("enabled", True) and words:
        upper = bool(cap.get("uppercase", True))
        hi = ass_color(primary)
        prepared = []
        for s, e, w in words:
            t = clean_text(w)
            if t and e > 0 and s < duration:
                prepared.append([max(0.0, s), min(duration, max(e, s + 0.08)), t.upper() if upper else t])
        groups = group_words(prepared, int(cap.get("words_per_line", 3) or 3))
        for gi, g in enumerate(groups):
            g_end = g[-1][1] + 0.35
            if gi + 1 < len(groups):
                g_end = min(g_end, groups[gi + 1][0][0])
            g_end = min(duration, max(g_end, g[-1][0] + 0.15))
            big = "{\\fscx125\\fscy125}" if any(a - 0.2 <= g[0][0] <= b or a <= g[-1][1] <= b + 0.2 for a, b in emph) else ""
            if style == "highlight":      # the spoken word turns yellow, nothing moves — easiest to read
                yel = ass_color("#FFE100")
                for i, (s, e, _) in enumerate(g):
                    end = g[i + 1][0] if i + 1 < len(g) else g_end
                    if end <= s:
                        continue
                    parts = [f"{{\\c{yel}}}{word}{{\\c{ass_color('#FFFFFF')}}}" if k == i else word
                             for k, (_, _, word) in enumerate(g)]
                    lines.append(f"Dialogue: 0,{_t(s)},{_t(end)},Cap,,0,0,0,,{big}{' '.join(parts)}")
                    events += 1
            elif style == "pop":
                for i, (s, e, _) in enumerate(g):
                    end = g[i + 1][0] if i + 1 < len(g) else g_end
                    if end <= s:
                        continue
                    parts = [f"{{\\c{hi}\\fscx114\\fscy114}}{word}{{\\r}}" if k == i else word
                             for k, (_, _, word) in enumerate(g)]
                    lines.append(f"Dialogue: 0,{_t(s)},{_t(end)},Cap,,0,0,0,,{big}{' '.join(parts)}")
                    events += 1
            elif style == "karaoke":
                parts = []
                for i, (s, e, word) in enumerate(g):
                    nxt = g[i + 1][0] if i + 1 < len(g) else g_end
                    parts.append(f"{{\\k{max(1, int(round((nxt - s) * 100)))}}}{word}")
                lines.append(f"Dialogue: 0,{_t(g[0][0])},{_t(g_end)},Cap,,0,0,0,,{big}{' '.join(parts)}")
                events += 1
            else:
                text = " ".join(w for _, _, w in g)
                lines.append(f"Dialogue: 0,{_t(g[0][0])},{_t(g_end)},Cap,,0,0,0,,{big}{{\\fad(60,60)}}{text}")
                events += 1
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8-sig")
    return events > 0
