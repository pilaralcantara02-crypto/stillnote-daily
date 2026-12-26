#!/usr/bin/env python3
"""
Render daily batches for @stillnote.daily:
- Enforces Instagram Reels (9:16, 1080x1920) & Carousel (4:5, 1080x1350) safe zones.
- Renders warm-white modern typography (Inter Display) with subtle warm drop shadow.
- Converts the 4 daily 9:16 pieces into smooth H.264/AAC .mp4 Reels with a gentle
  Ken Burns motion on the background and a crisp fade-in typography overlay.
- Generates static preview frames + a contact sheet for draft review before publishing.
"""

import argparse
import json
import math
import subprocess
import sys
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter, ImageFont

FONT_DIR = Path("/usr/share/fonts/opentype/inter")
FONT_BODY = FONT_DIR / "InterDisplay-SemiBold.otf"
FONT_BODY_REG = FONT_DIR / "InterDisplay-SemiBold.otf"
FONT_LABEL = FONT_DIR / "Inter-Medium.otf"

TEXT_COLOR = (255, 254, 251, 255)      # #FFFEFB crisp pure warm white
LABEL_COLOR = (255, 254, 251, 240)     # high-contrast warm white for eyebrow/footer
SHADOW_COLOR = (26, 19, 13, 190)       # crisp warm espresso shadow for grid legibility
SCRIM_RGB = (38, 29, 20)               # warm taupe scrim for bright backgrounds


def fit_crop(img: Image.Image, target_w: int, target_h: int, bias=(0.5, 0.5)) -> Image.Image:
    """Aspect-fill resize + biased crop to exact dimensions."""
    src_w, src_h = img.size
    target_ratio = target_w / target_h
    src_ratio = src_w / src_h

    if src_ratio > target_ratio:
        new_h = target_h
        new_w = int(round(src_w * (target_h / src_h)))
    else:
        new_w = target_w
        new_h = int(round(src_h * (target_w / src_w)))

    resized = img.resize((new_w, new_h), Image.Resampling.LANCZOS)
    max_x = max(0, new_w - target_w)
    max_y = max(0, new_h - target_h)
    left = int(round(max_x * bias[0]))
    top = int(round(max_y * bias[1]))
    return resized.crop((left, top, left + target_w, top + target_h))


def apply_soft_scrim(base: Image.Image, center_y_ratio: float, strength: float) -> Image.Image:
    """Apply a gentle elliptical warm scrim behind the text area for effortless legibility."""
    if strength <= 0:
        return base.convert("RGBA")
    w, h = base.size
    mw, mh = 180, int(round(180 * h / w))
    mask = Image.new("L", (mw, mh), 0)
    cx = mw * 0.50
    cy = mh * center_y_ratio
    rx = mw * 0.68
    ry = mh * 0.36
    max_alpha = int(round(255 * strength))
    px = mask.load()
    for y in range(mh):
        dy = (y - cy) / ry
        dy2 = dy * dy
        for x in range(mw):
            dx = (x - cx) / rx
            d = math.sqrt(dx * dx + dy2)
            if d < 1.0:
                val = 0.5 * (1.0 + math.cos(math.pi * d))
                px[x, y] = int(round(max_alpha * val))
    mask = mask.resize((w, h), Image.Resampling.BICUBIC)
    scrim = Image.new("RGBA", (w, h), (*SCRIM_RGB, 255))
    scrim.putalpha(mask)
    out = base.convert("RGBA")
    out.alpha_composite(scrim)
    return out


def measure_tracked_width(draw: ImageDraw.ImageDraw, text: str, font, tracking: float = 0.0) -> float:
    if not text:
        return 0.0
    widths = [draw.textlength(ch, font=font) for ch in text]
    return sum(widths) + tracking * max(0, len(text) - 1)


def draw_tracked_text(draw: ImageDraw.ImageDraw, pos, text: str, font, fill, tracking: float = 0.0, anchor_center=True):
    """Draw single-line text with optional letter tracking."""
    if not text:
        return
    widths = [draw.textlength(ch, font=font) for ch in text]
    total_w = sum(widths) + tracking * max(0, len(text) - 1)
    x = pos[0] - (total_w / 2.0 if anchor_center else 0.0)
    y = pos[1]
    for idx, ch in enumerate(text):
        draw.text((x, y), ch, font=font, fill=fill)
        x += widths[idx] + tracking


def auto_fit_body_size(
    draw: ImageDraw.ImageDraw,
    lines: list[str],
    target_size: int,
    max_width: float,
    min_size: int = 60,
    tracking: float = 0.4,
) -> int:
    """Pick the largest readable body font size <= target_size that keeps all lines within max_width."""
    non_empty = [ln for ln in lines if ln.strip()]
    if not non_empty:
        return target_size
    size = target_size
    while size > min_size:
        font = ImageFont.truetype(str(FONT_BODY_REG), size)
        widest = max(measure_tracked_width(draw, ln, font, tracking=tracking) for ln in non_empty)
        if widest <= max_width:
            return size
        size -= 2
    return min_size


