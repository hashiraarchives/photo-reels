"""
AAP - Actress Actor and Pinups
Thumbnail & Title Generator  (Phase A CTR redesign)

New thumbnail style, modeled on the successful same-niche channels
(@yapaknews / @OldWorldPhotos): the beautiful image sells the click.
- ONE dominant, gorgeous face filling the frame (bigger crop)
- Warm vintage color grading (greyscale sources get a warm sepia colorize)
- NO red arrow and NO on-thumbnail text by default (both behind config flags)
- A thin warm-gold border + a small corner monogram as a consistent brand signature
- Sourced from a large, rotated pool (recently-used ledger) so the channel grid stays fresh

Every behavioral change is a config kill-switch (config.THUMB_*), so the old
look can be recovered without a code change.
"""

import os
import json
import random
import re
import math
from typing import List, Dict, Optional, Tuple
from PIL import (Image, ImageDraw, ImageFont, ImageFilter, ImageEnhance,
                 ImageOps, ImageStat, ImageChops)
import config


# Path to curated portrait images for thumbnails
THUMBNAIL_BASES_DIR = os.path.join(config.ASSETS_FOLDER, "thumbnail_bases")
_GOLD = (212, 175, 55)


def extract_names_from_metadata(metadata: Dict) -> List[str]:
    """Extract celebrity names from video metadata (KNOWN_STARS weighted 10x)."""
    from youtube_uploader import KNOWN_STARS, _looks_like_movie_title

    name_counts: Dict[str, int] = {}
    for img in metadata.get('images', []):
        title = img.get('title', '') or ''
        caption = img.get('generated_caption', '') or ''
        for text in [title, caption]:
            text_lower = text.lower()
            for star in KNOWN_STARS:
                if star in text_lower:
                    proper_name = ' '.join(w.capitalize() for w in star.split())
                    name_counts[proper_name] = name_counts.get(proper_name, 0) + 10
            for match in re.findall(r'\b([A-Z][a-z]+ [A-Z][a-z]+)\b', text):
                if _looks_like_movie_title(match):
                    continue
                if any(w in match.lower() for w in ['film', 'movie', 'picture', 'photo', 'magazine']):
                    continue
                name_counts[match] = name_counts.get(match, 0) + 1

    return [name for name, _ in sorted(name_counts.items(), key=lambda x: x[1], reverse=True)[:5]]


def generate_title(metadata: Dict) -> str:
    """Fallback title (Gemini-unavailable path) — delegates to the shared builder."""
    from youtube_uploader import build_fallback_title
    return build_fallback_title(metadata)


# ---------------------------------------------------------------------------
# Thumbnail subject sourcing: large rotated pool + recently-used ledger
# ---------------------------------------------------------------------------
def _candidate_portraits() -> List[str]:
    """
    Curated portrait pool = the hand-picked thumbnail_bases PLUS the per-actress
    asset folders (assets/<Name>/photo_*.jpg). Far larger and more varied than
    the original 25 fixed portraits, so the channel grid looks fresh.
    """
    cands: List[str] = []
    if os.path.isdir(THUMBNAIL_BASES_DIR):
        for f in os.listdir(THUMBNAIL_BASES_DIR):
            if f.lower().endswith(('.jpg', '.jpeg', '.png')):
                cands.append(os.path.join(THUMBNAIL_BASES_DIR, f))
    assets = config.ASSETS_FOLDER
    if os.path.isdir(assets):
        for name in os.listdir(assets):
            sub = os.path.join(assets, name)
            if os.path.isdir(sub) and name not in ('thumbnail_bases', 'intro_voice'):
                for f in os.listdir(sub):
                    if f.lower().endswith(('.jpg', '.jpeg', '.png')):
                        cands.append(os.path.join(sub, f))
    return cands


def _load_recent() -> List[str]:
    try:
        with open(config.THUMB_RECENT_LEDGER, 'r', encoding='utf-8') as f:
            data = json.load(f)
            return data if isinstance(data, list) else []
    except Exception:
        return []


def _record_recent(base_path: str):
    """Append a used base to the recently-used ledger (best-effort)."""
    try:
        ledger = _load_recent()
        ledger.append(os.path.basename(base_path))
        os.makedirs(os.path.dirname(config.THUMB_RECENT_LEDGER), exist_ok=True)
        with open(config.THUMB_RECENT_LEDGER, 'w', encoding='utf-8') as f:
            json.dump(ledger[-200:], f)
    except Exception as e:
        print(f"  Could not update thumbnail ledger: {e}")


def _pick_fresh(cands: List[str]) -> Optional[str]:
    """Choose from candidates, avoiding the last THUMB_RECENT_AVOID used ones."""
    if not cands:
        return None
    avoid_n = getattr(config, 'THUMB_RECENT_AVOID', 20)
    avoid = set(_load_recent()[-avoid_n:])
    fresh = [c for c in cands if os.path.basename(c) not in avoid]
    return random.choice(fresh or cands)


def get_curated_portrait() -> Optional[str]:
    """Pick any curated portrait (used for mixed/generic videos) — max variety."""
    return _pick_fresh(_candidate_portraits())


def get_portrait_for_star(name: str) -> Optional[str]:
    """
    Pick a curated portrait that actually depicts `name`, so the thumbnail face
    matches a star named in the title (avoids click-and-quit). Returns None if we
    have no curated image of that star (caller then falls back to the pool).
    """
    if not name:
        return None
    key = name.lower().replace(' ', '_')
    key2 = name.lower().replace(' ', '')
    matches = [
        c for c in _candidate_portraits()
        if key in c.lower().replace(' ', '_') or key2 in os.path.basename(c).lower().replace('_', '')
    ]
    return _pick_fresh(matches)


# ---------------------------------------------------------------------------
# Rendering helpers
# ---------------------------------------------------------------------------
def _load_font(size: int) -> ImageFont.FreeTypeFont:
    for font_path in ["arialbd.ttf", "impact.ttf", "arial.ttf",
                      "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"]:
        try:
            return ImageFont.truetype(font_path, size)
        except (IOError, OSError):
            continue
    return ImageFont.load_default()


def _is_low_saturation(img: Image.Image) -> bool:
    """True for near-greyscale source photos."""
    s = img.convert('HSV').split()[1]
    px = img.size[0] * img.size[1] or 1
    return (sum(s.histogram()[:40]) / px) > 0.85


def _is_toned_monochrome(img: Image.Image) -> bool:
    """
    True for a SEPIA / albumen / age-toned scan: monochrome carrying a single
    tint rather than real colour photography.

    Saturation alone cannot tell these apart — an aged sepia print is highly
    "saturated" while containing no colour information at all, so a pure
    saturation test lets exactly the muddy-yellow images we are trying to
    eliminate through as "real colour". Real colour photography spreads across
    many hues (skin, sky, fabric, backdrop); a toned print concentrates in one
    narrow hue band.
    """
    try:
        h, s, _ = img.convert('HSV').split()
        hist = h.histogram()
        # Only consider pixels that carry some colour at all.
        total = sum(hist) or 1
        # Hue is 0-255 in Pillow. Find the widest contiguous band holding 80%.
        peak = max(range(256), key=lambda i: hist[i])
        acc = hist[peak]
        lo = hi = peak
        while acc < 0.80 * total and (hi - lo) < 255:
            nxt_hi = hist[(hi + 1) % 256]
            nxt_lo = hist[(lo - 1) % 256]
            if nxt_hi >= nxt_lo:
                hi += 1
                acc += nxt_hi
            else:
                lo -= 1
                acc += nxt_lo
        spread = hi - lo
        # Calibrated on real thumbnails: sepia/age-toned scans measured 5, 7,
        # 22, 23; genuine colour photographs measured 36, 130, 140. 30 sits in
        # the gap with margin on both sides, so the gold-costume Colbert shot
        # (our best-performing thumbnail, narrow-hue but truly colour) is kept
        # in colour while every toned scan is neutralised.
        return spread <= 30
    except Exception:
        return False


def _looks_like_line_art(path: str) -> bool:
    """
    Veto for DRAWINGS: silhouettes, fashion plates, cartoons. A 2026-09-24
    thumbnail led with a black silhouette illustration; flat line art has too
    few edges for the print-matter test. What gives it away is tone: a
    photograph is mostly midtones, a drawing is paper and ink. Calibrated on
    that shipped panel (0.036 of pixels in 40-215) against 45 random curated
    pool photos (lowest 0.357). Threshold 0.15 sits with a wide margin.
    """
    try:
        g = Image.open(path).convert('L')
        g.thumbnail((400, 400))
        hist = g.histogram()
        return sum(hist[40:216]) / max(1, sum(hist)) < 0.15
    except Exception:
        return False


