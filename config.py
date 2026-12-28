"""
AAP - Actress Actor and Pinups
Centralized Configuration Settings

Auto-detects Railway vs local Windows environment.
"""

import os

# === ENVIRONMENT DETECTION ===
IS_RAILWAY = os.environ.get('RAILWAY_ENVIRONMENT') is not None
# 2026-08: the pipeline runs on GITHUB ACTIONS now. Actions has no persistent
# volume, so mutable state (the goldmine CSVs' used-marks, the title/star
# ledgers) lives in the REPO and is committed back at the end of each run.
IS_GITHUB = os.environ.get('GITHUB_ACTIONS') == 'true'
_REPO = os.path.dirname(os.path.abspath(__file__))

# === PATHS ===
if IS_GITHUB:
    DATA_FOLDER = os.path.join(_REPO, "seed_data")
    ASSETS_FOLDER = os.path.join(_REPO, "assets")
    OUTPUT_FOLDER = os.path.join(_REPO, "output")
elif IS_RAILWAY:
    DATA_FOLDER = "/data"
    ASSETS_FOLDER = "/app/assets"
    OUTPUT_FOLDER = "/tmp/aap_output"
else:
    DATA_FOLDER = os.path.join(os.path.expanduser("~"), "OneDrive", "Desktop", "AAP Locked in")
    ASSETS_FOLDER = DATA_FOLDER
    OUTPUT_FOLDER = os.path.join(DATA_FOLDER, "videos")

LOGO_PATH = os.path.join(ASSETS_FOLDER, "channel logo.png")
INTRO_VIDEO_PATH = os.path.join(ASSETS_FOLDER, "intro.mp4")

# === GEMINI AI ===
GEMINI_API_KEY = os.environ.get('GEMINI_API_KEY')
# 2026-08: FLASH-LITE, the cheapest tier — cost is a real constraint here and
# the only job is short JSON packaging (titles/tags), which lite handles fine.
# Measured: 1.3s round trip, 20 tokens in / 9 out on a title call, so a day of
# output is a handful of thousands of tokens. Verified working against the live
# API (2.5-flash-lite is gone; 3.5-flash-lite is current).
GEMINI_MODEL = os.environ.get('GEMINI_MODEL', 'gemini-3.5-flash-lite')
# 2026-10: with a key set, Gemini is a second pair of EYES only -- it checks
# each candidate photo (real photo? minor? unsafe? how warm a moment?) and
# never generates or alters an image. Writing stays factual and templated
# unless these are switched on: a model-written caption can invent facts
# this audience will catch.
GEMINI_VISION_CHECK = True
GEMINI_VISION_MAX_PER_RUN = 240   # photo checks per daily run (cost cap)
GEMINI_TITLES = False             # Gemini-written long-form titles
GEMINI_CAPTIONS = False           # Gemini-rewritten long-form captions
GEMINI_VOICEOVER = False          # Gemini-scripted voice intro (pre-recorded intro otherwise)

# === VISION IMAGE SCOUTING — OFF (cost) ===
# Gemini vision genuinely solves the junk-image problem (measured on real pool
# images: studio portrait 8, trailer frame 2, scene still 3 — discrimination the
# filename/edge heuristics never achieved). But it costs one image request PER
# PHOTO, i.e. ~14 requests per short and ~130 per long-form, which is by far the
# most expensive thing the pipeline could do. Owner decision: not worth it.
# The existing free heuristics (leading-lady gate, print-matter edge veto,
# quality gate) stay in force. Flip VISION_SCOUT=True to re-enable.
VISION_SCOUT = False
VISION_MIN_SCORE = 6         # keep >= this (0-10), only when scouting is on
VISION_OVERSELECT = 1.3      # download buffer for quality-gate rejects
# Shorts need a bigger buffer than long-form: the print-matter veto and frame
# ranking discard whole frames, and a short is only 13 of them, so losing 4
# visibly shortens the video (a test run fell from 56s to 46.5s).
SHORT_OVERSELECT = 1.9

