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
FONT_BODY = FONT_DIR / "InterDisplay-Light.otf"
FONT_BODY_REG = FONT_DIR / "InterDisplay-Regular.otf"
FONT_LABEL = FONT_DIR / "Inter-Regular.otf"

TEXT_COLOR = (252, 251, 248, 252)      # #FCFBF8 warm crisp white
LABEL_COLOR = (252, 251, 248, 232)     # softly translucent warm white with crisp legibility
SHADOW_COLOR = (34, 26, 18, 140)       # subtle warm espresso shadow
SCRIM_RGB = (42, 33, 24)               # warm taupe scrim for bright backgrounds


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
    """Apply a very gentle elliptical warm scrim behind the text area for effortless legibility."""
    if strength <= 0:
        return base.convert("RGBA")
    w, h = base.size
    mw, mh = 180, int(round(180 * h / w))
    mask = Image.new("L", (mw, mh), 0)
    cx = mw * 0.50
    cy = mh * center_y_ratio
    rx = mw * 0.62
    ry = mh * 0.34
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
    body_size: int = 58,
    eyebrow_size: int = 23,
    footer_size: int = 23,
) -> Image.Image:
    """Create a transparent RGBA typography overlay with subtle warm Gaussian shadow."""
    shadow_layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    text_layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    s_draw = ImageDraw.Draw(shadow_layer)
    t_draw = ImageDraw.Draw(text_layer)

    body_font = ImageFont.truetype(str(FONT_BODY_REG), body_size)
    eyebrow_font = ImageFont.truetype(str(FONT_LABEL), eyebrow_size)
    footer_font = ImageFont.truetype(str(FONT_LABEL), footer_size)

    # Center text optically inside horizontal safe margins
    safe_center_x = (safe_left + (width - safe_right)) / 2.0
    line_step = int(round(body_size * 1.42))
    blank_step = int(round(body_size * 0.72))

    # Measure total block height
    block_heights = [blank_step if line.strip() == "" else line_step for line in lines]
    total_body_h = sum(block_heights)
    eyebrow_gap = 56 if eyebrow else 0
    inline_footer_h = (52 + footer_size) if (footer and footer_y is None) else 0
    total_h = total_body_h + (eyebrow_size + eyebrow_gap if eyebrow else 0) + inline_footer_h

    start_y = int(round(height * anchor_y_ratio - total_h / 2.0))

    cur_y = start_y
    if eyebrow:
        draw_tracked_text(s_draw, (safe_center_x, cur_y + 3), eyebrow.upper(), eyebrow_font, SHADOW_COLOR, tracking=5.5)
        draw_tracked_text(t_draw, (safe_center_x, cur_y), eyebrow.upper(), eyebrow_font, LABEL_COLOR, tracking=5.5)
        line_y = cur_y + eyebrow_size + 22
        half_len = 26
        s_draw.line([(safe_center_x - half_len, line_y + 2), (safe_center_x + half_len, line_y + 2)], fill=(34, 26, 18, 90), width=2)
        t_draw.line([(safe_center_x - half_len, line_y), (safe_center_x + half_len, line_y)], fill=(252, 251, 248, 160), width=2)
        cur_y += eyebrow_size + eyebrow_gap

    for line in lines:
        if line.strip() == "":
            cur_y += blank_step
            continue
        draw_tracked_text(s_draw, (safe_center_x, cur_y + 4), line, body_font, SHADOW_COLOR, tracking=0.8)
        draw_tracked_text(t_draw, (safe_center_x, cur_y), line, body_font, TEXT_COLOR, tracking=0.8)
        cur_y += line_step

    if footer:
        fy = (cur_y + 44) if footer_y is None else footer_y
        draw_tracked_text(s_draw, (safe_center_x, fy + 3), footer, footer_font, SHADOW_COLOR, tracking=3.2)
        draw_tracked_text(t_draw, (safe_center_x, fy), footer, footer_font, LABEL_COLOR, tracking=3.2)

    blurred_shadow = shadow_layer.filter(ImageFilter.GaussianBlur(radius=9))
    combined = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    combined.alpha_composite(blurred_shadow)
    combined.alpha_composite(text_layer)
    return combined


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