def _looks_like_print_matter(path: str) -> bool:
    """
    Content-based veto for ADS, POSTERS and TITLE CARDS reaching thumbnails.
    The filename gate cannot catch these — a magazine ad page scanned as
    "Gloria Swanson 1923.jpg" passes every name check, and exactly that (plus a
    Shanghai Express poster and a title card) shipped on live thumbnails.

    Type and layout spread strong small-scale contrast across MOST of the frame,
    while a photograph of a person concentrates its detail in the subject.
    Measured on the actual shipped junk vs good panels:
      ad page 0.51 · poster 0.54 · title card 1.00
      portraits/figures 0.08–0.38 (worst case: a sequin gown at 0.38)
    0.45 sits between with margin on both sides.
    """
    try:
        g = Image.open(path).convert('L').resize((128, 144))
        e = g.filter(ImageFilter.FIND_EDGES)
        busy = total = 0
        for ty in range(0, 144, 12):
            for tx in range(0, 128, 16):
                m = ImageStat.Stat(e.crop((tx, ty, tx + 16, ty + 12))).mean[0]
                total += 1
                if m > 40:
                    busy += 1
        return (busy / max(total, 1)) > 0.45
    except Exception:
        return False


# Figure/pinup hints — used to pair one FIGURE panel with one FACE panel, the
# contrast that makes the diptych seductive rather than two similar close-ups.
_FIGURE_HINT = re.compile(
    r'\b(swimsuit|bathing|pin-?up|swimwear|beach|pool|leggy|legs|dancer|showgirl|'
    r'chorus|gown|evening dress|stocking|fishnet|shorts|cheesecake|full[- ]length|'
    r'figure|posing|glamour)\b', re.I)

# --- INTIMACY & WARMTH (owner, 2026-10, after the Golden Frame Hollywood study) --
# Their winners are real moments: a kiss, an embrace, a couple dancing, a day
# at the beach, a candlelit table. A thumbnail is now ranked for that warmth
# first -- always a REAL photo that is in the video, never a generated or
# altered one, and never voyeuristic.
_INTIMATE_HINT = [
    (re.compile(r'\b(kiss|kisses|kissing|embrace|embraces|embracing|hug|hugs|hugging|'
                r'romance|romantic|love scene|in love|sweethearts?|honeymoon|wedding|bride|'
                r'newlyweds?|married|husband|wife)\b', re.I), 3.0),
    (re.compile(r'\b(dancing|dances|dance|waltz|tango)\b', re.I), 2.0),
    (re.compile(r'\b(beach|bathing|bathers?|swimsuit|swimwear|pool|seaside|surf|sunbath\w*|'
                r'bathing beauty|bathing beauties)\b', re.I), 2.0),
    (re.compile(r'\b(dinner|supper|candle\w*|nightclub|night club|cocoanut grove|trocadero|'
                r'party|cocktail|champagne|toast)\b', re.I), 1.5),
    (re.compile(r'\b(couple|together|with (?:his|her) (?:wife|husband))\b', re.I), 1.0),
]


def _faces(path: str):
    """Face boxes via OpenCV's bundled Haar cascades (free, local). Returns
    [] when OpenCV isn't installed -- the keyword signal still works."""
    try:
        import cv2
    except Exception:
        return []
    try:
        img = cv2.imread(path, cv2.IMREAD_GRAYSCALE)
        if img is None:
            return []
        s = 700.0 / max(img.shape[:2])
        if s < 1:
            img = cv2.resize(img, None, fx=s, fy=s)
        img = cv2.equalizeHist(img)
        boxes = []
        W = img.shape[1]
        # frontal faces, then profiles facing either way (the profile cascade
        # only knows one direction, so it also runs on the mirrored image):
        # an embrace is two faces turned toward each other
        passes = [('haarcascade_frontalface_default.xml', False, 6),
                  ('haarcascade_profileface.xml', False, 4),
                  ('haarcascade_profileface.xml', True, 4)]
        for name, mirror, neigh in passes:
            cc = cv2.CascadeClassifier(cv2.data.haarcascades + name)
            src = cv2.flip(img, 1) if mirror else img
            found = cc.detectMultiScale(src, scaleFactor=1.1, minNeighbors=neigh,
                                        minSize=(int(W * 0.06),) * 2)
            for (x, y, w, h) in (found if len(found) else []):
                if mirror:
                    x = W - x - w
                # drop a hit that duplicates one already found
                if not any(abs(x - bx) < w * 0.5 and abs(y - by) < h * 0.5 for bx, by, bw, bh in boxes):
                    boxes.append((int(x), int(y), int(w), int(h)))
        return boxes
    except Exception:
        return []


def intimacy_score(path: str, hint: str = '') -> float:
    """How warm and intimate a frame is: caption/filename words for a kiss,
    embrace, dance, beach or evening out, plus two detected faces close
    enough to touch (a kiss or an embrace)."""
    score = sum(w for rx, w in _INTIMATE_HINT if rx.search(hint or ''))
    try:
        import star_data as sd
        if sd.screen_couple(hint):
            score += 1.5          # a named actress and actor together: a screen couple
    except Exception:
        pass
    faces = _faces(path) if getattr(config, 'THUMB_FACE_PROXIMITY', True) else []
    if len(faces) >= 2:
        faces = sorted(faces, key=lambda b: b[2] * b[3], reverse=True)[:2]
        (x1, y1, w1, h1), (x2, y2, w2, h2) = faces
        gap = max(x1, x2) - min(x1 + w1, x2 + w2)          # <0 means overlap
        size = (w1 + w2) / 2.0
        vgap = abs((y1 + h1 / 2) - (y2 + h2 / 2))
        hsep = abs((x1 + w1 / 2) - (x2 + w2 / 2))
        # two people face to face are similar in size, level, and beside
        # each other -- stacked or mismatched boxes are a false detection
        # (a lamp, a pattern) on the same person (calibrated on test frames)
        pair = (max(w1, w2) / max(1, min(w1, w2)) <= 1.6 and vgap < 0.6 * size
                and hsep > 0.4 * size)
        if pair and gap < 0.35 * size:
            score += 2.5                                    # cheek to cheek
        elif pair and gap < 1.5 * size:
            score += 1.0                                    # a couple, side by side
    return score


def _subject_point(img: Image.Image) -> Tuple[float, float]:
    """
    Estimate where the subject's head is, Pillow-only (no OpenCV / no ML).

    In a cover-cropped vintage portrait the head is the most detailed region in
    the upper half of the frame, and it is lighter than the backdrop far more
    often than not. We take the detail (edge) energy in the upper band, weight
    it toward mid/high luminance so hair-vs-backdrop edges don't dominate, and
    return its centroid. Falls back to upper-centre if the image is featureless.
    """
    W, H = img.size
    try:
        g = img.convert('L').resize((96, 54), Image.BILINEAR)
        edges = g.filter(ImageFilter.FIND_EDGES)
        ep = list(edges.getdata())
        lp = list(g.getdata())
        gw, gh = 96, 54
        top = int(gh * 0.72)          # head lives in the upper ~72% after cropping
        sx = sy = tot = 0.0
        for y in range(1, top):
            for x in range(2, gw - 2):   # ignore the frame border columns
                i = y * gw + x
                lum = lp[i]
                # Detail, biased toward brighter (skin/lit) areas.
                wgt = ep[i] * (0.35 + 0.65 * (lum / 255.0))
                sx += x * wgt
                sy += y * wgt
                tot += wgt
        if tot <= 0:
            raise ValueError('no detail')
        cx, cy = sx / tot, sy / tot
        px = (cx / gw) * W
        py = (cy / gh) * H
        # HARD ENVELOPE. Adversarial testing across 25 real pool images showed a
        # pure edge-energy centroid mislocating the subject roughly a quarter of
        # the time (landing on a lace bodice, a pair of shoes, a torso). Because
        # create_thumbnail cover-crops head-safe, the head is *always* in the
        # upper-centre band — so we clamp hard into it and let the centroid only
        # nudge within that band. Wrong-but-plausible beats confidently-wrong,
        # and this cannot fail silently in an ugly way.
        px = min(W * 0.72, max(W * 0.28, px))
        py = min(H * 0.38, max(H * 0.12, py))
        return px, py
    except Exception:
        return W * 0.5, H * 0.26