# === SHORTS (paused 2026-12 for 30-day long-form audience realignment) ===
# Studio Analytics (Dec 2026) showed Shorts drew 93% of new subs from a mobile,
# 47%-female, 40%-under-55 demo with only 3% overlap into the 64%-TV, 92%-male,
# 100%-55+ long-form audience (and burned ~6,400 API quota units/day).
# Flip back to 1+ anytime, or use `workflow_dispatch` with `shorts: N`.
SHORTS_PER_DAY = 0
SHORT_WIDTH = 1080
SHORT_HEIGHT = 1920
SHORT_IMAGE_COUNT = 13       # 3x3s + 10x5s - xfade overlap = ~56s
SHORT_IMAGE_DURATION = 4.6   # long enough to read one caption (formal montage)
SHORT_HOOK_CLIPS = 1         # a single quicker opener (3x3s was unreadable with captions)
SHORT_HOOK_DURATION = 3.5
SHORT_MUSIC_START = (18, 45) # random offset window so tracks don't all open alike
SHORT_KENBURNS = True
# A short needs only ~17 rows, so it can afford to take them all from the
# CURATED pool. The bulk pools are where damaged scans and scene stills live —
# a test short built from them led with an unglamorous, damaged street photo.
SHORT_CURATED_ONLY = True
LONGFORM_PER_DAY = 2         # 2026-12-28 (owner): 4x cadence — 2 daily long-form launches
LONGFORM_EVERY_N_DAYS = 1    # daily (11:30 AM & 9:00 PM SGT)
LONGFORM_SLOTS_SGT = ["11:30", "21:00"]  # SGT (UTC+8): 11:30 AM (= 10:30 PM ET) & 9:00 PM (= 8:00 AM ET)
DOWNLOAD_WIDTH = 1920        # max px fetched from Commons (API-resolved; never upscaled)

# === CSV FILES ===
# goldmine3 = the curated, license-checked, real-portrait pool from harvest_goldmine3.py.
# It is listed FIRST so the cleaner portraits are drawn before the older (poster/scene-
# polluted) goldmine1/2 pools.
GOLDMINE3_CSV = os.path.join(DATA_FOLDER, "goldmine3_links.csv")
GOLDMINE_CSV = os.path.join(DATA_FOLDER, "goldmine_links.csv")
GOLDMINE2_CSV = os.path.join(DATA_FOLDER, "goldmine2_links.csv")
# 2026-10 refill: PD rows the goldmine3 harvester had held back as borderline
GOLDMINE4_CSV = os.path.join(DATA_FOLDER, "goldmine4_links.csv")
# 2026-10 life moments (harvest_life.py): real PD beach/bathing-beauty photos,
# with a life_theme column. Used by themed shorts and themed long-form days.
GOLDMINE_LIFE_CSV = os.path.join(DATA_FOLDER, "goldmine_life_links.csv")

# === VIDEO SETTINGS ===
# 1080p since 2026-08 (owner call): 4K roughly quadrupled encode time for
# marginal visible gain on ~1000-3000px vintage scans, and the render budget
# is better spent on TWO videos per day than one 4K video.
WIDTH = 1920
HEIGHT = 1080
# Multiplier applied to all hardcoded pixel sizes (caption box/font, frame
# vignette, side text, logo overlay). 1.0 at 1080p baseline, 2.0 at 4K.
# Wrap every hardcoded px value with `int(N * config.SCALE)`.
SCALE = HEIGHT / 1080.0
FPS = 30
# 2026-07 relaunch: match the verified winning container of the reference
# channels (~100 photos @ ~12s = 20-22 min, music-only). Doubles watch-time
# per impression vs the old 45 @ 15s (~11 min) format; daily 4K encode load
# is unchanged because cadence dropped from 2 videos/day to 1.
IMAGE_DURATION = 12        # seconds per image (verified reference-channel pace)
LOGO_DURATION = 15         # seconds for intro video (intro.mp4, when enabled)
VIDEO_LENGTH_MIN = 15      # minutes minimum
VIDEO_LENGTH_MAX = 18      # minutes maximum
IMAGES_PER_VIDEO = 80      # 2026-12-28: 80 curated photos @ 10-14s = ~16 min sweet spot
                           # (mid-roll ready, fast CI render, sustainable at 2 videos/day)

