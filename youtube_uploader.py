"""
AAP - Actress Actor and Pinups
YouTube Video Uploader

Uploads videos to YouTube using the Data API v3 with OAuth 2.0 authentication.
Generates optimized titles, descriptions, and tags for the 65+ audience.
"""

import os
import random
import sys
import json
import re
import hashlib
import time
from datetime import datetime, timedelta
from typing import Optional, Dict, List
import config

# Google API imports
try:
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from google.auth.transport.requests import Request
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload
    from googleapiclient.errors import HttpError
    GOOGLE_LIBS_OK = True
except ImportError:
    # Degrade instead of killing the process at import. Title/description/chapter
    # generation (and tests) must still work without the upload libs; only the
    # actual upload path needs them, and it checks GOOGLE_LIBS_OK below.
    GOOGLE_LIBS_OK = False
    Credentials = InstalledAppFlow = Request = build = MediaFileUpload = None
    HttpError = Exception


# OAuth 2.0 scopes for YouTube upload
SCOPES = ['https://www.googleapis.com/auth/youtube.upload',
          'https://www.googleapis.com/auth/youtube']
# 2026-10 compounding loop: a one-time re-consent adds analytics (watch time,
# retention per video) and force-ssl (the channel's own first comment).
ANALYTICS_SCOPE = 'https://www.googleapis.com/auth/yt-analytics.readonly'
COMMENT_SCOPE = 'https://www.googleapis.com/auth/youtube.force-ssl'
REAUTH_SCOPES = SCOPES + [ANALYTICS_SCOPE, COMMENT_SCOPE]
_CREDENTIALS = None


def granted_scopes() -> List[str]:
    """Scopes the stored token actually carries ([] before the first auth)."""
    return list(getattr(_CREDENTIALS, 'scopes', None) or [])


def get_authenticated_service():
    """
    Authenticate with YouTube API using OAuth 2.0.
    Returns authenticated YouTube service object.

    On Railway: seeds token from YOUTUBE_TOKEN_JSON env var on first run,
    then uses the volume-persisted token file. Never opens a browser.
    """
    if not GOOGLE_LIBS_OK:
        print("Error: Google API libraries not installed; cannot authenticate or upload.")
        return None

    credentials = None

    # Railway: always write token from env var (ensures latest token is used)
    if config.IS_RAILWAY:
        token_json = os.environ.get('YOUTUBE_TOKEN_JSON')
        if token_json:
            os.makedirs(os.path.dirname(config.YOUTUBE_TOKEN_FILE), exist_ok=True)
            with open(config.YOUTUBE_TOKEN_FILE, 'w') as f:
                f.write(token_json)
        elif not os.path.exists(config.YOUTUBE_TOKEN_FILE):
            print("Error: No YOUTUBE_TOKEN_JSON env var and no token file on volume")
            return None

    # Load existing token if available. Scopes come from the token itself:
    # forcing a scope list here would make the refresh request ask for any
    # scope the token was never granted, and Google rejects the whole refresh
    # (invalid_scope) -- which would stop uploads, not just analytics.
    if os.path.exists(config.YOUTUBE_TOKEN_FILE):
        try:
            credentials = Credentials.from_authorized_user_file(config.YOUTUBE_TOKEN_FILE)
        except Exception as e:
            print(f"Error loading token: {e}")

    # Refresh or get new credentials
    if not credentials or not credentials.valid:
        if credentials and credentials.expired and credentials.refresh_token:
            try:
                credentials.refresh(Request())
            except Exception:
                credentials = None

        if not credentials:
            # On Railway / GitHub Actions there is no browser: run_local_server
            # would wait for one until the job timed out. Bail out instead.
            if config.IS_RAILWAY or getattr(config, 'IS_GITHUB', False):
                print("Error: YouTube token is invalid/missing on Railway and cannot re-authenticate.")
                print("Re-generate the token locally and update the YOUTUBE_TOKEN_JSON env var.")
                return None

            if not os.path.exists(config.YOUTUBE_CREDENTIALS_FILE):
                print(f"Error: {config.YOUTUBE_CREDENTIALS_FILE} not found!")
                print("Please download OAuth credentials from Google Cloud Console.")
                return None

            flow = InstalledAppFlow.from_client_secrets_file(
                config.YOUTUBE_CREDENTIALS_FILE, SCOPES
            )
            credentials = flow.run_local_server(port=0)

        # Save credentials for next run
        with open(config.YOUTUBE_TOKEN_FILE, 'w') as token:
            token.write(credentials.to_json())

    global _CREDENTIALS
    _CREDENTIALS = credentials
    return build('youtube', 'v3', credentials=credentials)


def get_analytics_service():
    """YouTube Analytics API client, or None until the token carries the
    yt-analytics.readonly scope (one-time re-consent: scripts/reauth_youtube.py)."""
    if _CREDENTIALS is None:
        get_authenticated_service()
    if ANALYTICS_SCOPE not in granted_scopes():
        return None
    try:
        return build('youtubeAnalytics', 'v2', credentials=_CREDENTIALS)
    except Exception as e:
        print(f"Analytics client unavailable: {e}")
        return None


# Curated set of classic Hollywood stars used to disambiguate person names from
# movie titles and other capitalized phrases when parsing Wikimedia metadata.
KNOWN_STARS = {
    'marilyn monroe', 'audrey hepburn', 'grace kelly', 'elizabeth taylor',
    'rita hayworth', 'ava gardner', 'bette davis', 'joan crawford',
    'ginger rogers', 'katharine hepburn', 'vivien leigh', 'ingrid bergman',
    'sophia loren', 'brigitte bardot', 'lauren bacall', 'gene tierney',
    'veronica lake', 'lana turner', 'dorothy lamour', 'hedy lamarr',
    'clark gable', 'humphrey bogart', 'cary grant', 'james stewart',
    'marlon brando', 'john wayne', 'gregory peck', 'rock hudson',
    'paul newman', 'james dean', 'kirk douglas', 'burt lancaster',
    'errol flynn', 'gary cooper', 'spencer tracy', 'orson welles',
    'dolores rio', 'carole lombard', 'jean harlow', 'mae west',
    'barbara stanwyck', 'claudette colbert', 'irene dunne', 'myrna loy',
    'raquel welch', 'natalie wood', 'jane russell', 'jayne mansfield',
    'rita moreno', 'kim novak', 'doris day', 'shirley temple',
    'judy garland', 'fred astaire', 'gene kelly', 'frank sinatra',
    'dean martin', 'sammy davis', 'tony curtis', 'jack lemmon',
    'steve mcqueen', 'sean connery', 'peter o\'toole', 'richard burton',
    'clint eastwood', 'robert redford',
    'bettie page', 'teresa wright', 'glenda farrell', 'mary miles minter',
    'bebe daniels', 'boris karloff',
    'ann-margret', 'barbara eden', 'tina louise', 'angie dickinson',
    'julie newmar', 'mamie van doren', 'ursula andress', 'claudia cardinale',
    'elke sommer', 'jill st. john', 'stella stevens', 'gina lollobrigida',
    'anita ekberg', 'dorothy dandridge', 'lena horne', 'catherine deneuve',
    'farrah fawcett', 'jaclyn smith', 'jane seymour', 'lynda carter',
    'sharon tate', 'faye dunaway', 'goldie hawn', 'candice bergen',
    'jane fonda', 'ali macgraw', 'peggy lipton', 'joan collins',
    'julie london', 'shirley maclaine', 'eva marie saint',
}

# The channel's audience is overwhelmingly men 65+ who came for glamorous
# ACTRESSES. Three weeks of live thumbnails showed ~44% led with a man or a
# couple (Kirk Douglas, Orson Welles, men in suits) — an avoidable click loss.
# Thumbnail subject selection requires a match in this set; the VIDEOS still
# feature everyone in KNOWN_STARS.
LEADING_LADIES = {
    'marilyn monroe', 'audrey hepburn', 'grace kelly', 'elizabeth taylor',
    'rita hayworth', 'ava gardner', 'bette davis', 'joan crawford',
    'ginger rogers', 'katharine hepburn', 'vivien leigh', 'ingrid bergman',
    'sophia loren', 'brigitte bardot', 'lauren bacall', 'gene tierney',
    'veronica lake', 'lana turner', 'dorothy lamour', 'hedy lamarr',
    'dolores rio', 'carole lombard', 'jean harlow', 'mae west',
    'barbara stanwyck', 'claudette colbert', 'irene dunne', 'myrna loy',
    'raquel welch', 'natalie wood', 'jane russell', 'jayne mansfield',
    'rita moreno', 'kim novak', 'doris day', 'judy garland',
    'bettie page', 'teresa wright', 'glenda farrell', 'mary miles minter',
    'bebe daniels', 'greta garbo', 'marlene dietrich', 'louise brooks',
    'clara bow', 'lillian gish', 'mary pickford', 'betty grable',
    'norma shearer', 'gloria swanson', 'olivia de havilland', 'joan fontaine',
    'loretta young', 'paulette goddard', 'ann sheridan', 'susan hayward',
    'esther williams', 'cyd charisse', 'linda darnell', 'jeanne crain',
    'kay francis', 'jean arthur', 'rosalind russell', 'donna reed',
    'deborah kerr', 'janet leigh', 'anne baxter', 'maureen o\'hara',
    'anita ekberg', 'gina lollobrigida', 'debbie reynolds',
    # 'shirley temple' deliberately excluded: her photos in this pool are her
    # child-star era, which is off-brand for a glamour channel (a test short
    # titled itself "Shirley Temple in 1937").
    'constance bennett', 'miriam hopkins', 'sylvia sidney', 'alice faye',
    'betty hutton', 'eleanor powell', 'joan bennett',
    'ann-margret', 'barbara eden', 'tina louise', 'angie dickinson',
    'julie newmar', 'mamie van doren', 'ursula andress', 'claudia cardinale',
    'elke sommer', 'jill st. john', 'stella stevens', 'dorothy dandridge',
    'lena horne', 'catherine deneuve', 'farrah fawcett', 'jaclyn smith',
    'jane seymour', 'lynda carter', 'sharon tate', 'faye dunaway',
    'goldie hawn', 'candice bergen', 'jane fonda', 'ali macgraw',
    'peggy lipton', 'joan collins', 'julie london', 'shirley maclaine',
    'eva marie saint',
}

# Movie titles and other capitalized phrases that the old name-extraction regex
# kept misclassifying as person names — they polluted tags ("ebb tide") and the
# extracted "names_found" list ("The Affairs", "Eyed Jacks", "His Wife").
NON_NAME_PHRASES = {
    'the affairs', 'the man', 'the woman', 'the boy', 'the girl', 'the world',
    'the bride', 'the wife', 'the husband', 'the mother', 'the father',
    'the king', 'the queen', 'the saint', 'the rainmaker', 'the midshipman',
    'the bonded', 'the ordeal', 'the enemy', 'the grasp', 'the amateur',
    'the phantom', 'the little', 'the man who', 'the moth',
    'his wife', 'her husband', 'his life',
    'ebb tide', 'top gun', 'kingofkings',
    'eyed jacks', 'one-eyed jacks', 'man proof', 'foolish wives',
    'becky sharp', 'uncle tom', 'silent film', 'sound film',
    'film still', 'movie still', 'press photo', 'publicity photo',
    'paramount pictures', 'warner bros', 'metro goldwyn',
    'universal pictures', 'columbia pictures', 'rko radio',
    'twentieth century', 'united artists', 'argentinean magazine',
    'film actor', 'film actress', 'new york', 'los angeles',
    'united states', 'motion picture', 'rialto theate',
}


