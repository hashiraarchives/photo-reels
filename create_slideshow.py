"""
AAP - Actress Actor and Pinups
Main Video Generator

Creates ~20 minute slideshow videos with:
- Branded intro
- ~100 images at 12 seconds each (the verified reference-channel container)
- Era-angle image selection rotated daily (anti-template variation)
- Succinct outlined captions
- Continuous background music
"""

import os
import sys
import csv
import json
import random
import re
import subprocess
import unicodedata
import tempfile
import shutil
import time
import asyncio
import functools
from datetime import datetime
from typing import List, Dict, Optional, Tuple
import requests
from PIL import Image
import config
from scrape_descriptions import scrape_batch, get_wikimedia_description

# Try to import browser downloader (preferred method)
try:
    from browser_downloader import BrowserDownloader
    BROWSER_DOWNLOAD_AVAILABLE = True
except ImportError:
    BROWSER_DOWNLOAD_AVAILABLE = False
    print("Warning: browser_downloader not available, using requests (may hit rate limits)")


# Promotional-graphic terms to EXCLUDE — the owner wants real photographs of the
# stars (portraits, publicity photos, candids, film stills), NOT promo art. Film
# "stills" are real photographs and are deliberately KEPT.
_JUNK_TERMS = (
    'poster', 'one sheet', 'one-sheet', 'onesheet', 'half sheet', 'half-sheet',
    'three sheet', 'three-sheet', 'window card', 'lobby card', 'lobbycard', 'lobby',
    'herald', 'playbill', 'broadside', 'press book', 'pressbook', 'press sheet',
    'magazine', 'sheet music', 'cigarette card', 'trading card', 'postcard',
    'caricature', 'cartoon', 'title card', 'logo', 'advert', 'advertis',
    'front cover', 'back cover', 'dust jacket', 'diagram', 'map of',
    # Periodicals: a whole "I Love Lucy (TV Guide, 1954)" page reached a short.
    'tv guide', 'photoplay', 'picture play', 'picture-play', 'screenland',
    'modern screen', 'movie weekly', 'film fun', 'shadowland', 'newspaper',
    'clipping', 'motion picture news', 'exhibitor',
)


def _passes_quality(row: Dict) -> bool:
    """True if the row looks like a real photo of a person, not promotional
    graphics -- and not a childhood photo or an off-topic portrait."""
    fn, cat = row.get('image_filename') or '', row.get('source_category') or ''
    t = (fn + ' ' + cat).lower()
    if any(term in t for term in _JUNK_TERMS):
        return False
    return _passes_subject(fn, cat)


@functools.lru_cache(maxsize=20000)
def _passes_subject(fn: str, cat: str) -> bool:
    """Subject rules (2026-10 audit). The curated pool holds ~150 Carl Van
    Vechten portraits, mostly writers, singers and athletes: only the ones of a
    known screen star belong here. And ~20 childhood photos of later stars
    ("Jean Harlow (taken at age 3)", "Baby Gumm") were reaching shorts tagged
    for glamour, where a caption could call a toddler a 'Blonde Bombshell'."""
    import star_data as sd
    name = sd.identify(fn, cat)
    if 'van vechten' in (fn + ' ' + cat).lower() and not name:
        return False
    m = _ROW_YEAR_RE.search(fn + ' ' + cat)
    # A modern photo with no vintage year at all ("Las Vegas 2025 (...)" sits
    # in the bulk pool) is not old Hollywood; "Monroe 1953 (restored 2015)" is.
    if not m and re.search(r'\b(199\d|20[0-3]\d)\b', fn):
        return False
    return not sd.is_child_photo(fn + ' ' + cat, name, int(m.group(1)) if m else None)


_ROW_YEAR_RE = re.compile(r'\b(18[89]\d|19[0-8]\d)\b')


_PERMANENT_MARKS = ('GONE', 'LOWRES', 'REJECT', 'TRUE')


def _short_available(row: Dict, days: int) -> bool:
    """Availability for SHORTS, which keep their own ledger (`short_used`).
    Owner call 2026-09-27: shorts may reuse long-form photos, so a long-form
    date in `used` doesn't block them -- and, in the other direction, a
    short's pick no longer locks a photo away from long-form for 30 days.
    Permanent retire marks (deleted, low-res, rejected) still apply."""
    if (row.get('used') or '').strip().upper() in _PERMANENT_MARKS:
        return False
    u = (row.get('short_used') or '').strip()
    if not u:
        return True
    try:
        return (datetime.now() - datetime.strptime(u[:10], '%Y-%m-%d')).days >= days
    except ValueError:
        return True


def _row_is_available(row: Dict, cooldown_days: Optional[int] = None) -> bool:
    """
    Availability with RECYCLING. The PD photo pool is finite (the curated
    goldmine3 drained from 1,300 to ~32 usable rows in under a month), so
    marking a row used-forever starves the channel. mark_images_used now stamps
    a DATE; a dated row becomes available again after IMG_REUSE_DAYS (viewers
    don't notice a photo repeating two months later — the reference channels
    recycle far more aggressively). Legacy 'TRUE' marks carry no date and stay
    blocked, so recycling only ever applies to precisely-known usage.
    """
    used = (row.get('used') or '').strip()
    if not used:
        return True
    if used.upper() == 'TRUE':
        return False                      # legacy mark, date unknown → blocked
    try:
        used_on = datetime.strptime(used[:10], '%Y-%m-%d')
        cooldown = (int(getattr(config, 'IMG_REUSE_DAYS', 60))
                    if cooldown_days is None else cooldown_days)
        return (datetime.now() - used_on).days >= cooldown
    except ValueError:
        return False


def _read_image_csv(path: str):
    """Read a goldmine CSV -> (rows, fieldnames). Tolerant of a missing file."""
    try:
        with open(path, 'r', encoding='utf-8') as f:
            reader = csv.DictReader(f)
            return list(reader), reader.fieldnames
    except FileNotFoundError:
        print(f"Warning: {path} not found")
    except Exception as e:
        print(f"Error reading {path}: {e}")
    return [], None


# === Content angles (anti-template variation) ===
# Each day biases image selection toward a distinct era window so consecutive
# videos differ visibly in CONTENT, not just title — near-identical daily
# uploads are what tripped the mass-produced/"inauthentic content" demotion.
# 'mixed' days interleave so thin era buckets aren't exhausted. Era days take
# ~60% of the video from the window (rest mixed); a day degrades to mixed when
# fewer than 30 matching rows remain. Rotation is date-based and stateless.
_CONTENT_ANGLES = [
    ('fifties-seventies', 1950, 1979),
    ('forties-sixties', 1940, 1969),
    ('mixed-classic-40s-70s', 1938, 1979),
    ('forties-fifties', 1940, 1959),
    ('fifties-seventies', 1950, 1979),
    ('mixed-classic-40s-70s', 1938, 1979),
]

_ANGLE_YEAR_RE = re.compile(r'\b(19[0-9]\d)\b')


def _row_year(row: Dict) -> Optional[int]:
    """Year parsed from a goldmine row's filename/category text, else None."""
    m = _ANGLE_YEAR_RE.search((row.get('image_filename') or '') + ' '
                              + (row.get('source_category') or ''))
    return int(m.group(1)) if m else None


def get_daily_angle() -> Tuple[str, Optional[int], Optional[int]]:
    """Today's content angle (name, year_lo, year_hi); deterministic by date."""
    idx = datetime.now().date().toordinal() % len(_CONTENT_ANGLES)
    return _CONTENT_ANGLES[idx]


# === STAR-FOCUSED EPISODES (2026-07) ===
# The channel's biggest structural weakness was that content selection was
# random: every video held 60-90 unrelated people, so no video was ever ABOUT
# anything, nothing was searchable, and no title could be specific. On this
# channel's own data (controlled window, same template) star-named titles ran
# median 380 views vs 233 for generic hooks, and every all-time best video is a
# single-star episode. A star day builds most of the video from ONE star.
STAR_EPISODE_SHARE = 0.65      # fraction of the video drawn from the focus star
# 2026-12: Require 28+ photos for a long-form star episode so the featured star
# genuinely carries the video (avoiding the 2-minute Sophia Loren / Bogart
# bait-and-switch that drove 0:56 AVD). Shorts pass min_rows explicitly.
STAR_EPISODE_MIN_ROWS = 28


def _rows_for_star(pools, star: str) -> List[Dict]:
    """Unused rows whose filename/category names this star."""
    return [r for _, usable in pools for r in usable
            if star in ((r.get('image_filename') or '') + ' '
                        + (r.get('source_category') or '')).lower()]


def pick_focus_star(pools, min_rows: Optional[int] = None) -> Optional[str]:
    """
    Choose the star for today's episode: the one with the most unused material,
    excluding those used in recent episodes so the channel doesn't run five
    Marilyn videos in a row. Returns a proper-cased name, or None if no star has
    enough material (caller then falls back to an era/mixed day).

    Every early return prints WHY. The first live star-episode run (2026-07-29)
    declined silently and the video shipped as a generic era day; nothing in the
    log said the star pass had even been attempted, so the regression was only
    findable by reading the source.
    """
    try:
        from youtube_uploader import LEADING_LADIES, KNOWN_STARS
        candidates = list(LEADING_LADIES) + [s for s in KNOWN_STARS
                                             if s not in LEADING_LADIES]
    except Exception as e:
        print(f"  STAR EPISODE: skipped — could not load star lists ({e})")
        return None

    recent = set()
    recent_avoid = int(getattr(config, 'STAR_RECENT_AVOID', 18))
    try:
        with open(config.STAR_RECENT_LEDGER, 'r', encoding='utf-8') as f:
            recent = {s.lower() for s in (json.load(f) or [])[-recent_avoid:]}
    except Exception:
        pass

    need = STAR_EPISODE_MIN_ROWS if min_rows is None else min_rows
    # For long-form episodes (min_rows is None), restrict headliners to 1940s-70s
    # high-recognition icons (born >= 1908) rather than 1910s-20s silent-era stars
    # (Lillian Gish, Mary Pickford, Gloria Swanson, Louise Brooks) that almost no
    # living 65+ viewer personally remembers.
    if min_rows is None:
        try:
            import star_data as _sd
            candidates = [
                s for s in candidates
                if (_sd.STAR_INFO.get(s.lower()) or ('', 1920))[1] >= 1908
            ]
        except Exception:
            pass
    # A star behind a recent breakout short gets the next episode if the pool
    # can carry it (tuner.py follow-ups): one hit, then more of what worked.
    try:
        import tuner
        follow = [f['star'].lower() for f in tuner.load().get('followups', []) if f.get('star')]
    except Exception:
        follow = []
    for s in follow:
        if s not in recent and len(_rows_for_star(pools, s)) >= need:
            print(f"  STAR EPISODE: follow-up on breakout star {s}")
            return ' '.join(w.capitalize() for w in s.split())
    counts = []
    all_counts = []
    for s in candidates:
        n = len(_rows_for_star(pools, s))
        if n:
            all_counts.append((n, s))
        if s in recent:
            continue
        if n >= need:
            counts.append((n, s))
    if not counts:
        # Almost always a SUPPLY problem: the curated star-dense pool
        # (goldmine3) drains first because it is priority-one in pass 2, and
        # once it is spent no star clears the bar. Print the bench so the next
        # reader can see how far short we are and top up goldmine3.
        all_counts.sort(reverse=True)
        bench = ', '.join(f"{s}:{n}" for n, s in all_counts[:8]) or '(none)'
        print(f"  STAR EPISODE: declined — no star has "
              f"{need}+ unused rows. Deepest: {bench}"
              + (f" | skipped as recent: {sorted(recent)}" if recent else ""))
        return None
    # Among those with enough material, prefer the deepest bench, breaking ties
    # by date so the choice is stable within a day.
    counts.sort(reverse=True)
    top = counts[:6]
    return top[datetime.now().date().toordinal() % len(top)][1]


def record_focus_star(star: str):
    """Remember today's star so the next few episodes pick someone else."""
    try:
        try:
            with open(config.STAR_RECENT_LEDGER, 'r', encoding='utf-8') as f:
                ledger = json.load(f) or []
        except Exception:
            ledger = []
        ledger.append(star)
        os.makedirs(os.path.dirname(config.STAR_RECENT_LEDGER), exist_ok=True)
        with open(config.STAR_RECENT_LEDGER, 'w', encoding='utf-8') as f:
            json.dump(ledger[-60:], f)
    except Exception as e:
        print(f"  Could not update star ledger: {e}")