# === LONG-FORM PACING & COLD OPEN (2026-12 retention overhaul) ===
# Studio retention curves showed 48-56% drop-off before 0:30 and 0:56 AVD (3% APV)
# on 25-min stretched slideshows with the 13s spoken intro. Now: true 0:00 cold open
# directly on the strongest glamour photo, pure music fade-in, 10-14s readable pace.
LONGFORM_ENABLE_INTRO_VIDEO = False  # False = first hero photo lands at 0:00 (no logo screen)
LONGFORM_ENABLE_INTRO_VOICE = False  # False = pure music (removes 13s VO + auto-CC collision)
LONGFORM_TARGET_MINUTES = 16         # ~15-17 min container (proven Browse/TV sweet spot at 2/day)
LONGFORM_LEAD_DAYS = 7               # keep 14 long-form uploads queued 7 days ahead (2/day) for Ads review
LONGFORM_CATCHUP_PER_RUN = 2         # up to 4 uploads/run while filling gaps (safely under 10k API quota)
LONGFORM_COLD_OPEN = 6               # strongest 1945-79 glamour photos first, 7s each
LONGFORM_EVERYDAY_SHARE = 0.20       # share of a long video from everyday mid-century America
LONGFORM_CURATED_REUSE_DAYS = 7      # 7-day curated recycle keeps goldmine3 fresh at 2 videos/day
LONGFORM_MAX_PRE1930_SHARE = 0.03    # cap pre-1930 silent-era filler (audience is 65+, grew up 50s-80s)
LONGFORM_STAR_EPISODE_RATE = 0.30    # 30% honest star episodes (1940s-70s icons); 70% broad multi-star
LONGFORM_PACE_START = 10   # seconds per photo just after the quick opening
LONGFORM_PACE_END = 13.5   # ...gently easing to this by the end of the body
LONGFORM_PACE_MAX = 15     # never stall on one static slide longer than this
LONGFORM_FINALE = [15, 16, 18]       # gentle closing holds without 60-75s dead air
LONGFORM_CAPTION_FADE_SEC = 8.0      # fade captions out cleanly after 8s so viewers admire the photo
LONGFORM_TRIM_SCAN_BORDERS = True    # auto-crop white/black museum scan borders & catalog margins
LONGFORM_VISION_HOOK_CHECK = True    # Gemini vision-vet top cold-open & thumbnail candidates

# === LONG-FORM LOOK (2026-12): crisp neutral B&W / true color + high-legibility TV captions ===
# 64.4% of long-form watch time is on living-room TVs (84.2% age 65+).
LONGFORM_CAPTION_COLOR = "white"         # crisp high-contrast white for 10-ft TV readability
LONGFORM_CAPTION_OUTLINE = "black"       # clean dark outline
LONGFORM_AMBER = False                   # preserve authentic B&W & true vintage color (no sepia wash)
LONGFORM_WARM_TONE = 0.0                 # 0 = untouched authentic photography
LONGFORM_CLEAN_SIDEBAR = True            # subtle vignette + small logo only (no vertical sidebar text)

# === KEN BURNS EFFECT ===
ZOOM_MIN = 1.0
ZOOM_MAX = 1.15
PAN_MAX_PERCENT = 0.05     # 5% of frame

# === TEXT OVERLAY ===
FONT_SIZE = 48
FONT_COLOR = "white"
TEXT_BG_COLOR = "black"
TEXT_BG_OPACITY = 0.6
TEXT_POSITION = "bottom"
TEXT_FADE_DURATION = 0.5

# === AUDIO SETTINGS ===
MUSIC_VOLUME = 0.3         # 30% volume for background music
AUDIO_FADE_OUT = 2.0       # seconds to fade out at end

# === AUDIO FILES ===
AUDIO_FILES = [
    os.path.join(ASSETS_FOLDER, "Satin and Smoke (5) - Copy.mp3"),
    os.path.join(ASSETS_FOLDER, "Satin and Smoke (6).mp3"),
    os.path.join(ASSETS_FOLDER, "Satin and Smoke (7).mp3"),
    os.path.join(ASSETS_FOLDER, "Nighttime Stroll - E's Jammy Jams - Copy.mp3"),
    os.path.join(ASSETS_FOLDER, "Soul and Mind - E's Jammy Jams - Copy.mp3"),
    os.path.join(ASSETS_FOLDER, "Wish You'd Never Left - TrackTribe - Copy.mp3"),
]