def render_reel_mp4(bg_path: Path, overlay_path: Path, out_mp4: Path, duration: float = 6.5, fps: int = 30, audio_path: Path | None = None):
    """
    Convert a 9:16 image + transparent typography overlay into an Instagram-ready Reel .mp4:
    - 1080x1920, 30 fps, H.264 High Profile, yuv420p, +faststart
    - Gentle smooth zoom-in (1.00 -> 1.045) on the background
    - Crisp typography overlay with soft 0.55s fade-in
    - Warm soft ambient AAC stereo track (or clean silent AAC fallback if none found)
    """
    total_frames = int(round(duration * fps))
    zoom_step = 0.045 / total_frames
    filter_complex = (
        f"[0:v]scale=2160:3840:flags=lanczos,"
        f"zoompan=z='min(1.0+on*{zoom_step:.6f},1.045)':"
        f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
        f"d={total_frames}:s=1080x1920:fps={fps},format=rgba[bg];"
        f"[1:v]format=rgba,fade=t=in:st=0:d=0.55:alpha=1[txt];"
        f"[bg][txt]overlay=0:0:shortest=1,format=yuv420p[v]"
    )
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-loop", "1", "-i", str(bg_path),
        "-loop", "1", "-i", str(overlay_path),
    ]
    if audio_path and audio_path.exists():
        cmd += ["-stream_loop", "-1", "-i", str(audio_path)]
    else:
        cmd += ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100"]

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


def render_batch(batch_dir: Path):
    manifest_path = batch_dir / "batch.json"
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    out_dir = batch_dir / "rendered"
    tmp_dir = out_dir / "_layers"
    out_dir.mkdir(parents=True, exist_ok=True)
    tmp_dir.mkdir(parents=True, exist_ok=True)

    review_tiles = []

    for item in data["items"]:
        fmt = item["format"]
        item_id = item["id"]
        slot = item["slot"]
        time_str = item["scheduled_local"][11:16] + " AST"

        if fmt == "reel_9x16":
            w, h = 1080, 1920
            bg = load_bg(batch_dir, item, w, h, bias=(0.5, 0.5))
            anchor_y = float(item.get("text_anchor_y", 0.43))
            scrim_strength = float(item.get("scrim_strength", 0.20 if not item.get("solid_bg") else 0.0))
            bg_scrim = apply_soft_scrim(bg, anchor_y, scrim_strength).convert("RGB")

            bg_layer_path = tmp_dir / f"{item_id}_bg.png"
            overlay_path = tmp_dir / f"{item_id}_overlay.png"
            preview_jpg = out_dir / f"{item_id}_preview.jpg"
            reel_mp4 = out_dir / f"{item_id}.mp4"

            bg_scrim.save(bg_layer_path)
            overlay = build_text_overlay(
                width=w,
                height=h,
                eyebrow=item.get("eyebrow", ""),
                lines=item["lines"],
                footer="@stillnote.daily",
                anchor_y_ratio=anchor_y,
                safe_left=115,
                safe_right=165,
                footer_y=None,
                body_size=56,
                eyebrow_size=22,
                footer_size=21,
            )
            overlay.save(overlay_path)

            comp = bg_scrim.convert("RGBA")
            comp.alpha_composite(overlay)
            comp.convert("RGB").save(preview_jpg, quality=94)

            audio_track = resolve_ambient_audio(slot, item)
            print(f"[Slot {slot}] Rendering Reel MP4 -> {reel_mp4.name} (audio={audio_track.name if audio_track else 'silent'}) ...")
            render_reel_mp4(bg_layer_path, overlay_path, reel_mp4, duration=6.5, fps=30, audio_path=audio_track)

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

                scrim_strength = float(slide.get("scrim_strength", 0.0 if is_solid else item.get("scrim_strength", 0.22)))
                anchor_y = float(slide.get("text_anchor_y", 0.46 if is_solid else 0.34))
                bg_scrim = apply_soft_scrim(bg, anchor_y, scrim_strength)
                overlay = build_text_overlay(
                    width=w,
                    height=h,
                    eyebrow=slide.get("eyebrow", ""),
                    lines=slide["lines"],
                    footer=slide.get("footer", "@stillnote.daily"),
                    anchor_y_ratio=anchor_y,
                    safe_left=110,
                    safe_right=110,
                    footer_y=1180 if is_solid else None,
                    body_size=56 if snum == 1 else 52,
                    eyebrow_size=22,
                    footer_size=22,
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
    seq_label = data.get("grid_sequence") or "4 Reels (9:16 MP4) + 1 Carrusel (4:5)"
    make_contact_sheet(
        review_tiles,
        contact_sheet,
        title=f"@stillnote.daily  —  {data.get('batch_id', '')} Draft Review (America/Moncton)",
        subtitle=f"Secuencia: {seq_label}",
    )

    carousel_item = next((i for i in data["items"] if i["format"] == "carousel_4x5"), None)
    if carousel_item:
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
    args = parser.parse_args()
    render_batch(args.batch_dir)