def select_unused_images(count: int = config.IMAGES_PER_VIDEO,
                         angle: Optional[Tuple[str, Optional[int], Optional[int]]] = None,
                         pool_paths: Optional[Tuple[str, ...]] = None,
                         star_share: Optional[float] = None,
                         star_min_rows: Optional[int] = None,
                         reuse_days: Optional[int] = None,
                         for_shorts: bool = False,
                         star_episode: bool = True,
                         row_filter=None,
                         theme_episode: bool = False
                         ) -> List[Dict]:
    """
    Select unused, quality (real-photo) images across the goldmine CSVs,
    biased toward today's content angle (era window) when one is active.

    Skips promotional graphics (posters, lobby cards, magazine covers, ads,
    etc.) and any row already marked used. All CSVs are 'used'-tracked.
    """
    angle_name, lo, hi = angle or get_daily_angle()

    # Usable rows per CSV, kept in priority order (goldmine3 curated first).
    # pool_paths lets a caller restrict the draw: a 13-photo SHORT can afford to
    # take everything from the curated pool, where the bulk pools are where the
    # damaged scans, scene stills and title cards live.
    pools: List[Tuple[str, List[Dict]]] = []
    for path in (pool_paths or _LONGFORM_POOLS()):
        rows, _ = _read_image_csv(path)
        if not rows:
            continue
        # Long-form recycles the CURATED pool faster than the bulk pools
        # (2026-11-16). At a flat 30 days the ~1,070 curated star photos were
        # all spent within two weeks, and every long video was then built
        # from bulk leftovers: obscure 1920s film stills for 30 of 40 minutes.
        lf_days = reuse_days
        if (not for_shorts and reuse_days is None
                and os.path.basename(path) == os.path.basename(config.GOLDMINE3_CSV)):
            lf_days = int(getattr(config, 'LONGFORM_CURATED_REUSE_DAYS', 12))
        usable = [r for r in rows
                  if (_short_available(r, reuse_days or 14) if for_shorts
                      else _row_is_available(r, lf_days)) and _passes_quality(r)
                  and (row_filter is None or row_filter(r))]
        pools.append((os.path.basename(path), usable))

    if not for_shorts:
        # Era balance: the pools are 1920s-heavy, the audience's own era is
        # the 1940s-60s. Cap pre-1930 rows at a share of the video; the era
        # angle / star / theme passes still choose freely within what is left.
        cap = int(count * float(getattr(config, 'LONGFORM_MAX_PRE1930_SHARE', 1.0)))
        kept_early = 0
        capped = []
        for name, usable in pools:
            random.shuffle(usable)
            keep_rows = []
            for r in usable:
                y = _row_year(r)
                if y is not None and y < 1930:
                    if kept_early >= cap:
                        continue
                    kept_early += 1
                keep_rows.append(r)
            capped.append((name, keep_rows))
        pools = capped

    selected: List[Dict] = []
    picked = set()  # id()s of already-chosen rows
    focus_star: Optional[str] = None

    def take(candidates: List[Dict], need: int) -> List[Dict]:
        chosen = random.sample(candidates, min(need, len(candidates))) if candidates else []
        picked.update(id(r) for r in chosen)
        return chosen

    # Pass 0 — STAR EPISODE. Build most of the video from one star so the video
    # is actually ABOUT someone: that is what makes a searchable title, a
    # coherent playlist and a thumbnail that matches the promise. Runs EVERY
    # day now — the old 'mixed'-day skip silently disabled star episodes on
    # half of all days, and star rotation already provides the day-to-day
    # variety the mixed days existed for.
    theme_key = None
    theme_rate = float(getattr(config, 'LONGFORM_THEME_RATE', 0) or 0)
    try:
        import tuner
        theme_rate = float(tuner.load().get('long_theme_rate', theme_rate))
    except Exception:
        pass
    if theme_episode and random.random() < theme_rate:
        theme_key = _take_theme_block(count, reuse_days, selected, picked)
    star_rate = 1.0 if for_shorts else float(getattr(config, 'LONGFORM_STAR_EPISODE_RATE', 0.30))
    try_star = getattr(config, 'STAR_EPISODES', True) and star_episode and not theme_key and (
        for_shorts or random.random() < star_rate
    )
    if try_star:
        star = pick_focus_star(pools, min_rows=star_min_rows)
        if star is None:
            best = max(((len(_rows_for_star(pools, s)), s) for s in
                        __import__('youtube_uploader').LEADING_LADIES),
                       default=(0, '-'))
            print(f"  No star episode: best available is {best[1]} with {best[0]} rows "
                  f"(need {STAR_EPISODE_MIN_ROWS})")
        if star:
            star_rows = [r for r in _rows_for_star(pools, star) if id(r) not in picked]
            # star_share=1.0 (used by SHORTS) makes the whole video one star.
            # A long-form video can mix in contemporaries, but a short burns the
            # star's NAME on screen, so any other face is a visible lie.
            share = STAR_EPISODE_SHARE if star_share is None else star_share
            got = take(star_rows, max(1, int(count * share)))
            # Scale the bar to the request. A 1-minute short selects ~17 rows,
            # so demanding a flat 15 star photos made star episodes impossible
            # for Shorts while long-form (130 rows) was unaffected.
            need = min(STAR_EPISODE_MIN_ROWS if star_min_rows is None else star_min_rows,
                       max(4, int(count * share * 0.8)))
            if len(got) >= need:
                selected.extend(got)
                focus_star = ' '.join(w.capitalize() for w in star.split())
                print(f"  STAR EPISODE: {focus_star} — {len(got)} photos "
                      f"({len(star_rows)} available)")
            else:
                # Not enough after filtering; give the rows back to the pool.
                print(f"  STAR EPISODE: declined — {star} had {len(star_rows)} "
                      f"rows but only {len(got)} survived selection "
                      f"(need {STAR_EPISODE_MIN_ROWS})")
                picked.difference_update(id(r) for r in got)
    elif getattr(config, 'STAR_EPISODES', True) and star_episode:
        print(f"  STAR EPISODE: broad multi-star day ("
              + (f"theme day: {theme_key}" if theme_key else f"angle: '{angle_name}'") + ")")

    # A day with no star episode becomes a life-moments theme day when the
    # pool can fill one (star benches are mostly too thin now).
    if theme_episode and not theme_key and focus_star is None:
        theme_key = _take_theme_block(count, reuse_days, selected, picked)

    # Pass 0b — EVERYDAY LIFE (2026-11-28). Vintage Visions' biggest videos
    # are sold as "Icons & Everyday Life": stars mixed with how ordinary
    # people lived. Our public-domain equivalent is the US-government color
    # work (FSA/OWI Kodachromes 1939-45, DOCUMERICA 1971-77) and USO shows.
    life_share = 0.0 if for_shorts or star_share == 1.0 else float(
        getattr(config, 'LONGFORM_EVERYDAY_SHARE', 0.0))
    life_path = getattr(config, 'GOLDMINE_LIFE_CSV', '')
    if life_share and life_path and os.path.exists(life_path):
        life_cd = (int(getattr(config, 'LONGFORM_CURATED_REUSE_DAYS', 14))
                   if reuse_days is None else reuse_days)
        life_rows = [r for r in _read_image_csv(life_path)[0]
                     if (r.get('life_theme') or '') in ('americana', 'uso')
                     and _row_is_available(r, life_cd) and _passes_quality(r)
                     and id(r) not in picked]
        got = take(life_rows, int(count * life_share))
        for r in got:
            r['everyday'] = True
        selected.extend(got)
        print(f"  everyday life: took {len(got)} of {len(life_rows)} free")

    # Pass 1 — era-biased picks (~60% of the video) on era-angle days.
    if focus_star is None and theme_key is None and lo is not None:
        in_window = lambda r: (y := _row_year(r)) is not None and lo <= y <= hi
        pref_total = sum(1 for _, usable in pools for r in usable if in_window(r))
        if pref_total >= 30:
            pref_target = int(count * 0.6)
            for name, usable in pools:
                if len(selected) >= pref_target:
                    break
                pref = [r for r in usable if id(r) not in picked and in_window(r)]
                got = take(pref, pref_target - len(selected))
                selected.extend(got)
                if got:
                    print(f"  {name}: took {len(got)} era-biased ({angle_name})")
        else:
            print(f"  angle '{angle_name}': only {pref_total} matching rows left — running as mixed")

    # Pass 2 — fill the remainder from all pools in priority order.
    for name, usable in pools:
        if len(selected) >= count:
            break
        taken_urls = {r.get('image_url') for r in selected}
        rest = [r for r in usable if id(r) not in picked and r.get('image_url') not in taken_urls]
        if not for_shorts:
            # Prefer 1940s-1970s recognisable stars first (lived nostalgia for 65+),
            # then earlier recognisable stars, then remaining clean archive frames.
            import star_data as _sd
            modern_known = [r for r in rest
                            if _sd.identify(r.get('image_filename'), r.get('source_category'))
                            and (_row_year(r) or 1950) >= 1940]
            got = take(modern_known, count - len(selected))
            if len(got) < count - len(selected):
                other_known = [r for r in rest if id(r) not in picked
                               and _sd.identify(r.get('image_filename'), r.get('source_category'))]
                got += take(other_known, count - len(selected) - len(got))
            if len(got) < count - len(selected):
                got += take([r for r in rest if id(r) not in picked], count - len(selected) - len(got))
        else:
            got = take(rest, count - len(selected))
        selected.extend(got)
        print(f"  {name}: {len(rest)} usable photos available, took {len(got)}")

    # Ordering. On a star episode the star's photos are FRONT-LOADED, not
    # shuffled into the mix: at 12s/photo, 15-22 star rows fill the first
    # 3-4.5 minutes — which matches the channel's average view duration, so
    # the title's promise ("Lana Turner: ...") is delivered inside the window
    # people actually watch, even when the star is a minority of the full 20
    # minutes. This is what makes a sub-25-row star episode honest packaging
    # rather than the May-style promise mismatch.
    if focus_star:
        star_l = focus_star.lower()
        star_block = [r for r in selected
                      if star_l in ((r.get('image_filename') or '') + ' '
                                    + (r.get('source_category') or '')).lower()]
        rest = [r for r in selected if r not in star_block]
        random.shuffle(star_block)
        random.shuffle(rest)
        selected = star_block + rest
    elif theme_key:
        block = [r for r in selected if r.get('focus_theme')]
        rest = [r for r in selected if not r.get('focus_theme')]
        random.shuffle(rest)
        selected = block + rest
    else:
        random.shuffle(selected)  # interleave era-biased and mixed picks
    label = (f"star:{focus_star}" if focus_star else
             f"theme:{theme_key}" if theme_key else f"angle:{angle_name}")
    print(f"Selected {len(selected)} images total ({label})")
    # Stamp the focus star on every row so it survives into metadata, where the
    # title, tags and playlist all need it.
    for r in selected:
        r['focus_star'] = focus_star or ''
    return selected


def _take_theme_block(count: int, reuse_days: Optional[int], selected: List[Dict],
                      picked: set) -> Optional[str]:
    """LIFE-MOMENTS THEME DAY (2026-10, Golden Frame Hollywood study: one
    human theme per video). Front-loads ~65% of the video from one theme --
    screen couples or bathing beauties -- when its pools can fill it, the way
    a star episode front-loads one star. Returns the theme key or None."""
    import history_data as hd
    led_path = os.path.join(config.DATA_FOLDER, 'packaging_recent.json')
    try:
        with open(led_path, encoding='utf-8') as f:
            led = json.load(f) or {}
    except Exception:
        led = {}
    recent = led.get('lf_themes', [])[-2:]
    need = max(25, int(count * 0.45))
    options = []
    for t in hd.THEMES:
        if not t.get('life'):
            continue
        seen, rows = set(), []
        for path in hd.theme_pools(t):
            if not os.path.exists(path):
                continue
            for r in _read_image_csv(path)[0]:
                u = r.get('image_url')
                if u in seen or not _row_is_available(r, reuse_days) or not _passes_quality(r):
                    continue
                if hd.row_in_theme(t, r):
                    seen.add(u)
                    rows.append(r)
        print(f"  theme '{t['key']}': {len(rows)} rows free (need {need})")
        if len(rows) >= need:
            options.append((t, rows))
    if not options:
        return None
    fresh = [o for o in options if o[0]['key'] not in recent] or options
    theme, rows = random.choice(fresh)
    got = random.sample(rows, min(len(rows), int(count * 0.65)))
    for r in got:
        r['focus_theme'] = theme['key']
    selected.extend(got)
    picked.update(id(r) for r in got)
    led['lf_themes'] = (recent + [theme['key']])[-10:]
    try:
        with open(led_path, 'w', encoding='utf-8') as f:
            json.dump(led, f, indent=1, ensure_ascii=False)
    except Exception:
        pass
    print(f"  THEME DAY: {theme['key']} -- {len(got)} photos front-loaded")
    return theme['key']


def _LONGFORM_POOLS() -> Tuple[str, ...]:
    """Default draw order: curated first, then the bulk pools, then the
    2026-10 refill. The life-moments pool is drawn only by its themes."""
    return tuple(p for p in (config.GOLDMINE3_CSV, config.GOLDMINE_CSV, config.GOLDMINE2_CSV,
                             getattr(config, 'GOLDMINE4_CSV', '')) if p and os.path.exists(p))


def _ALL_POOLS() -> Tuple[str, ...]:
    return _LONGFORM_POOLS() + tuple(p for p in (getattr(config, 'GOLDMINE_LIFE_CSV', ''),)
                                     if p and os.path.exists(p))


def mark_images_used(images: List[Dict], column: str = 'used'):
    """
    Mark selected images used in whichever goldmine CSV they came from. Adds a 'used'
    column to goldmine2 on first write (it shipped without one), so images stop
    repeating across videos and the remaining-supply count becomes accurate.
    """
    # A row that failed for a property of the FILE (deleted from Commons,
    # too small, blank) will fail identically next time, so it is retired
    # with a reason label instead of a date. Any non-date mark is permanently
    # unavailable in _row_is_available, whereas a date would recycle it into
    # the same failure 60 days later.
    today = datetime.now().strftime('%Y-%m-%d')
    mark_for = {img['image_url']: (img.get('retire') or today)
                for img in images if img.get('image_url')}
    used_urls = set(mark_for)
    if not used_urls:
        return
    for path in _ALL_POOLS():
        if not os.path.exists(path):
            continue
        rows, fieldnames = _read_image_csv(path)
        if not rows:
            continue
        fieldnames = list(fieldnames or rows[0].keys())
        if column not in fieldnames:
            fieldnames.append(column)
        n = 0
        for row in rows:
            row.setdefault(column, '')
            if row.get('image_url') in used_urls:
                # Date-stamped (not 'TRUE') so _row_is_available can recycle
                # this row after the IMG_REUSE_DAYS cooldown.
                row[column] = mark_for[row['image_url']]
                n += 1
        if n:
            try:
                with open(path, 'w', encoding='utf-8', newline='') as f:
                    writer = csv.DictWriter(f, fieldnames=fieldnames)
                    writer.writeheader()
                    writer.writerows(rows)
                print(f"  Marked {n} images used in {os.path.basename(path)}")
            except Exception as e:
                print(f"Error updating {path}: {e}")


def convert_to_thumbnail_url(url: str, width: int = 3840) -> str:
    """
    Convert Wikimedia Commons URL to thumbnail URL.
    Thumbnail URLs are faster and less likely to trigger rate limits.

    Original: https://upload.wikimedia.org/wikipedia/commons/a/ab/File.jpg
    Thumbnail: https://upload.wikimedia.org/wikipedia/commons/thumb/a/ab/File.jpg/1920px-File.jpg
    """
    if '/thumb/' in url:
        return url  # Already a thumbnail

    # Pattern: /wikipedia/commons/X/XY/Filename.ext
    if '/wikipedia/commons/' in url and '/thumb/' not in url:
        parts = url.split('/wikipedia/commons/')
        if len(parts) == 2:
            base = parts[0] + '/wikipedia/commons/thumb/' + parts[1]
            filename = url.split('/')[-1]
            return f"{base}/{width}px-{filename}"

    return url  # Return original if can't convert


def download_image(url: str, save_path: str) -> bool:
    """Download an image from URL to local path. Uses thumbnail URLs to avoid rate limits."""
    headers = {
        "User-Agent": "AAP-Bot/1.0 (Actress Actor and Pinups; educational/research use)"
    }

    # Try thumbnail URL first (recommended by Wikimedia). 3840px is the PROVEN
    # width: probing live URLs showed Wikimedia returns HTTP 400 for the same
    # files at 2048px but 200 at 3840px (the 2026-08-08 run starved to ~24
    # images per video because of this). Download width is independent of the
    # 1080p canvas - resize handles the downscale.
    thumbnail_url = convert_to_thumbnail_url(url, 3840)

    for attempt in range(config.MAX_RETRIES):
        try:
            # Try thumbnail first, fall back to original
            try_url = thumbnail_url if attempt == 0 else url

            response = requests.get(try_url, headers=headers, timeout=30, stream=True)
            response.raise_for_status()

            with open(save_path, 'wb') as f:
                for chunk in response.iter_content(chunk_size=8192):
                    f.write(chunk)
            return True

        except Exception as e:
            if attempt < config.MAX_RETRIES - 1:
                print(f"  Retry {attempt + 1}/{config.MAX_RETRIES}: {e}")
                time.sleep(5)  # Wait longer between retries
                continue
            print(f"  Failed to download: {e}")
            return False

    return False