# === FFMPEG ===
if IS_RAILWAY or IS_GITHUB:
    FFMPEG_PATH = "ffmpeg"
    FFPROBE_PATH = "ffprobe"
    # Bold DejaVu Sans for crisp 10-foot living-room TV legibility (84% age 65+).
    CAPTION_FONT_FILE = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
else:
    FFMPEG_PATH = r"C:\ffmpeg\ffmpeg-8.0-essentials_build\bin\ffmpeg.exe"
    FFPROBE_PATH = r"C:\ffmpeg\ffmpeg-8.0-essentials_build\bin\ffprobe.exe"
    CAPTION_FONT_FILE = r"C:\Windows\Fonts\arialbd.ttf"

# === YOUTUBE API ===
if IS_GITHUB:
    YOUTUBE_CREDENTIALS_FILE = os.path.join(_REPO, "client_secret.json")
    YOUTUBE_TOKEN_FILE = os.path.join(_REPO, "youtube_token.json")
elif IS_RAILWAY:
    YOUTUBE_CREDENTIALS_FILE = "/app/client_secret.json"
    YOUTUBE_TOKEN_FILE = "/data/youtube_token.json"
else:
    YOUTUBE_CREDENTIALS_FILE = os.path.join(os.path.expanduser("~"), "Desktop", "ActressAutoShort", "client_secret.json")
    YOUTUBE_TOKEN_FILE = os.path.join(os.path.expanduser("~"), "Desktop", "ActressAutoShort", "youtube_token.json")

DEFAULT_CATEGORY_ID = "24"  # Entertainment
DEFAULT_PRIVACY = "private"  # scheduled publishing (private → auto-public at publishAt)
AAP_PLAYLIST_ID = "PLLulfiW_JfsuNgd5op8Bn2Qf5lKBrJqBg"  # "Actress Actor and Pinups" main playlist

# === SCHEDULING ===
UPLOAD_HOUR = 11           # 11:30 AM & 9:00 PM SGT
UPLOAD_MINUTE = 30
DAILY_VIDEO_COUNT = 2      # videos per day
SCHEDULE_TIMES = ["11:30", "21:00"]  # SGT - two daily launch slots

# === THUMBNAIL — 2024 Classic Revival (2026-12-28 owner direction) ===
# 'classic_2024': striking dark-red & hot-pink 2-panel/3-panel vintage glamour
# collage with the signature red/pink brush-stroke banner + VOL. XX pill badge
# (modeled directly on AAP's 51K/41K/36K/15K-view 2024 breakout hits).
THUMB_STYLE = "classic_2024"      # 'classic_2024' | 'hero' (single full-bleed) | 'split'
# Verified against the CURRENT thumbnails of both reference channels (fetched
# live via API): they run ONE full-frame pinup-era figure shot (face + figure
# visible, subject fills the frame) + a bold red arrow — NOT split diptychs,
# NOT face close-ups. Owner decision: "authentic pinup era" level (real
# 1940s-50s swimsuit/gown glamour), arrow ON but senior-friendly (bold, white
# outline). AAP CTR was 2-3% on the elegant-faces diptych; target is 7-10%.
THUMB_ENABLE_ARROW = False        # OFF 2026-10 (owner: "not the red arrows"); measured no effect on OWP
THUMB_INTIMACY = True             # rank thumbnail frames for warmth: kiss/embrace/dance/beach/evening out
THUMB_FACE_PROXIMITY = True       # ...plus two faces touching (OpenCV Haar, free); skipped if cv2 missing
THUMB_WARMTH = 0.05               # crisp punchy neutral B&W (0.35 browned B&W; keep real color vivid)
THUMB_POSTER_RATE = 0.0           # 2026-12: clean zero-text hero images (19/20 RR hits have 0 text;
                                  # own tuner also showed plain +0.05 beating poster +0.01)