def build_text_overlay(
    width: int,
    height: int,
    eyebrow: str,
    lines: list[str],
    footer: str,
    anchor_y_ratio: float,
    safe_left: int,
    safe_right: int,
    footer_y: int | None = None,
    body_size: int = 88,
    eyebrow_size: int = 30,
    footer_size: int = 28,
    shadow_alpha: int = 190,
) -> Image.Image:
    """Create a transparent RGBA typography overlay sized for crisp readability on Instagram's 3:4 profile grid."""
    shadow_layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    text_layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    s_draw = ImageDraw.Draw(shadow_layer)
    t_draw = ImageDraw.Draw(text_layer)
    shadow_col = (SHADOW_COLOR[0], SHADOW_COLOR[1], SHADOW_COLOR[2], shadow_alpha)

    # Dead-center horizontally so the 3:4 profile grid tile is optically balanced,
    # while bounding width by the stricter side margin so Reel UI icons stay clear.
    max_side_margin = max(safe_left, safe_right)
    max_text_w = width - 2 * max_side_margin
    safe_center_x = width / 2.0

    fitted_body_size = auto_fit_body_size(t_draw, lines, target_size=body_size, max_width=max_text_w, min_size=58, tracking=0.4)
    body_font = ImageFont.truetype(str(FONT_BODY_REG), fitted_body_size)
    eyebrow_font = ImageFont.truetype(str(FONT_LABEL), eyebrow_size)
    footer_font = ImageFont.truetype(str(FONT_LABEL), footer_size)

    line_step = int(round(fitted_body_size * 1.28))
    blank_step = int(round(fitted_body_size * 0.62))

    # Measure total block height
    block_heights = [blank_step if line.strip() == "" else line_step for line in lines]
    total_body_h = sum(block_heights)
    eyebrow_gap = 64 if eyebrow else 0
    inline_footer_h = (60 + footer_size) if (footer and footer_y is None) else 0
    total_h = total_body_h + (eyebrow_size + eyebrow_gap if eyebrow else 0) + inline_footer_h

    start_y = int(round(height * anchor_y_ratio - total_h / 2.0))

    cur_y = start_y
    if eyebrow:
        draw_tracked_text(s_draw, (safe_center_x, cur_y + 4), eyebrow.upper(), eyebrow_font, shadow_col, tracking=5.2)
        draw_tracked_text(t_draw, (safe_center_x, cur_y), eyebrow.upper(), eyebrow_font, LABEL_COLOR, tracking=5.2)
        line_y = cur_y + eyebrow_size + 24
        half_len = 34
        s_draw.line([(safe_center_x - half_len, line_y + 3), (safe_center_x + half_len, line_y + 3)], fill=(26, 19, 13, min(120, shadow_alpha)), width=3)
        t_draw.line([(safe_center_x - half_len, line_y), (safe_center_x + half_len, line_y)], fill=(255, 254, 251, 185), width=3)
        cur_y += eyebrow_size + eyebrow_gap

    for line in lines:
        if line.strip() == "":
            cur_y += blank_step
            continue
        draw_tracked_text(s_draw, (safe_center_x, cur_y + 5), line, body_font, shadow_col, tracking=0.4)
        draw_tracked_text(t_draw, (safe_center_x, cur_y), line, body_font, TEXT_COLOR, tracking=0.4)
        cur_y += line_step

    if footer:
        fy = (cur_y + 48) if footer_y is None else footer_y
        draw_tracked_text(s_draw, (safe_center_x, fy + 4), footer, footer_font, shadow_col, tracking=2.6)
        draw_tracked_text(t_draw, (safe_center_x, fy), footer, footer_font, LABEL_COLOR, tracking=2.6)

    blurred_shadow = shadow_layer.filter(ImageFilter.GaussianBlur(radius=11))
    combined = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    combined.alpha_composite(blurred_shadow)
    combined.alpha_composite(text_layer)
    return combined