def _draw_curled_arrow(img: Image.Image,
                       color: Tuple[int, int, int] = (230, 30, 45),
                       stroke: int = 11) -> Image.Image:
    """
    Senior-friendly red pointer (2026-07 redesign, owner request): a BOLD,
    smooth single arc with a large head, red with a white outline so it reads
    instantly against any photo — no thin squiggles. It starts in the upper
    corner opposite the subject's lean and points toward the face/figure
    (upper-center of the cover-cropped frame). Both reference channels use
    this device on nearly every thumbnail.
    """
    THUMB_W, THUMB_H = img.size
    # Target the ACTUAL subject, not a fixed point. Three weeks of live
    # thumbnails showed the old fixed upper-centre target landing on hat brims,
    # foreheads and empty backdrop — an arrow pointing at nothing is worse than
    # no arrow. _subject_point finds the head region from image detail.
    hx, hy = _subject_point(img)
    # Start from the emptier side so the arc crosses background, not the face.
    side = -1 if hx > THUMB_W * 0.5 else 1
    sx = min(THUMB_W - 40.0, max(40.0, hx + side * THUMB_W * 0.34))
    sy = max(30.0, hy - THUMB_H * 0.20)
    # STOP SHORT of the subject. The head estimate is approximate (it can land
    # on hair or a hat brim), and a bold arrow that lands ON the face damages
    # the very thing selling the click. Pulling the head back toward the start
    # makes the arrow GESTURE at the subject instead of covering it — and it
    # stays sensible even when the estimate is off.
    _dx, _dy = sx - hx, sy - hy
    _d = math.hypot(_dx, _dy) or 1.0
    _gap = THUMB_W * 0.11
    tx = hx + (_dx / _d) * _gap
    ty = hy + (_dy / _d) * _gap
    # One gentle arc bowing outward — simple to parse at a glance
    mx, my = (sx + tx) / 2, (sy + ty) / 2
    dx, dy = tx - sx, ty - sy
    dist = math.hypot(dx, dy) or 1
    ctrl_x = mx - (dy / dist) * dist * 0.35 * side
    ctrl_y = my + (dx / dist) * dist * 0.35 * side
    pts = []
    for i in range(33):
        t = i / 32
        bx = (1 - t) ** 2 * sx + 2 * (1 - t) * t * ctrl_x + t ** 2 * tx
        by = (1 - t) ** 2 * sy + 2 * (1 - t) * t * ctrl_y + t ** 2 * ty
        pts.append((bx, by))
    pts[-1] = (tx, ty)

    layer = Image.new('RGBA', img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    ha = math.atan2(pts[-1][1] - pts[-5][1], pts[-1][0] - pts[-5][0])

    def head(size):
        w1 = (tx + size * math.cos(ha + math.radians(152)),
              ty + size * math.sin(ha + math.radians(152)))
        w2 = (tx + size * math.cos(ha - math.radians(152)),
              ty + size * math.sin(ha - math.radians(152)))
        return [pts[-1], w1, w2]

    # White outline pass (wider), then red pass on top → pops on any background
    d.line(pts, fill=(255, 255, 255, 255), width=stroke + 8, joint='curve')
    d.polygon(head(44), fill=(255, 255, 255, 255))
    d.line(pts, fill=color + (255,), width=stroke, joint='curve')
    d.polygon(head(34), fill=color + (255,))

    if img.mode != 'RGBA':
        img = img.convert('RGBA')
    return Image.alpha_composite(img, layer).convert('RGB')


def _cover_crop(img: Image.Image, w: int, h: int, top_bias: float) -> Image.Image:
    """Scale-to-cover then crop to w x h, biasing the vertical window upward (faces)."""
    ow, oh = img.size
    scale = max(w / ow, h / oh)
    nw, nh = int(ow * scale), int(oh * scale)
    img = img.resize((nw, nh), Image.LANCZOS)
    left = (nw - w) // 2
    top = int((nh - h) * top_bias)
    return img.crop((left, top, left + w, top + h))


def _grade(img: Image.Image, greyscale: bool = False) -> Image.Image:
    """
    2026-07 REGRADE — measured against the reference channels' live thumbnails:
    they average saturation 13 and colour-cast ~0, i.e. clean NEUTRAL
    black-and-white with a wide tonal range. Our previous grade sepia-colorized
    every photo (measured saturation 128, warm cast +58), which made the whole
    channel grid read as one muddy yellow smear and is the single biggest visual
    gap vs the competitors.

    New behaviour:
      • Genuinely COLOUR originals keep their colour (our best-performing
        thumbnail was a real colour photo) — but the artificial warm tint is
        gone and any yellow cast is neutralised.
      • Everything else → clean neutral B&W: autocontrast to recover faded
        scans, a gentle S-curve for punch, mild sharpening.
      • NEVER adds a sepia/warm tint. `greyscale` now only forces B&W on a
        colour source; the tinting path is retired.
    """
    if img.mode != 'RGB':
        img = img.convert('RGB')

    # A sepia/age-toned scan is monochrome wearing a tint — treat it as B&W, or
    # the muddy yellow look we set out to remove survives untouched.
    is_colour = not _is_low_saturation(img) and not _is_toned_monochrome(img)

    # 2026-08 VIBRANCY pass (owner: recent thumbnails "too dull" — CTR fell even
    # as watch time rose). The neutral regrade overshot into flat. Punch it up:
    if is_colour and not greyscale:
        # Real colour photo: neutralise the age cast, then push it VIVID —
        # rich saturation, bright, contrasty. Colour frames are the channel's
        # best performers; make them sing.
        img = _neutralise_cast(img)
        img = ImageOps.autocontrast(img, cutoff=(1, 1))
        img = ImageEnhance.Color(img).enhance(1.38)
        img = ImageEnhance.Contrast(img).enhance(1.20)
        img = ImageEnhance.Brightness(img).enhance(1.06)
    else:
        # B&W scan → DRAMATIC monochrome, not flat grey: hard autocontrast,
        # deep S-curve (rich blacks, luminous highlights), slight lift. This is
        # what the winners' B&W actually looks like — punchy, not passive.
        g = img.convert('L')
        g = ImageOps.autocontrast(g, cutoff=(2, 1))
        g = g.point(_SCURVE_DEEP)
        g = ImageEnhance.Brightness(g).enhance(1.05)
        img = g.convert('RGB')
        warmth = float(getattr(config, 'THUMB_WARMTH', 0.0))
        if warmth > 0:
            # 2026-10 (owner: "nostalgic warmth"): a SUBTLE warm tone over the
            # B&W -- a fraction of a sepia toning, not the July muddy-yellow
            # cast (sat 128) that the regrade above removed.
            toned = ImageOps.colorize(g, black=(18, 12, 6), mid=(140, 120, 96),
                                      white=(255, 247, 230))
            img = Image.blend(img, toned, min(warmth, 1.0))

    return ImageEnhance.Sharpness(img).enhance(1.35)


# Gentle S-curve: richer blacks and brighter highlights without clipping detail.
_SCURVE = [max(0, min(255, int(255 * (0.5 - 0.5 * math.cos(math.pi * (i / 255.0)) ** 1.0)
                              * 0.22 + i * 0.78))) for i in range(256)]
# Deep S-curve for the vibrancy grade: 40% curve weight — dramatic contrast,
# rich blacks, luminous highlights (still monotonic, no clipping plateaus).
_SCURVE_DEEP = [max(0, min(255, int(255 * (0.5 - 0.5 * math.cos(math.pi * (i / 255.0)))
                                   * 0.40 + i * 0.60))) for i in range(256)]


def _neutralise_cast(img: Image.Image) -> Image.Image:
    """Grey-world white balance — removes the yellow/orange cast typical of aged
    colour stock so colour thumbnails read clean rather than dingy."""
    stat = ImageStat.Stat(img)
    r, g, b = stat.mean
    grey = (r + g + b) / 3.0 or 1.0
    # Correct only partially (0.7) so the photo keeps its period character.
    def lut(mean):
        f = 1.0 + 0.7 * ((grey / (mean or 1.0)) - 1.0)
        return [max(0, min(255, int(i * f))) for i in range(256)]
    return Image.merge('RGB', [
        ch.point(lut(m)) for ch, m in zip(img.split(), (r, g, b))
    ])


def _apply_vignette(img: Image.Image) -> Image.Image:
    """
    Soft edge darkening to focus the eye inward.

    FIXED 2026-07: the previous implementation drew vertical edge lines and then
    horizontal edge lines into the SAME RGBA layer. ImageDraw replaces alpha
    rather than combining it, so the horizontal pass wiped out the vertical
    pass wherever they overlapped. Reproduced on flat grey: a hard 43-level
    seam at y=depth and y=h-depth, and corners no darker than edge midpoints —
    i.e. every thumbnail shipped with two full-width bands across it, which at
    grid size read as a half-loaded image.

    Now the two ramps are built as separate 8-bit masks and MULTIPLIED, giving a
    smooth, corner-weighted falloff with no seams.
    """
    w, h = img.size
    # mx 70 → 42 (2026-08 vibrancy pass): the heavy edge darkening was part of
    # why tiles read dull at grid size; keep just enough falloff to focus.
    depth, mx = min(200, w // 3), 42

    def ramp(n: int, size: int) -> List[int]:
        # 255 in the interior, easing down to (255-mx) at the very edge.
        out = [255] * size
        for i in range(min(n, size)):
            a = int(mx * (1 - i / float(n)) ** 2.2)
            out[i] = 255 - a
            out[size - 1 - i] = 255 - a
        return out

    col = ramp(depth, w)
    row = ramp(depth, h)
    hmask = Image.new('L', (w, h))
    hmask.putdata(col * h)                       # horizontal falloff
    vmask = Image.new('L', (w, h))
    vrow = []
    for y in range(h):
        vrow.extend([row[y]] * w)                # vertical falloff
    vmask.putdata(vrow)
    mask = ImageChops.multiply(hmask, vmask)     # corners get both → darkest

    black = Image.new('RGB', (w, h), (0, 0, 0))
    return Image.composite(img.convert('RGB'), black, mask)


def _apply_frame(img: Image.Image) -> Image.Image:
    """Thin warm-gold border + small AAP corner monogram (brand signature)."""
    if not getattr(config, 'THUMB_ENABLE_FRAME', True):
        return img
    w, h = img.size
    draw = ImageDraw.Draw(img)
    for i in range(6):
        draw.rectangle([i, i, w - 1 - i, h - 1 - i], outline=_GOLD)
    cx, cy, r = 64, 62, 34
    mono = Image.new('RGBA', (w, h), (0, 0, 0, 0))
    md = ImageDraw.Draw(mono)
    md.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(0, 0, 0, 90), outline=_GOLD + (220,), width=2)
    fm = _load_font(26)
    bb = md.textbbox((0, 0), "AAP", font=fm)
    md.text((cx - (bb[2] - bb[0]) / 2, cy - (bb[3] - bb[1]) / 2 - 3), "AAP", font=fm, fill=_GOLD + (235,))
    return Image.alpha_composite(img.convert('RGBA'), mono).convert('RGB')


def _draw_word(img: Image.Image, word: str, text_color: str) -> Image.Image:
    """Optional single elegant ALL-CAPS word low in the frame (off by default)."""
    w, h = img.size
    grad = Image.new('RGBA', (w, h), (0, 0, 0, 0))
    gd = ImageDraw.Draw(grad)
    gs = int(h * 0.55)
    for y in range(gs, h):
        a = int(190 * (((y - gs) / (h - gs)) ** 1.5))
        gd.line([(0, y), (w, y)], fill=(0, 0, 0, a))
    img = Image.alpha_composite(img.convert('RGBA'), grad).convert('RGB')
    draw = ImageDraw.Draw(img)
    word = word.upper().split('\n')[0]
    f = _load_font(74)
    bb = draw.textbbox((0, 0), word, font=f)
    x = (w - (bb[2] - bb[0])) // 2
    y = h - 74 - 50
    for off in [5, 4, 3, 2]:
        for dx, dy in [(-off, 0), (off, 0), (0, -off), (0, off),
                       (-off, -off), (off, off), (-off, off), (off, -off)]:
            draw.text((x + dx, y + dy), word, font=f, fill='black')
    draw.text((x, y), word, font=f, fill=text_color)
    return img


def poster_text(metadata: Dict, title: str):
    """(headline, subline) for the poster-style thumbnail: what the video is,
    in two or three big words, and its decade span. Built only from facts the
    video keeps (its star, theme, everyday share, decade range)."""
    import re as _re
    star = (metadata.get('focus_star') or '').strip()
    tk = (metadata.get('theme_key') or '').strip()
    imgs = metadata.get('images', [])
    m = _re.search(r'\((\d{4}s?)\s*(?:[-\u2013]|to)\s*(\d{4}s?)\)', title or '')
    sub = f"{m.group(1)} \u2013 {m.group(2)}" if m else ''
    if star:
        return star.upper(), sub or 'RARE PHOTOS'
    if tk:
        return {'couples': 'SCREEN COUPLES', 'beach': 'BATHING BEAUTIES'}.get(
            tk, tk.replace('_', ' ').upper()), sub
    if imgs and sum(1 for i in imgs if i.get('everyday')) >= 0.15 * len(imgs):
        return 'ICONS & EVERYDAY LIFE', sub
    seed = sum(map(ord, title or ''))
    # nostalgic, golden-age wording (owner, 2026-12-04); recent ones are skipped
    pool = ['GOLDEN ERA ICONS', 'HOLLYWOOD GLAMOUR', 'TIMELESS ELEGANCE', 'THE GOLDEN AGE',
            'SILVER SCREEN LEGENDS', 'VINTAGE BEAUTIES', 'OLD HOLLYWOOD MAGIC',
            'GLAMOUR OF YESTERYEAR', 'STARS OF THE PAST', 'LEGENDS OF THE SCREEN']
    return pool[seed % len(pool)], sub


# Poster colour schemes, matched to the photo so the lettering looks designed
# for it: (headline, second line, outline, ribbon, ribbon text).
_PALETTES = {
    'mono':  ((242, 193, 78), (250, 236, 200), (20, 10, 2), (140, 22, 26), (255, 246, 228)),
    'warm':  ((250, 222, 160), (255, 244, 222), (38, 14, 6), (110, 18, 34), (255, 240, 220)),
    'cool':  ((236, 214, 160), (246, 240, 226), (10, 16, 32), (22, 44, 86), (240, 232, 210)),
    'rose':  ((244, 200, 176), (255, 240, 232), (40, 12, 20), (128, 34, 64), (255, 238, 230)),
}


def _palette_for(img: Image.Image):
    """Pick a scheme from the photo's own colour: black-and-white gets classic
    gold and deep red; warm photos cream and burgundy; cool photos champagne
    and navy; pink/rose tones rose gold and plum."""
    w, h = img.size
    small = img.convert('RGB').crop((0, 0, w, int(h * 0.6))).resize((64, 22))   # above the ribbon
    hsv = small.convert('HSV')
    px = list(hsv.getdata())
    sat = sum(p[1] for p in px) / len(px)
    if sat < 28:
        return _PALETTES['mono']
    colored = [p for p in px if p[1] > 40 and p[2] > 40]
    if not colored:
        return _PALETTES['mono']
    hues = [p[0] * 360 / 255 for p in colored]
    rose = sum(1 for h in hues if h >= 300 or h < 12) / len(hues)
    warm = sum(1 for h in hues if 12 <= h < 70) / len(hues)
    cool = sum(1 for h in hues if 150 <= h < 260) / len(hues)
    if cool > max(warm, rose):
        return _PALETTES['cool']
    if rose > warm:
        return _PALETTES['rose']
    return _PALETTES['warm']


def add_poster_text(path: str, headline: str, sub: str = '') -> None:
    """Poster-style lettering, the standard on every competitor thumbnail:
    a big gold serif headline with a heavy dark outline over a dark ribbon in
    the lower third (faces sit in the upper half), the decade span in a
    small red ribbon beneath."""
    img = Image.open(path).convert('RGB')
    W, H = img.size
    fpath = getattr(config, 'SERIF_FONT_FILE', None)

    def font(sz):
        try:
            return ImageFont.truetype(fpath, sz) if fpath else _load_font(sz)
        except (IOError, OSError):
            return _load_font(sz)
    d = ImageDraw.Draw(img)
    words = headline.split()
    lines = [headline]
    size = 104
    while size > 56 and d.textlength(headline, font=font(size)) > W * 0.86:
        size -= 6
    if d.textlength(headline, font=font(size)) > W * 0.86 and len(words) > 1:
        half = (len(words) + 1) // 2
        lines = [' '.join(words[:half]), ' '.join(words[half:])]
        size = 100
        while size > 56 and max(d.textlength(l, font=font(size)) for l in lines) > W * 0.86:
            size -= 6
    f = font(size)
    lh = int(size * 1.05)
    sub_f = font(40)
    block_h = lh * len(lines) + (58 if sub else 0)
    y0 = H - block_h - 46
    rib = Image.new('RGBA', (W, H), (0, 0, 0, 0))
    rd = ImageDraw.Draw(rib)
    for y in range(max(0, y0 - 40), H):
        a = int(200 * min(1.0, (y - (y0 - 40)) / 70))
        rd.line([(0, y), (W, y)], fill=(12, 8, 4, a))
    img = Image.alpha_composite(img.convert('RGBA'), rib).convert('RGB')
    d = ImageDraw.Draw(img)
    gold, cream, edge, ribbon, ribbon_text = _palette_for(img)
    for i, ln in enumerate(lines):
        tw = d.textlength(ln, font=f)
        d.text(((W - tw) / 2, y0 + i * lh), ln, font=f, fill=gold if i == 0 else cream,
               stroke_width=max(4, size // 14), stroke_fill=edge)
    if sub:
        tw = d.textlength(sub, font=sub_f)
        bx0, by0 = (W - tw) / 2 - 22, y0 + lh * len(lines) + 6
        d.rectangle([bx0, by0, bx0 + tw + 44, by0 + 50], fill=ribbon)
        d.text(((W - tw) / 2, by0 + 3), sub, font=sub_f, fill=ribbon_text)
    img.save(path, 'JPEG', quality=95)


def _smart_cover_crop(img: Image.Image, w: int, h: int, image_path: Optional[str] = None,
                      top_bias: float = 0.14) -> Image.Image:
    """Scale-to-cover then crop to w x h, using OpenCV face detection when
    available so faces land cleanly in the upper third with guaranteed headroom
    (never clipping skulls/hairlines on 16:9 TV thumbnails)."""
    ow, oh = img.size
    scale = max(w / ow, h / oh)
    nw, nh = int(round(ow * scale)), int(round(oh * scale))
    resized = img.resize((nw, nh), Image.LANCZOS)

    left = (nw - w) // 2
    top = int((nh - h) * top_bias)

    if image_path and os.path.exists(image_path):
        try:
            faces = _faces(image_path)
            if faces:
                # _faces() runs on max-side=700 grayscale; map back to resized coords
                det_scale = 700.0 / max(ow, oh) if max(ow, oh) > 700 else 1.0
                to_resized = scale / det_scale
                # Prefer largest prominent face in the upper 70% of the image
                best_f = max(faces, key=lambda b: b[2] * b[3] * (1.2 if b[1] < (oh * det_scale * 0.55) else 0.8))
                fx, fy, fw, fh = [v * to_resized for v in best_f]
                # Give ~55% of face height as headroom above the face box (hair/hat)
                desired_top = fy - fh * 0.55
                top = int(max(0, min(nh - h, desired_top)))
                if nw > w:
                    desired_left = (fx + fw / 2.0) - (w / 2.0)
                    left = int(max(0, min(nw - w, desired_left)))
        except Exception:
            pass

    top = max(0, min(nh - h, top))
    left = max(0, min(nw - w, left))
    return resized.crop((left, top, left + w, top + h))


def _is_true_color(path: str) -> bool:
    """True when `path` is genuine color photography (not B&W or sepia-toned)."""
    try:
        with Image.open(path) as im:
            rgb = im.convert('RGB')
            rgb.thumbnail((256, 256))
            return not _is_low_saturation(rgb) and not _is_toned_monochrome(rgb)
    except Exception:
        return False


def _rank_hero_candidates(paths: List[str], hints: Optional[List[str]] = None,
                          focus: str = '') -> List[Tuple[float, str, str]]:
    """Rank clean thumbnail candidates for 55-inch TV stopping power:
    real vivid color + high warmth/glamour + clear face + clean framing,
    vetoing print-matter, drawings, minors, and unsafe frames."""
    ranked: List[Tuple[float, str, str]] = []
    fl = (focus or '').strip().lower()
    fl_last = fl.split()[-1] if fl else ''
    for i, p in enumerate(paths[:10]):
        try:
            if _looks_like_print_matter(p) or _looks_like_line_art(p):
                continue
            hint = (hints[i] if hints and i < len(hints) else '') or ''
            key = ' '.join(hint.lower().split()[:2])
            vision_bonus = 0.0
            if getattr(config, 'GEMINI_API_KEY', None):
                from gemini_generator import vision_check, vision_reject
                res = vision_check(p)
                if vision_reject(res):
                    print(f"  thumbnail vision veto ({vision_reject(res)}): {os.path.basename(p)}")
                    continue
                if res:
                    vision_bonus = (res.get('warmth', 5.0) * 0.35) + (res.get('quality', 5.0) * 0.25)
            color_bonus = 2.2 if _is_true_color(p) else 0.0
            intim = intimacy_score(p, hint) if getattr(config, 'THUMB_INTIMACY', True) else 0.0
            fig_bonus = 1.0 if _FIGURE_HINT.search(hint) else 0.0
            fscore = min(4.0, _frame_score(p))
            with Image.open(p) as im:
                ow, oh = im.size
            aspect = oh / max(ow, 1)
            # Moderate portraits & landscape glamour fill 16:9 TV tiles cleanly
            aspect_bonus = 0.8 if aspect <= 1.45 else (-0.4 if aspect > 1.75 else 0.2)
            star_bonus = 2.5 if (fl and (fl in hint.lower() or (fl_last and fl_last in hint.lower()))) else 0.0
            total = star_bonus + color_bonus + vision_bonus + intim + fig_bonus + aspect_bonus + fscore
            ranked.append((total, p, key))
        except Exception:
            continue
    ranked.sort(key=lambda t: t[0], reverse=True)
    return ranked


def create_thumbnail(image_path: str, output_path: str,
                     title_text: str = None, text_color: str = '#F4D67A') -> str:
    """
    Single FULL-FRAME subject thumbnail using OpenCV face-aware smart crop
    so faces sit cleanly in the upper third (2x larger on living-room TVs,
    never clipping skulls/hairlines). Feed it the ORIGINAL photo, not the
    pillarboxed video canvas.
    """
    THUMB_W, THUMB_H = 1280, 720
    with Image.open(image_path) as im:
        img = im.convert('RGB')
        ow, oh = img.size
        aspect = oh / max(ow, 1)
        if aspect >= 1.45:
            bias = 0.05
        elif aspect >= 1.0:
            bias = 0.12
        else:
            bias = 0.35
        img = _smart_cover_crop(img, THUMB_W, THUMB_H, image_path=image_path, top_bias=bias)
        img = _grade(img, random.random() < getattr(config, 'THUMB_GREYSCALE_RATIO', 0.0))
        img = _apply_vignette(img)
        if getattr(config, 'THUMB_ENABLE_TEXT', False) and title_text:
            img = _draw_word(img, getattr(config, 'THUMB_TEXT_WORD', None) or title_text, text_color)
        img = _apply_frame(img)
        if getattr(config, 'THUMB_ENABLE_ARROW', False):
            img = _draw_curled_arrow(img)
        img.save(output_path, 'JPEG', quality=95)
    return output_path


def _frame_score(path: str) -> float:
    """
    Rank a thumbnail candidate by how much it looks like a clean PORTRAIT
    (a subject over a plainer background) rather than a cluttered environmental
    scene. Plain edge-variance was fooled by clutter — a bookshelf/office or a
    street scene has detail everywhere and scored HIGH, so the picker once put a
    library shot on the thumbnail. Instead we score SUBJECT-vs-BACKGROUND
    structure:
      • ratio  = central edge detail / surrounding edge detail
                 (a portrait's detail is concentrated on the face; a scene's is
                  spread across the whole frame)
      • smooth = fraction of the centre that is calm (skin / studio backdrop);
                 a face has a big smooth region, a bookshelf/street does not
      • exposure favours a well-lit mid-tone subject
    Validated to separate faces from hallway/street/magazine frames ~2×.
    Pillow-only (no OpenCV) so it runs on the slim Railway image.
    """
    from PIL import ImageFilter, ImageStat
    with Image.open(path) as im:
        g = im.convert('L')
        g.thumbnail((600, 600))
        w, h = g.size
        box = (int(w * 0.28), int(h * 0.10), int(w * 0.72), int(h * 0.92))
        edges = g.filter(ImageFilter.FIND_EDGES)
        center = g.crop(box)
        center_edges = center.filter(ImageFilter.FIND_EDGES)
        ce = ImageStat.Stat(center_edges).var[0]
        iv = ImageStat.Stat(edges.crop(box)).var[0]
        fv = ImageStat.Stat(edges).var[0]
        ai = (box[2] - box[0]) * (box[3] - box[1])
        af = w * h
        border = max(1.0, (fv * af - iv * ai) / max(1, af - ai))
        ratio = ce / border
        hist = center_edges.histogram()            # mode 'L' → 256 bins
        total = sum(hist) or 1
        smooth = sum(hist[:12]) / total            # calm (low-edge) fraction
        mean = ImageStat.Stat(center).mean[0]
        exposure = 1.0 - min(abs(mean - 130) / 130.0, 1.0)

        # smooth**2 used to be a straight multiplier, which REWARDED emptiness —
        # a near-blank frame scored highest, and that is how a "The Palm Beach
        # Story" title card (large calm areas of lettering on a calm ground) beat
        # real portraits onto a live thumbnail. Smoothness is now a bounded
        # bonus for clean backdrops, and a frame with almost no detail is
        # penalised rather than promoted.
        smooth_bonus = min(smooth, 0.80)
        detail = min(ce / 400.0, 1.0)              # real subject detail present?
        if detail < 0.05:                          # essentially featureless
            return 0.0
        return ratio * (0.35 + 0.65 * smooth_bonus) * detail * (0.5 + 0.5 * exposure)


def _pick_split_pair(paths: List[str], names: Optional[List[str]] = None) -> List[str]:
    """
    Pick the 2 candidate frames for the diptych.

    2026-08 (owner: "more seductive"): the ideal pair is one FIGURE shot
    (gown/swimsuit/full-length glamour) beside one FACE shot — the contrast is
    what makes the tile arresting; two similar close-ups read as filler. So:
    ads/posters/title cards are vetoed by CONTENT (the filename gate missed a
    scanned ad page, a poster and a title card that all shipped live), then the
    best figure-hinted frame takes one panel if one exists, and the best
    remaining DIFFERENT-subject frame takes the other.
    """
    scored = []
    intimate = {}
    for i, p in enumerate(paths[:8]):
        try:
            if _looks_like_print_matter(p) or _looks_like_line_art(p):
                continue
            hint = (names[i] if names and i < len(names) else '') or ''
            key = ' '.join(hint.lower().split()[:2])  # subject fingerprint
            figure = bool(_FIGURE_HINT.search(hint))
            intimate[p] = intimacy_score(p, hint) if getattr(config, 'THUMB_INTIMACY', False) else 0.0
            if getattr(config, 'GEMINI_API_KEY', None):
                # second pair of eyes: veto, and a better read of warmth
                from gemini_generator import vision_check, vision_reject
                res = vision_check(p)
                if vision_reject(res):
                    print(f"  thumbnail vision veto ({vision_reject(res)}): {os.path.basename(p)}")
                    continue
                if res:
                    intimate[p] = max(intimate[p], res['warmth'] / 2.5)
            scored.append((_frame_score(p), p, key, figure))
        except Exception:
            continue
    if len(scored) < 2:
        # Not enough clean frames — fall back to the raw list rather than fail.
        return [p for _, p, _, _ in scored] or paths[:2]
    scored.sort(key=lambda t: t[0], reverse=True)

    # 2026-10: the warmest real moment (a kiss, an embrace, a dance, a beach
    # day) leads the diptych; a different warm frame takes the other panel.
    if any(v >= 2.0 for v in intimate.values()):
        scored.sort(key=lambda t: (intimate.get(t[1], 0.0), t[0]), reverse=True)
        first = scored[0]
        rest = [s for s in scored[1:] if not s[2] or s[2] != first[2]] or scored[1:]
        print(f"  Diptych by intimacy: {[(os.path.basename(s[1]), round(intimate.get(s[1], 0), 1)) for s in scored[:4]]}")
        return [first[1], rest[0][1]]

    figures = [s for s in scored if s[3]]
    if figures:
        first = figures[0]                       # best figure shot leads
        rest = [s for s in scored if s is not first]
    else:
        first = scored[0]
        rest = scored[1:]
    second = next((s for s in rest if not s[2] or s[2] != first[2]),
                  rest[0] if rest else first)
    return [first[1], second[1]]


def create_split_thumbnail(image_paths: List[str], output_path: str) -> str:
    """
    Old-World-Photos-style diptych: TWO real compilation frames split down the
    middle, each graded, with a thin gold center divider + the brand frame. No
    text — the seductive vintage faces carry the click.
    """
    THUMB_W, THUMB_H = 1280, 720
    half = THUMB_W // 2
    greyscale = random.random() < getattr(config, 'THUMB_GREYSCALE_RATIO', 0.0)
    canvas = Image.new('RGB', (THUMB_W, THUMB_H), (10, 8, 6))
    for i, p in enumerate(image_paths[:2]):
        with Image.open(p) as im:
            sub = im.convert('RGB')
            ow, oh = sub.size
            aspect = oh / max(ow, 1)
            # The panel is 640x720 (aspect 1.125), close to portrait, so tall
            # sources survive well — but a FULL-LENGTH figure shot still needs a
            # near-top crop or the gown becomes a headless torso. Head-safe
            # bias by source shape (mirrors create_thumbnail's fix).
            if aspect >= 1.60:
                bias = 0.04     # full-length: head at top, figure below
            elif aspect > 1.0:
                bias = 0.22     # portrait: whole head + shoulders
            else:
                bias = 0.42     # landscape: centre-ish
            sub = _smart_cover_crop(sub, half, THUMB_H, image_path=p, top_bias=bias)
            sub = _grade(sub, greyscale)
            canvas.paste(sub, (i * half, 0))
    canvas = _apply_vignette(canvas)
    if getattr(config, 'THUMB_ENABLE_FRAME', False):
        # thin gold center divider + outer brand frame
        ImageDraw.Draw(canvas).rectangle([half - 4, 0, half + 4, THUMB_H], fill=_GOLD)
        canvas = _apply_frame(canvas)
    else:
        # clean subtle dark hairline divider (borderless editorial look)
        ImageDraw.Draw(canvas).rectangle([half - 2, 0, half + 2, THUMB_H], fill=(16, 14, 12))
    if getattr(config, 'THUMB_ENABLE_ARROW', False):
        canvas = _draw_curled_arrow(canvas)
    canvas.save(output_path, 'JPEG', quality=95)
    return output_path


def _apply_classic_2024_red_pink_overlay(canvas: Image.Image,
                                         vol_num: Optional[int] = None,
                                         photo_count: Optional[int] = None) -> Image.Image:
    """
    2024 AAP Revival Overlay (2026-12-28 owner direction):
    Striking DARK RED (#8C0622 / #B50D32) & VIBRANT HOT PINK (#FF2B7A / #FF6BAA)
    accents inspired directly by AAP's 51K/41K/15K-view 2024 hits:
      1. Subtle crimson-rose corner glow & crisp dark-red/pink outer border.
      2. Signature bottom-left jagged/angled dark-red + pink brush-stroke banner
         with bold crisp white 'Actress, Actor & Pinups' lettering.
      3. High-contrast dark-red & hot-pink 'VOL. XX' badge (+ photo count chip)
         in the top-right corner so numerics pop immediately at mobile & TV size.
    """
    W, H = canvas.size
    DARK_RED = (138, 8, 34)
    CRIMSON = (186, 12, 48)
    HOT_PINK = (255, 43, 122)
    SOFT_PINK = (255, 168, 206)
    DEEP_WINE = (48, 4, 18)

    base = canvas.convert('RGBA')

    # 1) Subtle dark-red/rose glow along the bottom & outer edges so panels pop
    glow = Image.new('RGBA', (W, H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    band_top = int(H * 0.72)
    for y in range(band_top, H):
        t = (y - band_top) / max(1, H - band_top)
        a = int(165 * (t ** 1.45))
        r = int(42 + 46 * t)
        g = int(4 + 4 * t)
        b = int(18 + 20 * t)
        gd.line([(0, y), (W, y)], fill=(r, g, b, a))
    base = Image.alpha_composite(base, glow)

    # 2) Crisp outer double frame: dark-red outer stroke + luminous hot-pink inner hairline
    ov = Image.new('RGBA', (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)
    for i in range(8):
        d.rectangle([i, i, W - 1 - i, H - 1 - i], outline=DARK_RED + (255,))
    for i in range(8, 12):
        d.rectangle([i, i, W - 1 - i, H - 1 - i], outline=HOT_PINK + (235,))

    # 3) Bottom-left striking jagged brush-stroke ribbon (dark red + hot pink highlight)
    # Directly evolves the 2024 51K/41K-view brush stroke into a sharper dark-red & pink signature
    bx0, by0 = 18, H - 128
    bx1, by1 = 620, H - 30
    # Outer deep-wine shadow
    shadow_poly = [
        (bx0 + 6, by0 + 18), (bx1 + 14, by0 + 2), (bx1 - 12, by0 + 26),
        (bx1 + 26, by0 + 44), (bx1 - 8, by0 + 68), (bx1 + 8, by1 - 6),
        (bx0 + 16, by1 + 10), (bx0 - 2, by1 - 24),
    ]
    d.polygon(shadow_poly, fill=DEEP_WINE + (215,))
    # Main dark-red brush body
    red_poly = [
        (bx0, by0 + 12), (bx1 + 6, by0 - 6), (bx1 - 22, by0 + 16),
        (bx1 + 18, by0 + 36), (bx1 - 14, by0 + 58), (bx1, by1 - 12),
        (bx0 + 10, by1 + 4), (bx0 - 6, by1 - 28),
    ]
    d.polygon(red_poly, fill=CRIMSON + (248,))
    # Vibrant hot-pink upper & lower slash accents along the brush stroke
    pink_top = [
        (bx0 + 6, by0 + 12), (bx1 - 14, by0 - 4), (bx1 - 26, by0 + 7),
        (bx0 + 10, by0 + 22),
    ]
    pink_bot = [
        (bx0 + 16, by1 - 10), (bx1 - 24, by1 - 22), (bx1 - 10, by1 - 12),
        (bx0 + 12, by1 + 2),
    ]
    d.polygon(pink_top, fill=HOT_PINK + (245,))
    d.polygon(pink_bot, fill=HOT_PINK + (230,))

    # Crisp italic-serif or bold brand text inside the brush stroke
    brand_font_path = None
    try:
        brand_font_path = config._italic_font()
    except Exception:
        brand_font_path = getattr(config, 'SERIF_FONT_FILE', None)

    def _font(sz: int, italic: bool = False):
        fp = brand_font_path if italic else getattr(config, 'CAPTION_FONT_FILE', None)
        if fp and os.path.exists(fp):
            try:
                return ImageFont.truetype(fp, sz)
            except (IOError, OSError):
                pass
        return _load_font(sz)

    brand_txt = "Actress, Actor & Pinups"
    bf = _font(44, italic=True)
    # Keep comfortably inside the brush body
    while bf.size > 30 and d.textlength(brand_txt, font=bf) > (bx1 - bx0 - 58):
        bf = _font(bf.size - 2, italic=True)
    tx = bx0 + 28
    ty = by0 + 24
    d.text((tx + 3, ty + 3), brand_txt, font=bf, fill=(18, 2, 8, 235))
    d.text((tx, ty), brand_txt, font=bf, fill=(255, 245, 250, 255),
           stroke_width=3, stroke_fill=DEEP_WINE + (255,))

    # 4) Compact eyebrow chip above bottom-left ribbon ("80 CLASSIC PHOTOS") so faces stay 100% clear
    if photo_count and int(photo_count) >= 20:
        sub_txt = f"{int(photo_count)} CLASSIC PHOTOS"
        sf = _font(24, italic=False)
        sw = d.textlength(sub_txt, font=sf)
        sx0 = bx0 + 10
        sx1 = int(sx0 + sw + 28)
        sy1 = by0 - 2
        sy0 = sy1 - 36
        d.rounded_rectangle([sx0, sy0, sx1, sy1], radius=8,
                            fill=(32, 4, 16, 232), outline=HOT_PINK + (245,), width=2)
        d.text((sx0 + 14, sy0 + 4), sub_txt, font=sf, fill=SOFT_PINK + (255,))

    # 5) Sleek, compact Top-Right VOL. XX badge (dark red fill + hot pink glow rim)
    if vol_num:
        vol_txt = f"VOL. {int(vol_num)}"
        vf = _font(42, italic=False)
        vw = d.textlength(vol_txt, font=vf)
        pad_x, pad_y = 20, 10
        rx1 = W - 22
        rx0 = int(rx1 - vw - pad_x * 2)
        ry0 = 20
        ry1 = ry0 + 42 + pad_y * 2
        # Drop shadow
        d.rounded_rectangle([rx0 + 4, ry0 + 4, rx1 + 4, ry1 + 4], radius=14, fill=(12, 2, 8, 195))
        # Dark-red pill with vibrant hot-pink outer border
        d.rounded_rectangle([rx0, ry0, rx1, ry1], radius=14,
                            fill=DARK_RED + (245,), outline=HOT_PINK + (255,), width=4)
        # Subtle inner pink top sheen line
        d.line([(rx0 + 14, ry0 + 6), (rx1 - 14, ry0 + 6)], fill=SOFT_PINK + (175,), width=2)
        d.text((rx0 + pad_x, ry0 + pad_y - 3), vol_txt, font=vf, fill=(255, 255, 255, 255),
               stroke_width=2, stroke_fill=DEEP_WINE + (255,))

    return Image.alpha_composite(base, ov).convert('RGB')


def create_classic_2024_thumbnail(image_paths: List[str], output_path: str,
                                  vol_num: Optional[int] = None,
                                  photo_count: Optional[int] = None) -> str:
    """
    2024 Breakout Revival Thumbnail (2026-12-28 owner direction):
    Side-by-side 3-panel triptych (or 2-panel diptych / single hero) of crisp,
    face-aware smart-cropped vintage actress portraits separated by dark-red &
    hot-pink hairlines, topped with the dark-red/pink brush banner & VOL. XX badge.
    """
    THUMB_W, THUMB_H = 1280, 720
    paths = [p for p in (image_paths or []) if p and os.path.exists(p)][:3]
    if not paths:
        raise ValueError("No valid images for classic_2024 thumbnail")

    n = len(paths)
    greyscale = random.random() < getattr(config, 'THUMB_GREYSCALE_RATIO', 0.0)
    canvas = Image.new('RGB', (THUMB_W, THUMB_H), (18, 4, 10))
    panel_w = THUMB_W // n

    for i, p in enumerate(paths):
        pw = (THUMB_W - panel_w * (n - 1)) if i == n - 1 else panel_w
        with Image.open(p) as im:
            sub = im.convert('RGB')
            ow, oh = sub.size
            aspect = oh / max(ow, 1)
            if aspect >= 1.55:
                bias = 0.05
            elif aspect >= 1.0:
                bias = 0.16
            else:
                bias = 0.34
            sub = _smart_cover_crop(sub, pw, THUMB_H, image_path=p, top_bias=bias)
            sub = _grade(sub, greyscale)
            canvas.paste(sub, (i * panel_w, 0))

    canvas = _apply_vignette(canvas)

    # Dark-red & hot-pink slender panel dividers between panels
    if n >= 2:
        dr = ImageDraw.Draw(canvas)
        for k in range(1, n):
            x = k * panel_w
            dr.rectangle([x - 4, 0, x + 4, THUMB_H], fill=(138, 8, 34))
            dr.rectangle([x - 1, 0, x + 1, THUMB_H], fill=(255, 58, 136))

    canvas = _apply_classic_2024_red_pink_overlay(canvas, vol_num=vol_num, photo_count=photo_count)
    canvas.save(output_path, 'JPEG', quality=95)
    return output_path


def generate_thumbnail_and_title(metadata_path: str) -> Dict:
    """Generate thumbnail + title from a video metadata file."""
    with open(metadata_path, 'r', encoding='utf-8') as f:
        metadata = json.load(f)

    # Title/packaging via Gemini, fall back to the shared builder
    gemini_result = None
    try:
        if not getattr(config, 'GEMINI_TITLES', False):
            # 2026-10: titles come from the history/theme templates (they
            # only promise what the video shows); Gemini is used for vision
            raise RuntimeError("Gemini titles off (GEMINI_TITLES=False)")
        from gemini_generator import generate_with_gemini
        print("  Calling Gemini AI for title...")
        gemini_result = generate_with_gemini(metadata)
        if gemini_result:
            print(f"  Gemini title: {gemini_result['title'].encode('ascii', 'replace').decode()}")
        else:
            print("  Gemini returned no result, using fallback title")
    except Exception as e:
        print(f"  Gemini failed ({e}), using fallback title")

    if gemini_result:
        title = gemini_result['title']
        thumbnail_text = gemini_result.get('thumbnail_text', 'RARE')
        text_color = gemini_result.get('text_color', '#F4D67A')
    else:
        title = generate_title(metadata)
        thumbnail_text = random.choice(["RARE", "UNSEEN", "GOLDEN ERA", "RARE COLLECTION"])
        text_color = '#F4D67A'

    video_path = metadata.get('video_file', '')
    output_dir = os.path.dirname(video_path) or config.OUTPUT_FOLDER
    base_name = os.path.splitext(os.path.basename(video_path))[0]
    thumbnail_path = os.path.join(output_dir, f"{base_name}_thumbnail.jpg")

    # Build the thumbnail from the video's OWN compilation photos (relevance).
    # DEFAULT since 2026-07: ONE full-frame subject built from the ORIGINAL
    # photo (verified: both reference channels run a single figure filling the
    # whole frame — not diptychs, not tight face crops). Candidates arrive
    # pre-ranked pinup/portrait/star-first from create_slideshow. Fall back to
    # the split diptych (canvases), then single-canvas, then curated pool.
    _with_paths = [img for img in metadata.get('images', [])
                   if img.get('local_path') and os.path.exists(img['local_path'])]
    video_imgs = [img['local_path'] for img in _with_paths]
    # Subject hints so the two diptych halves show different stars when possible
    video_hints = [(img.get('generated_caption') or img.get('image_filename') or '')
                   for img in _with_paths]
    # Original (un-pillarboxed) photos — the preferred thumbnail source.
    video_origs = [img['local_orig'] for img in _with_paths
                   if img.get('local_orig') and os.path.exists(img['local_orig'])]
    thumb_rendered = False

    # 0) 2024 CLASSIC REVIVAL (2026-12-28 owner direction): striking dark-red &
    # hot-pink 3-panel triptych (or 2-panel diptych) + VOL. XX numeric badge.
    vol_match = re.search(r'\bvol\.?\s*#?\s*(\d+)\b', title or '', re.I)
    vol_num = int(vol_match.group(1)) if vol_match else metadata.get('volume_number')
    photo_count = int(metadata.get('image_count', len(metadata.get('images', []))) or
                      getattr(config, 'IMAGES_PER_VIDEO', 80))
    ranked_heroes: List[Tuple[float, str, str]] = []
    if getattr(config, 'THUMB_STYLE', '') == 'classic_2024' and video_origs:
        try:
            eligible_imgs = [img for img in _with_paths
                             if img.get('thumb_eligible')
                             and img.get('local_orig') and os.path.exists(img['local_orig'])]
            pool = [img['local_orig'] for img in eligible_imgs]
            pool_hints = [(img.get('generated_caption') or img.get('image_filename') or '')
                          for img in eligible_imgs]
            print(f"  Classic-2024 thumbnail pool: {len(pool)} eligible / {len(video_origs)} persisted")
            if not pool:
                raise ValueError("no eligible frame")
            focus = (metadata.get('focus_star') or '').strip()
            ranked_heroes = _rank_hero_candidates(pool, hints=pool_hints, focus=focus)
            # Pick up to 3 DISTINCT actresses for the iconic 2024 triptych/diptych look
            chosen: List[str] = []
            seen_keys = set()
            for _, p, k in ranked_heroes:
                if k and k in seen_keys:
                    continue
                chosen.append(p)
                if k:
                    seen_keys.add(k)
                if len(chosen) >= 3:
                    break
            if len(chosen) < 2 and len(ranked_heroes) >= 2:
                chosen = [ranked_heroes[0][1], ranked_heroes[1][1]]
            if not chosen:
                chosen = pool[:3]
            create_classic_2024_thumbnail(chosen, thumbnail_path, vol_num=vol_num, photo_count=photo_count)
            print(f"  Classic-2024 dark-red/pink thumbnail ({len(chosen)} panels, Vol.{vol_num}): "
                  f"{[os.path.basename(p) for p in chosen]}")
            thumb_rendered = True
        except Exception as e:
            print(f"  Classic-2024 thumbnail failed ({e}); falling back")

    # 1) SINGLE full-bleed hero from the best ORIGINAL photo.
    if not thumb_rendered and not getattr(config, 'THUMB_SPLIT', False) and video_origs:
        try:
            eligible_imgs = [img for img in _with_paths
                             if img.get('thumb_eligible')
                             and img.get('local_orig') and os.path.exists(img['local_orig'])]
            pool = [img['local_orig'] for img in eligible_imgs]
            pool_hints = [(img.get('generated_caption') or img.get('image_filename') or '')
                          for img in eligible_imgs]
            print(f"  Thumbnail pool: {len(pool)} eligible / {len(video_origs)} persisted"
                  f"{'' if pool else ' — no leading-lady frame, using the curated pool'}")
            if not pool:
                raise ValueError("no eligible frame")
            focus = (metadata.get('focus_star') or '').strip()
            ranked_heroes = _rank_hero_candidates(pool, hints=pool_hints, focus=focus)
            best = ranked_heroes[0][1] if ranked_heroes else pool[0]
            with Image.open(best) as _im:
                best_aspect = _im.size[1] / max(_im.size[0], 1)
            if best_aspect > 1.75 and len(ranked_heroes) >= 2:
                second = next((p for _, p, k in ranked_heroes[1:] if k != ranked_heroes[0][2]), ranked_heroes[1][1])
                create_split_thumbnail([best, second], thumbnail_path)
                print(f"  Borderless split thumbnail (tall hero {best_aspect:.2f}): "
                      f"{[os.path.basename(best), os.path.basename(second)]}")
            else:
                create_thumbnail(best, thumbnail_path, title_text=thumbnail_text, text_color=text_color)
                print(f"  Full-bleed smart-cropped hero thumbnail: {os.path.basename(best)}")
            thumb_rendered = True
        except Exception as e:
            print(f"  Full-frame thumbnail failed ({e}); falling back to split")

    # 2) Split diptych — the default. Built from the ORIGINAL photos (the video
    # canvas is pillarboxed, so the subject would render small), and restricted
    # to frames create_slideshow marked thumb_eligible (named leading lady,
    # solo, not a title card / trailer / scene).
    if not thumb_rendered:
        _elig = [img for img in _with_paths
                 if img.get('thumb_eligible') and img.get('local_orig')
                 and os.path.exists(img['local_orig'])]
        # Gated frames only (2026-10): with none, fall through to the curated
        # pool rather than an arbitrary frame of the video.
        _src = _elig
        split_paths = [img['local_orig'] for img in _src]
        split_hints = [(img.get('generated_caption') or img.get('image_filename') or '')
                       for img in _src]
        print(f"  Diptych pool: {len(_elig)} eligible / {len(_with_paths)} persisted"
              f"{'' if _elig else ' — no leading-lady frame, using the curated pool'}")
    if not thumb_rendered and len(split_paths) >= 2:
        pair = _pick_split_pair(split_paths, names=split_hints)
        # A star episode's thumbnail shows the star: if the pair picker chose
        # two other faces, swap the weaker panel for the star's best frame.
        focus = (metadata.get('focus_star') or '').strip().lower()
        if focus:
            is_star = lambda p: any(focus.split()[-1] in h.lower()
                                    for q, h in zip(split_paths, split_hints) if q == p)
            if not any(is_star(p) for p in pair):
                star_ps = [p for p in split_paths if is_star(p)]
                if star_ps:
                    pair = [star_ps[0], pair[0]]
                    print(f"  Diptych: swapped in a {metadata.get('focus_star')} frame")
        try:
            create_split_thumbnail(pair, thumbnail_path)
            print(f"  Split thumbnail from compilation frames: {[os.path.basename(p) for p in pair]}")
            thumb_rendered = True
        except Exception as e:
            print(f"  Split thumbnail failed ({e}); falling back to single frame")

    # 2b) Diptych wanted but only ONE gated frame survived. Render that frame
    # full-frame from its ORIGINAL rather than dropping to step 3, which takes
    # video_imgs[0] — an arbitrary, UNGATED, pillarboxed canvas. Skipping this
    # is how 2026-08-08 shipped a lone uniformed man and a halftone print scan
    # on a glamour channel: the leading-lady/print-matter gating was silently
    # discarded exactly when it had done its job and left a single winner.
    if not thumb_rendered and len(split_paths) == 1:
        try:
            create_thumbnail(split_paths[0], thumbnail_path,
                             title_text=thumbnail_text, text_color=text_color)
            print("  Full-frame thumbnail from the single gated original: "
                  f"{os.path.basename(split_paths[0])}")
            thumb_rendered = True
        except Exception as e:
            print(f"  Single gated-original thumbnail failed ({e}); falling back to canvas")

    # 3) Single real compilation frame (canvas) -- UNGATED, so now only when
    # no curated portrait exists either (see 4, which runs first).
    if not thumb_rendered:
        star = (metadata.get('focus_star') or '').strip()
        portrait_image = (get_portrait_for_star(star) if star else None) or get_curated_portrait()
        if portrait_image:
            try:
                create_thumbnail(portrait_image, thumbnail_path, title_text=thumbnail_text,
                                 text_color=text_color)
                _record_recent(portrait_image)
                print(f"  Thumbnail subject (curated, no gated frame): {os.path.basename(portrait_image)}")
                thumb_rendered = True
            except Exception as e:
                print(f"  Curated thumbnail failed ({e})")
    if not thumb_rendered and video_imgs:
        try:
            create_thumbnail(video_imgs[0], thumbnail_path, title_text=thumbnail_text, text_color=text_color)
            print(f"  Single thumbnail from compilation frame: {os.path.basename(video_imgs[0])}")
            thumb_rendered = True
        except Exception as e:
            print(f"  Single-frame thumbnail failed ({e}); falling back to curated pool")

    # 4) Curated-pool fallback (no usable video frames).
    if not thumb_rendered:
        portrait_image = get_curated_portrait()
        if portrait_image:
            try:
                create_thumbnail(portrait_image, thumbnail_path, title_text=thumbnail_text, text_color=text_color)
                _record_recent(portrait_image)
                print(f"  Thumbnail subject (curated fallback): {os.path.basename(portrait_image)}")
                thumb_rendered = True
            except Exception as e:
                print(f"  Curated thumbnail failed ({e})")
    if not thumb_rendered:
        print("  Warning: No image available for thumbnail")
        thumbnail_path = None

    # Save optional A/B/C Test & Compare thumbnail variants for YouTube Studio
    thumb_variants: List[str] = []
    if thumbnail_path and os.path.exists(thumbnail_path) and getattr(config, 'THUMB_SAVE_AB_VARIANTS', True):
        try:
            import shutil as _sh
            va = os.path.join(output_dir, f"{base_name}_thumb_A.jpg")
            _sh.copy(thumbnail_path, va)
            thumb_variants.append(va)
            if len(ranked_heroes) >= 2:
                alt = next((p for _, p, k in ranked_heroes[1:] if k != ranked_heroes[0][2]), ranked_heroes[1][1])
                vb = os.path.join(output_dir, f"{base_name}_thumb_B.jpg")
                vc = os.path.join(output_dir, f"{base_name}_thumb_C.jpg")
                if getattr(config, 'THUMB_STYLE', '') == 'classic_2024':
                    # B = 2-panel dark-red/pink diptych; C = single hero dark-red/pink
                    create_classic_2024_thumbnail([ranked_heroes[0][1], alt], vb,
                                                  vol_num=vol_num, photo_count=photo_count)
                    create_classic_2024_thumbnail([ranked_heroes[0][1]], vc,
                                                  vol_num=vol_num, photo_count=photo_count)
                else:
                    create_thumbnail(alt, vb, title_text=thumbnail_text, text_color=text_color)
                    create_split_thumbnail([ranked_heroes[0][1], alt], vc)
                thumb_variants.extend([vb, vc])
                print(f"  Saved {len(thumb_variants)} Studio Test & Compare thumbnail variants (A/B/C)")
        except Exception as e:
            print(f"  Thumbnail A/B variants skipped ({e})")

    # POSTER TEXT (2026-12): disabled when config.THUMB_POSTER_RATE <= 0 so stale
    # tuning.json does not re-enable text banners over clean TV hero thumbnails.
    poster = False
    if thumbnail_path:
        rate = float(getattr(config, 'THUMB_POSTER_RATE', 0.0))
        if rate > 0:
            try:
                import tuner
                rate = float(tuner.load().get('thumb_poster_rate', rate))
            except Exception:
                pass
        poster = rate > 0 and random.random() < rate
        if poster:
            try:
                head, sub = poster_text(metadata, title)
                add_poster_text(thumbnail_path, head, sub)
                print(f"  Poster text: {head} | {sub}")
            except Exception as e:
                poster = False
                print(f"  Poster text skipped ({e})")
    names = extract_names_from_metadata(metadata)
    result = {
        'title': title,
        'thumbnail_path': thumbnail_path,
        'thumbnail_variants': thumb_variants,
        'thumb_poster': poster,
        'names_found': names,
        'source': gemini_result['source'] if gemini_result else 'template',
    }
    if gemini_result:
        if 'all_titles' in gemini_result:
            result['all_titles'] = gemini_result['all_titles']
        if 'gemini_tags' in gemini_result:
            result['gemini_tags'] = gemini_result['gemini_tags']

    result_path = metadata_path.replace('_metadata.json', '_youtube.json')
    with open(result_path, 'w', encoding='utf-8') as f:
        json.dump(result, f, indent=2)

    print(f"\nGenerated YouTube assets:")
    print(f"  Title: {title.encode('ascii', 'replace').decode()}")
    print(f"  Thumbnail: {thumbnail_path}")
    print(f"  Source: {'Gemini AI' if gemini_result else 'Template'}")
    return result


if __name__ == "__main__":
    import argparse
    import glob

    parser = argparse.ArgumentParser(description='Generate YouTube thumbnail and title')
    parser.add_argument('metadata', nargs='?', help='Path to metadata JSON file')
    parser.add_argument('--latest', action='store_true', help='Use most recent video metadata')
    args = parser.parse_args()

    if args.latest or not args.metadata:
        files = glob.glob(os.path.join(config.OUTPUT_FOLDER, "*_metadata.json"))
        if files:
            args.metadata = max(files, key=os.path.getctime)
            print(f"Using latest: {args.metadata}")
        else:
            print("No metadata files found!")
            exit(1)

    result = generate_thumbnail_and_title(args.metadata)
    print(f"\nDone! Title: {result['title'].encode('ascii', 'replace').decode()}")