THUMB_ENABLE_TEXT = False         # on-thumbnail word + subtext OFF — image sells it.
THUMB_TEXT_WORD = None            # if THUMB_ENABLE_TEXT, force this single ALL-CAPS word (else rotate)
THUMB_GREYSCALE_RATIO = 0.0       # 0.0 = keep real color photos vivid (top CTR driver on both channels)
THUMB_ENABLE_FRAME = False        # 2026-12: borderless full-bleed (gold frame + AAP seal shrank/homogenized tiles)
THUMB_FACE_BIAS = 0.20            # fallback vertical bias when OpenCV face detection finds no box
# 2026-12: Single full-bleed hero portrait using OpenCV face-aware smart crop
# (solves the old skull-clipping bug while making faces 2x larger on 64% TV screens).
# Ultra-tall narrow photos (h/w > 1.75) still cleanly fall back to a borderless 2-panel split.
THUMB_SPLIT = False
THUMB_SAVE_AB_VARIANTS = True     # save _thumb_A/B/C.jpg variants for Studio Test & Compare
THUMB_USE_VIDEO_LEAD = False      # (legacy) single-frame from the video; superseded
THUMB_RECENT_LEDGER = os.path.join(DATA_FOLDER, "thumb_recent.json")
# Recently-used TITLES. Avoid repeating any opening for ~2+ months.
TITLE_RECENT_LEDGER = os.path.join(DATA_FOLDER, "title_recent.json")
TITLE_RECENT_AVOID = 40           # how many recent titles to consider "too soon"

# === STAR EPISODES (2026-12) ===
STAR_EPISODES = True
STAR_RECENT_LEDGER = os.path.join(DATA_FOLDER, "star_recent.json")
STAR_RECENT_AVOID = 18            # don't repeat the same star within 18 episodes (~5-6 weeks)
THUMB_RECENT_AVOID = 20           # don't reuse the same base within this many uploads (feed freshness)

# === TITLES — Phase A ===
# Owner prefers GENERIC + DIRECT titles (e.g. "Legendary Hollywood Actresses in
# Stunning Rare Photos") over naming individual stars — matches the reference
# channels, which title collectively. Flip to True to allow star-named titles.
# ON since 2026-07 (star episodes). Own-channel data, controlled Feb-Apr window
# with the same era/production/thumbnail template on both groups: star-named
# titles ran n=95 median 380 / p90 1,612 vs generic hooks n=65 median 233 /
# p90 925 (+63% median). Every all-time best video is a single-star episode.
TITLE_ALLOW_STAR_NAMES = True
# OFF since 2026-07: on this channel's OWN data, in a controlled Feb-Apr window
# (same era, same production, same thumbnail template), emoji-prefixed titles
# ran median 149 views vs 380 for non-emoji. It was adopted as a "niche CTR
# signature" copied from competitors — our own numbers say it costs us.
TITLE_ALLOW_EMOJI = False
TITLE_STYLE_2024 = True           # 2026-12-28 (owner): classic 2024 hits format with numerics,
                                  # 'Classic, Nostalgic, Cinematic, Amazing Photos, Vol. XX'
VOLUME_COUNTER_FILE = os.path.join(DATA_FOLDER, "volume_counter.json")
TITLE_BRAND_SUFFIX = "| Actress Actor and Pinups"  # appended ONLY when it fits (see gemini_generator)
TITLE_BRAND_SUFFIX_MAXLEN = 70    # append the suffix only if the total title stays within this
TITLE_MAX_LEN = 96                # hard cap (YouTube allows 100; keeps Vol. XX intact)

# === DESCRIPTION — Phase A ===
ENABLE_CHAPTERS = True            # build per-video chapters/timestamps (was generated but unused)

# === PHASE B — render/retention tuning (flag-gated; defaults = CURRENT behavior) ===
# Verified from the reference channels: ~12s/photo, ~20min, music-only (no per-photo
# narration). Owner's Phase B = keep ~45 photos, retune TIMING + INTRO (+ 65+ caption
# legibility + music polish), A/B'd against the current style. Ken Burns stays OFF
# (AAP's own data: zoom dropped avg view 3.0min -> 1.21min).
FAST_OPENING_CLIPS = 6            # first N images play shorter for early momentum (promoted from a local)
FAST_OPENING_DURATION = 7         # seconds for those opening clips (42s crisp visual hook)
XFADE_DUR = 0.5                   # crossfade seconds (double-coupled to total_duration + chapter timeline)
INTRO_DURATION_OVERRIDE = 4       # seconds of branded intro.mp4 (used only if LONGFORM_ENABLE_INTRO_VIDEO=True)
# Caption STYLE (2026-12 TV legibility: crisp bold white sans-serif, clean dark
# outline + soft translucent pill that fades out cleanly after 8s).
CAPTION_FONT_SCALE = 1.0          # extra multiplier on the (already enlarged) caption fonts
CAPTION_OUTLINE_RATIO = 0.085     # black outline thickness as a fraction of font size (0 = none)
CAPTION_BAR = True                # subtle dark translucent backdrop behind captions (fades out with text)
CAPTION_BOX_OPACITY = 0.45        # bar darkness IF CAPTION_BAR is True
AUDIO_FADE_IN = 1.5               # gentle music fade-in at 0:00 (cold open)