def split_lines_two_beats(lines: list[str]) -> tuple[list[int], list[int]]:
    """Split line indices into Beat 1 (hook, t=0s) and Beat 2 (payoff, t=1.4s) without shifting layout."""
    non_empty_idx = [i for i, ln in enumerate(lines) if ln.strip()]
    if len(non_empty_idx) <= 1:
        return non_empty_idx, []
    blank_indices = [i for i, ln in enumerate(lines) if not ln.strip()]
    if blank_indices:
        split_at = blank_indices[0]
        p1 = [i for i in non_empty_idx if i < split_at]
        p2 = [i for i in non_empty_idx if i > split_at]
        if p1 and p2:
            return p1, p2
    # No blank line: create a natural curiosity gap (first ~half -> remaining payoff)
    cut = max(1, (len(non_empty_idx) + 1) // 2)
    if len(non_empty_idx) == 3:
        cut = 2
    return non_empty_idx[:cut], non_empty_idx[cut:]


def build_staged_text_overlays(
    width: int,
    height: int,
    eyebrow: str,
    lines: list[str],
    footer: str,
    anchor_y_ratio: float,
    safe_left: int,
    safe_right: int,
    cta_prompt: str = "",
    body_size: int = 88,
    eyebrow_size: int = 30,
    footer_size: int = 28,
    shadow_alpha: int = 190,
) -> tuple[Image.Image, Image.Image, Image.Image | None, Image.Image]:
    """
    Build pixel-aligned staged layers for Reels retention loops:
    - part1: Eyebrow + Beat 1 hook (visible at t=0.0s)
    - part2: Beat 2 emotional payoff + @stillnote.daily (fades in at t=1.4s -> 100% solid before t=2.0s thumbnail)
    - cta: Subtle editorial whisper pill at y=1415 (fades in at t=3.0s, invisible on 3:4 profile grid thumbnail)
    - full_cover: part1 + part2 composited (exact 2.0s grid preview)
    """
    p1_shadow = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    p1_text = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    p2_shadow = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    p2_text = Image.new("RGBA", (width, height), (0, 0, 0, 0))

    s1, t1 = ImageDraw.Draw(p1_shadow), ImageDraw.Draw(p1_text)
    s2, t2 = ImageDraw.Draw(p2_shadow), ImageDraw.Draw(p2_text)
    shadow_col = (SHADOW_COLOR[0], SHADOW_COLOR[1], SHADOW_COLOR[2], shadow_alpha)

    max_side_margin = max(safe_left, safe_right)
    max_text_w = width - 2 * max_side_margin
    safe_center_x = width / 2.0

    fitted_body_size = auto_fit_body_size(t1, lines, target_size=body_size, max_width=max_text_w, min_size=58, tracking=0.4)
    body_font = ImageFont.truetype(str(FONT_BODY_REG), fitted_body_size)
    eyebrow_font = ImageFont.truetype(str(FONT_LABEL), eyebrow_size)
    footer_font = ImageFont.truetype(str(FONT_LABEL), footer_size)

    line_step = int(round(fitted_body_size * 1.28))
    blank_step = int(round(fitted_body_size * 0.62))
    block_heights = [blank_step if line.strip() == "" else line_step for line in lines]
    total_body_h = sum(block_heights)
    eyebrow_gap = 64 if eyebrow else 0
    inline_footer_h = (60 + footer_size) if footer else 0
    total_h = total_body_h + (eyebrow_size + eyebrow_gap if eyebrow else 0) + inline_footer_h

    start_y = int(round(height * anchor_y_ratio - total_h / 2.0))
    cur_y = start_y

    if eyebrow:
        draw_tracked_text(s1, (safe_center_x, cur_y + 4), eyebrow.upper(), eyebrow_font, shadow_col, tracking=5.2)
        draw_tracked_text(t1, (safe_center_x, cur_y), eyebrow.upper(), eyebrow_font, LABEL_COLOR, tracking=5.2)
        line_y = cur_y + eyebrow_size + 24
        half_len = 34
        s1.line([(safe_center_x - half_len, line_y + 3), (safe_center_x + half_len, line_y + 3)], fill=(26, 19, 13, min(120, shadow_alpha)), width=3)
        t1.line([(safe_center_x - half_len, line_y), (safe_center_x + half_len, line_y)], fill=(255, 254, 251, 185), width=3)
        cur_y += eyebrow_size + eyebrow_gap

    p1_idx, p2_idx = split_lines_two_beats(lines)
    p1_set = set(p1_idx)

    for idx, line in enumerate(lines):
        if line.strip() == "":
            cur_y += blank_step
            continue
        if idx in p1_set:
            draw_tracked_text(s1, (safe_center_x, cur_y + 5), line, body_font, shadow_col, tracking=0.4)
            draw_tracked_text(t1, (safe_center_x, cur_y), line, body_font, TEXT_COLOR, tracking=0.4)
        else:
            draw_tracked_text(s2, (safe_center_x, cur_y + 5), line, body_font, shadow_col, tracking=0.4)
            draw_tracked_text(t2, (safe_center_x, cur_y), line, body_font, TEXT_COLOR, tracking=0.4)
        cur_y += line_step

    if footer:
        fy = cur_y + 48
        # Put footer on part2 if part2 exists, otherwise part1
        sf, tf = (s2, t2) if p2_idx else (s1, t1)
        draw_tracked_text(sf, (safe_center_x, fy + 4), footer, footer_font, shadow_col, tracking=2.6)
        draw_tracked_text(tf, (safe_center_x, fy), footer, footer_font, LABEL_COLOR, tracking=2.6)

    part1 = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    part1.alpha_composite(p1_shadow.filter(ImageFilter.GaussianBlur(radius=11)))
    part1.alpha_composite(p1_text)

    part2 = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    part2.alpha_composite(p2_shadow.filter(ImageFilter.GaussianBlur(radius=11)))
    part2.alpha_composite(p2_text)

    full_cover = part1.copy()
    full_cover.alpha_composite(part2)

    cta_layer = None
    if cta_prompt:
        cta_layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        c_draw = ImageDraw.Draw(cta_layer)
        cta_font = ImageFont.truetype(str(FONT_LABEL), 28)
        tw = measure_tracked_width(c_draw, cta_prompt, cta_font, tracking=1.4)
        pad_x, pad_y = 34, 18
        pill_w = tw + pad_x * 2
        pill_h = 28 + pad_y * 2
        # Safely above Instagram's bottom Reels UI bar (y~1580..1920) & well below main text
        pill_cy = max(cur_y + 185, 1410)
        pill_cy = min(pill_cy, 1475)
        x0 = int(round(safe_center_x - pill_w / 2.0))
        y0 = int(round(pill_cy - pill_h / 2.0))
        x1 = int(round(safe_center_x + pill_w / 2.0))
        y1 = int(round(pill_cy + pill_h / 2.0))
        c_draw.rounded_rectangle(
            [x0, y0, x1, y1],
            radius=pill_h // 2,
            fill=(34, 26, 19, 128),
            outline=(255, 254, 251, 110),
            width=2,
        )
        draw_tracked_text(c_draw, (safe_center_x, y0 + pad_y - 2), cta_prompt, cta_font, (255, 254, 251, 245), tracking=1.4)

    return part1, part2, cta_layer, full_cover


AUDIO_DIR = Path("/home/antigravity/stillnote-daily/assets/audio")
SLOT_AUDIO_MAP = {
    1: "morning_warmth.m4a",
    2: "midday_pause.m4a",
    4: "golden_hour.m4a",
    5: "evening_stillness.m4a",
}


def resolve_ambient_audio(slot: int, item: dict) -> Path | None:
    custom = item.get("audio_file")
    if custom:
        p = Path(custom)
        if p.exists():
            return p
    default_name = SLOT_AUDIO_MAP.get(slot, "midday_pause.m4a")
    candidate = AUDIO_DIR / default_name
    return candidate if candidate.exists() else None


def apply_festive_sparkles(base: Image.Image, seed: int = 2027) -> Image.Image:
    """Add delicate, quiet-luxury champagne-gold bokeh & tiny 4-point star glints framing a festive card."""
    import random
    rng = random.Random(seed)
    w, h = base.size
    # Use transparent champagne-gold (not black!) so Gaussian blur has pure luminous edges
    glow_layer = Image.new("RGBA", (w, h), (255, 241, 205, 0))
    sharp_layer = Image.new("RGBA", (w, h), (255, 247, 224, 0))
    g_draw = ImageDraw.Draw(glow_layer)
    s_draw = ImageDraw.Draw(sharp_layer)

    # Soft champagne-gold bokeh orbs concentrated gently around top & bottom framing bands
    for _ in range(42):
        x = rng.randint(40, w - 40)
        if rng.random() < 0.80:
            y = rng.randint(int(h * 0.08), int(h * 0.33)) if rng.random() < 0.5 else rng.randint(int(h * 0.65), int(h * 0.89))
        else:
            y = rng.randint(int(h * 0.14), int(h * 0.85))
        r = rng.choice([7, 11, 15, 20, 26])
        alpha = rng.randint(40, 105)
        g_draw.ellipse((x - r, y - r, x + r, y + r), fill=(255, 244, 210, alpha))

    # Crisp tiny 4-point champagne-gold star glints in upper & lower framing areas
    star_spots = [
        (0.18, 0.21, 18), (0.82, 0.24, 22), (0.31, 0.16, 12), (0.71, 0.18, 13),
        (0.22, 0.74, 20), (0.78, 0.72, 18), (0.62, 0.79, 13), (0.37, 0.80, 12),
        (0.14, 0.44, 11), (0.86, 0.52, 12),
    ]
    for rx, ry, arm in star_spots:
        cx, cy = int(w * rx), int(h * ry)
        col = (255, 250, 232, 230)
        g_draw.ellipse((cx - arm, cy - arm, cx + arm, cy + arm), fill=(255, 242, 202, 95))
        pts = [
            (cx, cy - arm),
            (cx + max(2, arm // 5), cy - max(2, arm // 5)),
            (cx + arm, cy),
            (cx + max(2, arm // 5), cy + max(2, arm // 5)),
            (cx, cy + arm),
            (cx - max(2, arm // 5), cy + max(2, arm // 5)),
            (cx - arm, cy),
            (cx - max(2, arm // 5), cy - max(2, arm // 5)),
        ]
        s_draw.polygon(pts, fill=col)

    glow_layer = glow_layer.filter(ImageFilter.GaussianBlur(radius=10))
    out = base.convert("RGBA")
    out.alpha_composite(glow_layer)
    out.alpha_composite(sharp_layer)
    return out


def make_snow_tile(out_path: Path, width: int = 1080, height: int = 1920, seed: int = 42) -> Path:
    """Create a seamless double-height RGBA bokeh snowflake strip for gentle vertical drifting."""
    import random
    rng = random.Random(seed)
    tile = Image.new("RGBA", (width, height), (255, 254, 250, 0))
    draw = ImageDraw.Draw(tile)
    for _ in range(75):
        x = rng.randint(10, width - 10)
        y = rng.randint(10, height - 10)
        r = rng.choice([2, 2, 3, 3, 4, 5])
        alpha = rng.randint(75, 165)
        draw.ellipse((x - r, y - r, x + r, y + r), fill=(255, 254, 250, alpha))
    tile = tile.filter(ImageFilter.GaussianBlur(radius=1.6))
    strip = Image.new("RGBA", (width, height * 2), (255, 254, 250, 0))
    strip.paste(tile, (0, 0))
    strip.paste(tile, (0, height))
    strip.save(out_path)
    return out_path


def make_sparkle_tile(out_path: Path, width: int = 1080, height: int = 1920, seed: int = 2027) -> Path:
    """Create a seamless double-height RGBA champagne-gold shimmer strip for gentle upward drift."""
    import random
    rng = random.Random(seed)
    tile = Image.new("RGBA", (width, height), (255, 242, 204, 0))
    draw = ImageDraw.Draw(tile)
    for _ in range(65):
        x = rng.randint(15, width - 15)
        y = rng.randint(15, height - 15)
        r = rng.choice([2, 3, 4, 6, 8])
        alpha = rng.randint(85, 185)
        draw.ellipse((x - r, y - r, x + r, y + r), fill=(255, 242, 204, alpha))
    tile = tile.filter(ImageFilter.GaussianBlur(radius=2.2))
    strip = Image.new("RGBA", (width, height * 2), (255, 242, 204, 0))
    strip.paste(tile, (0, 0))
    strip.paste(tile, (0, height))
    strip.save(out_path)
    return out_path


def render_reel_mp4(
    bg_path: Path,
    overlay_path: Path,
    out_mp4: Path,
    duration: float = 6.5,
    fps: int = 30,
    audio_path: Path | None = None,
    motion_effect: str | None = None,
    overlay_part2_path: Path | None = None,
    overlay_cta_path: Path | None = None,
):
    """
    Convert a 9:16 image + staged transparent typography overlays into an Instagram-ready Reel .mp4:
    - 1080x1920, 30 fps, H.264 High Profile, yuv420p, +faststart
    - Gentle smooth zoom-in (1.00 -> 1.045) on the background
    - Optional subtle atmospheric micro-motion ('snow', 'sparkle', or 'warm_glow')
    - Beat 1 hook typography visible from frame 0.0s
    - Optional Beat 2 payoff fades in at t=1.40s..1.80s (100% solid before t=2.0s grid cover!)
    - Optional whisper CTA pill fades in at t=3.00s..3.45s (invisible on t=2.0s grid cover!)
    - Warm soft ambient AAC stereo track (or clean silent AAC fallback if none found)
    """
    total_frames = int(round(duration * fps))
    zoom_step = 0.045 / total_frames

    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-loop", "1", "-framerate", str(fps), "-i", str(bg_path),           # 0: bg
        "-loop", "1", "-framerate", str(fps), "-i", str(overlay_path),      # 1: part1 (or full)
    ]
    if audio_path and audio_path.exists():
        cmd += ["-stream_loop", "-1", "-i", str(audio_path)]                # 2: audio
    else:
        cmd += ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100"]

    next_idx = 3
    fx_idx = None
    if motion_effect == "snow":
        snow_path = bg_path.parent / "_snow_strip.png"
        if not snow_path.exists():
            make_snow_tile(snow_path)
        cmd += ["-loop", "1", "-framerate", str(fps), "-i", str(snow_path)]
        fx_idx = next_idx
        next_idx += 1
    elif motion_effect == "sparkle":
        sp_path = bg_path.parent / "_sparkle_strip.png"
        if not sp_path.exists():
            make_sparkle_tile(sp_path)
        cmd += ["-loop", "1", "-framerate", str(fps), "-i", str(sp_path)]
        fx_idx = next_idx
        next_idx += 1

    p2_idx = None
    if overlay_part2_path and overlay_part2_path.exists():
        cmd += ["-loop", "1", "-framerate", str(fps), "-i", str(overlay_part2_path)]
        p2_idx = next_idx
        next_idx += 1

    cta_idx = None
    if overlay_cta_path and overlay_cta_path.exists():
        cmd += ["-loop", "1", "-framerate", str(fps), "-i", str(overlay_cta_path)]
        cta_idx = next_idx
        next_idx += 1

    chains = []
    if motion_effect == "sparkle":
        chains.append(
            f"[0:v]scale=2160:3840:flags=lanczos,"
            f"zoompan=z='min(1.0+on*{zoom_step:.6f},1.045)':"
            f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
            f"d={total_frames}:s=1080x1920:fps={fps},"
            f"eq=brightness='0.012*sin(2*PI*t/2.8)':eval=frame,format=rgba[bg]"
        )
    elif motion_effect == "warm_glow":
        chains.append(
            f"[0:v]scale=2160:3840:flags=lanczos,"
            f"zoompan=z='min(1.0+on*{zoom_step:.6f},1.045)':"
            f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
            f"d={total_frames}:s=1080x1920:fps={fps},"
            f"eq=brightness='0.015*sin(2*PI*t/3.0)':eval=frame,format=rgba[bg]"
        )
    else:
        chains.append(
            f"[0:v]scale=2160:3840:flags=lanczos,"
            f"zoompan=z='min(1.0+on*{zoom_step:.6f},1.045)':"
            f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
            f"d={total_frames}:s=1080x1920:fps={fps},format=rgba[bg]"
        )

    cur = "bg"
    if motion_effect == "snow" and fx_idx is not None:
        chains.append(f"[{fx_idx}:v]format=rgba[sn]")
        chains.append(f"[{cur}][sn]overlay=x='0':y='-1920+mod(t*72,1920)':shortest=1[bgfx]")
        cur = "bgfx"
    elif motion_effect == "sparkle" and fx_idx is not None:
        chains.append(f"[{fx_idx}:v]format=rgba[sp]")
        chains.append(f"[{cur}][sp]overlay=x='0':y='-mod(t*58,1920)':shortest=1[bgfx]")
        cur = "bgfx"

    chains.append("[1:v]format=rgba[p1]")
    chains.append(f"[{cur}][p1]overlay=0:0:shortest=1[v1]")
    cur = "v1"

    if p2_idx is not None:
        chains.append(f"[{p2_idx}:v]format=rgba,fade=t=in:st=1.40:d=0.40:alpha=1[p2]")
        chains.append(f"[{cur}][p2]overlay=0:0:shortest=1[v2]")
        cur = "v2"

    if cta_idx is not None:
        chains.append(f"[{cta_idx}:v]format=rgba,fade=t=in:st=3.00:d=0.45:alpha=1[cta]")
        chains.append(f"[{cur}][cta]overlay=0:0:shortest=1[v3]")
        cur = "v3"

    chains.append(f"[{cur}]format=yuv420p[v]")
    filter_complex = ";".join(chains)

    cmd += [
        "-filter_complex", filter_complex,
        "-map", "[v]", "-map", "2:a",
        "-t", f"{duration:.2f}",
        "-c:v", "libx264", "-preset", "medium", "-crf", "18",
        "-profile:v", "high", "-level", "4.1",
        "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2",
        "-movflags", "+faststart",
        str(out_mp4),
    ]
    subprocess.run(cmd, check=True)


def make_contact_sheet(
    preview_paths: list[tuple[str, Path]],
    out_path: Path,
    title: str = "@stillnote.daily  —  Daily Batch Draft Review (America/Moncton)",
    subtitle: str = "4 Reels (9:16 MP4) + 1 Carousel Cover (4:5)  ·  Safe zones verified",
    tile_w: int = 360,
    tile_h: int = 640,
):
    """Build a clean visual review board with warm cream backdrop."""
    if not preview_paths:
        return
    pad = 36
    header_h = 110
    cols = len(preview_paths)
    sheet_w = pad + cols * (tile_w + pad)
    sheet_h = header_h + tile_h + 95

    sheet = Image.new("RGB", (sheet_w, sheet_h), (245, 239, 230))
    draw = ImageDraw.Draw(sheet)
    title_font = ImageFont.truetype(str(FONT_BODY_REG), 34)
    sub_font = ImageFont.truetype(str(FONT_LABEL), 18)
    cap_font = ImageFont.truetype(str(FONT_LABEL), 18)

    draw.text((pad, 26), title, font=title_font, fill=(64, 54, 44))
    draw.text((pad, 72), subtitle, font=sub_font, fill=(122, 108, 94))

    for idx, (label, path) in enumerate(preview_paths):
        x = pad + idx * (tile_w + pad)
        y = header_h
        im = Image.open(path).convert("RGB")
        im.thumbnail((tile_w, tile_h), Image.Resampling.LANCZOS)
        ox = x + (tile_w - im.width) // 2
        oy = y + (tile_h - im.height) // 2
        draw.rectangle([x - 2, y - 2, x + tile_w + 2, y + tile_h + 2], fill=(232, 223, 209))
        sheet.paste(im, (ox, oy))
        draw.text((x, y + tile_h + 18), label, font=cap_font, fill=(76, 65, 54))

    sheet.save(out_path, quality=94)


def make_solid_bg(width: int, height: int, hex_top: str, hex_bottom: str | None = None) -> Image.Image:
    """Create a silky-smooth, ultra-clean warm solid/subtle-gradient minimalist card background."""
    def hex_to_rgb(h: str) -> tuple[int, int, int]:
        h = h.lstrip("#")
        return tuple(int(h[i:i+2], 16) for i in (0, 2, 4))

    c1 = hex_to_rgb(hex_top)
    c2 = hex_to_rgb(hex_bottom) if hex_bottom else c1
    if c1 == c2:
        return Image.new("RGB", (width, height), c1)

    grad = Image.new("RGB", (1, height))
    px = grad.load()
    for y in range(height):
        t = y / max(1, height - 1)
        px[0, y] = tuple(int(round(c1[i] + (c2[i] - c1[i]) * t)) for i in range(3))
    return grad.resize((width, height), Image.Resampling.BILINEAR)


def load_bg(batch_dir: Path, spec: dict, w: int, h: int, bias=(0.5, 0.5)) -> Image.Image:
    if spec.get("solid_bg"):
        return make_solid_bg(w, h, spec["solid_bg"], spec.get("solid_bg_bottom"))
    raw_path = batch_dir / spec["raw_image"]
    raw_img = Image.open(raw_path).convert("RGB")
    return fit_crop(raw_img, w, h, bias=bias)


def render_batch(batch_dir: Path, active_only: bool = False):
    manifest_path = batch_dir / "batch.json"
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    out_dir = batch_dir / "rendered"
    tmp_dir = out_dir / "_layers"
    out_dir.mkdir(parents=True, exist_ok=True)
    tmp_dir.mkdir(parents=True, exist_ok=True)

    review_tiles = []

    for item in data["items"]:
        if active_only and str(item.get("published_media_id", "")).startswith("SKIPPED_"):
            continue
        fmt = item["format"]
        item_id = item["id"]
        slot = item["slot"]
        time_str = item["scheduled_local"][11:16] + " AST"

        if fmt == "reel_9x16":
            w, h = 1080, 1920
            bg = load_bg(batch_dir, item, w, h, bias=(0.5, 0.5))
            raw_anchor = float(item.get("text_anchor_y", 0.45))
            # Keep text nicely inside Instagram's 3:4 profile grid center crop (y=240..1680)
            anchor_y = max(0.41, min(raw_anchor, 0.50))
            base_scrim = float(item.get("scrim_strength", 0.42 if not item.get("solid_bg") else 0.0))
            scrim_strength = max(base_scrim, 0.42) if not item.get("solid_bg") else 0.0
            bg_rgba = apply_soft_scrim(bg, anchor_y, scrim_strength)
            if item.get("festive_sparkles"):
                bg_rgba = apply_festive_sparkles(bg_rgba, seed=2027 + slot)
            bg_scrim = bg_rgba.convert("RGB")

            bg_layer_path = tmp_dir / f"{item_id}_bg.png"
            overlay_p1_path = tmp_dir / f"{item_id}_overlay_p1.png"
            overlay_p2_path = tmp_dir / f"{item_id}_overlay_p2.png"
            overlay_cta_path = tmp_dir / f"{item_id}_overlay_cta.png"
            preview_jpg = out_dir / f"{item_id}_preview.jpg"
            reel_mp4 = out_dir / f"{item_id}.mp4"

            bg_scrim.save(bg_layer_path)
            staged = bool(item.get("staged_reveal", False))
            cta_prompt = item.get("cta_prompt", "")

            if staged or cta_prompt:
                part1, part2, cta_layer, full_cover = build_staged_text_overlays(
                    width=w,
                    height=h,
                    eyebrow=item.get("eyebrow", ""),
                    lines=item["lines"],
                    footer="@stillnote.daily",
                    anchor_y_ratio=anchor_y,
                    safe_left=110,
                    safe_right=125,
                    cta_prompt=cta_prompt,
                    body_size=88,
                    eyebrow_size=30,
                    footer_size=28,
                    shadow_alpha=150 if item.get("solid_bg") else 200,
                )
                part1.save(overlay_p1_path)
                part2.save(overlay_p2_path)
                if cta_layer is not None:
                    cta_layer.save(overlay_cta_path)
                elif overlay_cta_path.exists():
                    overlay_cta_path.unlink()

                comp = bg_scrim.convert("RGBA")
                comp.alpha_composite(full_cover)
                comp.convert("RGB").save(preview_jpg, quality=94)

                audio_track = resolve_ambient_audio(slot, item)
                motion_fx = item.get("motion_effect")
                print(
                    f"[Slot {slot}] Rendering STAGED Reel MP4 -> {reel_mp4.name} "
                    f"(audio={audio_track.name if audio_track else 'silent'}, fx={motion_fx or 'zoom'}, cta={'yes' if cta_layer else 'no'}) ..."
                )
                render_reel_mp4(
                    bg_layer_path,
                    overlay_p1_path,
                    reel_mp4,
                    duration=float(item.get("duration", 6.5)),
                    fps=30,
                    audio_path=audio_track,
                    motion_effect=motion_fx,
                    overlay_part2_path=overlay_p2_path if staged else None,
                    overlay_cta_path=overlay_cta_path if cta_layer is not None else None,
                )
            else:
                overlay_path = tmp_dir / f"{item_id}_overlay.png"
                overlay = build_text_overlay(
                    width=w,
                    height=h,
                    eyebrow=item.get("eyebrow", ""),
                    lines=item["lines"],
                    footer="@stillnote.daily",
                    anchor_y_ratio=anchor_y,
                    safe_left=110,
                    safe_right=125,
                    footer_y=None,
                    body_size=88,
                    eyebrow_size=30,
                    footer_size=28,
                    shadow_alpha=145 if item.get("solid_bg") else 190,
                )
                overlay.save(overlay_path)

                comp = bg_scrim.convert("RGBA")
                comp.alpha_composite(overlay)
                comp.convert("RGB").save(preview_jpg, quality=94)

                audio_track = resolve_ambient_audio(slot, item)
                motion_fx = item.get("motion_effect")
                print(f"[Slot {slot}] Rendering Reel MP4 -> {reel_mp4.name} (audio={audio_track.name if audio_track else 'silent'}, fx={motion_fx or 'zoom'}) ...")
                render_reel_mp4(bg_layer_path, overlay_path, reel_mp4, duration=6.5, fps=30, audio_path=audio_track, motion_effect=motion_fx)

            item["rendered_files"] = {
                "video_mp4": str(reel_mp4.relative_to(batch_dir)),
                "preview_jpg": str(preview_jpg.relative_to(batch_dir)),
            }
            tag = "Imagen B-roll" if not item.get("solid_bg") else "Fondo liso"
            review_tiles.append((f"Slot {slot} · {time_str}\nReel 9:16 ({tag})", preview_jpg))

        elif fmt == "carousel_4x5":
            w, h = 1080, 1350
            slide_files = []
            carousel_dir = out_dir / item_id
            carousel_dir.mkdir(parents=True, exist_ok=True)

            for slide in item["slides"]:
                snum = slide["slide_num"]
                bias = tuple(slide.get("crop_bias", [0.5, 0.5]))
                slide_spec = slide if (slide.get("raw_image") or slide.get("solid_bg")) else item
                is_solid = bool(slide_spec.get("solid_bg"))

                if is_solid:
                    bg = make_solid_bg(w, h, slide_spec["solid_bg"], slide_spec.get("solid_bg_bottom"))
                else:
                    raw_img = Image.open(batch_dir / slide_spec["raw_image"]).convert("RGB")
                    bg = fit_crop(raw_img, w, h, bias=bias)

                base_scrim = float(slide.get("scrim_strength", 0.0 if is_solid else item.get("scrim_strength", 0.28)))
                scrim_strength = 0.0 if is_solid else max(base_scrim, 0.28)
                raw_anchor = float(slide.get("text_anchor_y", 0.46 if is_solid else 0.42))
                anchor_y = max(0.36, min(raw_anchor, 0.50))
                bg_scrim = apply_soft_scrim(bg, anchor_y, scrim_strength)
                if slide.get("festive_sparkles"):
                    bg_scrim = apply_festive_sparkles(bg_scrim, seed=2050 + snum)
                overlay = build_text_overlay(
                    width=w,
                    height=h,
                    eyebrow=slide.get("eyebrow", ""),
                    lines=slide["lines"],
                    footer=slide.get("footer", "@stillnote.daily"),
                    anchor_y_ratio=anchor_y,
                    safe_left=120,
                    safe_right=120,
                    footer_y=1175 if is_solid else None,
                    body_size=82 if snum == 1 else 74,
                    eyebrow_size=28,
                    footer_size=26,
                    shadow_alpha=145 if is_solid else 190,
                )
                bg_scrim.alpha_composite(overlay)
                slide_out = carousel_dir / f"slide_{snum:02d}.jpg"
                bg_scrim.convert("RGB").save(slide_out, quality=95)
                slide_files.append(str(slide_out.relative_to(batch_dir)))

            print(f"[Slot {slot}] Rendered {len(slide_files)} Carousel 4:5 slides -> {carousel_dir.name}/")
            item["rendered_files"] = {
                "slides": slide_files,
                "cover_jpg": slide_files[0],
            }
            cover_tag = "Fondo liso" if item["slides"][0].get("solid_bg") else "Imagen portada"
            review_tiles.append((f"Slot {slot} · {time_str}\nCarrusel 4:5 ({cover_tag})", batch_dir / slide_files[0]))

    contact_sheet = out_dir / "batch_review_board.jpg"
    seq_label = data.get("grid_sequence") or "2 Reels (9:16 MP4) · Fondo liso ↔ Imagen"
    make_contact_sheet(
        review_tiles,
        contact_sheet,
        title=f"@stillnote.daily  —  {data.get('batch_id', '')} Active Reels (America/Moncton)",
        subtitle=f"Secuencia: {seq_label}",
    )

    if not active_only:
        carousel_item = next((i for i in data["items"] if i["format"] == "carousel_4x5"), None)
        if carousel_item and carousel_item.get("rendered_files", {}).get("slides"):
            slides = [(f"Slide {idx+1} / {len(carousel_item['rendered_files']['slides'])}", batch_dir / p) for idx, p in enumerate(carousel_item["rendered_files"]["slides"])]
            strip_path = out_dir / "carousel_5slides_strip.jpg"
            make_contact_sheet(
                slides,
                strip_path,
                title=f"@stillnote.daily  —  {data.get('batch_id', '')} Slot 3 Carousel (4:5 · 14:30 AST)",
                subtitle="Secuencia de 5 slides (1080×1350 px) diseñada para guardados y compartidos",
                tile_w=360,
                tile_h=450,
            )

    manifest_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Done! Contact sheet saved at: {contact_sheet}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Render a @stillnote.daily batch.")
    parser.add_argument("batch_dir", type=Path, help="Path to batch folder containing batch.json")
    parser.add_argument("--active-only", action="store_true", help="Skip items marked SKIPPED_*")
    args = parser.parse_args()
    render_batch(args.batch_dir, active_only=args.active_only)