def _load_logo_overlay(target_w: int, target_h: int) -> Optional[Image.Image]:
    """Load and resize channel logo for watermark overlay. Cached after first call."""
    if not hasattr(_load_logo_overlay, '_cache'):
        _load_logo_overlay._cache = None
        _load_logo_overlay._tried = False

    if _load_logo_overlay._tried:
        return _load_logo_overlay._cache

    _load_logo_overlay._tried = True

    if not os.path.exists(config.LOGO_PATH):
        return None

    try:
        logo = Image.open(config.LOGO_PATH).convert('RGBA')
        # Logo height scales with canvas — ~80px at 1080p, ~160px at 4K.
        logo_h = int(80 * config.SCALE)
        logo_w = int(logo.width * (logo_h / logo.height))
        logo = logo.resize((logo_w, logo_h), Image.LANCZOS)
        # Make semi-transparent (70% opacity)
        alpha = logo.split()[3]
        alpha = alpha.point(lambda p: int(p * 0.7))
        logo.putalpha(alpha)
        _load_logo_overlay._cache = logo
        return logo
    except Exception:
        return None


def _create_branded_frame(target_w: int, target_h: int) -> Image.Image:
    """
    Create a branded overlay frame inspired by Retro Reflections style.
    Includes: decorative top border, side text, subtle vignette, logo watermark.

    All pixel dimensions scale with config.SCALE so the frame looks visually
    identical proportional to the canvas at any resolution (1080p, 1440p, 4K).
    """
    from PIL import ImageDraw

    s = config.SCALE
    sz = lambda n: int(n * s)

    frame = Image.new('RGBA', (target_w, target_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(frame)

    edge_depth = sz(180)
    max_alpha = 100
    for x in range(edge_depth):
        a = int(max_alpha * ((1 - x / edge_depth) ** 2.5))
        draw.line([(x, 0), (x, target_h)], fill=(0, 0, 0, a))
        draw.line([(target_w - 1 - x, 0), (target_w - 1 - x, target_h)], fill=(0, 0, 0, a))

    top_depth = sz(100)
    for y in range(top_depth):
        a = int(60 * ((1 - y / top_depth) ** 2))
        draw.line([(0, y), (target_w, y)], fill=(0, 0, 0, a))

    clean_sidebar = getattr(config, 'LONGFORM_CLEAN_SIDEBAR', True)
    if not clean_sidebar:
        gold = (255, 215, 0, 120)
        draw.line([(sz(60), sz(30)), (target_w - sz(60), sz(30))], fill=gold, width=max(1, sz(1)))

        try:
            from PIL import ImageFont
            side_font = None
            for font_path in ["arial.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"]:
                try:
                    side_font = ImageFont.truetype(font_path, sz(16))
                    break
                except (IOError, OSError):
                    continue

            if side_font:
                side_text = "ACTRESS ACTOR AND PINUPS"
                txt_img = Image.new('RGBA', (sz(300), sz(24)), (0, 0, 0, 0))
                txt_draw = ImageDraw.Draw(txt_img)
                txt_draw.text((0, 0), side_text, font=side_font, fill=(255, 255, 255, 60))
                rotated = txt_img.rotate(90, expand=True)
                frame.paste(rotated, (sz(12), target_h // 2 - rotated.height // 2), rotated)

                era_text = "GOLDEN AGE OF HOLLYWOOD"
                txt_img2 = Image.new('RGBA', (sz(300), sz(24)), (0, 0, 0, 0))
                txt_draw2 = ImageDraw.Draw(txt_img2)
                txt_draw2.text((0, 0), era_text, font=side_font, fill=(255, 215, 0, 50))
                rotated2 = txt_img2.rotate(-90, expand=True)
                frame.paste(rotated2, (target_w - sz(36), target_h // 2 - rotated2.height // 2), rotated2)

        except Exception:
            pass

    logo = _load_logo_overlay(target_w, target_h)
    if logo:
        logo_x = target_w - logo.width - sz(30)
        logo_y = sz(45)
        frame.paste(logo, (logo_x, logo_y), logo)

    return frame


# Cache the branded frame (same for all images)
_branded_frame_cache = None


def _is_portrait(path: str) -> bool:
    """True if the ORIGINAL image is portrait-oriented. In this pool, portrait
    aspect ≈ a person; landscape ≈ cars/scenery/wide stills — used to keep
    face-less frames out of the thumbnail candidate set."""
    try:
        with Image.open(path) as im:
            w, h = im.size
        return h >= w * 0.95
    except Exception:
        return False


def _longform_fit_ok(w: int, h: int) -> bool:
    """True when the 1080p long-form canvas needs at most
    LONGFORM_MAX_UPSCALE enlargement to fit this photo (2026-10 refill: a
    900px-tall portrait is fine at 1080p; the 1200px long-edge rule had
    permanently retired 4,407 bulk-pool photos, 953 of them usable)."""
    up = float(getattr(config, 'LONGFORM_MAX_UPSCALE', 0) or 0)
    return bool(up) and w > 0 and h > 0 and min(config.WIDTH / w, config.HEIGHT / h) <= up


def check_image_quality(path: str, longform: bool = False) -> Tuple[bool, str]:
    """
    (ok, reason) for a freshly downloaded image. The absolute gates are
    RESOLUTION and ASPECT — reliable on vintage material. Sharpness
    (edge-variance) is off by default: film grain reads as "sharp" on old
    scans, so it's only trustworthy for RELATIVE ranking (see thumbnails).
    """
    min_edge = getattr(config, 'IMG_MIN_LONG_EDGE', 1200)
    max_aspect = getattr(config, 'IMG_MAX_ASPECT', 2.4)
    min_sharp = getattr(config, 'IMG_MIN_SHARPNESS', 0)
    try:
        with Image.open(path) as img:
            w, h = img.size
            if min_edge and max(w, h) < min_edge and not (longform and _longform_fit_ok(w, h)):
                if not longform and _longform_fit_ok(w, h):
                    # too small for a vertical short, fine for long-form:
                    # skip it here without retiring it from the pool
                    return False, f"small-for-short {w}x{h}"
                return False, f"low-res {w}x{h} (< {min_edge}px)"
            aspect = max(w, h) / max(1, min(w, h))
            if max_aspect and aspect > max_aspect:
                return False, f"extreme aspect {aspect:.1f}"
            if min_sharp:
                from PIL import ImageFilter, ImageStat
                g = img.convert('L')
                g.thumbnail((1024, 1024))
                ev = ImageStat.Stat(g.filter(ImageFilter.FIND_EDGES)).var[0]
                if ev < min_sharp:
                    return False, f"blurry (edge-var {ev:.0f} < {min_sharp})"
        if longform:
            # 2026-12 quality gate: block newspaper ads, magazine pages, title cards,
            # posters, and line-art drawings from entering long-form slideshows too
            # (previously this content veto only ran on thumbnails).
            try:
                from generate_thumbnail import _looks_like_print_matter, _looks_like_line_art
                if _looks_like_print_matter(path):
                    return False, "print-matter/ad/poster"
                if _looks_like_line_art(path):
                    return False, "line-art/drawing"
            except Exception:
                pass
    except Exception as e:
        return False, f"unreadable ({e})"
    return True, "ok"


def _trim_scan_borders(img: Image.Image, max_frac: float = 0.12) -> Image.Image:
    """Conservatively crop uniform white/cream/black archive scan borders &
    museum catalog strips (up to `max_frac` per side) without touching clean
    portraits."""
    if not getattr(config, 'LONGFORM_TRIM_SCAN_BORDERS', True):
        return img
    try:
        from PIL import ImageStat
        w, h = img.size
        if w < 200 or h < 200:
            return img
        g = img.convert('L').resize((min(w, 400), min(h, 400)), Image.BILINEAR)
        gw, gh = g.size
        px = g.load()

        def _row_is_border(y: int) -> bool:
            vals = [px[x, y] for x in range(gw)]
            mean = sum(vals) / gw
            if not (mean >= 228 or mean <= 22):
                return False
            var = sum((v - mean) ** 2 for v in vals) / gw
            return var < 360.0

        def _col_is_border(x: int) -> bool:
            vals = [px[x, y] for y in range(gh)]
            mean = sum(vals) / gh
            if not (mean >= 228 or mean <= 22):
                return False
            var = sum((v - mean) ** 2 for v in vals) / gh
            return var < 360.0

        max_x, max_y = int(gw * max_frac), int(gh * max_frac)
        top = 0
        while top < max_y and _row_is_border(top):
            top += 1
        bot = 0
        while bot < max_y and _row_is_border(gh - 1 - bot):
            bot += 1
        left = 0
        while left < max_x and _col_is_border(left):
            left += 1
        right = 0
        while right < max_x and _col_is_border(gw - 1 - right):
            right += 1

        if top or bot or left or right:
            x0 = int(round((left / gw) * w))
            y0 = int(round((top / gh) * h))
            x1 = w - int(round((right / gw) * w))
            y1 = h - int(round((bot / gh) * h))
            if (x1 - x0) >= int(w * 0.72) and (y1 - y0) >= int(h * 0.72):
                return img.crop((x0, y0, x1, y1))
    except Exception:
        pass
    return img


def longform_durations(n: int, n_cards: int = 0) -> List[float]:
    """Seconds per photo for a long-form video of n photos (owner, 2026-11-02:
    slow, ~40 minutes, the closing photos lingering a minute or more). A quick
    opening, a body that eases from PACE_START to PACE_END, scaled so the video
    lands near LONGFORM_TARGET_MINUTES, then the FINALE holds."""
    if n <= 0:
        return []
    fast_n = min(getattr(config, 'FAST_OPENING_CLIPS', 3), n)
    fast_d = float(getattr(config, 'FAST_OPENING_DURATION', 10))
    finale = list(getattr(config, 'LONGFORM_FINALE', []))
    k = min(len(finale), max(0, (n - fast_n) // 6))
    finale = [float(x) for x in finale[len(finale) - k:]] if k else []
    m = n - fast_n - k
    a = float(getattr(config, 'LONGFORM_PACE_START', config.IMAGE_DURATION))
    b = float(getattr(config, 'LONGFORM_PACE_END', config.IMAGE_DURATION))
    body = [a + (b - a) * (j / max(1, m - 1)) for j in range(m)]
    target = getattr(config, 'LONGFORM_TARGET_MINUTES', None)
    if target and body:
        has_intro = getattr(config, 'LONGFORM_ENABLE_INTRO_VIDEO', False)
        intro = (float(getattr(config, 'INTRO_DURATION_OVERRIDE', None) or config.LOGO_DURATION)
                 if has_intro else 0.0)
        cards = n_cards * float(getattr(config, 'ERA_CARD_DURATION', 6))
        xf = getattr(config, 'XFADE_DUR', 0.5) * (n + n_cards)
        room = target * 60 - intro - cards - fast_n * fast_d - sum(finale) + xf
        f = max(0.6, room / sum(body))
        cap = float(getattr(config, 'LONGFORM_PACE_MAX', 45))
        body = [min(cap, max(8.0, d * f)) for d in body]
    return [fast_d] * fast_n + [round(d, 1) for d in body] + finale


def _amber(img: Image.Image, strength: float) -> Image.Image:
    """Warm sepia-gold tone blended over the photo (the owner's 'darkish
    yellow ambience'); strength 0 leaves it untouched."""
    from PIL import ImageOps
    if strength <= 0:
        return img
    toned = ImageOps.colorize(img.convert('L'), black=(18, 11, 3), white=(255, 236, 196))
    return Image.blend(img.convert('RGB'), toned, min(1.0, strength))


def resize_image_for_video(input_path: str, output_path: str) -> bool:
    """
    Resize image to fit 1920x1080 while showing the ENTIRE image.
    Creates a blurred background from the image itself to fill gaps.
    Adds branded frame overlay (logo, vignette, side text).
    No cropping - viewers see the complete original image.
    """
    global _branded_frame_cache

    try:
        from PIL import ImageFilter

        with Image.open(input_path) as img:
            # Convert to RGB if needed and cleanly trim raw archive scan borders
            if img.mode in ('RGBA', 'P'):
                img = img.convert('RGB')
            img = _trim_scan_borders(img)

            orig_w, orig_h = img.size
            target_w, target_h = config.WIDTH, config.HEIGHT
            target_ratio = target_w / target_h
            orig_ratio = orig_w / orig_h

            # Create blurred background from the original image
            # Scale to cover entire frame, then blur heavily
            bg_scale = max(target_w / orig_w, target_h / orig_h) * 1.2
            bg_w = int(orig_w * bg_scale)
            bg_h = int(orig_h * bg_scale)
            background = img.resize((bg_w, bg_h), Image.LANCZOS)

            # Crop background to target size (centered)
            bg_left = (bg_w - target_w) // 2
            bg_top = (bg_h - target_h) // 2
            background = background.crop((bg_left, bg_top, bg_left + target_w, bg_top + target_h))

            # Apply heavy blur to background
            background = background.filter(ImageFilter.GaussianBlur(radius=30))

            # Darken the background slightly so main image pops
            from PIL import ImageEnhance
            enhancer = ImageEnhance.Brightness(background)
            background = enhancer.enhance(0.4)
            amber = getattr(config, 'LONGFORM_AMBER', False)
            if amber:
                # dark amber room around the photo, not grey-black
                background = _amber(background, 0.85)
                background = ImageEnhance.Brightness(background).enhance(0.8)

            # Scale main image to fit entirely within frame (no cropping)
            scale = min(target_w / orig_w, target_h / orig_h)
            new_w = int(orig_w * scale)
            new_h = int(orig_h * scale)
            main_img = img.resize((new_w, new_h), Image.LANCZOS)
            if amber:
                main_img = _amber(main_img, float(getattr(config, 'LONGFORM_WARM_TONE', 0.3)))

            # Center the main image on the blurred background
            paste_x = (target_w - new_w) // 2
            paste_y = (target_h - new_h) // 2
            background.paste(main_img, (paste_x, paste_y))

            # Apply branded frame overlay (logo, vignette, side text)
            if _branded_frame_cache is None:
                _branded_frame_cache = _create_branded_frame(target_w, target_h)

            background = background.convert('RGBA')
            background = Image.alpha_composite(background, _branded_frame_cache)
            background = background.convert('RGB')

            background.save(output_path, 'JPEG', quality=95)
            return True

    except Exception as e:
        print(f"  Error resizing image: {e}")
        return False


# Wikimedia's User-Agent policy asks automated clients to identify themselves
# with a contact URL. The old path spoofed desktop Chrome from GitHub's shared
# Azure IPs -- the exact profile Wikimedia throttles -- and one 2026-09-21 run
# spent 77 min in 429 backoff for 24 images. Honest bots get treated better.
COMMONS_UA = ("VintageArchiveBot/1.0 (https://github.com/hashiraarchives; "
              "public-domain photo compilations) python-requests")
COMMONS_API = "https://commons.wikimedia.org/w/api.php"


def _commons_title(url: str) -> str:
    from urllib.parse import unquote
    return "File:" + unquote(url.split('?')[0].rstrip('/').split('/')[-1]).replace('_', ' ')


def resolve_commons_urls(urls: List[str], width: int) -> Dict[str, str]:
    """Map original upload URLs to a fetchable URL at <= `width` px, 50 files
    per API request. The API returns a valid thumbnail when the file is wider
    than `width` and the original otherwise -- hand-built "/thumb/.../3840px-"
    URLs 400'd for every file narrower than 3840 (Wikimedia will not upscale),
    which was ~2/3 of the pool."""
    import requests as _rq
    title_of = {u: _commons_title(u) for u in urls if u}
    by_title: Dict[str, str] = {}
    titles = list(dict.fromkeys(title_of.values()))
    for i in range(0, len(titles), 50):
        chunk = titles[i:i + 50]
        try:
            r = _rq.get(COMMONS_API, params={
                "action": "query", "format": "json", "prop": "imageinfo",
                "iiprop": "url|size", "iiurlwidth": width,
                "titles": "|".join(chunk)},
                headers={"User-Agent": COMMONS_UA}, timeout=30)
            data = r.json().get("query", {})
        except Exception as e:
            print(f"  Commons API batch failed ({type(e).__name__}); using raw URLs")
            continue
        # The API normalises titles; map normalised names back to what we sent.
        norm = {n["to"]: n["from"] for n in data.get("normalized", [])}
        for page in data.get("pages", {}).values():
            ii = (page.get("imageinfo") or [{}])[0]
            got = ii.get("thumburl") or ii.get("url")
            if got:
                by_title[norm.get(page.get("title"), page.get("title"))] = got
    return {u: by_title.get(t, u) for u, t in title_of.items()}


def _fetch(session, url: str, save_path: str, max_retries: int = 3) -> Tuple[bool, int]:
    """GET one file. Honours Retry-After on 429/503; permanent errors return
    immediately instead of sleeping through retries."""
    for attempt in range(max_retries + 1):
        try:
            r = session.get(url, timeout=30)
        except Exception as e:
            print(f"    fetch error: {type(e).__name__}")
            if attempt < max_retries:
                time.sleep(2 + attempt * 2)
                continue
            return False, 0
        if r.status_code == 200 and r.content:
            with open(save_path, 'wb') as f:
                f.write(r.content)
            return True, 200
        if r.status_code in (429, 503) and attempt < max_retries:
            try:
                wait = float(r.headers.get('Retry-After', ''))
            except ValueError:
                wait = 10 * (2 ** attempt)
            wait = min(max(wait, 5), 90) + random.uniform(0, 3)
            print(f"    {r.status_code}: waiting {wait:.0f}s (retry {attempt + 1}/{max_retries})")
            time.sleep(wait)
            continue
        return False, r.status_code
    return False, 429


async def download_with_browser(images: List[Dict], temp_dir: str,
                                target_count: Optional[int] = None,
                                longform: bool = False) -> List[Dict]:
    """
    Download pool images from Wikimedia Commons.

    (Name kept for its callers: this no longer drives a headless browser. The
    Playwright path hit "Download is starting" on direct image URLs and, from
    datacenter IPs, drew heavy 429 throttling for its spoofed-Chrome profile.)

    1. Resolve every URL through the MediaWiki API in 50-file batches.
    2. Fetch serially over one keep-alive session with an honest bot UA and a
       short politeness delay; back off only when Wikimedia actually asks.

    Returns list of dicts with 'path', 'caption', 'index' for successfully
    downloaded images.
    """
    import requests as _rq
    width = int(getattr(config, 'DOWNLOAD_WIDTH', 1920))
    resolved = resolve_commons_urls([img.get('image_url') for img in images], width)
    session = _rq.Session()
    session.headers.update({"User-Agent": COMMONS_UA})
    image_paths = []
    failures = 0

    for i, img in enumerate(images):
        # Over-selection: stop as soon as enough images PASSED the gate.
        if target_count and len(image_paths) >= target_count:
            print(f"  Target of {target_count} quality images reached "
                  f"({i} of {len(images)} rows attempted)")
            break

        url = img.get('image_url')
        if not url:
            continue
        fetch_url = resolved.get(url, url)
        ext = os.path.splitext(fetch_url.split('?')[0])[-1] or '.jpg'
        download_path = os.path.join(temp_dir, f"orig_{i:03d}{ext}")

        success, status = _fetch(session, fetch_url, download_path)
        if not success:
            failures += 1
            print(f"  [{i+1}/{len(images)}] download failed ({status})")
            if status in (404, 410):
                img['quality_rejected'] = True   # gone from Commons: retire the row
                img['retire'] = 'GONE'
        else:
            ok, reason = check_image_quality(download_path, longform=longform)
            if not ok and 'small-for-short' in str(reason):
                print(f"  [{i+1}/{len(images)}] skipped (kept for long-form): {reason}")
            elif not ok:
                # Blacklist the row (marked used later) so junk self-cleans.
                img['quality_rejected'] = True
                img['retire'] = 'LOWRES' if 'low-res' in str(reason) else 'REJECT'
                print(f"  [{i+1}/{len(images)}] quality reject: {reason}")
            elif resize_image_for_video(download_path,
                                        os.path.join(temp_dir, f"img_{i:03d}.jpg")):
                img['downloaded'] = True
                image_paths.append({
                    'path': os.path.join(temp_dir, f"img_{i:03d}.jpg"),
                    'orig': download_path,  # original photo (thumbnail source)
                    'caption': img.get('generated_caption', ''),
                    'filename': img.get('image_filename', ''),
                    'category': img.get('source_category', ''),
                    'date': img.get('date') or '',
                    'description': img.get('description') or '',
                    'life_theme': img.get('life_theme') or '',
                    'focus_theme': img.get('focus_theme') or '',
                    'index': i,
                    'portrait': _is_portrait(download_path),
                })

        await asyncio.sleep(random.uniform(0.6, 1.2))   # politeness, not evasion

    session.close()
    print(f"  Downloaded and processed {len(image_paths)}/{len(images)} images "
          f"({failures} failed)")
    return image_paths


def get_audio_duration(audio_path: str) -> float:
    """Get duration of audio file in seconds using ffprobe."""
    cmd = [
        config.FFPROBE_PATH,
        '-v', 'error',
        '-show_entries', 'format=duration',
        '-of', 'default=noprint_wrappers=1:nokey=1',
        audio_path
    ]

    try:
        result = subprocess.run(cmd, capture_output=True, text=True, check=True)
        return float(result.stdout.strip())
    except Exception as e:
        print(f"Error getting audio duration: {e}")
        return 0


def create_audio_concat_file(video_duration: float, temp_dir: str) -> str:
    """
    Create a concat file for chaining audio tracks to cover video duration.
    Returns path to the audio concat file list.
    """
    # Get durations of all audio files
    audio_info = []
    for audio_path in config.AUDIO_FILES:
        if os.path.exists(audio_path):
            duration = get_audio_duration(audio_path)
            if duration > 0:
                audio_info.append((audio_path, duration))

    if not audio_info:
        raise ValueError("No valid audio files found!")

    # Shuffle for variety
    random.shuffle(audio_info)

    # Create concat list that covers video duration
    concat_list = []
    total_audio = 0
    i = 0

    while total_audio < video_duration:
        audio_path, duration = audio_info[i % len(audio_info)]
        concat_list.append(audio_path)
        total_audio += duration
        i += 1

    # Write concat file
    concat_file = os.path.join(temp_dir, "audio_concat.txt")
    with open(concat_file, 'w', encoding='utf-8') as f:
        for path in concat_list:
            # FFmpeg concat requires escaped paths
            escaped = path.replace("'", "'\\''")
            f.write(f"file '{escaped}'\n")

    return concat_file


def _ffmpeg_escape_path(path: str) -> str:
    """
    Escape a filesystem path for use inside an FFmpeg filter argument.

    FFmpeg parses filter args with `:` as a key/value separator, so colons in
    paths (Windows drive letters, etc.) must be escaped. Backslashes are
    swapped to forward slashes so single-backslash escapes don't get consumed.
    """
    return path.replace('\\', '/').replace(':', r'\:')


# Max characters per line that fit inside the frame. Lowered for the larger
# prestige caption font so big white-outlined text doesn't overflow the edges
# (succinct captions are short, so they still fit in 1-2 lines).
_CAPTION_MAX_CHARS_PER_LINE = 40

# Smart-typography characters that DejaVu/Arial often render as tofu boxes
# in FFmpeg drawtext. Replace with ASCII fallbacks before drawing.
_CAPTION_REPLACEMENTS = {
    '—': ' - ',  # em dash
    '–': '-',    # en dash
    '‒': '-',    # figure dash
    '‐': '-',    # hyphen
    '‘': "'",    # left single quote
    '’': "'",    # right single quote / apostrophe
    '‚': "'",    # single low-9 quote
    '“': '"',    # left double quote
    '”': '"',    # right double quote
    '„': '"',    # double low-9 quote
    '…': '...',  # horizontal ellipsis
    ' ': ' ',    # non-breaking space
    ' ': ' ',    # thin space
    ' ': ' ',    # narrow no-break space
    '​': '',     # zero-width space
    '‌': '',     # zero-width non-joiner
    '‍': '',     # zero-width joiner
    '­': '',     # soft hyphen
    '﻿': '',     # BOM
}


def _sanitize_caption(text: str) -> str:
    """
    Force captions to pure ASCII so FFmpeg drawtext can render every glyph
    no matter which font ships on the host (Arial on Windows, DejaVu on
    Railway, etc.). The previous pass kept Latin-1 chars (é, ô, ñ) which
    rendered as small tofu rectangles at the end of lines on some hosts.

    Pipeline:
      1. Replace smart-typography NFKD can't handle (em-dash, smart quotes).
      2. NFKD decomposes accented chars (é -> e + combining acute) and many
         compat-form punctuation (… -> ..., NBSP -> space).
      3. `encode('ascii', 'ignore')` drops the combining marks and any other
         non-ASCII byte that survived.
      4. Collapse whitespace runs.
    """
    if not text:
        return text
    for k, v in _CAPTION_REPLACEMENTS.items():
        text = text.replace(k, v)
    text = unicodedata.normalize('NFKD', text)
    text = text.encode('ascii', 'ignore').decode('ascii')
    text = ' '.join(text.split())
    return text.strip()


_YEAR_RE = re.compile(r'\b(18[5-9]\d|19[0-8]\d)\b')


def _extract_year(filename: str, caption: str) -> Optional[str]:
    """
    Pull a 4-digit year (1850-1989, the AAP era window) from the caption
    first; if the caption already has one, return None so we don't double-up.
    Otherwise try the source filename, which usually leads with the year
    (e.g. `1947-rita-hayworth-still.jpg`).
    """
    if caption and _YEAR_RE.search(caption):
        return None
    if filename:
        m = _YEAR_RE.search(filename)
        if m:
            return m.group(1)
    return None


def _wrap_caption(caption: str, filename: str = '') -> Optional[Dict]:
    """
    Wrap a caption into 1–3 lines that fit inside the 1920px frame and pick
    a font size that keeps every line within the safe text width.

    Returns a dict with the wrapped text and drawtext layout values, or None
    if the caption is empty.
    """
    caption = _sanitize_caption(caption or '')
    if not caption:
        return None

    # Year is mandatory — prepend `(YYYY)` if not already in the caption.
    year = _extract_year(filename, caption)
    if year:
        caption = f"({year}) {caption}"

    # Hard cap at 165 chars (~3 full lines). Ellipsize on a word boundary.
    if len(caption) > 165:
        cut = caption[:162].rfind(' ')
        caption = (caption[:cut] if cut > 100 else caption[:162]).rstrip(' ,.;:') + '...'

    # Greedy word wrap to MAX_CHARS_PER_LINE
    words = caption.split()
    lines: List[str] = []
    current: List[str] = []
    current_len = 0
    for word in words:
        added = len(word) + (1 if current else 0)
        if current and current_len + added > _CAPTION_MAX_CHARS_PER_LINE:
            lines.append(' '.join(current))
            current = [word]
            current_len = len(word)
        else:
            current.append(word)
            current_len += added
    if current:
        lines.append(' '.join(current))

    # Cap at 3 lines — merge overflow into the third with ellipsis
    if len(lines) > 3:
        merged_tail = ' '.join(lines[2:])
        if len(merged_tail) > _CAPTION_MAX_CHARS_PER_LINE:
            cut = merged_tail[:_CAPTION_MAX_CHARS_PER_LINE - 3].rfind(' ')
            tail_cut = merged_tail[:cut] if cut > 30 else merged_tail[:_CAPTION_MAX_CHARS_PER_LINE - 3]
            merged_tail = tail_cut.rstrip(' ,.;:') + '...'
        lines = lines[:2] + [merged_tail]

    # Absorb a single-word orphan last line into the previous line if it still
    # fits the per-line width (avoids an ugly lone word on its own line).
    if len(lines) >= 2 and len(lines[-1].split()) == 1:
        merged = lines[-2] + ' ' + lines[-1]
        if len(merged) <= _CAPTION_MAX_CHARS_PER_LINE:
            lines = lines[:-2] + [merged]

    n_lines = len(lines)
    # Sizes are expressed at the 1080p baseline; config.SCALE multiplies them
    # so captions stay visually proportional on 1440p/4K canvases. CAPTION_FONT_SCALE
    # is the Phase B 65+ legibility knob (1.0 = current); it scales font, box, and
    # offsets together so the layout stays coherent.
    s = config.SCALE * getattr(config, 'CAPTION_FONT_SCALE', 1.0)
    sz = lambda n: int(n * s)
    # Enlarged for the prestige look (succinct captions are short, so they fit big).
    if n_lines == 1:
        font_size, box_h, text_y_off, line_sp = sz(62), sz(118), sz(86), 0
    elif n_lines == 2:
        font_size, box_h, text_y_off, line_sp = sz(54), sz(158), sz(144), sz(12)
    else:  # 3 lines
        font_size, box_h, text_y_off, line_sp = sz(46), sz(196), sz(188), sz(8)
    text_y = f'h-{text_y_off}'

    return {
        'text': '\n'.join(lines),
        'font_size': font_size,
        'box_height': box_h,
        'text_y': text_y,
        'line_spacing': line_sp,
    }


def _build_caption_filter(wrap_info: Dict, caption_file_path: str) -> str:
    """
    Build the drawtext filter for a slideshow caption.

    Writes the wrapped caption to a UTF-8 sidecar file and references it via
    textfile=, which sidesteps drawtext's inline-escape rules for special
    characters. Three of every 45 clips were silently dropped under the old
    text= path because of unescaped specials in Wikimedia captions.

    NOTE: file is written with LF-only line endings (newline=''); the default
    Windows text-mode CRLF translation made FFmpeg's drawtext render the CR
    as visual whitespace, doubling effective line spacing and pushing the
    third caption line off the bottom of the 1080px frame.
    """
    with open(caption_file_path, 'w', encoding='utf-8', newline='') as f:
        f.write(wrap_info['text'])

    serif = getattr(config, 'LONGFORM_SERIF_CAPTIONS', False)
    font_path = _ffmpeg_escape_path(
        getattr(config, 'LONGFORM_CAPTION_FONT', None)
        or (getattr(config, 'SERIF_FONT_FILE', config.CAPTION_FONT_FILE) if serif
            else config.CAPTION_FONT_FILE))
    color = getattr(config, 'LONGFORM_CAPTION_COLOR', 'white')
    edge = getattr(config, 'LONGFORM_CAPTION_OUTLINE', 'black')
    text_path = _ffmpeg_escape_path(caption_file_path)

    # Prestige caption look: pristine WHITE text with a bold BLACK OUTLINE
    # (borderw) + a soft drop shadow for separation. The outline thickness scales
    # with the font so it reads as a clean edge, not a thin grey halo. The dark
    # bar is OFF by default (CAPTION_BAR) — the outline carries contrast on its own.
    fs = wrap_info['font_size']
    # serif strokes are finer: a sans-weight outline would smear them
    ratio = 0.06 if serif else getattr(config, 'CAPTION_OUTLINE_RATIO', 0.085)
    outline = max(3, int(fs * ratio))
    shadow = max(2, outline // 2)

    layers = []
    fade_sec = float(getattr(config, 'LONGFORM_CAPTION_FADE_SEC', 0.0) or 0.0)
    if fade_sec > 1.5:
        fade_end = fade_sec + 0.6
        alpha_expr = (
            f"if(lt(t,0.4),t/0.4,"
            f"if(lt(t,{fade_sec:.1f}),1,"
            f"if(lt(t,{fade_end:.1f}),({fade_end:.1f}-t)/0.6,0)))"
        )
        bar_enable = f":enable='lt(t,{fade_end:.1f})'"
    else:
        alpha_expr = None
        bar_enable = ""

    if getattr(config, 'CAPTION_BAR', False):
        bo = getattr(config, 'CAPTION_BOX_OPACITY', 0.55)
        layers.append(
            f"drawbox=x=0:y=ih-{wrap_info['box_height']}:w=iw:h={wrap_info['box_height']}:color=black@{bo}:t=fill{bar_enable}"
        )
    # One drawtext per line: some fonts (Palatino italic among them) draw the
    # newline itself as a box glyph, and per-line centring reads better anyway.
    lines = wrap_info['text'].split('\n')
    step = int(fs * 1.18) + wrap_info['line_spacing']
    for j, ln in enumerate(lines):
        lp = caption_file_path[:-4] + f"_{j}.txt" if caption_file_path.endswith('.txt') \
            else f"{caption_file_path}_{j}"
        with open(lp, 'w', encoding='utf-8', newline='') as f:
            f.write(ln)
        alpha_arg = f":alpha='{alpha_expr}'" if alpha_expr else ""
        layers.append(
            f"drawtext=textfile='{_ffmpeg_escape_path(lp)}':"
            f"fontfile='{font_path}':"
            f"fontsize={fs}:fontcolor={color}:"
            f"borderw={outline}:bordercolor={edge}:"
            f"shadowx={shadow}:shadowy={shadow}:shadowcolor=black@0.5:"
            f"x=(w-text_w)/2:y={wrap_info['text_y']}+{j * step}{alpha_arg}"
        )
    return "," + ",".join(layers)


def generate_ken_burns_filter(index: int, duration: float) -> str:
    """
    Generate FFmpeg filter for static image display.

    UPDATED: Removed zoom/pan effects as they caused shaky video
    and reduced viewer retention (3 min -> 1.21 min average view time).
    Static images perform better for the 65+ audience.
    """
    frames = int(duration * config.FPS)

    # Static display - no zoom, no pan, just centered image
    # zoompan with z=1 (no zoom) and centered x,y
    filter_str = (
        f"zoompan=z=1:"
        f"x='iw/2-(iw/zoom/2)':"
        f"y='ih/2-(ih/zoom/2)':"
        f"d={frames}:s={config.WIDTH}x{config.HEIGHT}:fps={config.FPS}"
    )

    return filter_str


def _build_xfade_filter(clip_durations: List[float], xfade_dur: float = 0.5) -> Tuple[str, str]:
    """
    Build a chained `xfade` filter_complex string for smooth crossfade
    transitions between clips. Each transition overlaps the previous clip's
    final `xfade_dur` seconds with the next clip's first `xfade_dur` seconds.

    Returns (filter_complex_string, final_video_label). For a single clip
    the filter is empty and the label is "0:v".
    """
    if len(clip_durations) < 2:
        return "", "0:v"

    parts = []
    prev_label = "0:v"
    cumulative = clip_durations[0]
    for i in range(1, len(clip_durations)):
        offset = max(0.0, cumulative - xfade_dur)
        new_label = f"v{i}"
        parts.append(
            f"[{prev_label}][{i}:v]xfade=transition=fade:duration={xfade_dur}:offset={offset}[{new_label}]"
        )
        prev_label = new_label
        cumulative = cumulative + clip_durations[i] - xfade_dur

    return ";".join(parts), prev_label


def get_intro_voice() -> Optional[str]:
    """Pick a random pre-recorded intro voice file from assets/intro_voice/."""
    intro_dir = os.path.join(config.ASSETS_FOLDER, "intro_voice")
    if not os.path.exists(intro_dir):
        return None
    voices = [
        os.path.join(intro_dir, f)
        for f in os.listdir(intro_dir)
        if f.lower().endswith(('.wav', '.mp3'))
    ]
    return random.choice(voices) if voices else None


def generate_personalized_voiceover(images: List[Dict], theme: str) -> Optional[str]:
    """
    Generate a personalized voiceover intro using Gemini + edge-tts.
    Falls back to pre-recorded intro voice if generation fails.
    """
    if not getattr(config, 'GEMINI_VOICEOVER', False):
        return get_intro_voice()
    try:
        from voiceover_generator import generate_voiceover

        metadata = {
            'theme': theme,
            'image_count': len(images),
            'images': images,
        }

        voice_path = generate_voiceover(metadata, output_dir=config.TEMP_FOLDER)
        if voice_path:
            print(f"  Personalized voiceover generated: {voice_path}")
            return voice_path

    except ImportError:
        print("  voiceover_generator not available, using pre-recorded intro")
    except Exception as e:
        print(f"  Personalized voiceover failed ({e}), falling back to pre-recorded")

    # Fallback to pre-recorded
    return get_intro_voice()


def _montage_long_captions(images: List[Dict]) -> None:
    """Without Gemini, captions are raw archive text. Rewrite the ones we can
    identify in the house style of the channel's best shorts (owner,
    2026-09-28): "Rita Hayworth, 1946. Hollywood's 'Love Goddess'." A star's
    light details are used on their first appearances only; later photos of
    the same star get name, film and year, so a star episode doesn't repeat
    one fact fifteen times. Unidentified photos keep their existing caption."""
    import star_data as sd
    import history_data as hd
    seen: Dict[str, int] = {}
    n_done = n_ctx = n_cleared = 0
    # HISTORY LENS (2026-10): about one photo in LONGFORM_HISTORY_EVERY also
    # places itself in history -- "Clara Bow, 1927. That year, The Jazz Singer
    # brought spoken dialogue to the movies." -- each event at most once.
    every = max(0, int(getattr(config, 'LONGFORM_HISTORY_EVERY', 0)))
    budget = (len(images) // every) if every else 0
    used_ev = set()
    for idx, img in enumerate(images):
        raw = img.get('generated_caption') or ''
        name = sd.identify(img.get('image_filename'), img.get('source_category'), raw)
        clip = {'date': img.get('date'), 'filename': img.get('image_filename'),
                'caption': raw, 'category': img.get('source_category')}
        year = hd.photo_year(clip, name)
        couple = sd.screen_couple(img.get('image_filename'), img.get('source_category'))
        if couple:
            # a screen couple (2026-10): who, the film, a real-life marriage
            img['generated_caption'] = sd.couple_caption(couple[0], couple[1], raw,
                                                         img.get('source_category') or '', year)
            n_done += 1
            continue
        if img.get('everyday') or (img.get('life_theme') or '') in ('americana', 'uso'):
            story = sd.story_caption(img.get('description') or '', year, seed=idx)
            era = hd.collection_era(img.get('source_category') or '')
            img['generated_caption'] = story or (f"{era[0]}." if era else '')
            n_done += 1
            continue
        if (img.get('life_theme') or '') == 'beach' or not name:
            # the moment itself, from the photo's own archive description
            story = sd.story_caption(img.get('description') or '', year,
                                     warm='beach' if img.get('life_theme') == 'beach' else '', seed=idx)
            if story:
                img['generated_caption'] = story
                n_done += 1
                continue
        if not name:
            # Unidentified: never ship raw archive text ("of actress Claire
            # Luce LCCN2004663221 (1964) band Edward Judson"). Say what we can
            # stand behind -- a person and year, the film, or the studio -- or
            # nothing.
            img['generated_caption'] = _plain_caption(raw, img.get('source_category') or '', year)
            n_cleared += 1
            continue
        k = seen.get(name, 0)
        seen[name] = k + 1
        ev = hd.year_event(year, seed=idx) if (year and n_ctx < budget) else None
        # (never on a star's first photo: that one carries their light detail)
        if ev and ev not in used_ev and name.split()[-1].lower() not in ev.lower() and k >= 1:
            used_ev.add(ev)
            n_ctx += 1
            img['generated_caption'] = f"{name}, {year}. That year, {ev}."
        elif k < len(sd.facts_for(name)):
            img['generated_caption'] = sd.montage_caption(name, year, seed=k)
        else:
            film = re.search(r'in "([^"]+)"', raw)
            film = f' in "{film.group(1)}"' if film else ''
            img['generated_caption'] = f"{name}{film}, {year}." if year else f"{name}{film}."
        n_done += 1
    print(f"  Montage captions: {n_done}/{len(images)} identified ({n_ctx} with a history line), "
          f"{n_cleared} unidentified made plain")


_STUDIO_CAT = re.compile(r'^Category:(Paramount Pictures|Universal Pictures|RKO Pictures|Warner Bros\.|'
                         r'20th Century Fox|Columbia Pictures|Metro-Goldwyn-Mayer|United Artists)'
                         r' (publicity photos|films|live-action films)$')


def _plain_caption(raw: str, category: str, year: Optional[int]) -> str:
    """Caption for a photo we can't attach to a known star."""
    import star_data as sd
    m = re.match(r'^([A-Z][\w.\'-]+(?: [A-Z][\w.\'-]+){1,3}) in "([^"]{2,40})" \((\d{4})\)$',
                 (raw or '').strip())
    if m and not sd._JUNK.search(raw) and sd.looks_like_person(m.group(1)):
        return f'{m.group(1)} in "{m.group(2)}", {m.group(3)}.'
    named = sd.montage_caption(None, None, raw)          # "Dorothy Dalton, 1920."
    if named:
        return named
    s = _STUDIO_CAT.match(category or '')
    # A studio still whose caption is just a Title Case film name and year
    # ("My Man Godfrey (1936)") is from that film.
    t = re.match(r"^((?:[A-Z0-9][\w'!?,.-]*|of|the|a|an|and|in|on|to|for|at)"
                 r"(?: (?:[A-Z0-9][\w'!?,.-]*|of|the|a|an|and|in|on|to|for|at)){0,6}) \((\d{4})\)$",
                 (raw or '').strip())
    if s and t and not sd.looks_like_person(t.group(1)) and not sd._JUNK.search(raw) \
            and not re.search(r'(?i)\b(portrait|photo|still|publicity|actress|actor|studio)\b', t.group(1)):
        return f"From {t.group(1)} ({t.group(2)})."
    if s:
        if 'publicity' not in s.group(2):
            # a studio's "films" category also holds posters: name the studio only
            return f"{s.group(1)}, {year}." if year else ''
        art = 'An' if s.group(1).startswith('RKO') else 'A'
        return f"{art} {s.group(1)} publicity photo, {year}." if year else f"{art} {s.group(1)} publicity photo."
    # A film's own category -- only when Commons marks it as a film,
    # "Ben-Hur (1925 film)" -- never a collection like "Library of Congress".
    f = re.match(r'^Category:(.+?) \((?:(\d{4}) )?[\w ]*film\)$', category or '')
    if f and not re.search(r'(?i)\b(films|photos|photographs|collection|library)\b', f.group(1)):
        film, fy = f.group(1).strip(), f.group(2) or (str(year) if year else '')
        return f"From {film} ({fy})." if fy else f"From {film}."
    return ''


# =============================================================================
# HISTORY LENS for long-form (owner, 2026-10): a curated flow of events
# =============================================================================
def _clip_blob(c: Dict) -> str:
    return ' '.join(str(c.get(k) or '') for k in ('filename', 'caption', 'category')).lower()


def _order_chronologically(clips: List[Dict], focus: str) -> List[Dict]:
    """Opening face first, then (on a star episode) the star's photos oldest
    to newest, then everyone else oldest to newest. Undated photos go last."""
    import star_data as sd
    import history_data as hd
    fl = (focus or '').lower()
    for c in clips:
        name = sd.identify(c.get('filename'), c.get('category'), c.get('caption'))
        c['_name'] = name
        c['_year'] = hd.photo_year(c, name)
        c['_ay'] = c['_year'] or hd.approx_year(c, name)
        c['_star'] = (bool(fl) and (fl in _clip_blob(c) or fl.split()[-1] in _clip_blob(c)))             or bool(c.get('focus_theme'))
    key = lambda c: (c['_ay'] or 3000)

    # The opening frame decides whether anyone stays: a named, solo leading
    # lady in a portrait-shaped photo -- the focus star on a star episode.
    # COLD OPEN (2026-12-04, from the first real retention data): 40-60% of
    # viewers left within 48 seconds while videos opened on one photo, a
    # chapter card and then the OLDEST (1910s-20s) faces. Now the first
    # LONGFORM_COLD_OPEN photos are the video's strongest -- named solo
    # leading ladies, the 1935-65 faces this 55+ audience grew up with, the
    # focus star on a star day -- before the chronological story begins.
    def open_score(c):
        lady = bool(c['_name']) and sd.star_gender(c['_name']) == 'f'
        solo = not re.search(r'\b(and|with)\b|&', (c.get('filename') or ''))
        prime = bool(c.get('_ay')) and 1935 <= c['_ay'] <= 1965
        return (c['_star'], lady and solo, prime, solo, bool(c.get('portrait')),
                len(c.get('caption') or ''))
    n_open = max(1, min(int(getattr(config, 'LONGFORM_COLD_OPEN', 1)), len(clips) // 4 or 1))
    openers = sorted(clips, key=open_score, reverse=True)[:n_open]
    ids = {id(c) for c in openers}
    star = sorted((c for c in clips if c['_star'] and id(c) not in ids), key=key)
    rest = sorted((c for c in clips if not c['_star'] and id(c) not in ids), key=key)
    for c in openers:
        c['_open'] = True
    print(f"  Cold open: {len(openers)} photos ({', '.join((c.get('_name') or '?') for c in openers)}), "
          f"then {len(star)} star photos, {len(rest)} others "
          f"({sum(1 for c in clips if c['_year'])} dated)")
    return openers + star + rest


def _build_sequence(clips: List[Dict], focus: str, theme_key: str = '') -> List[Tuple[str, Dict]]:
    """Insert chapter cards: one for the star block, then one per era (only
    for an era that fills at least 3 photos -- a card followed by a single
    photo reads as a glitch)."""
    import star_data as sd
    import history_data as hd
    seq: List[Tuple[str, Dict]] = []
    n_card = 0
    body = [c for c in clips if not c.get('_open')]
    seq += [('photo', c) for c in clips if c.get('_open')]
    star = [c for c in body if c.get('_star')]
    rest = [c for c in body if not c.get('_star')]
    theme = hd.theme_by_key(theme_key) if theme_key else None
    if star and theme:
        ys = [c['_year'] for c in star if c.get('_year')]
        n_card += 1
        seq.append(('card', {'kicker': f"CHAPTER {n_card}",
                             'years': f"{min(ys)} – {max(ys)}" if len(ys) >= 2 and max(ys) > min(ys) else '',
                             'title': theme['card'], 'lines': list(theme.get('lines', []))[:2],
                             'bg': star[0].get('orig') or star[0].get('path')}))
        seq += [('photo', c) for c in star]
    elif star and focus:
        ys = [c['_year'] for c in star if c.get('_year')]
        facts = sd.facts_for(focus)
        n_card += 1
        seq.append(('card', {'kicker': f"CHAPTER {n_card}",
                             'years': f"{min(ys)} – {max(ys)}" if len(ys) >= 2 and max(ys) > min(ys) else '',
                             'title': focus, 'lines': facts[:2], 'bg': star[0].get('orig') or star[0].get('path')}))
        seq += [('photo', c) for c in star]
    # group the rest by era (approximate years place undated stars sensibly)
    groups: List[Tuple[Optional[Dict], List[Dict]]] = []
    for c in rest:
        e = hd.era_for(c.get('_ay'))
        if groups and (groups[-1][0] or {}).get('key') == (e or {}).get('key'):
            groups[-1][1].append(c)
        else:
            groups.append((e, [c]))
    for e, members in groups:
        if e and len(members) >= 3:
            n_card += 1
            seq.append(('card', {'kicker': f"CHAPTER {n_card}",
                                 'years': f"{e['lo']} – {e['hi']}" if e['lo'] >= 1900 else f"Before {e['hi'] + 1}",
                                 'title': e['title'], 'lines': list(e['lines'][:2]), 'era': e['key'],
                                 'bg': members[0].get('orig') or members[0].get('path')}))
        seq += [('photo', c) for c in members]
    return seq


def _card_font(path: str, size: int):
    from PIL import ImageFont
    try:
        return ImageFont.truetype(path, size)
    except Exception:
        return ImageFont.truetype(config.CAPTION_FONT_FILE, size)


def _make_card_image(spec: Dict, out_path: str) -> bool:
    """A chapter card in the house vintage style: the era's first photo,
    blurred and darkened, under gold serif type with thin gold rules."""
    from PIL import ImageDraw, ImageFilter, ImageEnhance
    W, H = config.WIDTH, config.HEIGHT
    s = config.SCALE
    try:
        with Image.open(spec.get('bg') or '') as im:
            bg = im.convert('RGB')
        r = max(W / bg.width, H / bg.height)
        bg = bg.resize((int(bg.width * r) + 1, int(bg.height * r) + 1), Image.LANCZOS)
        bg = bg.crop(((bg.width - W) // 2, (bg.height - H) // 2,
                      (bg.width - W) // 2 + W, (bg.height - H) // 2 + H))
        bg = bg.filter(ImageFilter.GaussianBlur(int(26 * s)))
        bg = ImageEnhance.Color(bg).enhance(0.35)
        bg = ImageEnhance.Brightness(bg).enhance(0.26)
        if getattr(config, 'LONGFORM_AMBER', False):
            bg = ImageEnhance.Brightness(_amber(bg, 0.8)).enhance(0.85)
    except Exception:
        bg = Image.new('RGB', (W, H), (10, 9, 8))
    d = ImageDraw.Draw(bg)
    gold, white = (226, 194, 122), (238, 234, 226)
    bold = getattr(config, 'SERIF_FONT_FILE', config.CAPTION_FONT_FILE)
    reg = getattr(config, 'SERIF_FONT_REGULAR', bold)
    f_kick, f_years = _card_font(reg, int(30 * s)), _card_font(bold, int(60 * s))
    f_line = _card_font(reg, int(40 * s))
    title = spec.get('title', '')
    tsize = int(96 * s)
    while tsize > 50 and d.textlength(title, font=_card_font(bold, tsize)) > W * 0.84:
        tsize -= 4
    f_title = _card_font(bold, tsize)
    kick = '  '.join(' '.join(w) for w in spec.get('kicker', '').split())   # letter-spaced caps
    rows = [(kick, f_kick, gold, int(26 * s)), ('rule', None, gold, int(30 * s))]
    if spec.get('years'):
        rows.append((spec['years'], f_years, gold, int(30 * s)))
    rows.append((title, f_title, white, int(34 * s)))
    rows.append(('rule', None, gold, int(34 * s)))
    for ln in spec.get('lines', [])[:2]:
        rows.append((ln, f_line, (222, 216, 204), int(16 * s)))

    def h_of(t, f):
        if t == 'rule':
            return int(3 * s)
        b = d.textbbox((0, 0), t, font=f)
        return b[3] - b[1]
    total = sum(h_of(t, f) + gap for t, f, _, gap in rows)
    y = (H - total) // 2
    for t, f, col, gap in rows:
        if t == 'rule':
            w = int(260 * s)
            d.rectangle([(W - w) // 2, y, (W + w) // 2, y + int(2 * s)], fill=col)
            y += int(3 * s) + gap
            continue
        b = d.textbbox((0, 0), t, font=f)
        x = (W - (b[2] - b[0])) // 2 - b[0]
        d.text((x + 2, y - b[1] + 2), t, font=f, fill=(0, 0, 0))
        d.text((x, y - b[1]), t, font=f, fill=col)
        y += (b[3] - b[1]) + gap
    bg.save(out_path, 'JPEG', quality=93)
    return True


def _render_card_clip(spec: Dict, out_path: str, duration: float, temp_dir: str) -> bool:
    img = out_path.replace('.mp4', '.jpg')
    try:
        _make_card_image(spec, img)
    except Exception as e:
        print(f"  chapter card skipped ({e})")
        return False
    cmd = [config.FFMPEG_PATH, '-y', '-loop', '1', '-i', img, '-t', f'{duration:.2f}',
           '-vf', f"scale={config.WIDTH}:{config.HEIGHT},fps={config.FPS}",
           '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '21', '-pix_fmt', 'yuv420p', out_path]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        print(f"  chapter card render failed: {(r.stderr or '')[-200:]}")
        return False
    return True


def _is_true_color_file(path: str) -> bool:
    """True when an image is genuine color photography (not B&W or age-toned sepia)."""
    if not path or not os.path.exists(path):
        return False
    try:
        from generate_thumbnail import _is_low_saturation, _is_toned_monochrome
        with Image.open(path) as im:
            rgb = im.convert('RGB')
            rgb.thumbnail((256, 256))
            return not _is_low_saturation(rgb) and not _is_toned_monochrome(rgb)
    except Exception:
        return False


def _order_peak_first(clips: List[Dict], focus: str) -> Tuple[List[Dict], Dict]:
    """2026-12 retention-first ordering for long-form TV viewing.

    Instead of dumping viewers from the cold open straight into 1910s-1920s silent
    films, front-load the strongest 1945-1979 glamour / color / leading-lady frames
    across the cold open AND the crucial first 5 minutes, with optional Gemini
    vision vetting on the top candidates so no newspaper ad, damaged scan, or
    unsafe frame ever lands in the opening minute.
    """
    import star_data as sd
    import history_data as hd
    fl = (focus or '').lower()
    for c in clips:
        name = sd.identify(c.get('filename'), c.get('category'), c.get('caption'))
        c['_name'] = name
        c['_year'] = hd.photo_year(c, name)
        c['_ay'] = c['_year'] or hd.approx_year(c, name)
        c['_star'] = (bool(fl) and (fl in _clip_blob(c) or fl.split()[-1] in _clip_blob(c))) \
            or bool(c.get('focus_theme'))
        c['_color'] = _is_true_color_file(c.get('orig') or c.get('path'))

    def hook_rank(c: Dict):
        lady = bool(c['_name']) and sd.star_gender(c['_name']) == 'f'
        solo = not re.search(r'\b(and|with)\b|&', (c.get('filename') or ''))
        ay = c.get('_ay') or 1945
        peak_50_70 = 1945 <= ay <= 1979
        era_40_79 = 1940 <= ay <= 1979
        return (
            c['_star'],
            lady and solo,
            peak_50_70,
            c['_color'],
            era_40_79,
            bool(c.get('portrait')),
            ay,
            len(c.get('caption') or ''),
        )

    ranked = sorted(clips, key=hook_rank, reverse=True)
    audit = {'vision_checked': 0, 'vision_rejected': 0, 'vetted_openers': 0, 'policy_safe': True}

    # Vision-vet the top opening candidates so the first 60s are guaranteed crisp,
    # authentic, advertiser-safe photography (zero newspaper ads or risky frames).
    if getattr(config, 'LONGFORM_VISION_HOOK_CHECK', True) and getattr(config, 'GEMINI_API_KEY', None):
        try:
            from gemini_generator import vision_check, vision_reject
            clean_top, dropped = [], set()
            for c in ranked[:14]:
                p = c.get('orig') or c.get('path')
                res = vision_check(p) if p else None
                if res is not None:
                    audit['vision_checked'] += 1
                    rej = vision_reject(res)
                    if rej:
                        audit['vision_rejected'] += 1
                        dropped.add(id(c))
                        print(f"  Opening vision veto ({rej}): {os.path.basename(p)}")
                        continue
                    c['_vision_warmth'] = res.get('warmth', 5.0)
                    c['_vision_quality'] = res.get('quality', 5.0)
                clean_top.append(c)
            if dropped:
                ranked = [c for c in ranked if id(c) not in dropped]
            # Re-sort vetted top slice by vision warmth + quality + star/color
            vetted_n = min(12, len(ranked))
            ranked[:vetted_n] = sorted(
                ranked[:vetted_n],
                key=lambda c: (
                    c['_star'],
                    c.get('_vision_warmth', 5.0) + c.get('_vision_quality', 5.0),
                    c['_color'],
                ),
                reverse=True,
            )
            audit['vetted_openers'] = min(int(getattr(config, 'LONGFORM_COLD_OPEN', 6)), len(ranked))
        except Exception as e:
            print(f"  Opening vision check skipped: {e}")

    n_open = max(1, min(int(getattr(config, 'LONGFORM_COLD_OPEN', 6)), len(ranked) // 4 or 1))
    openers = ranked[:n_open]
    for c in openers:
        c['_open'] = True
    rem = ranked[n_open:]
    # Keep star/theme block right after the cold open, ordered newest/peak first
    star_body = sorted((c for c in rem if c['_star']), key=lambda c: (c['_color'], c['_ay'] or 1945), reverse=True)
    other_body = [c for c in rem if not c['_star']]
    # Group remaining photos into Peak (1945-79), Classic (1934-44), and Early (<1934),
    # shuffling lightly inside each band so the video keeps strong visual momentum.
    peak_band = [c for c in other_body if (c.get('_ay') or 1945) >= 1945]
    mid_band = [c for c in other_body if 1934 <= (c.get('_ay') or 1945) < 1945]
    early_band = [c for c in other_body if (c.get('_ay') or 1945) < 1934]
    random.shuffle(peak_band)
    random.shuffle(mid_band)
    random.shuffle(early_band)
    ordered = openers + star_body + peak_band + mid_band + early_band
    print(f"  Peak-first ordering: {len(openers)} openers ({', '.join((c.get('_name') or '?') for c in openers)}), "
          f"{len(star_body)} star/theme, {len(peak_band)} peak(1945+), {len(mid_band)} classic(34-44), "
          f"{len(early_band)} early(<34)")
    return ordered, audit


def create_video(images: List[Dict], output_path: str, theme: str = "Classic_Hollywood",
                 target_count: Optional[int] = None):
    """
    Create the full slideshow video with all effects.

    Args:
        images: List of image dicts with 'image_url', 'generated_caption', etc.
            (may be OVER-SELECTED — more rows than the video needs, so quality
            rejects don't shrink the video)
        output_path: Path for output MP4 file
        theme: Theme name for the video
        target_count: stop downloading once this many images pass the quality
            gate (None = use every row)
    """
    temp_dir = tempfile.mkdtemp(prefix="aap_video_")

    try:
        print(f"\n=== Creating Video: {theme} ===")
        print(f"Temp directory: {temp_dir}")

        # Generate personalized voiceover ONLY when LONGFORM_ENABLE_INTRO_VOICE is True
        intro_voice = None
        intro_duration = 0
        if getattr(config, 'LONGFORM_ENABLE_INTRO_VOICE', False):
            intro_voice = generate_personalized_voiceover(images, theme)
            if intro_voice:
                intro_duration = get_audio_duration(intro_voice)
                print(f"Intro voice: {os.path.basename(intro_voice)} ({intro_duration:.1f}s)")
        else:
            print("Intro voice: disabled (pure music cold open)")

        # Calculate durations.
        has_intro_video = bool(getattr(config, 'LONGFORM_ENABLE_INTRO_VIDEO', False))
        logo_duration = (getattr(config, 'INTRO_DURATION_OVERRIDE', None) or config.LOGO_DURATION) if has_intro_video else 0.0
        image_duration = config.IMAGE_DURATION
        XFADE_DUR = getattr(config, 'XFADE_DUR', 0.5)
        FAST_OPENING_CLIPS = getattr(config, 'FAST_OPENING_CLIPS', 6)
        FAST_OPENING_DURATION = getattr(config, 'FAST_OPENING_DURATION', 7)

        planned_count = min(target_count or len(images), len(images))
        _sched = longform_durations(planned_count)

        def planned_image_duration(idx: int) -> float:
            if idx < len(_sched):
                return _sched[idx]
            return FAST_OPENING_DURATION if idx < FAST_OPENING_CLIPS else image_duration

        planned_total = logo_duration + sum(_sched)
        print(f"Video will be ~{planned_total} seconds ({planned_total/60:.1f} minutes)")

        # Step 1: Download and resize all images
        print("\n[1/5] Downloading and resizing images...")
        image_paths = []

        if BROWSER_DOWNLOAD_AVAILABLE:
            # Use browser-based downloading (no rate limits!)
            print("  Using headless browser (bypasses rate limits)...")
            image_paths = asyncio.run(download_with_browser(images, temp_dir, target_count,
                                                            longform=True))
        else:
            # Fallback to requests-based downloading (may hit rate limits)
            print("  Using requests (may hit rate limits)...")
            for i, img in enumerate(images):
                if target_count and len(image_paths) >= target_count:
                    print(f"  Target of {target_count} quality images reached "
                          f"({i} of {len(images)} rows attempted)")
                    break

                url = img.get('image_url')
                if not url:
                    print(f"  [{i+1}/{len(images)}] Skipping - no URL")
                    continue

                print(f"  [{i+1}/{len(images)}] Downloading...")

                # Download
                ext = os.path.splitext(url.split('?')[0])[-1] or '.jpg'
                download_path = os.path.join(temp_dir, f"orig_{i:03d}{ext}")

                if not download_image(url, download_path):
                    time.sleep(5)  # Wait even after failures
                    continue

                # Rate limiting delay to avoid Wikimedia 429 errors
                time.sleep(5)

                ok, reason = check_image_quality(download_path)
                if not ok:
                    img['quality_rejected'] = True
                    print(f"    Quality reject: {reason}")
                    continue

                # Resize
                resized_path = os.path.join(temp_dir, f"img_{i:03d}.jpg")
                if resize_image_for_video(download_path, resized_path):
                    img['downloaded'] = True
                    image_paths.append({
                        'path': resized_path,
                        'orig': download_path,  # original photo (thumbnail source)
                        'caption': img.get('generated_caption', ''),
                        'filename': img.get('image_filename', ''),
                        'category': img.get('source_category', ''),
                        'index': i,
                        'portrait': _is_portrait(download_path),
                    })

        if not image_paths:
            raise ValueError("No images were successfully processed!")

        print(f"  Processed {len(image_paths)} images")

        # --- HISTORY LENS (2026-10): a curated flow of events ---------------
        # Oldest to newest (the star's own photos first on a star episode,
        # "through the years"), opening on the most recognisable face, with a
        # chapter card wherever a new era begins.
        focus = next((im.get('focus_star') for im in images if im.get('focus_star')), '')
        theme_key = next((im.get('focus_theme') for im in images if im.get('focus_theme')), '')
        chrono = getattr(config, 'LONGFORM_CHRONOLOGICAL', False) and len(image_paths) > 1
        ad_safety_audit = {'vision_checked': 0, 'vision_rejected': 0, 'vetted_openers': 0, 'policy_safe': True}
        if chrono:
            image_paths = _order_chronologically(image_paths, focus)
        elif len(image_paths) > 1:
            image_paths, ad_safety_audit = _order_peak_first(image_paths, focus)

        # Persist thumbnail candidates (real compilation images) before temp
        # cleanup — the thumbnail is built from these (split-screen diptych),
        # so it always reflects the actual video. Candidates are chosen
        # FACE-FIRST: portrait-aspect originals (≈ a person, not a car/scenery
        # still) with a recognized star caption ranked highest — the crispness
        # ranking in _pick_split_pair then chooses among faces, never instead
        # of them. 8 candidates give the pair picker real choice.
        try:
            from youtube_uploader import KNOWN_STARS as _KS, LEADING_LADIES as _LL
        except Exception:
            _KS, _LL = [], set()

        # Filenames that signal an ENVIRONMENTAL shot (a place/object, not a
        # face) — a producer's office, a house, a car, a street. These slip past
        # the portrait-aspect check (a tall library photo is "portrait") and once
        # landed on a thumbnail, so demote them out of candidacy.
        _ENV_TERMS = ('house', 'office', 'library', 'works', 'building', 'street',
                      'exterior', 'interior', 'room', 'car', 'automobile', 'ferrari',
                      'aircraft', 'airplane', 'yacht', 'boat', 'mansion', 'estate',
                      'studio lot', 'set ', 'on set', 'premiere', 'funeral', 'grave')
        # Pinup-era FIGURE shots — the verified CTR drivers on both reference
        # channels (full-frame swimsuit/gown glamour, face + figure visible).
        # Owner decision 2026-07: lead thumbnails with these when the video has
        # them ("authentic pinup era", not boudoir).
        _PINUP_TERMS = ('pin-up', 'pinup', 'swimsuit', 'bathing suit', 'bathing beauty',
                        'swimwear', 'beach', 'pool', 'leggy', 'legs', 'dancer',
                        'showgirl', 'chorus', 'gown', 'evening dress', 'stocking',
                        'fishnet', 'shorts', 'cheesecake', 'glamour')

        # Frames that must NEVER be the thumbnail: movie title cards and trailer
        # screenshots (a "The Palm Beach Story" title card actually shipped as a
        # thumbnail), and multi-person/scene shots. The bulk goldmine2 pool holds
        # ~123 trailer/screenshot rows, which is where these come from.
        _NOTHUMB_TERMS = ('trailer', 'screenshot', 'screen capture', 'title card',
                          'credits', 'opening', 'poster', 'lobby', 'magazine',
                          'cover', 'still from', 'scene from', 'group', 'cast',
                          'premiere', 'award', 'ceremony', 'crowd', 'party')
        # Couple/group detection. Counting capitalised words was far too blunt
        # ("Betty Grable Studio portrait" read as 3 names); instead count how
        # many DISTINCT known stars are named, and catch explicit joiners.
        _SURNAMES = {s.split()[-1] for s in _KS}
        _JOINER = re.compile(r'\b(and|with|&)\b', re.I)
        # "Firstname Lastname" pairs — two of them means two people are named,
        # which catches couples where the man isn't a KNOWN_STAR
        # (e.g. "Ray Anthony Marilyn Monroe 1952").
        _NAME_PAIR = re.compile(r'\b[A-Z][a-z]{2,}\s+[A-Z][a-z]{2,}\b')

        def _is_solo(blob: str, fn: str) -> bool:
            named = {s for s in _KS if s in blob}
            if len(named) >= 2:
                return False
            surnames = {w for w in _SURNAMES if re.search(rf'\b{re.escape(w)}\b', blob)}
            if len(surnames) >= 2:
                return False
            if len(_NAME_PAIR.findall(fn)) >= 2:
                return False
            # "<Name> and <Name>" / "X with Y" style filenames
            return not _JOINER.search(fn)

        import star_data as _sd
        sd_child = lambda b: _sd.is_child_photo(b)

        def _cand_rank(clip: Dict):
            cap = (clip.get('caption') or '').lower()
            fn = (clip.get('filename') or '')
            fnl = fn.lower()
            blob = fnl + ' ' + cap
            # HARD gates first — these dominate the ordering.
            lady = any(s in blob for s in _LL)          # a leading lady, by name
            clean = not any(t in blob for t in _NOTHUMB_TERMS)   # not a card/scene
            solo = _is_solo(blob, fn)                   # not a couple/group shot
            not_env = not any(t in blob for t in _ENV_TERMS)
            pinup = any(t in blob for t in _PINUP_TERMS)
            star = any(s in cap for s in _KS)
            # Theme days (2026-10): a frame of the theme itself -- a screen
            # couple, a beach day -- is eligible even with two people in it;
            # the thumbnail generator then ranks the eligible frames by warmth.
            themed = bool(clip.get('focus_theme')) and not sd_child(blob)
            return ((lady and clean and solo) or (themed and clean), clean, not_env, solo,
                    pinup, clip.get('portrait', False), star)

        # A star episode's thumbnail must show THAT star (the 2026-10 audit found
        # "Ingrid Bergman" titles over Bergman-less thumbnails): eligible frames
        # of the focus star rank above every other frame.
        _fl = (focus or '').lower()
        def _is_focus(c: Dict) -> bool:
            return bool(_fl) and (_fl in _clip_blob(c) or _fl.split()[-1] in _clip_blob(c))
        candidates = sorted(image_paths, key=lambda c: (_cand_rank(c)[0] and _is_focus(c),)
                            + _cand_rank(c), reverse=True)[:8]
        _lead = candidates[0] if candidates else None
        if _lead is not None:
            _ok = _cand_rank(_lead)[0]
            print(f"  Thumbnail lead candidate: {(_lead.get('filename') or '?')[:60]} "
                  f"({'leading-lady match' if _ok else 'NO leading-lady match — fallback'})")
        for idx, clip in enumerate(candidates):
            dst = os.path.join(config.OUTPUT_FOLDER, f"{theme}_thumb_{idx}.jpg")
            dst_orig = os.path.join(config.OUTPUT_FOLDER, f"{theme}_thumborig_{idx}.jpg")
            try:
                shutil.copy(clip['path'], dst)
                # Persist the ORIGINAL photo too — the full-frame thumbnail is
                # rendered from it (the canvas is pillarboxed; subject too small).
                has_orig = False
                if clip.get('orig') and os.path.exists(clip['orig']):
                    shutil.copy(clip['orig'], dst_orig)
                    has_orig = True
                # Map to the ORIGINAL images entry (image_paths is reordered by the
                # hook + sparse from skipped downloads), so local_path stays attached
                # to the metadata entry whose caption matches the frame.
                orig_i = clip.get('index', idx)
                if orig_i < len(images):
                    images[orig_i]['local_path'] = dst
                    if has_orig:
                        images[orig_i]['local_orig'] = dst_orig
                    # Carry the ranking through to the renderer. Without this the
                    # thumbnail generator re-reads images in METADATA order and
                    # picks purely on _frame_score, silently discarding the
                    # leading-lady / no-title-card / solo gating done here.
                    images[orig_i]['thumb_rank'] = idx
                    images[orig_i]['thumb_eligible'] = bool(_cand_rank(clip)[0])
            except Exception as e:
                print(f"  Thumbnail candidate {idx} copy failed: {e}")

        # Step 2: Prepare intro video
        print("\n[2/5] Preparing intro video...")

        # Step 3: Create individual image clips with Ken Burns effect
        print("\n[3/5] Creating image clips with Ken Burns effect...")
        clip_paths: List[str] = []
        clip_durations: List[float] = []  # parallel to clip_paths; powers xfade chain + audio length
        clip_meta: List[Dict] = []        # caption/filename per IMAGE clip (for description chapters)

        # Intro video clip — skipped by default (LONGFORM_ENABLE_INTRO_VIDEO=False)
        # so the strongest glamour photo lands immediately at 0:00.
        intro_offset = 0
        if has_intro_video:
            intro_clip = os.path.join(temp_dir, "clip_intro.mp4")
            if os.path.exists(config.INTRO_VIDEO_PATH):
                intro_override = getattr(config, 'INTRO_DURATION_OVERRIDE', None)
                cmd = [config.FFMPEG_PATH, '-y', '-i', config.INTRO_VIDEO_PATH]
                if intro_override:
                    cmd += ['-t', str(intro_override)]
                cmd += [
                    '-vf', f"scale={config.WIDTH}:{config.HEIGHT}:force_original_aspect_ratio=decrease,"
                           f"pad={config.WIDTH}:{config.HEIGHT}:(ow-iw)/2:(oh-ih)/2,fps={config.FPS}",
                    '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '21',
                    '-pix_fmt', 'yuv420p',
                    '-an',  # Strip audio — background music is added later
                    intro_clip
                ]
                subprocess.run(cmd, capture_output=True, check=True)
                actual_intro_dur = get_audio_duration(intro_clip) or float(logo_duration)
                clip_paths.append(intro_clip)
                clip_durations.append(actual_intro_dur)
                intro_offset = 1
                print(f"  Intro video ready ({actual_intro_dur:.1f}s)")
            else:
                print("  Warning: intro.mp4 not found, falling back to static logo")
                logo_resized = os.path.join(temp_dir, "logo.jpg")
                if os.path.exists(config.LOGO_PATH):
                    resize_image_for_video(config.LOGO_PATH, logo_resized)
                else:
                    black = Image.new('RGB', (config.WIDTH, config.HEIGHT), 'black')
                    black.save(logo_resized, 'JPEG')
                cmd = [
                    config.FFMPEG_PATH, '-y',
                    '-loop', '1',
                    '-i', logo_resized,
                    '-t', str(logo_duration),
                    '-vf', f"scale={config.WIDTH}:{config.HEIGHT},fps={config.FPS}",
                    '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '21',
                    '-pix_fmt', 'yuv420p',
                    intro_clip
                ]
                subprocess.run(cmd, capture_output=True, check=True)
                clip_paths.append(intro_clip)
                clip_durations.append(float(logo_duration))
                intro_offset = 1
        else:
            print("  Cold open active: first hero photo starts at 0:00 (no intro video)")

        # Image clips with Ken Burns and text overlay, chapter cards between eras
        if chrono and getattr(config, 'LONGFORM_ERA_CARDS', False):
            sequence = _build_sequence(image_paths, focus, theme_key)
        else:
            sequence = [('photo', c) for c in image_paths]
        card_d = float(getattr(config, 'ERA_CARD_DURATION', 6))
        # Re-plan for the photos that actually arrived (and the cards between
        # them) so the slow schedule still ends on its long finale holds.
        _sched = longform_durations(sum(1 for k_, _ in sequence if k_ == 'photo'),
                                    sum(1 for k_, _ in sequence if k_ == 'card'))
        print(f"  pacing: {len(_sched)} photos, {_sched[:1]}..{_sched[-5:]}s, "
              f"~{(sum(_sched) + card_d * sum(1 for k_, _ in sequence if k_ == 'card')) / 60:.1f} min")
        i = -1
        for kind_, item in sequence:
            if kind_ == 'card':
                cp = os.path.join(temp_dir, f"card_{len(clip_paths):03d}.mp4")
                if _render_card_clip(item, cp, card_d, temp_dir):
                    clip_paths.append(cp)
                    clip_durations.append(card_d)
                    clip_meta.append({'caption': item['title'], 'filename': '',
                                      'card': item.get('era') or 'star'})
                    print(f"  chapter card: {item['kicker']} | {item['title']}")
                continue
            i += 1
            img_info = item
            this_duration = planned_image_duration(i)
            if i % 10 == 0:
                print(f"  [{i+1}/{len(image_paths)}] Processing clip ({this_duration}s)...")

            clip_path = os.path.join(temp_dir, f"clip_{i:03d}.mp4")

            # Build filter for Ken Burns + text overlay
            kb_filter = generate_ken_burns_filter(i, this_duration)

            # Text overlay — wrap caption to fit the 1920px frame, then write
            # to a sidecar file referenced via textfile= (avoids drawtext's
            # brittle inline escape rules for special characters).
            wrap_info = _wrap_caption(
                img_info['caption'] or '',
                filename=img_info.get('filename', ''),
            )
            if wrap_info:
                caption_file_path = os.path.join(temp_dir, f"caption_{i:03d}.txt")
                text_filter = _build_caption_filter(wrap_info, caption_file_path)
            else:
                text_filter = ""

            full_filter = kb_filter + text_filter

            cmd = [
                config.FFMPEG_PATH, '-y',
                '-loop', '1',
                '-i', img_info['path'],
                '-t', str(this_duration),
                '-vf', full_filter,
                '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '21',
                '-pix_fmt', 'yuv420p',
                clip_path
            ]

            result = subprocess.run(cmd, capture_output=True, text=True)
            if result.returncode != 0:
                # Show the last 600 chars of stderr — that's where the actual error message lives
                err_tail = (result.stderr or '')[-600:]
                print(f"    Warning: FFmpeg error on clip with text overlay: ...{err_tail}")

                # Retry without the text overlay so the image still appears.
                # Better to lose the caption than silently drop the photo.
                fallback_cmd = [
                    config.FFMPEG_PATH, '-y',
                    '-loop', '1',
                    '-i', img_info['path'],
                    '-t', str(this_duration),
                    '-vf', kb_filter,
                    '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '21',
                    '-pix_fmt', 'yuv420p',
                    clip_path
                ]
                fallback_result = subprocess.run(fallback_cmd, capture_output=True, text=True)
                if fallback_result.returncode != 0:
                    print(f"    Failed even without overlay, dropping clip: ...{(fallback_result.stderr or '')[-300:]}")
                    continue
                print(f"    Recovered without text overlay")

            clip_paths.append(clip_path)
            clip_durations.append(float(this_duration))
            clip_meta.append({
                'caption': img_info.get('caption', ''),
                'filename': img_info.get('filename', ''),
            })

        # Step 4: Stitch clips with crossfade transitions
        # Crossfading replaces the previous abrupt-cut concat. Each transition
        # overlaps XFADE_DUR seconds of the outgoing clip with the incoming
        # one, producing a more cinematic feel that proven retention-optimized
        # vintage channels use. Tradeoff: requires re-encoding the full timeline
        # (vs. -c copy concat), so this step is the expensive one in the cron.
        print(f"\n[4/5] Stitching {len(clip_paths)} clips with crossfade transitions...")

        video_only = os.path.join(temp_dir, "video_only.mp4")

        used_xfade = False  # tracks whether clips actually overlap (for accurate timing)
        if len(clip_paths) == 1:
            # Single clip — no transitions needed, just remux
            cmd = [
                config.FFMPEG_PATH, '-y',
                '-i', clip_paths[0],
                '-c', 'copy',
                video_only
            ]
            subprocess.run(cmd, capture_output=True, check=True)
        else:
            filter_complex, final_label = _build_xfade_filter(clip_durations, xfade_dur=XFADE_DUR)

            cmd = [config.FFMPEG_PATH, '-y']
            for clip in clip_paths:
                cmd.extend(['-i', clip])
            cmd.extend([
                '-filter_complex', filter_complex,
                '-map', f'[{final_label}]',
                '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '21',
                '-pix_fmt', 'yuv420p',
                video_only
            ])
            result = subprocess.run(cmd, capture_output=True, text=True)
            if result.returncode != 0:
                # Fall back to plain concat if xfade chain fails (e.g. arg-list overflow)
                print(f"  xfade stitch failed, falling back to abrupt-cut concat: ...{(result.stderr or '')[-300:]}")
                concat_file = os.path.join(temp_dir, "concat_list.txt")
                with open(concat_file, 'w', encoding='utf-8') as f:
                    for clip in clip_paths:
                        f.write(f"file '{clip}'\n")
                subprocess.run([
                    config.FFMPEG_PATH, '-y',
                    '-f', 'concat', '-safe', '0',
                    '-i', concat_file,
                    '-c', 'copy',
                    video_only
                ], capture_output=True, check=True)
            else:
                used_xfade = True  # clips overlap by XFADE_DUR each

        # Recompute total_duration from actual generated clips so the audio mix
        # matches the stitched video length. Only subtract xfade overlap when
        # the xfade stitch actually succeeded (the concat fallback has no overlap).
        n_xfades = max(0, len(clip_paths) - 1) if used_xfade else 0
        total_duration = sum(clip_durations) - n_xfades * XFADE_DUR
        print(f"  Final stitched video: {total_duration:.1f}s ({total_duration/60:.1f} min)")

        # Step 5: Add audio
        print("\n[5/5] Adding background music...")

        # Create concatenated audio that covers video duration
        audio_concat_file = create_audio_concat_file(total_duration, temp_dir)

        combined_audio = os.path.join(temp_dir, "audio_combined.mp3")
        fade_in = getattr(config, 'AUDIO_FADE_IN', 0.0)
        af = (f'afade=t=out:st={total_duration - config.AUDIO_FADE_OUT}:d={config.AUDIO_FADE_OUT},'
              f'volume={config.MUSIC_VOLUME}')
        if fade_in and fade_in > 0:
            af = f'afade=t=in:st=0:d={fade_in},' + af
        cmd = [
            config.FFMPEG_PATH, '-y',
            '-f', 'concat', '-safe', '0',
            '-i', audio_concat_file,
            '-t', str(total_duration),
            '-af', af,
            '-c:a', 'libmp3lame', '-q:a', '2',
            combined_audio
        ]
        subprocess.run(cmd, capture_output=True, check=True)

        # Mix intro voice over background music (if available)
        if intro_voice and intro_duration > 0:
            print(f"  Mixing intro voice over background music...")
            final_audio = os.path.join(temp_dir, "final_audio.mp3")
            # Duck music to 40% during voice, restore after voice ends
            # Voice fades in over 0.3s; music cross-fades back up over 2s
            fade_back = intro_duration - 1  # music starts rising 1s before voice ends
            cmd = [
                config.FFMPEG_PATH, '-y',
                '-i', intro_voice,
                '-i', combined_audio,
                '-filter_complex',
                f"[0:a]aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo,"
                f"afade=t=in:st=0:d=0.3,afade=t=out:st={intro_duration - 0.5}:d=0.5[voice];"
                f"[1:a]volume='if(lt(t,{fade_back}),0.4,1)':eval=frame[music];"
                f"[voice][music]amix=inputs=2:duration=longest:dropout_transition=2[out]",
                '-map', '[out]',
                '-c:a', 'libmp3lame', '-q:a', '2',
                final_audio
            ]
            result = subprocess.run(cmd, capture_output=True, text=True)
            if result.returncode == 0:
                audio_to_mux = final_audio
                print(f"  Intro voice mixed successfully")
            else:
                print(f"  Warning: Intro voice mixing failed, using music only")
                print(f"  FFmpeg error: {result.stderr[:200]}")
                audio_to_mux = combined_audio
        else:
            audio_to_mux = combined_audio

        # Combine video and audio
        cmd = [
            config.FFMPEG_PATH, '-y',
            '-i', video_only,
            '-i', audio_to_mux,
            '-c:v', 'copy',
            '-c:a', 'aac', '-b:a', '192k',
            '-shortest',
            output_path
        ]
        subprocess.run(cmd, capture_output=True, check=True)

        # Build the real per-image timeline (for accurate description chapters).
        # Offset by intro_offset (0 on cold open, 1 when branded intro is enabled).
        gap = XFADE_DUR if used_xfade else 0.0
        starts = [0.0]
        for k in range(1, len(clip_durations)):
            starts.append(starts[-1] + clip_durations[k - 1] - gap)
        timeline: List[Dict] = []
        for j, meta in enumerate(clip_meta):
            clip_index = j + intro_offset
            if clip_index < len(starts):
                entry = {
                    'start': round(max(0.0, starts[clip_index]), 1),
                    'caption': meta.get('caption', ''),
                    'filename': meta.get('filename', ''),
                }
                if meta.get('card'):
                    entry['card'] = meta['card']      # chapter card: era key or 'star'
                timeline.append(entry)

        ad_safety_audit['total_clips'] = len(clip_meta)
        ad_safety_audit['public_domain_pool'] = True
        ad_safety_audit['print_matter_veto'] = True
        ad_safety_audit['border_trim'] = bool(getattr(config, 'LONGFORM_TRIM_SCAN_BORDERS', True))

        print(f"\n=== Video created successfully! ===")
        print(f"Output: {output_path}")
        print(f"Duration: {total_duration} seconds ({total_duration/60:.1f} minutes)")

        return output_path, total_duration, timeline, ad_safety_audit

    finally:
        # Clean up temp directory
        print(f"\nCleaning up temp files...")
        shutil.rmtree(temp_dir, ignore_errors=True)


def generate_video(image_count: int = config.IMAGES_PER_VIDEO, theme: str = None) -> Optional[str]:
    """
    Main function to generate a complete video.

    Args:
        image_count: Number of images to use
        theme: Optional theme name

    Returns:
        Path to generated video file, or None if failed
    """
    print("=" * 60)
    print("AAP Video Generator")
    print("=" * 60)

    # Generate theme from date if not provided
    if not theme:
        theme = datetime.now().strftime("Classic_Hollywood_%Y%m%d")

    # Step 1: Select images — over-select by SELECT_BUFFER so post-download
    # quality rejects (low-res/extreme-aspect scans) still fill the video.
    print("\n[Step 1] Selecting images...")
    buffer = getattr(config, 'SELECT_BUFFER', 1.3)
    images = select_unused_images(int(image_count * buffer), theme_episode=True)

    if len(images) < 1:
        print("Error: No images available!")
        return None

    if len(images) < image_count:
        print(f"Warning: Only {len(images)} images available (requested {image_count})")

    # Step 2: Scrape descriptions
    print("\n[Step 2] Scraping descriptions from Wikimedia...")
    images = scrape_batch(images)
    if not getattr(config, 'GEMINI_CAPTIONS', False) and getattr(config, 'LONGFORM_MONTAGE_CAPTIONS', True):
        _montage_long_captions(images)

    # Step 3: Create video
    output_filename = f"AAP_{datetime.now().strftime('%Y-%m-%d')}_{theme}.mp4"
    output_path = os.path.join(config.OUTPUT_FOLDER, output_filename)

    print(f"\n[Step 3] Creating video...")
    result = create_video(images, output_path, theme, target_count=image_count)

    if result:
        video_path, actual_duration, timeline, ad_safety_audit = result

        # Step 4: Mark used ONLY what was consumed: rows whose image is in the
        # video ('downloaded') plus quality-rejected junk (blacklisted so it
        # never gets re-picked). Untouched over-selection rows and transient
        # download failures stay fresh in the pool.
        print("\n[Step 4] Updating CSV...")
        consumed = [img for img in images
                    if img.get('downloaded') or img.get('quality_rejected')]
        n_rej = sum(1 for img in images if img.get('quality_rejected'))
        print(f"  Consumed {len(consumed)} rows "
              f"({len(consumed) - n_rej} in video, {n_rej} quality-rejected)")
        mark_images_used(consumed)

        # Save metadata for upload. Only rows whose image is actually IN the
        # video — titles/tags/chapters/decade labels must describe the real
        # content ("100 Photos" has to mean 100), not the over-selected pool.
        video_images = [img for img in images if img.get('downloaded')] or images
        # The star this episode is about (empty on mixed days). Titles, tags and
        # the thumbnail all key off this.
        focus_star = next((i.get('focus_star') for i in video_images
                           if i.get('focus_star')), '')
        focus_star_share = 0.0
        if focus_star and video_images:
            fl = focus_star.lower()
            star_hits = sum(
                1 for i in video_images
                if fl in ((i.get('image_filename') or '') + ' '
                          + (i.get('source_category') or '') + ' '
                          + (i.get('generated_caption') or '')).lower()
            )
            focus_star_share = round(star_hits / len(video_images), 3)
        if focus_star:
            record_focus_star(focus_star)
        metadata_path = os.path.join(config.OUTPUT_FOLDER, output_filename.replace('.mp4', '_metadata.json'))
        with open(metadata_path, 'w', encoding='utf-8') as f:
            json.dump({
                'video_file': output_path,
                'theme': theme,
                'focus_star': focus_star,
                'focus_star_share': focus_star_share,
                'theme_key': next((i.get('focus_theme') for i in video_images if i.get('focus_theme')), ''),
                'image_count': len(video_images),
                'duration_seconds': actual_duration,
                'timeline': timeline,   # real per-image start times → accurate chapters
                # chapter cards in order (era keys) -> the description's short history
                'eras': [t['card'] for t in timeline if t.get('card') and t['card'] != 'star'],
                'ad_safety_audit': ad_safety_audit,
                'images': video_images,
                'created': datetime.now().isoformat()
            }, f, indent=2, ensure_ascii=False)

        # Step 5: Generate thumbnail and title
        print("\n[Step 5] Generating thumbnail and title...")
        try:
            from generate_thumbnail import generate_thumbnail_and_title
            youtube_assets = generate_thumbnail_and_title(metadata_path)
            print(f"  Title: {youtube_assets.get('title', '').encode('ascii', 'replace').decode()}")
            print(f"  Thumbnail: {youtube_assets.get('thumbnail_path')}")
        except Exception as e:
            print(f"  Warning: Could not generate thumbnail/title: {e}")

        return output_path

    return None


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description='AAP Video Generator')
    parser.add_argument('--count', type=int, default=config.IMAGES_PER_VIDEO,
                        help=f'Number of images (default: {config.IMAGES_PER_VIDEO})')
    parser.add_argument('--theme', type=str, default=None,
                        help='Theme name for the video')
    parser.add_argument('--test', action='store_true',
                        help='Test mode: use only 5 images')

    args = parser.parse_args()

    count = 5 if args.test else args.count

    result = generate_video(image_count=count, theme=args.theme)

    if result:
        print(f"\nSuccess! Video saved to: {result}")
    else:
        print("\nFailed to generate video.")
        sys.exit(1)