# === A/B EXPERIMENT (Phase B) — RETIRED 2026-07 ===
# Superseded by the relaunch format change (12s/photo is now the baseline and
# --daily produces a single video, so there is no second slot to A/B against).
# Harness kept for possible future experiments.
AB_TESTING_ENABLE = False
AB_ARM = None                    # set at runtime per video ('control'|'variant'); used only for tagging
PHASE_B_VARIANT = {              # overrides applied to the VARIANT arm only (pacing + intro)
    'IMAGE_DURATION': 12,        # ~12s/photo, matching the verified channel pace (was 15)
    'FAST_OPENING_DURATION': 8,  # snappier open at the 12s base
    'INTRO_DURATION_OVERRIDE': 7,# a recognizable face lands ~7s in instead of ~15s
    'AUDIO_FADE_IN': 2.0,        # gentle music entrance under the intro
}                                # (captions are now a global standard, not an A/B variable)

# === IMAGE QUALITY GATE (2026-07: reject scans that look bad on the 4K canvas) ===
# Applied post-download in create_slideshow. Rejected rows are blacklisted
# (marked used) so the pool self-cleans; over-selection compensates.
IMG_MIN_LONG_EDGE = 1200   # px; reject smaller (upscales look soft at 4K). 0 = off
LONGFORM_MAX_UPSCALE = 1.3 # long-form also accepts smaller photos needing <=1.3x to fit 1080p
IMG_MAX_ASPECT = 2.4       # reject panoramas/strips/documents. 0 = off
IMG_MIN_SHARPNESS = 0      # edge-variance floor; 0 = OFF (grain fools the metric on
                           # vintage scans — calibration 2026-07; use only if needed)
SELECT_BUFFER = 1.3        # over-select rows so quality rejects still fill the video
# Recycle used rows after this many days. The PD pool is finite (goldmine3
# drained 1,300 -> ~32 usable in a month); used-forever marking starves the
# channel, and the reference channels recycle far more aggressively. Only
# DATE-stamped rows recycle; legacy 'TRUE' marks stay blocked.
IMG_REUSE_DAYS = 14         # 2026-12-28: 14-day full-pool recycle supports 2 daily 80-photo videos cleanly

# === RATE LIMITING ===
WIKIMEDIA_DELAY = 2.5      # seconds between scrape requests
IMAGE_DOWNLOAD_DELAY = 3.0 # seconds between image downloads
MAX_RETRIES = 3            # retry failed downloads

# === TEMP FOLDER ===
TEMP_FOLDER = os.path.join(OUTPUT_FOLDER, "temp")

# Ensure output directories exist
os.makedirs(OUTPUT_FOLDER, exist_ok=True)
os.makedirs(TEMP_FOLDER, exist_ok=True)


# ---------------------------------------------------------------------------
# PUBLISHING & ENGAGEMENT (2026-09 revival)
# ---------------------------------------------------------------------------
# Publish slots in US EASTERN time (DST-aware), not SGT. The audience is
# retired US men: mornings with coffee, lunch, mid-afternoon and the evening
# sit-down. The old SGT offsets had long-form going live at 3 AM Eastern.
PUBLISH_TZ = "America/New_York"
SHORT_SLOTS_ET = ["08:00", "12:00", "15:00", "20:00"]   # extra shorts step +3h
LONGFORM_SLOT_ET = "14:00"                               # 2 PM ET = peak Studio viewer window (12-6 PM ET)