def _looks_like_movie_title(phrase: str) -> bool:
    """True if a capitalized phrase is more likely a movie/place than a person."""
    p = phrase.strip().lower()
    if p in NON_NAME_PHRASES:
        return True
    # Phrases starting with articles/prepositions are almost always titles
    first_word = p.split(' ', 1)[0]
    if first_word in {'the', 'a', 'an', 'of', 'for', 'from', 'in', 'with', 'between'}:
        return True
    return False


def extract_subject_from_metadata(metadata: Dict) -> str:
    """
    Extract the main person/subject from video metadata.

    Strategy: prefer names from KNOWN_STARS (highest confidence). Only fall back
    to regex matches if they pass the movie-title filter — otherwise we end up
    tagging videos with movie names like "Ebb Tide" or "The Affairs", which
    pollute YouTube search relevance.
    """
    star_counts: Dict[str, int] = {}
    candidate_counts: Dict[str, int] = {}

    for image in metadata.get('images', []):
        title = image.get('title', '') or ''
        caption = image.get('generated_caption', '') or ''

        for text in [title, caption]:
            text_lower = text.lower()
            for star in KNOWN_STARS:
                if star in text_lower:
                    proper = ' '.join(w.capitalize() for w in star.split())
                    star_counts[proper] = star_counts.get(proper, 0) + 1

            for match in re.findall(r'\b([A-Z][a-z]+ [A-Z][a-z]+)\b', text):
                if not _looks_like_movie_title(match):
                    candidate_counts[match] = candidate_counts.get(match, 0) + 1

    if star_counts:
        return max(star_counts, key=star_counts.get)
    if candidate_counts:
        # Require ≥2 mentions to avoid one-off filename quirks becoming the subject
        repeated = {n: c for n, c in candidate_counts.items() if c >= 2}
        if repeated:
            return max(repeated, key=repeated.get)
    return "Classic Hollywood Stars"


_YEAR_RE = re.compile(r'\b(18[5-9]\d|19[0-9]\d)\b')


def _video_seed(metadata: Dict) -> int:
    """
    A stable integer derived from THIS video's content (theme + file + image set),
    so the two videos generated in the same cron run never collide on the same
    fallback title/description variant (a duplicate-content signal that hurts reach).
    """
    src = (str(metadata.get('theme', '')) + '|' + str(metadata.get('video_file', '')) + '|'
           + '|'.join(sorted((img.get('image_filename') or '')
                             for img in metadata.get('images', [])[:12])))
    return int(hashlib.md5(src.encode('utf-8', 'ignore')).hexdigest(), 16)


def extract_top_stars(metadata: Dict, n: int = 3) -> List[tuple]:
    """Return up to n (ProperName, count) of the most-featured KNOWN_STARS, most first."""
    counts: Dict[str, int] = {}
    for image in metadata.get('images', []):
        text = ((image.get('title') or '') + ' ' + (image.get('generated_caption') or '')).lower()
        for star in KNOWN_STARS:
            if star in text:
                proper = ' '.join(w.capitalize() for w in star.split())
                counts[proper] = counts.get(proper, 0) + 1
    return sorted(counts.items(), key=lambda x: x[1], reverse=True)[:n]