# === ADS-ON REVIEW QUEUE (2026-12) ===
# YouTube Data API v3 uploads default to Monetization=Off. Every scheduled
# long-form upload is logged to seed_data/monetization_queue.json with direct
# Studio links and pre-vetted ad-safety status; GitHub Actions surfaces a
# rolling review queue and alerts when any unverified video is <= ADS_ALERT_DAYS
# from publishing.
STUDIO_CHANNEL_ID = "UC53sK8IiI5j8EfSaELsGDag"
ADS_ALERT_DAYS = 5
MONETIZATION_QUEUE_FILE = os.path.join(DATA_FOLDER, "monetization_queue.json")

# End-card question on each short's final clip (headline, subline). Warm,
# inviting, no assumptions about the viewer's age or the star's gender.
# Avoid apostrophes and colons: they are ffmpeg drawtext escape hazards.
SHORT_END_PROMPTS = [
    ("Your Hollywood crush?", "Tell us in the comments"),
    ("Your favorite star?", "Tell us in the comments"),
    ("Remember this era?", "Share a memory below"),
    ("First movie you saw?", "Tell us in the comments"),
    ("Who should we show next?", "Name a star below"),
]

# Add each upload to a per-star playlist ("Mary Pickford - Rare Photos") plus
# a format playlist. Binge paths keep viewers on the channel. Needs the
# youtube scope, which the current token has. Best-effort: never blocks upload.
AUTO_PLAYLISTS = True

# Post a warm question as the channel's first comment on every upload.
# Requires the youtube.force-ssl scope; skipped (logged once) until the token
# is re-authorised with it.
AUTO_FIRST_COMMENT = True

# Pool depth for shorts (2026-09-22). Minimum usable photos for a short to be
# published at all, and how many candidate rows to line up per short.
SHORT_MIN_CLIPS = 10
SHORT_CANDIDATE_MULT = 3.0

# Shorts personality (2026-09-27). Humor hook on the opening frames, a real
# quote from the featured star mid-way (star_data.QUOTES: sourced film lines
# only), and the star bar for a 13-photo short. Flip to False to disable.
SHORT_HUMOR_HOOKS = True
SHORT_QUOTE_CARDS = True
SHORT_STAR_MIN_ROWS = 11
SHORT_REUSE_DAYS = 14        # cooldown in the shorts-only ledger (short_used)
# Owner call 2026-09-27: shorts can be mixed reels of many actresses and may
# reuse long-form photos (shorts keep their own `short_used` ledger). Star
# shorts become an occasional variety format rather than the goal.
SHORT_STAR_RATE = 0.3        # share of shorts that TRY to be about one star
SHORT_WIT_LINES = True       # era-fitting one-liners on a few mid clips
SHORT_WIT_PER_SHORT = 3

# FORMAL MONTAGE (owner, 2026-09-28): the channel's best shorts (Jul-Sep 2025,
# 1.6k-4.8k views) showed the WHOLE photo on black with one centred caption
# per photo (name, year, light detail), ran ~55s on "Soul and Mind - E's Jammy
# Jams", and had short Title Case titles. 'montage' reproduces that; 'playful'
# brings back the humor hook / one-liners / lower name plate of 2026-09-27.
SHORT_LAYOUT = 'fit'               # 'fit' = whole photo on black; 'cover' = crop to fill
SHORT_CAPTION_STYLE = 'history'    # 'history' (2026-10, see HISTORY LENS) | 'montage' | 'playful'
SHORT_MUSIC_WEIGHTS = {"Soul and Mind": 6, "Nighttime Stroll": 2}   # others weigh 1
SHORT_TITLE_STYLE = 'history'      # 'history' (2026-10) | 'classic' = 2025 hit formula | 'hooky'
LONGFORM_MONTAGE_CAPTIONS = True   # house-style captions for long-form when Gemini is off

# ---------------------------------------------------------------------------
# HISTORY LENS (owner, 2026-10): "use the lens of history to educate... well
# packaged historical snippets and a well curated flow of events". Every video
# walks forward through time: a year ticker, era chapters, "that year..."
# context lines and themed story shorts. history_data.py holds the facts.
# Each switch below reverts one piece.
# ---------------------------------------------------------------------------
SHORT_THEME_RATE = 0.4             # share of shorts told as a themed story (WWII, talkies...)
SHORT_HISTORY_CLIPS = 12           # cold open + 11 photos in date order (~54s with the history lines)
SHORT_HISTORY_HOOK_DURATION = 4.0  # the cold open carries the short's promise: give it time to read
SHORT_HISTORY_IMAGE_DURATION = 4.4 # per photo; "That year" lines get +0.9s, the quote up to +1.5s
SHORT_HISTORY_LINES = 3            # "That year, ..." context lines per short
SHORT_TICKER = True                # gold year + era label in the bar above the photo
SHORT_KEYLINE = True               # thin gold frame line around the photo (vintage print look)
SHORT_FILM_GRAIN = True            # faint moving film grain
SHORT_PHOTO_MAX_H = 0.76           # photo height cap (leaves room for the ticker above)
SHORT_CAPTION_WIDTH = 840          # px; keeps captions clear of the Shorts like/comment rail
SHORT_HISTORY_PROMPTS = [          # end-card questions (no apostrophes or colons)
    ("Which decade was the best?", "Tell us in the comments"),
    ("Which era would you visit?", "Tell us in the comments"),
    ("Who did we miss?", "Name a star below"),
    ("Remember these faces?", "Share a memory below"),
]
LONGFORM_CHRONOLOGICAL = False     # 2026-12: peak-first glamour ordering (1945-79 first, never 1920s at 1:00)
LONGFORM_ERA_CARDS = False         # 2026-12: no mid-video text walls interrupting TV flow
LONGFORM_SERIF_CAPTIONS = False    # 2026-12: crisp bold sans-serif for 10-ft TV readability
LONGFORM_THEME_RATE = 0.25         # share of long-form days told as a life-moments theme
                                   # (screen couples, bathing beauties) when the pool can fill it
ERA_CARD_DURATION = 6              # seconds per chapter card (when LONGFORM_ERA_CARDS=True)
LONGFORM_HISTORY_EVERY = 0         # 2026-12: OFF — removes unrelated year trivia ("Disneyland opened")
PLAYLIST_BACKFILL_PER_RUN = 4      # past videos added to empty star playlists per run (50 quota each)
STATS_SNAPSHOT = True              # daily read-only stats of recent uploads -> seed_data/stats/
TUNER_ENABLED = True               # analytics.collect() + tuner.update() before each daily run;
                                   # leans the format mix toward winners (see tuner.py)


def _first_font(cands):
    """First existing font file; on Linux, also search the font tree."""
    for p in cands:
        if p and os.path.exists(p):
            return p
    import glob
    for pat in ('/usr/share/fonts/**/P052-Bold.otf', '/usr/share/fonts/**/DejaVuSerif-Bold.ttf'):
        hits = glob.glob(pat, recursive=True)
        if hits:
            return hits[0]
    return CAPTION_FONT_FILE


# Vintage serif for the ticker, era cards and history captions: P052 (a
# Palatino design, fonts-urw-base35) on the runner, DejaVu Serif if that
# package is missing, Palatino/Georgia on Windows.
SERIF_FONT_FILE = _first_font([
    '/usr/share/fonts/opentype/urw-base35/P052-Bold.otf',
    '/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf',
    r'C:\Windows\Fonts\palab.ttf',
    r'C:\Windows\Fonts\georgiab.ttf',
])
def _italic_font():
    import glob
    for p in ('/usr/share/fonts/opentype/urw-base35/P052-BoldItalic.otf',
              r'C:\Windows\Fonts\palabi.ttf', r'C:\Windows\Fonts\georgiaz.ttf'):
        if os.path.exists(p):
            return p
    hits = glob.glob('/usr/share/fonts/**/P052-BoldItalic*', recursive=True)
    return hits[0] if hits else SERIF_FONT_FILE


# Long-form captions: bold upright serif when LONGFORM_SERIF_CAPTIONS=True,
# or crisp bold sans-serif (CAPTION_FONT_FILE) when False.
LONGFORM_CAPTION_FONT = SERIF_FONT_FILE if LONGFORM_SERIF_CAPTIONS else CAPTION_FONT_FILE
SERIF_FONT_REGULAR = _first_font([
    '/usr/share/fonts/opentype/urw-base35/P052-Roman.otf',
    '/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf',
    r'C:\Windows\Fonts\pala.ttf',
    r'C:\Windows\Fonts\georgia.ttf',
])