def extract_decade_range(metadata: Dict) -> str:
    """Derive a varied decade label like '(1940s-1970s)' from caption/filename years."""
    years = []
    for image in metadata.get('images', []):
        for field in ('generated_caption', 'title', 'image_filename', 'date'):
            m = _YEAR_RE.search(str(image.get(field) or ''))
            if m:
                years.append(int(m.group(1)))
                break
    if not years:
        return "(1940s-1970s)"
    # Trim the tails: one stray 1915 caption shouldn't drag a 1940s-70s video
    # down to "(1910s-1970s)".
    years.sort()
    if len(years) >= 10:
        k = max(1, len(years) // 8)
        years = years[k:-k]
    lo_y, hi_y = min(years), max(years)
    # Never print an impossible decade before a focus star's own career (e.g.
    # Sophia Loren born 1934 -> never "(1920s-1960s)").
    focus = (metadata.get('focus_star') or '').strip()
    if focus:
        try:
            import star_data as sd
            info = sd.STAR_INFO.get(focus.lower())
            if info:
                min_plausible = info[1] + 16
                if lo_y < min_plausible <= hi_y:
                    lo_y = min_plausible
        except Exception:
            pass
    lo_d, hi_d = (lo_y // 10) * 10, (hi_y // 10) * 10
    return f"({lo_d}s)" if lo_d == hi_d else f"({lo_d}s-{hi_d}s)"


def dominant_star(metadata: Dict):
    """(lead_name or None, [top names]). 'dominant' = lead star fills a real share of the video.

    A star EPISODE states its subject explicitly via metadata['focus_star'];
    trust that first. The old count-based gate required >= 0.22 * image_count
    photos of one star, i.e. 22 photos at IMAGES_PER_VIDEO=100, which random
    selection essentially never produced - so star naming was permanently off.
    """
    focus = (metadata.get('focus_star') or '').strip()
    if focus:
        others = [n for n, _ in extract_top_stars(metadata, n=3) if n != focus]
        return focus, [focus] + others[:2]
    tops = extract_top_stars(metadata, n=3)
    if not tops:
        return None, []
    image_count = metadata.get('image_count', len(metadata.get('images', []))) or 1
    lead, count = tops[0]
    names = [t[0] for t in tops]
    if count >= max(3, int(0.22 * image_count)):
        return lead, names
    return None, names


def _title_key(title: str) -> str:
    """
    Collision key for a title: its opening words, normalised. Two titles with
    the same opening read as the same video in a subscriber's feed.

    Digits are stripped before keying, because the only thing separating
    "From Private Archives: 92 Rare Photos..." from "From Private Archives:
    Classic Hollywood..." is the photo count — to a scrolling viewer those are
    the same title.
    """
    t = re.sub(r'[^a-z ]', ' ', (title or '').lower())   # drops digits too
    t = re.sub(r'^(the|a|an|these|those)\s+', '', t.strip())
    return ' '.join(t.split()[:3])


def load_recent_titles() -> List[str]:
    """Recently published titles (persisted on the Railway volume)."""
    try:
        with open(config.TITLE_RECENT_LEDGER, 'r', encoding='utf-8') as f:
            data = json.load(f)
            return data if isinstance(data, list) else []
    except Exception:
        return []


def record_title(title: str):
    """Append a title to the recent ledger (best-effort, never fatal)."""
    try:
        ledger = load_recent_titles()
        ledger.append(title)
        path = config.TITLE_RECENT_LEDGER
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(ledger[-200:], f, ensure_ascii=False)
    except Exception as e:
        print(f"  Could not update title ledger: {e}")


def _title_words(title: str) -> List[str]:
    return re.sub(r'[^a-z ]', ' ', (title or '').lower()).split()


def _title_shingles(title: str, n: int = 5) -> set:
    """Contiguous n-word phrases, so we also catch templates that repeat in the
    TAIL rather than the opening (e.g. '...They Never Meant for Public Eyes',
    which appeared with several different openings in the same fortnight)."""
    w = _title_words(title)
    return {' '.join(w[i:i + n]) for i in range(len(w) - n + 1)}


# Every title the channel has ever published ([video_id, title], newest first),
# seeded from the channel's upload list on 2026-10-19 and appended on each
# upload. The 2026-10 audit found shorts reusing 2025 titles word for word
# ("Most Beautiful Actresses in Rare Moments" x4): a 25-title memory can't see
# that far back, and identical titles are part of the mass-produced profile.
TITLE_HISTORY = os.path.join(config.DATA_FOLDER, 'title_history.json')
_HISTORY_CACHE: Optional[List[list]] = None


def _norm_title(t: str) -> str:
    t = re.sub(r'#shorts', '', (t or '').lower())
    return ' '.join(re.sub(r'[^a-z0-9 ]', ' ', t).split())


def load_title_history() -> List[list]:
    global _HISTORY_CACHE
    if _HISTORY_CACHE is None:
        try:
            with open(TITLE_HISTORY, encoding='utf-8') as f:
                _HISTORY_CACHE = [x for x in json.load(f) if isinstance(x, list) and len(x) == 2]
        except Exception:
            _HISTORY_CACHE = []
    return _HISTORY_CACHE


def record_title_history(video_id: str, title: str):
    hist = load_title_history()
    hist.insert(0, [video_id, title])
    try:
        with open(TITLE_HISTORY, 'w', encoding='utf-8') as f:
            f.write('[\n' + ',\n'.join(json.dumps(x, ensure_ascii=False) for x in hist) + '\n]\n')
    except Exception as e:
        print(f"  Could not update title history: {e}")


def title_used_before(title: str) -> bool:
    """True if the channel has EVER published this exact title (case,
    punctuation and #Shorts ignored)."""
    n = _norm_title(title)
    return any(_norm_title(t) == n for _, t in load_title_history())


def is_title_too_similar(title: str) -> bool:
    """True if this title was ever used, or reuses a recent title's opening or
    a distinctive phrase."""
    if title_used_before(title):
        return True
    avoid_n = getattr(config, 'TITLE_RECENT_AVOID', 25)
    recent = load_recent_titles()[-avoid_n:]
    if not recent:
        return False
    key = _title_key(title)
    if key and any(_title_key(t) == key for t in recent):
        return True
    shingles = _title_shingles(title)
    if not shingles:
        return False
    return any(shingles & _title_shingles(t) for t in recent)


def finalize_title(title: str, allow_emoji: bool = False, emoji_on: bool = False) -> str:
    """Apply the optional leading star emoji + conditional brand suffix + hard length cap."""
    title = title.strip()
    suffix = getattr(config, 'TITLE_BRAND_SUFFIX', '')
    budget = getattr(config, 'TITLE_BRAND_SUFFIX_MAXLEN', 70)
    if suffix and 'actress actor and pinups' not in title.lower():
        if len(f"{title} {suffix}") <= budget:
            title = f"{title} {suffix}"
    if allow_emoji and emoji_on and not title[:1] in ('⭐', '\U0001f31f'):
        title = f"⭐ {title}"
    max_len = getattr(config, 'TITLE_MAX_LEN', 90)
    if len(title) > max_len:
        title = title[:max_len - 1].rstrip(' ,.;:-—') + '…'
    return title


_CANDID_RE = re.compile(r'candid|on the set|on set|behind the scenes|at home|off[- ]?screen|'
                        r'vacation|holiday|beach|party|nightclub|airport|arriv|rehears|'
                        r'relaxing|with (?:his|her) (?:wife|husband|son|daughter|dog)', re.I)


def _has_candid(metadata: Dict) -> bool:
    """True when at least 15% of the photos are genuinely candid/off-set, so a
    candid-framed title is a promise the video keeps."""
    imgs = metadata.get('images', [])
    if not imgs:
        return False
    hits = sum(1 for img in imgs if _CANDID_RE.search(' '.join(
        str(img.get(k) or '') for k in ('generated_caption', 'image_filename', 'title'))))
    return hits >= max(3, 0.15 * len(imgs))


def _star_span(metadata: Dict, star: str) -> str:
    """'(1937-1958)': the real year range of THIS star's dated photos in the
    video, or '' when fewer than two years are known."""
    import star_data as sd
    sl = star.lower()
    ys = []
    for img in metadata.get('images', []):
        blob = ' '.join(str(img.get(k) or '') for k in
                        ('generated_caption', 'image_filename', 'source_category', 'date')).lower()
        if sl not in blob and sl.split()[-1] not in blob:
            continue
        for field in ('date', 'image_filename', 'generated_caption'):
            m = _YEAR_RE.search(str(img.get(field) or ''))
            if m and sd.plausible_year(star, int(m.group(1))):
                ys.append(int(m.group(1)))
                break
    return f"({min(ys)}-{max(ys)})" if len(ys) >= 2 and max(ys) - min(ys) >= 3 else ''


_VOL_COUNTER_PATH = getattr(config, 'VOLUME_COUNTER_FILE',
                            os.path.join(config.DATA_FOLDER, 'volume_counter.json'))
_VOL_RE = re.compile(r'\bvol\.?\s*#?\s*(\d+)\b', re.I)


def get_next_volume_number() -> int:
    """Return the next sequential Vol. number (auto-seeded from title_history max Vol = 96)."""
    last_vol = 0
    try:
        with open(_VOL_COUNTER_PATH, 'r', encoding='utf-8') as f:
            last_vol = int(json.load(f).get('last_vol', 0))
    except Exception:
        pass
    # Never fall behind any volume already recorded in title_history.json
    try:
        for _, t in load_title_history():
            m = _VOL_RE.search(t or '')
            if m:
                last_vol = max(last_vol, int(m.group(1)))
    except Exception:
        pass
    return max(last_vol, 96) + 1


def commit_volume_number(title: str) -> Optional[int]:
    """Persist the volume number after a successful upload so dry runs never burn Vol numbers."""
    m = _VOL_RE.search(title or '')
    if not m:
        return None
    vol = int(m.group(1))
    cur = 0
    try:
        with open(_VOL_COUNTER_PATH, 'r', encoding='utf-8') as f:
            cur = int(json.load(f).get('last_vol', 0))
    except Exception:
        pass
    new_val = max(cur, vol)
    try:
        os.makedirs(os.path.dirname(_VOL_COUNTER_PATH), exist_ok=True)
        with open(_VOL_COUNTER_PATH, 'w', encoding='utf-8') as f:
            json.dump({
                'last_vol': new_val,
                'updated': datetime.utcnow().strftime('%Y-%m-%dT%H:%MZ'),
            }, f, indent=2)
            f.write('\n')
    except Exception as e:
        print(f"  Volume counter not saved: {e}")
    return new_val


def _build_2024_classic_title(metadata: Dict) -> str:
    """2024 breakout-style titles (owner, 2026-12-28): combines numerics
    (real photo count, years, auto-incrementing Vol. N) with AAP's proven
    2024 hit vocabulary ('Classic', 'Nostalgic', 'Cinematic', 'Amazing Photos',
    'Actress, Actor, and Pinups', 'Vol. N')."""
    decade = extract_decade_range(metadata)
    decade_bare = decade.strip('()')
    lead, names = dominant_star(metadata)
    allow_names = getattr(config, 'TITLE_ALLOW_STAR_NAMES', True)
    count = int(metadata.get('image_count', len(metadata.get('images', []))) or
                getattr(config, 'IMAGES_PER_VIDEO', 80))
    vol = int(metadata.get('volume_number') or get_next_volume_number())
    metadata['volume_number'] = vol
    seed = _video_seed(metadata) + vol * 13

    top_stars = [n for n, c in extract_top_stars(metadata, n=6) if c >= 2]
    if lead and lead not in top_stars:
        top_stars.insert(0, lead)

    pool: List[str] = []
    # Pattern 1: Exact mirror of AAP's #1 all-time 51.8K-view hit
    # ("Marilyn Monroe, Audrey Hepburn, Grace Kelly & 73 More Hollywood Legends (1911-1999) Vol 60")
    if allow_names and len(top_stars) >= 3:
        rest = max(10, count - 3)
        pool.append(f"{top_stars[0]}, {top_stars[1]}, {top_stars[2]} & {rest} Classic Hollywood Legends Vol. {vol}")
        pool.append(f"{count} Amazing Photos: {top_stars[0]}, {top_stars[1]} & Classic Stars ({decade_bare}) Vol. {vol}")
    elif allow_names and len(top_stars) >= 2:
        rest = max(10, count - 2)
        pool.append(f"{top_stars[0]}, {top_stars[1]} & {rest} More Classic Hollywood Legends Vol. {vol}")
        pool.append(f"{count} Amazing Nostalgic Photos of {top_stars[0]}, {top_stars[1]} & Legends Vol. {vol}")

    # Pattern 2: Focused Star + 2024 classic numeric / Vol framing
    if lead and allow_names:
        rest = max(10, count - 15)
        pool.extend([
            f"{count} Amazing Photos of {lead} & Classic Hollywood Legends | Nostalgic Vol. {vol}",
            f"{lead} & {rest} Classic Stars: Nostalgic Cinematic Photos ({decade_bare}) Vol. {vol}",
        ])

    # Pattern 3: Exact mirrors of AAP's 41.6K, 36.6K, 22.3K, 15.1K, 9.6K 2024 hits
    pool.extend([
        f"Actress, Actor, and Pinups Vol. {vol} | {count} Nostalgic Cinematic Classic Photos",
        f"Amazing Photos | Actress, Actor, and Pinups Vol. {vol} — Classic Hollywood ({decade_bare})",
        f"{count} Amazing Classic Photos of Vintage Hollywood Actresses | Nostalgic Vol. {vol}",
        f"Actress, Actor, and Pinups Vol. {vol}: {count} Classic Nostalgic Cinematic Moments",
        f"{count} Nostalgic & Cinematic Classic Hollywood Photos ({decade_bare}) | Vol. {vol}",
        f"Amazing Vintage Hollywood Photos Vol. {vol} | {count} Classic & Nostalgic Rare Images",
        f"{count} Amazing Photos of Classic Hollywood Legends & Pinups ({decade_bare}) Vol. {vol}",
        f"Classic, Nostalgic & Cinematic Hollywood | {count} Amazing Rare Photos Vol. {vol}",
    ])

    max_len = getattr(config, 'TITLE_MAX_LEN', 96)
    fit = [t for t in pool if len(t) <= max_len] or pool
    ordered = [fit[(seed + i) % len(fit)] for i in range(len(fit))]
    chosen = next((t for t in ordered if not is_title_too_similar(t)), ordered[0])
    # Ensure Vol. N is never clipped by length cap
    if len(chosen) > max_len:
        chosen = chosen[:max_len - 1].rstrip(' ,.;:-—|') + '…'
    return chosen


def build_fallback_title(metadata: Dict) -> str:
    """
    Fallback title (Gemini-unavailable path).
    When config.TITLE_STYLE_2024 is True (2026-12-28 owner direction), uses the
    proven 2024 numeric/Vol/Classic/Nostalgic/Cinematic/Amazing Photos templates.
    """
    if getattr(config, 'TITLE_STYLE_2024', False):
        return _build_2024_classic_title(metadata)
    decade = extract_decade_range(metadata)
    lead, names = dominant_star(metadata)
    allow_names = getattr(config, 'TITLE_ALLOW_STAR_NAMES', False)
    count = metadata.get('image_count', len(metadata.get('images', []))) or \
        getattr(config, 'IMAGES_PER_VIDEO', 100)

    # Generic (no-focus-star) fallbacks. Counts never LEAD (own data: count-led
    # titles ran median 142 vs 332); the decade anchor supplies specificity.
    # 2026-09-27 competitor study (564 long-form videos, views relative to each
    # channel's own median): viewer-nostalgia wording ("take you back", "your
    # youth") 1.27x, a decade range 1.12x; photo counts 0.89x, scandal/shock
    # 0.66x. Candid wording scored 1.37x but only goes on videos that really
    # contain candid material (see _has_candid) -- a studio-portrait video sold
    # as "caught off guard" is the promise mismatch that sank the channel in May.
    # HISTORY LENS (2026-10): the video now walks through time in chapters,
    # so titles can promise exactly that. Listed first; the nostalgia set
    # below stays as backup (competitor data: "take you back" 1.27x).
    eras = metadata.get('eras') or []
    female = not any(__import__('star_data').likely_male(n) for n in names[:3])
    who = "Hollywood's Leading Ladies" if female else "Hollywood's Greatest Stars"
    # 2026-12: Expanded 30+ template pool built around proven high-CTR cultural
    # angles ("Natural Beauty Before Filters" ran 4.25x median views on competitor
    # data; "Remember / Youth / Not Like This" dominated all-time top hits) while
    # staying 100% dignified and advertiser-safe.
    natural_beauty_templates = [
        f"When Hollywood Beauty Needed Zero Filters: Rare Unretouched Photos {decade}",
        f"Real Natural Beauty Before Filters: Rare Archive Photos {decade}",
        f"Effortless Elegance Caught on Film: Unseen Portraits of {who} {decade}",
        f"Before Botox and Filters: Pure Natural Beauty of Classic Hollywood {decade}",
        f"Unfiltered Glamour of a Golden Era: Rare Archive Photos {decade}",
        f"Timeless Natural Beauty Caught on Film: Rare Vintage Portraits {decade}",
        f"When Screen Glamour Was Effortless: Unretouched Archive Photos {decade}",
        f"Not Staged, Not Filtered: Rare Vintage Portraits of {who} {decade}",
    ]
    nostalgia_templates = [
        f"You Remember Them—But Not Like This: Rare Vintage Portraits {decade}",
        f"The Faces That Shaped a Generation: Classic Hollywood Icons {decade}",
        f"Remember the Stars Who Defined Your Youth? Rare Archive Photos {decade}",
        f"One Look Takes You Straight Back: Rare Portraits of {who} {decade}",
        f"Rare Photos That Bring Classic Hollywood Right Back to Life {decade}",
        f"When Stars Were Truly Stars: Unforgettable Vintage Portraits {decade}",
        f"Before the World Changed: Rare Photos of Classic Hollywood {decade}",
        f"The Glamour Shots That Made Classic Hollywood Unforgettable {decade}",
        f"Step Back Into Cinema's Most Elegant Years: Rare Portraits {decade}",
        f"Rarely Seen Portraits From Hollywood's Private Archives {decade}",
        f"The Classic Hollywood Photos Collectors Still Hunt For {decade}",
        f"Forgotten Frames, Unforgettable Faces: Classic Hollywood {decade}",
    ]
    history_templates = [
        f"Hollywood Glamour Through the Decades - Rare Photos {decade}",
        f"How Classic Hollywood Style Evolved, Decade by Decade {decade}",
    ]
    if any(e in eras for e in ('birth', 'silent')) and any(
            e in eras for e in ('golden', 'war', 'postwar', 'widescreen', 'sixties')):
        history_templates.insert(0, f"From Silent Films to Technicolor: {who} {decade}")
    templates = natural_beauty_templates + nostalgia_templates + history_templates
    # Mixed days can name two real faces inside (3+ photos each) for variety & search.
    featured = [n for n, c in extract_top_stars(metadata, n=6) if c >= 3]
    if not lead and len(featured) >= 2:
        a, b = featured[0], featured[1]
        featured_templates = [
            f"{a}, {b} & the Icons Who Defined Classic Glamour {decade}",
            f"From {a} to {b}: Unfiltered Hollywood Beauty in Rare Photos {decade}",
            f"{a}, {b} and More: Rare Portraits That Take You Straight Back {decade}",
            f"Remember {a} and {b}? Rare Candid & Studio Photos {decade}",
        ]
        templates = featured_templates + templates
    imgs = metadata.get('images', [])
    if imgs and sum(1 for i in imgs if i.get('everyday')) >= 0.15 * len(imgs):
        templates = [
            f"Natural Beauty & Everyday Life: Rare Vintage Archive Photos {decade}",
            f"Classic Icons & Real America: Unseen Vintage Photos {decade}",
            f"Hollywood Glamour Meets Everyday Life in Rare Archive Photos {decade}",
            f"How America Really Looked: Stars & Everyday Moments {decade}",
        ] + templates
    if _has_candid(metadata):
        templates = [
            f"When the Cameras Stopped Rolling: Rare Candid Hollywood Photos {decade}",
            f"Caught Off Guard: Rare Unposed Moments of Classic Stars {decade}",
            f"Behind the Curtain: Rare Candid Photos of Hollywood Legends {decade}",
            f"Unposed & Unfiltered: Classic Hollywood Stars Off Camera {decade}",
        ] + templates
    star_templates: List[str] = []
    if lead and allow_names:
        import star_data as sd
        pos = {'m': 'His', 'f': 'Her'}.get(sd.star_gender(names[0]) or '', 'Their')
        sy = _star_span(metadata, names[0])
        star_share = float(metadata.get('focus_star_share', 0.0) or 0.0)
        # Honest packaging: if the focus star is <45% of the video, title it as
        # a star-anchored ensemble so viewers never feel bait-and-switched when
        # other era icons appear!
        if 0.0 < star_share < 0.45:
            lead_pair = f"{names[0]}, {names[1]}" if len(names) >= 2 and names[1] != names[0] else names[0]
            star_templates = [
                f"{lead_pair} & the Legends of Classic Hollywood {decade}",
                f"Featuring {names[0]}: Unfiltered Classic Hollywood Glamour {decade}",
                f"{names[0]} and the Stars Who Defined an Era - Rare Photos {decade}",
                f"Natural Beauty of an Era: {names[0]} & Classic Icons {decade}",
            ]
        else:
            star_templates = [
                f"{names[0]} Through the Years: Rare Unretouched Photos {sy or decade}",
                f"{names[0]} Before Filters: Rare Glamour & Candid Portraits {sy or decade}",
                f"Remember {names[0]}? Rare Photos That Take You Right Back {sy or decade}",
                f"{names[0]} at the Height of {pos} Fame - Rare Archive Photos {sy or decade}",
                f"The {names[0]} Photos Collectors Still Hunt For {sy or decade}",
                f"They Truly Don't Make Them Like {names[0]} Anymore {sy or decade}",
            ]
            if _has_candid(metadata):
                star_templates.insert(0, f"{names[0]} Off Camera: Rare Candid Photos {sy or decade}")
    # Prefer templates that fit cleanly (leave room for the optional emoji),
    # so the title never gets ellipsized mid-phrase.
    seed = _video_seed(metadata)

    def _rotate(pool: List[str]) -> List[str]:
        fit = [t for t in pool if len(t) <= 86] or pool
        return [fit[(seed + i) % len(fit)] for i in range(len(fit))] if fit else []

    # Theme day (2026-10 life moments): the theme IS the promise.
    theme_templates: List[str] = []
    tk = (metadata.get('theme_key') or '').strip()
    if tk:
        import history_data as hd
        t = hd.theme_by_key(tk)
        if t:
            ys = []
            for img in metadata.get('images', []):
                if img.get('focus_theme'):
                    m = _YEAR_RE.search(' '.join(str(img.get(k) or '') for k in
                                                 ('date', 'image_filename', 'generated_caption')))
                    if m:
                        ys.append(int(m.group(1)))
            theme_templates = [hd.theme_title(t, k, ys) for k in range(len(t['titles']))]
    # Star titles first (when this is a star episode), generic only as backup.
    ordered = _rotate(theme_templates) + _rotate(star_templates) + _rotate(templates)
    title = next((t for t in ordered if not is_title_too_similar(t)), None)
    if title is None:
        # Everything resembles something recent: take the pattern used
        # longest ago, never simply the first (that repeated one title on
        # consecutive days).
        recent = [_title_key(t) for t in load_recent_titles()]
        def _age(t):
            k = _title_key(t)
            return len(recent) - 1 - max((i for i, r in enumerate(recent) if r == k), default=-1)
        title = max((t for t in ordered if not title_used_before(t)) or ordered, key=_age)
    return finalize_title(
        title,
        allow_emoji=getattr(config, 'TITLE_ALLOW_EMOJI', True),
        emoji_on=(seed % 2 == 0),
    )


def generate_title(metadata: Dict) -> str:
    """Fallback title generator (Gemini-unavailable path)."""
    return build_fallback_title(metadata)


def _resolve_star(caption: str) -> Optional[str]:
    """Return the proper-cased KNOWN_STAR named in the caption, else None."""
    cl = (caption or '').lower()
    for star in KNOWN_STARS:
        if star in cl:
            return ' '.join(w.capitalize() for w in star.split())
    return None


def _chapter_label(caption: str) -> Optional[str]:
    """
    Chapter label like 'Ava Gardner (1946)'. Built ONLY from a recognized
    KNOWN_STAR — raw Wikimedia captions otherwise yield garbage labels ('Still',
    film titles, truncated names like 'George' from 'George C. Scott') that erode
    trust with a fact-savvy audience. Returns None when no known star is present,
    so the caller skips that entry rather than shipping a bad chapter.
    """
    star = _resolve_star(caption)
    if not star:
        return None
    ym = _YEAR_RE.search(caption or '')
    return f"{star} ({ym.group(1)})" if ym else star


def build_chapters(metadata: Dict) -> List[str]:
    """
    Build YouTube chapters from the real per-clip timeline recorded by
    create_slideshow (metadata['timeline']). Only emits clean, star-anchored
    chapters (never guesses, never garbage) and never repeats the same star
    back-to-back. YouTube rules: first line 0:00, >=3 chapters, each >=10s
    apart, strictly increasing. Returns [] if fewer than ~3 clean chapters.
    """
    if not getattr(config, 'ENABLE_CHAPTERS', True):
        return []
    timeline = metadata.get('timeline') or []
    if not timeline:
        return []
    MIN_GAP = 25  # seconds between chapters
    chosen = []
    last = -999
    for entry in timeline:
        start = int(entry.get('start', 0))
        if start < last + MIN_GAP:
            continue
        label = _chapter_label(entry.get('caption'))
        if not label:
            continue
        if chosen and chosen[-1][1].split(' (')[0] == label.split(' (')[0]:
            continue  # don't list the same star twice in a row
        chosen.append((start, label))
        last = start
        if len(chosen) >= 12:
            break
    if len(chosen) < 2:
        return []
    lines = []
    if chosen[0][0] > 0:
        lines.append("0:00 Introduction")
    for start, label in chosen:
        lines.append(f"{start // 60}:{start % 60:02d} {label}")
    return lines if len(lines) >= 3 else []


# Owner-provided evergreen channel block (replaces the old boilerplate + the
# Wikimedia attribution line). Used verbatim as the description footer.
CHANNEL_EVERGREEN = """🎬 Welcome to Actress, Actor, and Pinups
Step into the golden age of Hollywood — where glamour, elegance, and natural timeless beauty defined an era.

Travel back in time through a curated archive of classic actresses, legendary leading men, and iconic pinup stars, captured in rare photographs from the 1930s to the 1980s. From studio portraits to candid behind-the-scenes frames, we preserve cinema's most memorable faces in crisp original black-and-white and authentic vintage color.

✨ What You'll Discover on This Channel:
📸 Rare studio portraits and candid behind-the-scenes photos
🎞️ Authentic vintage photography from Hollywood's classic decades
📸 Iconic glamour and pinup photography from the 1940s–1970s
🎞️ Unforgettable stars and the moments that made them legends
📸 Relaxing full-length photo collections set to nostalgic music

💫 Subscribe for Curated Vintage Collections Featuring:
👑 Marilyn Monroe • Audrey Hepburn • Grace Kelly • Sophia Loren
👑 Brigitte Bardot • Raquel Welch • Elizabeth Taylor • Cary Grant
👑 Rita Hayworth • Ava Gardner • Natalie Wood • and many more

📸 New curated collections every week | 100% Authentic Archival Photography
🔗 Explore the archive: https://www.youtube.com/@actressactorandpinups

#OldHollywood #VintageActresses #ClassicHollywood #PinupGirls #ClassicCinema #RetroPhotography #HollywoodHistory #FilmIcons #MarilynMonroe #TimelessBeauty #NaturalBeauty #GoldenAgeOfHollywood #Actress #Actor #Pinups"""


def _short_history_section(metadata: Dict, focus: str) -> str:
    """The video's chapters in order, plus a paragraph or two of the history
    they cover (history_data.ERAS). No timestamps: the owner asked for none."""
    import history_data as hd
    eras = [e for e in (hd.era_by_key(k) for k in (metadata.get('eras') or [])) if e]
    if not eras:
        return ''
    rows = ["📜 A Short History in Pictures",
            "This collection runs in chapters, oldest photos first:"]
    n = 0
    theme = hd.theme_by_key(metadata.get('theme_key') or '') if metadata.get('theme_key') else None
    if theme:
        n += 1
        rows.append(f"{n}. {theme['card']}")
    elif focus:
        n += 1
        span = _star_span(metadata, focus)
        rows.append(f"{n}. {focus} {span}".rstrip())
    for e in eras:
        n += 1
        rng = f"{e['lo']}-{e['hi']}" if e['lo'] >= 1900 else f"before {e['hi'] + 1}"
        rows.append(f"{n}. {e['title']} ({rng})")
    picks = [eras[0]] + ([eras[len(eras) // 2]] if len(eras) >= 3 else [])
    rows.append("")
    if theme:
        rows.append(theme['desc'])
    rows += [e['desc'] for e in picks]
    return "\n".join(rows)


def build_description(metadata: Dict, title: str = "") -> str:
    """
    Description in the style of the reference channels (pulled live 2026-08):
    a warm personal hook, then emoji-headed SEO paragraphs where the keywords
    (rare photos, vintage photographs, classic Hollywood, golden age glamour,
    historic, cinematic) are woven into NATURAL prose — not a keyword list.
    NO timestamps (owner request). Evergreen channel block as the footer.
    Sections rotate on the video seed so no two descriptions read identical.
    """
    stars = extract_top_stars(metadata, n=3)
    decade = extract_decade_range(metadata)
    image_count = metadata.get('image_count', len(metadata.get('images', [])))
    focus = (metadata.get('focus_star') or '').strip()
    seed = _video_seed(metadata)

    names = ', '.join(n for n, _ in stars) if stars else "classic Hollywood's most beautiful stars"
    lead_name = focus or (stars[0][0] if stars else "Old Hollywood")

    # — Hook: personal, nostalgic, restates the promise (first lines = search snippet)
    hooks = [
        (f"There's something about these old photographs that stops you mid-scroll — "
         f"the gowns, the lighting, the way {lead_name} could hold a room with one glance. "
         f"This collection of rare vintage photos {decade} is one of those finds."),
        (f"Some photographs don't age — they ripen. These {image_count} rare vintage "
         f"photographs of {names} {decade} carry the glamour, the mystery and the "
         f"quiet confidence of Hollywood's golden age."),
        (f"Step back into a world of studio lights and satin gowns. {lead_name} and the "
         f"legends of the golden age, captured in {image_count} rare photos most fans "
         f"have never seen — restored and presented in cinematic quality."),
        # The opening line of the channel's best shorts (owner, 2026-09-28).
        (f"This is what real Hollywood glamour looked like... Notice the sophisticated "
         f"styling and timeless beauty of {lead_name} and the stars of Golden Age cinema "
         f"{decade}. Who remembers this era?"),
        (f"Step into the Golden Age of cinema, where sophistication and glamour reigned "
         f"supreme. Notice the impeccable styling of {names} {decade}. Who else remembers "
         f"this iconic period in Hollywood history?"),
    ]

    # — Emoji-headed SEO sections (competitor pattern), rotated for variety
    sec_glamour = [
        ("✨ Golden Age Glamour, Frame by Frame\n"
         f"Studio portraits, publicity stills and candid moments of {names} — "
         "authentic vintage photography from the era when Hollywood invented glamour. "
         "Every gown, every wave of hair, every perfectly lit close-up is a piece of "
         "cinematic history."),
        ("✨ The Faces That Defined an Era\n"
         f"From silent-screen beauties to Technicolor icons, these classic Hollywood "
         f"photographs celebrate {names} at the height of their fame — rare glamour "
         "photos, timeless beauty, and the unmistakable style of old Hollywood."),
    ][seed % 2]
    sec_rare = [
        ("📸 Rare & Historic Photographs\n"
         f"Drawn from archives, studio collections and private albums, these rare "
         f"historical photos {decade} preserve moments the public rarely saw — "
         "unseen portraits, behind-the-scenes frames, and vintage images restored "
         "with care for today's screens."),
        ("📸 Preserved From the Archives\n"
         f"Each of these {image_count} vintage photographs was chosen for its rarity "
         "and beauty — authentic archival photography documenting the golden age of "
         "cinema, the stars, the fashion and the atmosphere of a vanished Hollywood."),
    ][(seed // 2) % 2]
    sec_nostalgia = (
        "🎬 A Nostalgic Journey Through Classic Cinema\n"
        "Sit back, relax and let the music carry you through decades of movie history — "
        "old Hollywood nostalgia, retro photography and the timeless elegance of the "
        "silver screen, in one cinematic slideshow. The pace slows as the film goes on, "
        "and the last photographs linger, so it makes a gentle way to end the evening, "
        "whether you are watching in America or Britain."
    )

    # A question right under the hook (still above the "...more" fold) turns a
    # passive viewer into a commenter; comments are the strongest signal a
    # small channel can earn.
    question = "💬 " + build_first_comment(focus, seed=seed)

    # Competitor pattern (all three channels): the title is the first line,
    # the stars inside are NAMED (every name is a search term), and a personal
    # voice sits among the SEO prose. Their descriptions run 2.2k-4.7k chars.
    roll = [n for n, _ in extract_top_stars(metadata, n=8)]
    if focus and focus not in roll:
        roll.insert(0, focus)
    roll_line = ("⭐ In this collection: " + ", ".join(roll[:8])) if roll else ""
    import star_data as sd
    q = sd.pick_quote(focus, seed) if focus else None
    quote_line = (f"🎬 \u201c{q[0]}\u201d \u2014 {focus}, {q[1]}") if q else ""
    notes = [
        ("❤️ A personal note: I put these collections together because these faces "
         "deserve to be remembered. If one of them takes you back to a Saturday "
         "matinee, a drive-in, or the late movie on TV, tell me about it in the "
         "comments. I read every single one."),
        ("❤️ Why I make these: somewhere in every old photograph is a memory "
         "waiting for someone. Maybe it's a star your mother adored, or the first "
         "film you saw on a date. Share it below. This is a kind corner of the "
         "internet, and your stories make it better."),
        ("❤️ Thank you for watching. These videos are meant to be a quiet, happy "
         "half hour: put the music on, sit back, and let the golden age do the "
         "rest. If a face brings back a memory, the comments are open."),
    ]
    tags_line = ' '.join('#' + re.sub(r"[^A-Za-z]", '', n) for n in roll[:2])
    tags_line = (tags_line + ' #OldHollywood #VintagePhotos').strip()

    parts = ([title, ""] if title else []) + [
        hooks[seed % len(hooks)], "",
        question, "",
    ]
    if roll_line:
        parts += [roll_line, ""]
    if quote_line:
        parts += [quote_line, ""]
    chapters = build_chapters(metadata)
    if chapters:
        parts += ["🎞️ Featured Moments"] + chapters + [""]
    history = _short_history_section(metadata, focus)
    if history:
        parts += [history, ""]
    parts += [
        sec_glamour, "",
        sec_rare, "",
        sec_nostalgia, "",
        notes[seed % len(notes)], "",
        tags_line, "",
        "━━━━━━━━━━━━━━━━━━━━━━", "",
        CHANNEL_EVERGREEN,
    ]
    return "\n".join(parts)


def generate_tags(metadata: Dict, gemini_tags: List[str] = None) -> List[str]:
    """
    Generate tags for the video.

    Uses the proven core tags from tags.md (~90%) plus a few contextual
    Gemini-suggested tags (~10%) for variety.
    """
    # Owner-confirmed best-performing tag set (these are doing well). Brand first,
    # then the high-value vintage/old-photo terms, rarity + curiosity angles last.
    # Trimmed to YouTube's 500-char limit (chars + 2 per multi-word tag for quotes + commas).
    # Distinctive / curiosity / rarity tags first so they survive the 500-char trim;
    # near-duplicate generic terms last (those drop first if budget is tight).
    core_tags = list(PROVEN_TAGS) + [
        "actress actor and pinups",
        "rare photos", "rare vintage photos", "unseen photos",
        "glamour photos", "vintage beauty", "vintage actresses",
        "old hollywood", "vintage hollywood", "classic hollywood", "hollywood golden age",
        "golden age", "classic cinema", "black and white photography", "retro photography",
        "historical photos", "nostalgia", "vintage photos", "old photos",
        "old vintage photos", "vintage photo", "vintage images",
        "old photographs", "old photos from the past",
    ]

    # PER-VIDEO SIGNAL. Previously ~26 of 29 tags were byte-identical across all
    # 1,096 uploads, so tags told YouTube nothing about any individual video.
    # A star episode front-loads that star's name variants, which is the only
    # part of the tag set that actually differs video to video.
    focus = (metadata.get('focus_star') or '').strip()
    if focus:
        f = focus.lower()
        last = f.split()[-1]
        for t in (f"{f} rare photos", f"{f} photos", last, f):
            if t not in core_tags:
                core_tags.insert(0, t)

    # Add subject name at the front if found
    subject = extract_subject_from_metadata(metadata)
    if subject and subject != "Classic Hollywood Stars":
        core_tags.insert(0, subject.lower())

    # Stamp the A/B arm (Phase B) near the front so it survives the 500-char trim —
    # lets the owner tell variant vs control videos apart in YouTube Studio.
    arm = getattr(config, 'AB_ARM', None)
    if arm:
        core_tags.insert(0, f"exp_phaseb_{arm}")

    # De-duplicate, preserving order (the focus star can arrive via two paths).
    _seen = set()
    core_tags = [t for t in core_tags if not (t in _seen or _seen.add(t))]

    # Mix in Gemini-suggested contextual tags for variety
    if gemini_tags:
        for tag in gemini_tags[:3]:
            tag_clean = tag.lower().strip().lstrip('#')
            if tag_clean and tag_clean not in core_tags:
                core_tags.append(tag_clean)

    # YouTube tag limit: 500 chars total.
    # Multi-word tags get +2 for quotes, plus 1 comma between each tag.
    def _yt_char_count(tags):
        total = 0
        for t in tags:
            total += len(t)
            if ' ' in t:
                total += 2  # YouTube wraps multi-word tags in quotes
        total += max(0, len(tags) - 1)  # commas between tags
        return total

    final_tags = []
    for tag in core_tags:
        candidate = final_tags + [tag]
        if _yt_char_count(candidate) > 495:
            break
        final_tags.append(tag)

    return final_tags


def upload_video(
    video_path: str,
    title: str,
    description: str,
    tags: List[str],
    category_id: str = config.DEFAULT_CATEGORY_ID,
    privacy: str = config.DEFAULT_PRIVACY,
    schedule_time: Optional[datetime] = None,
    thumbnail_path: Optional[str] = None,
    star: str = '',
    is_short: bool = False,
    log_info: Optional[Dict] = None,
) -> Optional[str]:
    """
    Upload a video to YouTube.

    Args:
        video_path: Path to the MP4 file
        title: Video title
        description: Video description
        tags: List of tags
        category_id: YouTube category ID (24 = Entertainment)
        privacy: "public", "private", or "unlisted"
        schedule_time: Optional UTC datetime to schedule publish (forces private)
        thumbnail_path: Optional path to thumbnail image

    Returns:
        Video ID if successful, None otherwise
    """
    if not os.path.exists(video_path):
        print(f"Error: Video file not found: {video_path}")
        return None

    youtube = get_authenticated_service()
    if not youtube:
        return None

    # If scheduling, force privacy to private
    effective_privacy = privacy
    if schedule_time:
        effective_privacy = 'private'

    # Prepare video metadata
    body = {
        'snippet': {
            'title': title,
            'description': description,
            'tags': tags,
            'categoryId': category_id,
            # English title/description and audio (music-only, English text).
            # 126 of the last 146 uploads had no audio language; Golden Frame
            # Hollywood sets both on every upload.
            'defaultLanguage': 'en',
            'defaultAudioLanguage': 'en',
        },
        'status': {
            'privacyStatus': effective_privacy,
            'selfDeclaredMadeForKids': False,
            # Owner's Studio setting: "altered or synthetic content" = No.
            # Automatic chapters / places / concepts have no API field; they
            # stay at YouTube's default, which is on.
            'containsSyntheticMedia': False,
        }
    }

    # Set scheduled publish time (must be UTC ISO 8601)
    if schedule_time:
        publish_str = schedule_time.strftime('%Y-%m-%dT%H:%M:%S.0Z')
        body['status']['publishAt'] = publish_str
        print(f"Scheduled publish: {publish_str}")

    # Create media upload
    media = MediaFileUpload(
        video_path,
        mimetype='video/mp4',
        resumable=True,
        chunksize=1024*1024  # 1MB chunks
    )

    try:
        print(f"Uploading: {title.encode('ascii', 'replace').decode()}")
        print(f"File: {video_path}")
        print(f"Privacy: {effective_privacy}")
        print(f"Tags ({len(tags)}): {sum(len(t) for t in tags)} chars = {tags}")

        # Execute upload
        request = youtube.videos().insert(
            part=','.join(body.keys()),
            body=body,
            media_body=media
        )

        response = None
        while response is None:
            status, response = request.next_chunk()
            if status:
                print(f"  Upload progress: {int(status.progress() * 100)}%")

        video_id = response['id']
        print(f"\nUpload successful!")
        print(f"Video ID: {video_id}")
        print(f"URL: https://www.youtube.com/watch?v={video_id}")

        # Record the published title so tomorrow's generator won't reuse its
        # opening. Only recorded on a SUCCESSFUL upload, so a failed run never
        # burns a title or a volume number.
        record_title(title)
        record_title_history(video_id, title)
        if not is_short:
            commit_volume_number(title)
        log_upload(video_id, title, schedule_time, is_short, star, log_info)
        if not is_short and schedule_time:
            try:
                import monetization_queue as mq
                mq.record_scheduled_upload(
                    video_id=video_id,
                    title=title,
                    publish_at=schedule_time,
                    ad_safety_audit=(log_info or {}).get('ad_safety_audit'),
                )
            except Exception as e:
                print(f"  Monetization queue record skipped: {e}")

        # Upload thumbnail if provided
        if thumbnail_path and os.path.exists(thumbnail_path):
            try:
                youtube.thumbnails().set(
                    videoId=video_id,
                    media_body=MediaFileUpload(thumbnail_path, mimetype='image/jpeg')
                ).execute()
                print(f"Thumbnail uploaded: {thumbnail_path}")
            except HttpError as e:
                print(f"Warning: Thumbnail upload failed: {e}")

        # Add to "Actress Actor and Pinups" playlist
        add_to_playlist(youtube, video_id, config.AAP_PLAYLIST_ID)

        # Binge paths + a conversation starter. Best-effort by construction:
        # the video is already up, so nothing here may turn it into a failure.
        try:
            engage_after_upload(youtube, video_id, star=star, is_short=is_short)
        except Exception as e:
            print(f"Engagement step skipped: {type(e).__name__}: {e}")

        return video_id

    except HttpError as e:
        global QUOTA_EXCEEDED
        if any(k in str(e) for k in ('quotaExceeded', 'uploadLimitExceeded', 'dailyLimitExceeded')):
            QUOTA_EXCEEDED = True
            print("YouTube upload quota for today is used up; further uploads wait for tomorrow.")
        print(f"YouTube API error: {e}")
        return None
    except Exception as e:
        print(f"Upload error: {e}")
        return None


def upload_from_metadata(metadata_path: str, privacy: str = None,
                         schedule_time: Optional[datetime] = None) -> Optional[str]:
    """
    Upload a video using its metadata JSON file.
    Uses Gemini-generated title/description from _youtube.json if available.

    Args:
        metadata_path: Path to the _metadata.json file
        privacy: Override privacy setting
        schedule_time: Optional UTC datetime for scheduled publishing

    Returns:
        Video ID if successful
    """
    with open(metadata_path, 'r', encoding='utf-8') as f:
        metadata = json.load(f)

    video_path = metadata.get('video_file')
    if not video_path or not os.path.exists(video_path):
        print(f"Error: Video file not found in metadata")
        return None

    # Check for Gemini-generated YouTube assets
    youtube_json_path = metadata_path.replace('_metadata.json', '_youtube.json')
    thumbnail_path = None

    gemini_tags = None
    if os.path.exists(youtube_json_path):
        with open(youtube_json_path, 'r', encoding='utf-8') as f:
            youtube_data = json.load(f)
        title = youtube_data.get('title') or generate_title(metadata)
        thumbnail_path = youtube_data.get('thumbnail_path')
        metadata['thumb_poster'] = bool(youtube_data.get('thumb_poster'))
        gemini_tags = youtube_data.get('gemini_tags')
        source = youtube_data.get('source', 'unknown')
        source_label = 'Gemini' if source == 'gemini' else f'fallback template ({source})'
        print(f"Title source: {source_label} — {title.encode('ascii', 'replace').decode()}")
    else:
        title = generate_title(metadata)

    # Per-video description: unique first lines + accurate chapters + hashtags
    description = build_description(metadata, title)

    tags = generate_tags(metadata, gemini_tags=gemini_tags)

    return upload_video(
        video_path=video_path,
        title=title,
        description=description,
        tags=tags,
        privacy=privacy or config.DEFAULT_PRIVACY,
        schedule_time=schedule_time,
        thumbnail_path=thumbnail_path,
        star=(metadata.get('focus_star') or '').strip(),
        log_info={'format': 'peak-glamour' if not metadata.get('eras') else 'history',
                  'theme_key': metadata.get('theme_key') or '',
                  'thumb_poster': bool(metadata.get('thumb_poster')),
                  'everyday': sum(1 for i in metadata.get('images', []) if i.get('everyday')),
                  'eras': metadata.get('eras') or [],
                  'images': metadata.get('image_count'),
                  'ad_safety_audit': metadata.get('ad_safety_audit') or {}},
    )


def add_to_playlist(youtube, video_id: str, playlist_id: str, retries: int = 4) -> bool:
    """Add a video to a playlist.

    Retries with backoff: right after playlists.insert the new playlist isn't
    visible to playlistItems yet and the add returns 409 SERVICE_UNAVAILABLE.
    That one race left 11 of 15 star playlists public and EMPTY (2026-10)."""
    for attempt in range(retries + 1):
        try:
            youtube.playlistItems().insert(
                part='snippet',
                body={
                    'snippet': {
                        'playlistId': playlist_id,
                        'resourceId': {
                            'kind': 'youtube#video',
                            'videoId': video_id
                        }
                    }
                }
            ).execute()
            print(f"Added to playlist: {playlist_id}")
            return True
        except HttpError as e:
            status = getattr(getattr(e, 'resp', None), 'status', 0)
            if status in (409, 500, 503) and attempt < retries:
                wait = 4 * (2 ** attempt)
                print(f"Playlist add returned {status}; retrying in {wait}s")
                time.sleep(wait)
                continue
            print(f"Error adding to playlist: {e}")
            return False
    return False


# ---------------------------------------------------------------------------
# MEASUREMENT (2026-10): what was published, in which format, and how it did.
# The token has no analytics scope, so public counts are the only signal; a
# daily snapshot lets formats be compared at the same age (day 3, day 7).
# ---------------------------------------------------------------------------
UPLOAD_LOG = os.path.join(config.DATA_FOLDER, 'upload_log.jsonl')


QUOTA_EXCEEDED = False   # set on a quota error; the scheduler stops uploading


def scheduled_long_days() -> set:
    """Publish dates (YYYY-MM-DD) that already have a long-form video, from
    the upload log. 17:00 Eastern is 21:00/22:00 UTC, so the UTC date is the
    Eastern date."""
    days = set()
    try:
        with open(UPLOAD_LOG, encoding='utf-8') as f:
            for line in f:
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if rec.get('kind') == 'long' and rec.get('publish_at'):
                    days.add(rec['publish_at'][:10])
    except FileNotFoundError:
        pass
    return days


def scheduled_long_slots(slots_sgt: Optional[List[str]] = None) -> set:
    """Return a set of '(YYYY-MM-DD, HH:MM)' SGT slots already booked in upload_log.jsonl.
    Matches any existing long-form upload within 180 minutes of a configured SGT slot so
    legacy 03:00/06:00 SGT uploads don't collide while missing 11:30 & 21:00 SGT slots
    are cleanly filled."""
    from datetime import timezone as _tz
    sgt = _tz(timedelta(hours=8))
    slots = list(slots_sgt or getattr(config, 'LONGFORM_SLOTS_SGT', ['11:30', '21:00']))
    booked = set()
    try:
        with open(UPLOAD_LOG, encoding='utf-8') as f:
            for line in f:
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if rec.get('kind') != 'long' or not rec.get('publish_at'):
                    continue
                ts = rec['publish_at'].strip().replace('Z', '+00:00')
                dt_utc = None
                for fmt in ('%Y-%m-%dT%H:%M:%S%z', '%Y-%m-%dT%H:%M%z'):
                    try:
                        dt_utc = datetime.strptime(ts, fmt)
                        break
                    except ValueError:
                        continue
                if not dt_utc:
                    continue
                dt_sgt = dt_utc.astimezone(sgt)
                d_iso = dt_sgt.strftime('%Y-%m-%d')
                # Mark exact matching slot (or nearest slot within 3 hours)
                best_slot = None
                best_diff = 999999
                for hhmm in slots:
                    h, m = (int(x) for x in hhmm.split(':'))
                    cand = dt_sgt.replace(hour=h, minute=m, second=0, microsecond=0)
                    diff = abs((dt_sgt - cand).total_seconds())
                    if diff < best_diff:
                        best_diff = diff
                        best_slot = hhmm
                if best_slot and best_diff <= 3 * 3600:
                    booked.add((d_iso, best_slot))
    except FileNotFoundError:
        pass
    return booked


def log_upload(video_id: str, title: str, schedule_time, is_short: bool,
               star: str = '', info: Optional[Dict] = None):
    rec = {'id': video_id, 'uploaded': datetime.utcnow().strftime('%Y-%m-%dT%H:%MZ'),
           'publish_at': schedule_time.strftime('%Y-%m-%dT%H:%MZ') if schedule_time else '',
           'kind': 'short' if is_short else 'long', 'star': star or '', 'title': title}
    rec.update(info or {})
    try:
        with open(UPLOAD_LOG, 'a', encoding='utf-8') as f:
            f.write(json.dumps(rec, ensure_ascii=False) + '\n')
    except Exception as e:
        print(f"  Upload log not written: {e}")


def snapshot_stats(youtube=None, n: int = 120) -> Optional[str]:
    """Read-only: public view/like/comment counts of the last n uploads into
    seed_data/stats/YYYY-MM-DD.json. About 6 quota units."""
    try:
        youtube = youtube or get_authenticated_service()
        ch = youtube.channels().list(part='contentDetails', mine=True).execute()['items'][0]
        pl = ch['contentDetails']['relatedPlaylists']['uploads']
        ids, token = [], None
        while len(ids) < n:
            r = youtube.playlistItems().list(part='contentDetails', playlistId=pl,
                                             maxResults=50, pageToken=token).execute()
            ids += [i['contentDetails']['videoId'] for i in r['items']]
            token = r.get('nextPageToken')
            if not token:
                break
        rows = []
        for i in range(0, min(len(ids), n), 50):
            r = youtube.videos().list(part='statistics,snippet',
                                      id=','.join(ids[i:i + 50])).execute()
            for v in r['items']:
                st = v.get('statistics', {})
                rows.append([v['id'], v['snippet']['publishedAt'][:16],
                             int(st.get('viewCount', 0)), int(st.get('likeCount', 0)),
                             int(st.get('commentCount', 0))])
        d = os.path.join(config.DATA_FOLDER, 'stats')
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, datetime.utcnow().strftime('%Y-%m-%d') + '.json')
        with open(path, 'w', encoding='utf-8') as f:
            f.write('[\n' + ',\n'.join(json.dumps(x) for x in rows) + '\n]\n')
        print(f"Stats snapshot: {len(rows)} videos -> {os.path.basename(path)}")
        return path
    except Exception as e:
        print(f"Stats snapshot skipped: {type(e).__name__}: {e}")
        return None


def backfill_star_playlists(youtube=None, budget: int = 4) -> int:
    """Fill EMPTY star playlists with the channel's past videos of that star
    (matched by name in the title, from title_history.json). Capped per run:
    each add costs 50 quota units and the daily uploads need most of the
    10,000. Returns the number of videos added."""
    if budget <= 0:
        return 0
    cache = _load_playlist_cache()
    stars = {t[:-len(' - Rare Vintage Photos')]: pid for t, pid in cache.items()
             if t.endswith(' - Rare Vintage Photos')}
    if not stars:
        return 0
    try:
        youtube = youtube or get_authenticated_service()
        counts = {}
        pids = list(stars.values())
        for i in range(0, len(pids), 50):
            r = youtube.playlists().list(part='contentDetails', id=','.join(pids[i:i + 50]),
                                         maxResults=50).execute()
            counts.update({p['id']: p['contentDetails']['itemCount'] for p in r['items']})
    except Exception as e:
        print(f"Playlist backfill skipped: {e}")
        return 0
    added = 0
    hist = load_title_history()
    for star, pid in stars.items():
        if added >= budget:
            break
        if counts.get(pid, 1) > 0:
            continue
        vids = [vid for vid, t in hist if star.lower() in (t or '').lower()][:2]
        for vid in vids:
            if added >= budget:
                break
            if add_to_playlist(youtube, vid, pid, retries=1):
                added += 1
    if added:
        print(f"Playlist backfill: added {added} past videos to empty star playlists")
    return added


# ---------------------------------------------------------------------------
# ENGAGEMENT (2026-09 revival): per-star playlists + a warm first comment
# ---------------------------------------------------------------------------
# Playlist IDs are cached in seed_data/ (committed back by the workflow) so a
# lookup costs nothing; on a cache miss we search the channel's own playlists
# before creating one, so a lost cache can never spawn duplicates.
_PLAYLIST_CACHE = os.path.join(config.DATA_FOLDER, 'playlists.json')
SHORTS_PLAYLIST_TITLE = "Old Hollywood in 60 Seconds"
_COMMENT_SCOPE_MISSING = False      # set once per run on a 403, then skipped


def _load_playlist_cache() -> Dict[str, str]:
    try:
        with open(_PLAYLIST_CACHE, encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return {}


def _save_playlist_cache(cache: Dict[str, str]):
    try:
        with open(_PLAYLIST_CACHE, 'w', encoding='utf-8') as f:
            json.dump(cache, f, indent=1, sort_keys=True)
    except Exception as e:
        print(f"Playlist cache not saved: {e}")


def ensure_playlist(youtube, title: str, description: str) -> Optional[str]:
    """Return the ID of the channel's playlist called `title`, creating it
    (public) if it does not exist."""
    cache = _load_playlist_cache()
    if title in cache:
        return cache[title]
    try:
        token = None
        while True:
            resp = youtube.playlists().list(part='snippet', mine=True,
                                            maxResults=50, pageToken=token).execute()
            for pl in resp.get('items', []):
                cache.setdefault(pl['snippet']['title'], pl['id'])
            token = resp.get('nextPageToken')
            if not token:
                break
        if title not in cache:
            pl = youtube.playlists().insert(part='snippet,status', body={
                'snippet': {'title': title[:150], 'description': description[:4900]},
                'status': {'privacyStatus': 'public'},
            }).execute()
            cache[title] = pl['id']
            print(f"Created playlist: {title}")
        _save_playlist_cache(cache)
        return cache[title]
    except HttpError as e:
        print(f"Playlist lookup/create failed: {e}")
        return None


def _star_playlist_title(star: str) -> str:
    return f"{star} - Rare Vintage Photos"


_COMMENT_QUESTIONS_STAR = [
    "Which {star} film is your favorite? We read every comment.",
    "Did you ever see {star} on the big screen - at a matinee, a drive-in, or on the late show? Tell us about it.",
    "{star} or someone else - who was the most beautiful star of the golden age? Make your case below.",
    "What is the first thing you think of when you hear the name {star}?",
]
_COMMENT_QUESTIONS_ANY = [
    "What was the first movie you ever saw in a theater - and who took you?",
    "Which star should we feature next? Drop a name and we will dig through the archives.",
    "Who was YOUR Hollywood crush growing up? No wrong answers here.",
    "They really don't make them like this anymore. Which classic film would you watch again tonight?",
]


def build_first_comment(star: str, seed: int = 0) -> str:
    rng = random.Random(seed or None)
    if star and rng.random() < 0.6:
        return rng.choice(_COMMENT_QUESTIONS_STAR).format(star=star)
    return rng.choice(_COMMENT_QUESTIONS_ANY)


def post_first_comment(youtube, video_id: str, text: str) -> bool:
    """Post the channel's own opening comment. Needs youtube.force-ssl; if the
    token lacks it we learn that from the first 403 and stop trying."""
    global _COMMENT_SCOPE_MISSING
    if _COMMENT_SCOPE_MISSING or not getattr(config, 'AUTO_FIRST_COMMENT', True):
        return False
    try:
        youtube.commentThreads().insert(part='snippet', body={'snippet': {
            'videoId': video_id,
            'topLevelComment': {'snippet': {'textOriginal': text}},
        }}).execute()
        print(f"First comment posted: {text}")
        return True
    except HttpError as e:
        if getattr(e, 'resp', None) is not None and e.resp.status == 403:
            _COMMENT_SCOPE_MISSING = True
            print("First comment skipped: token lacks youtube.force-ssl scope "
                  "(re-authorise once to enable). Not retrying this run.")
        else:
            print(f"First comment failed: {e}")
        return False


def engage_after_upload(youtube, video_id: str, star: str = '', is_short: bool = False):
    if getattr(config, 'AUTO_PLAYLISTS', True):
        if star:
            pid = ensure_playlist(
                youtube, _star_playlist_title(star),
                f"Rare, restored photographs of {star} from Hollywood's golden age. "
                f"New additions every week.")
            if pid:
                add_to_playlist(youtube, video_id, pid)
        if is_short:
            pid = ensure_playlist(
                youtube, SHORTS_PLAYLIST_TITLE,
                "One quiet minute of classic Hollywood glamour at a time. "
                "Rare vintage photographs of the golden age's greatest stars.")
            if pid:
                add_to_playlist(youtube, video_id, pid)
    post_first_comment(youtube, video_id,
                       build_first_comment(star, seed=sum(map(ord, video_id))))


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description='AAP YouTube Uploader')
    parser.add_argument('video', nargs='?', help='Path to video file or metadata JSON')
    parser.add_argument('--title', type=str, help='Custom title')
    parser.add_argument('--privacy', type=str, choices=['public', 'private', 'unlisted'],
                        default=config.DEFAULT_PRIVACY, help='Privacy setting')
    parser.add_argument('--test', action='store_true', help='Test mode: upload as unlisted')
    parser.add_argument('--auth-only', action='store_true', help='Only authenticate, do not upload')

    args = parser.parse_args()

    if args.auth_only:
        print("Authenticating with YouTube...")
        youtube = get_authenticated_service()
        if youtube:
            print("Authentication successful!")
            # Test by getting channel info
            try:
                response = youtube.channels().list(part='snippet', mine=True).execute()
                if response['items']:
                    channel = response['items'][0]['snippet']
                    print(f"Logged in as: {channel['title']}")
            except Exception as e:
                print(f"Could not get channel info: {e}")
        else:
            print("Authentication failed!")
        sys.exit(0)

    if not args.video:
        # Find most recent video in output folder
        import glob
        videos = glob.glob(os.path.join(config.OUTPUT_FOLDER, "*.mp4"))
        if videos:
            args.video = max(videos, key=os.path.getctime)
            print(f"Using most recent video: {args.video}")
        else:
            print("No video specified and none found in output folder.")
            parser.print_help()
            sys.exit(1)

    privacy = 'unlisted' if args.test else args.privacy

    # Check if it's a metadata file or video file
    if args.video.endswith('_metadata.json'):
        video_id = upload_from_metadata(args.video, privacy=privacy)
    else:
        # Try to find corresponding metadata
        metadata_path = args.video.replace('.mp4', '_metadata.json')
        if os.path.exists(metadata_path):
            video_id = upload_from_metadata(metadata_path, privacy=privacy)
        else:
            # Upload with default metadata
            title = args.title or f"Classic Hollywood - {datetime.now().strftime('%Y-%m-%d')}"
            description = "Vintage Hollywood photographs from the Golden Age of Cinema."
            tags = generate_tags({})

            video_id = upload_video(
                video_path=args.video,
                title=title,
                description=description,
                tags=tags,
                privacy=privacy
            )

    if video_id:
        print(f"\nSuccess! Video uploaded: https://www.youtube.com/watch?v={video_id}")
    else:
        print("\nUpload failed.")
        sys.exit(1)


# ---------------------------------------------------------------------------
# SHORTS packaging (2026-08) — different rules from long-form
# ---------------------------------------------------------------------------
# A Short is consumed in a scroll: the title is read in under a second, often
# after the video already started playing. So it is SHORT, leads with the
# searchable name, and carries #Shorts so YouTube shelves it correctly.
# Short titles. Own data (2026-09-21..26, n=17, directional only): "{star}
# in {year}" median 906 views, "before the studio polish" 788, generic 564,
# "{year}, unretouched" 180. Gendered wording lives in separate lists: a single
# shared list once produced "This is Gary Cooper at her peak".
_SHORT_STAR_ANY = [
    "{star}, before the studio polish",
    "They don't make stars like {star} anymore",
    "What {star} really looked like",
    "Nobody talks about this {star} photo",
    "{star} stopped the room",
    "Remember {star}? (rare photos)",
]
_SHORT_STAR_F = [
    "{star} didn't need a filter",
    "{star} at the absolute peak",
    "Admit it, you had a crush on {star}",      # only for stars born 1915+
]
_SHORT_STAR_M = [
    "Every guy wanted to be {star}",
    "{star}: pure old Hollywood cool",
    "{star} was cooler than all of us",
]
_SHORT_GENERIC = [
    "Old Hollywood glamour you've never seen",
    "The Golden Age looked like this",
    "Hollywood's most beautiful faces",
    "Rare glamour from the Golden Age",
    "Hollywood before filters existed",
    "No filters, no Botox, just old Hollywood",
    "They really don't make them like this anymore",
    "Proof Grandpa had great taste",
    "The original influencers (rare photos)",
    "Back when stars were STARS",
]


def _star_year(metadata: Dict, star: str) -> str:
    """First year that is (a) on a photo of THIS star and (b) possible for
    them. The old code took the first year on any caption in the short, which
    shipped "Marilyn Monroe in 1929" (age three) and "Lana Turner in 1935"."""
    import star_data as sd
    sl = star.lower()
    sn = sl.split()[-1]
    for img in metadata.get('images', []):
        blob = ' '.join(str(img.get(k) or '') for k in
                        ('generated_caption', 'image_filename', 'source_category')).lower()
        if sl not in blob and sn not in blob:
            continue
        for field in ('generated_caption', 'image_filename'):
            m = _YEAR_RE.search(str(img.get(field) or ''))
            if m and sd.plausible_year(star, int(m.group(1))):
                return m.group(1)
    return ''


# Tags on every one of the channel's best shorts (Jul-Sep 2025), supplied by
# the owner 2026-09-28. Exactly 497 of YouTube's 500 tag characters, so it is
# used as-is for Shorts; long-form puts its star names first and trims the tail.
PROVEN_TAGS = [
    "1900s", "1920s", "1950s", "1960s", "1970s", "actor", "actress", "amazing",
    "amazing historical photos", "beautiful", "black and white photography",
    "historic", "historic photos", "historical", "historical photos", "history",
    "hollywood", "men", "nostalgia", "old photos", "old photos from the past",
    "old vintage photos", "past photos", "photo of the past", "pinups",
    "rare historical photos", "rare history", "rare old photos",
    "selection of photos", "sexy", "vintage collection", "vintage photography",
    "vintage photos", "vintage pictures", "vintage story", "women",
]

# CLASSIC short titles: the formula of the channel's best shorts ever --
# "Rare Glimpse of Legendary Actresses" 3,969 views, "Timeless Elegance of
# Hollywood Legends" 3,251, "Unseen Actress Glamour in Old Photos" 2,713.
# Short (4-7 words), Title Case, no star name on a mixed reel, no #Shorts.
_CLASSIC_PATTERNS = [
    "Rare Glimpse of {group}", "Timeless Elegance of {group}",
    "{group} in Stunning Glimpses", "{group} in Stunning Old Photos",
    "Unseen Photos of {group} from the Past", "{group} Frozen in Rare Moments",
    "{group} of Hollywood's Golden Age", "{group} Caught in Rare Photos",
    "{group} Captured in Rare Moments", "Most Beautiful {plural} in Rare Moments",
    "Unseen {noun} Glamour in Old Photos", "Vintage {noun} Moments You've Never Seen",
    "Rare Vintage {noun} Moments", "Quick Glimpse at Old Hollywood Glamour",
    "Icons in Time: Stunning Vintage Photos of {group}",
]
_CLASSIC_GROUPS_F = ["Legendary Actresses", "Beautiful Actresses", "Glamorous Actresses",
                     "Classic Beauties", "Golden Age Actresses", "Hollywood's Leading Ladies"]
_CLASSIC_GROUPS_MIX = ["Hollywood Legends", "Vintage Hollywood Stars", "Golden Age Stars",
                       "Classic Film Stars", "Hollywood Icons"]
_CLASSIC_STAR = ["Rare Glimpse of {star}", "{star} in Stunning Old Photos",
                 "Timeless Elegance of {star}", "{star} Frozen in Rare Moments",
                 "Unseen Photos of {star}"]


def _classic_short_titles(metadata: Dict, seed: int) -> List[str]:
    import star_data as sd
    star = (metadata.get('focus_star') or '').strip()
    if star:
        cands = [t.format(star=star) for t in _CLASSIC_STAR]
        # "Rita Hayworth: WWII Pinup Girl" is the channel's #1 short ever
        # (4,795 views): name + a short nickname-style tag line.
        cands = [cands[(seed + i) % len(cands)] for i in range(len(cands))]
        for f in sd.facts_for(star):
            # nickname facts only ("Hollywood's 'Love Goddess'"): drop the
            # quote marks around the nickname, keep the possessive apostrophe
            if re.search(r"(?<=\s)'[^']+'", f) and len(star) + len(f) <= 50:
                nick = re.sub(r"(?<=\s)'([^']+)'", lambda m: m.group(1), f)
                cands.insert(0, f"{star}: {nick}")
        return cands
    names = metadata.get('names') or []
    genders = [sd.star_gender(n) for n in names]
    known = [g for g in genders if g]
    female = not known or sum(g == 'f' for g in known) >= 0.75 * len(known)
    if any(sd.likely_male(n) for n in names):
        female = False        # never "Actresses" over a man's photo
    groups = _CLASSIC_GROUPS_F if female else _CLASSIC_GROUPS_MIX
    noun = "Actress" if female else "Hollywood"
    plural = "Actresses" if female else "Hollywood Stars"
    def _clunky(t: str) -> bool:
        # "Hollywood Icons of Hollywood's Golden Age", "Vintage Photos of
        # Vintage Hollywood Stars": a content word used twice reads as filler.
        words = [re.sub(r"'s$", '', w).lower() for w in re.findall(r"[A-Za-z']+", t)]
        words = [w for w in words if len(w) > 3]
        return len(words) != len(set(words))
    cands = []
    for i, pat in enumerate(_CLASSIC_PATTERNS):
        for k in range(len(groups)):          # first group that reads cleanly
            t = pat.format(group=groups[(seed + i + k) % len(groups)], noun=noun, plural=plural)
            if not _clunky(t):
                cands.append(t)
                break
    return [cands[(seed * 7 + i) % len(cands)] for i in range(len(cands))]


def _decades(years) -> tuple:
    ys = [y for y in (years or []) if y]
    return ((min(ys) // 10) * 10, (max(ys) // 10) * 10) if ys else (None, None)


def _all_female(metadata: Dict) -> bool:
    """True only when every identified name is a woman (a man in a reel
    titled "Actresses" is the 2026-10 Ronald Colman bug)."""
    import star_data as sd
    names = metadata.get('names') or []
    return bool(names) and not any(sd.likely_male(n) for n in names) and \
        sum(sd.star_gender(n) == 'f' for n in names) >= max(1, len(names) // 2)


def _history_short_titles(metadata: Dict, seed: int) -> List[str]:
    """Titles for the history-lens shorts (2026-10): each says what the short
    actually is -- a star through the years, a chapter of Hollywood history,
    or a decade-by-decade walk -- in the short Title Case the 2025 hits used."""
    import star_data as sd
    import history_data as hd
    kind = metadata.get('short_kind')
    star = (metadata.get('focus_star') or '').strip()
    years = metadata.get('years') or []
    y0, y1 = (years + [None, None])[:2]
    d0, d1 = _decades(years)
    span = f"{d0}s to {d1}s" if d0 and d1 and d1 > d0 else (f"the {d0}s" if d0 else '')
    rot = lambda xs: [xs[(seed + i) % len(xs)] for i in range(len(xs))] if xs else []
    if kind == 'star' and star:
        cands = []
        for f in sd.facts_for(star):
            if re.search(r"(?<=\s)'[^']+'", f) and 'hairstyle' not in f and len(star) + len(f) <= 50:
                cands.append(f"{star}: " + re.sub(r"(?<=\s)'([^']+)'", lambda m: m.group(1), f))
        yrs = f" ({y0} to {y1})" if y0 and y1 and y1 - y0 >= 3 else ''
        cands += rot([f"{star} Through the Years{yrs}", f"The Life of {star} in Pictures",
                      f"Rare Photos of {star} Through the Years",
                      f"{star}: A Hollywood Life in Photos"])
        return cands
    if kind == 'theme':
        t = hd.theme_by_key(metadata.get('theme_key') or '')
        return rot([hd.theme_title(t, k, years) for k in range(len(t['titles']))]) if t else []
    female = _all_female(metadata)
    who = "Hollywood's Leading Ladies" if female else "Hollywood's Greatest Stars"
    eras = metadata.get('eras') or []
    cands = []
    if span:
        cands += [f"Hollywood Glamour Through the Decades ({d0}s to {d1}s)" if d1 > d0
                  else f"Hollywood Glamour in the {d0}s",
                  f"{who}, Decade by Decade" if d1 > d0 else f"{who} of the {d0}s",
                  f"How Hollywood Glamour Changed, {span}" if d1 > d0 else '',
                  f"A Walk Through Hollywood History, {span}" if d1 > d0 else '',
                  f"Old Hollywood, {y0} to {y1}" if y0 and y1 and y1 > y0 else '']
    if any(e in eras for e in ('birth', 'silent')) and any(
            e in eras for e in ('golden', 'war', 'postwar', 'widescreen', 'sixties')):
        cands.append(f"From Silent Films to Technicolor: {who}")
    cands += ["Hollywood History in Rare Photos", "Old Hollywood, Decade by Decade"]
    return rot([c for c in cands if c])


def build_short_title(metadata: Dict) -> str:
    """Punchy vertical-format title. <= ~70 chars including the tag.

    Names a star ONLY when the short is really about them (focus_star survives
    the renderer's 90% purity check). The old fallback guessed a name from the
    captions of a mixed reel, so all four shorts of 2026-09-26 carried one
    star's name over twelve other people's faces."""
    import star_data as sd
    star = (metadata.get('focus_star') or '').strip()
    seed = _video_seed(metadata)
    tail = " #Shorts" if getattr(config, 'SHORT_TITLE_HASHTAG', False) else ""

    style = getattr(config, 'SHORT_TITLE_STYLE', 'classic')
    if style == 'history' and metadata.get('short_kind'):
        cands = _history_short_titles(metadata, seed) + _classic_short_titles(metadata, seed)
        cand = next((c for c in cands if not is_title_too_similar(c)), cands[0])
        return f"{cand}{tail}"[:99]
    if style in ('classic', 'history'):
        cands = _classic_short_titles(metadata, seed)
        cand = next((c for c in cands if not is_title_too_similar(c)), cands[0])
        return f"{cand}{tail}"[:99]

    if star:
        g = sd.star_gender(star)
        born = sd.STAR_INFO.get(star.lower(), ('', 0))[1]
        pool = list(_SHORT_STAR_ANY)
        if g == 'f':
            pool += [t for t in _SHORT_STAR_F if 'crush' not in t or born >= 1915]
        elif g == 'm':
            pool += _SHORT_STAR_M
        cands = [t.format(star=star) for t in pool]
        cands = [cands[(seed + i) % len(cands)] for i in range(len(cands))]
        # The two strongest formats jump the queue on alternating seeds.
        year = _star_year(metadata, star)
        if year:
            cands.insert(0 if seed % 3 == 0 else 2, f"{star} in {year}")
        q = metadata.get('quote') or []
        if q and len(q[0]) <= 48:
            cands.insert(0 if seed % 2 == 0 else 1, f'{star}: "{q[0].rstrip(".")}"')
    else:
        cands = [_SHORT_GENERIC[(seed + i) % len(_SHORT_GENERIC)]
                 for i in range(len(_SHORT_GENERIC))]
        # Mixed reel: named people are search terms, and a quote heard on
        # screen makes a catchy, honest title. Both only when really present.
        names = metadata.get('names') or []
        if len(names) >= 2:
            kind = ('beauties' if all(sd.star_gender(n) == 'f' for n in names[:2])
                    else 'legends')
            cands.insert(1 if seed % 2 else 3,
                         f"{names[0]}, {names[1]} and more golden age {kind}")
        q = metadata.get('quote') or []
        if q and len(q[0]) <= 40:
            cands.insert(0 if seed % 2 == 0 else 2,
                         f'"{q[0].rstrip(".")}" and more Golden Age magic')

    cand = next((c for c in cands if not is_title_too_similar(c)), cands[0])
    return f"{cand}{tail}"[:99]


def build_short_description(metadata: Dict) -> str:
    """The description format of the channel's best shorts (owner, 2026-09-28):
    ONE short hook paragraph -- a statement, a "Notice..." line, a question --
    then the channel's welcome block. The #3 hit named its stars in that
    paragraph; names are search terms, so they go in when we have them."""
    import star_data as sd
    star = (metadata.get('focus_star') or '').strip()
    names = metadata.get('names') or []
    seed = _video_seed(metadata)
    q = metadata.get('quote') or []
    listed = ", ".join(names[:6])
    if metadata.get('short_kind') and getattr(config, 'SHORT_CAPTION_STYLE', '') == 'history':
        return _history_short_description(metadata, seed) + "\n\n" + CHANNEL_EVERGREEN
    hooks = [
        "This is what real Hollywood glamour looked like... Notice the sophisticated "
        "styling and timeless beauty of Golden Age cinema. Who remembers this era?",
        "Step into the Golden Age of cinema, where sophistication and glamour reigned "
        "supreme. Notice the impeccable styling and timeless beauty of a bygone era. "
        "Who else remembers this iconic period in Hollywood history?",
        "Rare photographs from the days when Hollywood truly sparkled. Notice the "
        "lighting, the gowns and the effortless elegance. Which star do you remember best?",
    ]
    if len(names) >= 3:
        hooks.append(f"Celebrating the sophistication and glamour of classic cinema's most "
                     f"iconic stars, including {listed}. Who was your favorite?")
    if star:
        facts = sd.facts_for(star)
        pron = {'f': 'her', 'm': 'him'}.get(sd.star_gender(star) or '', 'them')
        lead = f"{star}: {facts[0].rstrip('.')}." if facts else f"{star}, a true Golden Age legend."
        hooks = [f"{lead} Check out these rare photos of {pron} from Hollywood's golden age! "
                 f"Who remembers {star}?"]
    elif q and len(q) > 2:
        hooks.append(f"\u201c{q[0]}\u201d {q[2]} and more Golden Age stars in rare "
                     f"photographs. Notice the timeless glamour of a bygone era. Who remembers this era?")
    return hooks[seed % len(hooks)] + "\n\n" + CHANNEL_EVERGREEN


def _history_short_description(metadata: Dict, seed: int) -> str:
    """The owner's format -- ONE hook paragraph above the welcome block -- with
    the history the short actually shows: who, which years, and the
    "did you know" lines that appeared on screen."""
    import star_data as sd
    import history_data as hd
    kind = metadata.get('short_kind')
    star = (metadata.get('focus_star') or '').strip()
    names = metadata.get('names') or []
    years = metadata.get('years') or []
    y0, y1 = (years + [None, None])[:2]
    lines = metadata.get('history_lines') or []
    know = ''
    if lines:
        y, ev = lines[0]
        know = f" Did you know? In {y}, {ev}."
    if kind == 'star' and star:
        facts = sd.facts_for(star)
        lead = f"{star}: {facts[0].rstrip('.')}." if facts else f"{star}, a true Golden Age legend."
        span = f" Rare photos from {y0} to {y1}." if y0 and y1 and y1 > y0 else " Rare photos from Hollywood's golden age."
        return f"{lead}{span}{know} Who remembers {star}?"
    if kind == 'theme':
        t = hd.theme_by_key(metadata.get('theme_key') or '')
        who = f" Featuring {', '.join(names[:5])}." if len(names) >= 2 else ''
        q = (t['prompt'][0] if t else "Who remembers this era?")
        return f"{t['desc'] if t else ''}{who}{know} {q}".strip()
    span = (f"Hollywood glamour from {y0} to {y1}, one photo at a time"
            if y0 and y1 and y1 > y0 else "Hollywood glamour, decade by decade")
    who = f": {', '.join(names[:5])} and more" if len(names) >= 2 else ''
    eras = [e for e in (hd.era_by_key(k) for k in (metadata.get('eras') or [])) if e]
    via = ''
    if len(eras) >= 2:
        via = f" From {eras[0]['name']} to {eras[-1]['name']}."
    return f"{span}{who}.{via}{know} Which decade was your favorite?"


def generate_short_tags(metadata: Dict) -> List[str]:
    """The owner's proven Shorts tag list, verbatim (it fills the 500-char
    budget on its own; names already sit in the title, description and on
    screen)."""
    return list(PROVEN_TAGS)

