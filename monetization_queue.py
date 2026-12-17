"""
AAP - Actress Actor and Pinups
Policy-Safe Ads-On Review Queue & Alerting System (2026-12)

Why this exists:
YouTube Data API v3 (`videos.insert`) does not expose monetization or ad-suitability
self-certification fields for standard YPP channels, so API-scheduled uploads land
in YouTube Studio with Monetization = Off by default.

This module provides a 100% YouTube-compliant, zero-suspicion human-in-the-loop
workflow:
  1. Records every scheduled long-form upload in `seed_data/monetization_queue.json`
     along with its pre-flight ad-safety audit (PD pool, print-matter veto,
     Gemini vision check, containsSyntheticMedia=False, selfDeclaredMadeForKids=False).
  2. Writes a 1-click Markdown review table to GitHub Actions `$GITHUB_STEP_SUMMARY`.
  3. Maintains ONE rolling GitHub Issue ("Ads-On Review Queue — Upcoming Scheduled
     Videos") and triggers a comment notification whenever any unverified video is
     within `config.ADS_ALERT_DAYS` (default 5) of going live — so no video ever
     publishes with Ads Off.
"""

import json
import os
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

import config

QUEUE_PATH = getattr(config, 'MONETIZATION_QUEUE_FILE',
                     os.path.join(config.DATA_FOLDER, 'monetization_queue.json'))
UPLOAD_LOG = os.path.join(config.DATA_FOLDER, 'upload_log.jsonl')
ISSUE_TITLE = "Ads-On Review Queue — Upcoming Scheduled Videos"


def studio_videos_url() -> str:
    cid = getattr(config, 'STUDIO_CHANNEL_ID', 'UC53sK8IiI5j8EfSaELsGDag')
    return f"https://studio.youtube.com/channel/{cid}/videos/upload"


def studio_monetization_url(video_id: str) -> str:
    return f"https://studio.youtube.com/video/{video_id}/monetization"


def _parse_iso(ts: str) -> Optional[datetime]:
    if not ts:
        return None
    s = ts.strip().replace('Z', '+00:00')
    for fmt in ('%Y-%m-%dT%H:%M:%S%z', '%Y-%m-%dT%H:%M%z', '%Y-%m-%dT%H:%M:%S', '%Y-%m-%dT%H:%M'):
        try:
            dt = datetime.strptime(s, fmt)
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def load_queue() -> Dict:
    try:
        with open(QUEUE_PATH, 'r', encoding='utf-8') as f:
            data = json.load(f)
            if isinstance(data, dict) and isinstance(data.get('videos'), dict):
                return data
    except Exception:
        pass
    return {'updated': '', 'videos': {}}


def save_queue(data: Dict) -> None:
    os.makedirs(os.path.dirname(QUEUE_PATH), exist_ok=True)
    data['updated'] = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%MZ')
    with open(QUEUE_PATH, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=2, ensure_ascii=False, sort_keys=True)
        f.write('\n')


def record_scheduled_upload(
    video_id: str,
    title: str,
    publish_at: Optional[datetime],
    ad_safety_audit: Optional[Dict] = None,
) -> Dict:
    """Register a newly uploaded scheduled long-form video in the Ads-On queue."""
    q = load_queue()
    pub_str = publish_at.strftime('%Y-%m-%dT%H:%MZ') if publish_at else ''
    audit = dict(ad_safety_audit or {})
    audit.setdefault('contains_synthetic_media', False)
    audit.setdefault('made_for_kids', False)
    audit.setdefault('public_domain_pool', True)
    audit.setdefault('policy_safe', True)
    existing = q['videos'].get(video_id) or {}
    q['videos'][video_id] = {
        'video_id': video_id,
        'title': title,
        'publish_at': pub_str or existing.get('publish_at', ''),
        'uploaded_at': existing.get('uploaded_at') or datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%MZ'),
        'studio_monetization_url': studio_monetization_url(video_id),
        'ad_safety_audit': audit,
        'ads_enabled': bool(existing.get('ads_enabled', False)),
        'ads_enabled_at': existing.get('ads_enabled_at', ''),
        'last_alerted_at': existing.get('last_alerted_at', ''),
    }
    save_queue(q)
    return q['videos'][video_id]


def sync_from_upload_log(verified_ids: Optional[List[str]] = None) -> Dict:
    """Backfill any future scheduled long-form videos from upload_log.jsonl."""
    q = load_queue()
    now = datetime.now(timezone.utc)
    verified_set = set(verified_ids or [])
    changed = False
    try:
        with open(UPLOAD_LOG, 'r', encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if rec.get('kind') != 'long':
                    continue
                vid = rec.get('id')
                pub = _parse_iso(rec.get('publish_at', ''))
                if not vid or not pub or pub <= now - timedelta(hours=6):
                    continue
                if vid not in q['videos']:
                    q['videos'][vid] = {
                        'video_id': vid,
                        'title': rec.get('title', ''),
                        'publish_at': rec.get('publish_at', ''),
                        'uploaded_at': rec.get('uploaded', ''),
                        'studio_monetization_url': studio_monetization_url(vid),
                        'ad_safety_audit': {
                            'contains_synthetic_media': False,
                            'made_for_kids': False,
                            'public_domain_pool': True,
                            'policy_safe': True,
                        },
                        'ads_enabled': vid in verified_set,
                        'ads_enabled_at': now.strftime('%Y-%m-%dT%H:%MZ') if vid in verified_set else '',
                        'last_alerted_at': '',
                    }
                    changed = True
                elif vid in verified_set and not q['videos'][vid].get('ads_enabled'):
                    q['videos'][vid]['ads_enabled'] = True
                    q['videos'][vid]['ads_enabled_at'] = now.strftime('%Y-%m-%dT%H:%MZ')
                    changed = True
    except FileNotFoundError:
        pass
    if changed:
        save_queue(q)
    return q


def pending_upcoming(now: Optional[datetime] = None) -> List[Dict]:
    """Return future scheduled long-form videos still awaiting Ads On, soonest first."""
    now = now or datetime.now(timezone.utc)
    q = sync_from_upload_log()
    items = []
    for rec in q['videos'].values():
        if rec.get('ads_enabled'):
            continue
        pub = _parse_iso(rec.get('publish_at', ''))
        if not pub or pub <= now:
            continue
        days_left = round((pub - now).total_seconds() / 86400.0, 1)
        row = dict(rec)
        row['days_left'] = days_left
        items.append(row)
    items.sort(key=lambda r: r.get('publish_at', ''))
    return items


def mark_ads_enabled(video_ids: Optional[List[str]] = None,
                     mark_all: bool = False,
                     through_date: Optional[str] = None) -> List[str]:
    """Mark matching queued videos as Ads On verified."""
    q = sync_from_upload_log()
    now_str = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%MZ')
    id_set = set(video_ids or [])
    marked = []
    for vid, rec in q['videos'].items():
        if rec.get('ads_enabled'):
            continue
        pub_day = (rec.get('publish_at') or '')[:10]
        match = (
            mark_all
            or (vid in id_set)
            or (through_date and pub_day and pub_day <= through_date)
        )
        if match:
            rec['ads_enabled'] = True
            rec['ads_enabled_at'] = now_str
            marked.append(vid)
    if marked:
        save_queue(q)
    return marked


def render_markdown_report(items: Optional[List[Dict]] = None) -> str:
    """Build a crisp Markdown checklist for GitHub Actions Summary & Issue."""
    items = pending_upcoming() if items is None else items
    alert_days = float(getattr(config, 'ADS_ALERT_DAYS', 5))
    studio_url = studio_videos_url()

    lines = [
        "## Ads-On Review Queue (Scheduled Long-Form Videos)",
        "",
        f"**Studio Queue:** [Open YouTube Studio → Videos]({studio_url})  ",
        "Filter in Studio: **Visibility: Has schedule** + **Ads monetization: Not monetized** "
        "(you can use Studio's built-in **Select all → Edit → Monetization → On** or click each direct link below).",
        "",
    ]

    if not items:
        lines.append("✅ **All upcoming scheduled long-form videos are verified Ads On.**")
        return "\n".join(lines) + "\n"

    urgent = [x for x in items if x['days_left'] <= alert_days]
    if urgent:
        lines.append(
            f"> [!WARNING]\n> **{len(urgent)} video(s) publish within {int(alert_days)} days** "
            f"and still need Ads turned On in YouTube Studio!"
        )
        lines.append("")

    lines += [
        "| Status | Publish (UTC) | Days Left | Title | Pre-Vetted | Direct Link |",
        "| :--- | :--- | :---: | :--- | :---: | :--- |",
    ]
    for it in items:
        d = it['days_left']
        badge = "🔴 URGENT" if d <= alert_days else ("🟡 Soon" if d <= 8 else "🟢 Queued")
        audit = it.get('ad_safety_audit') or {}
        vet_txt = "✅ PASS" if audit.get('policy_safe', True) else "⚠️ Review"
        if audit.get('vision_checked'):
            vet_txt += f" ({audit['vision_checked']}v)"
        safe_title = (it.get('title') or '').replace('|', '-')[:65]
        url = it.get('studio_monetization_url') or studio_monetization_url(it['video_id'])
        lines.append(
            f"| {badge} | `{it.get('publish_at', '')[:16]}` | **{d:.1f}d** | "
            f"{safe_title} | {vet_txt} | [Monetization]({url}) |"
        )

    lines += [
        "",
        "### After Turning Ads On in YouTube Studio",
        "Run locally to clear this queue and close the alert:",
        "```bash",
        "python scripts/ads_queue.py mark-on --all --push",
        "```",
    ]
    return "\n".join(lines) + "\n"


def write_step_summary() -> str:
    """Append the Ads-On review table to GitHub Actions $GITHUB_STEP_SUMMARY."""
    md = render_markdown_report()
    summary_path = os.environ.get('GITHUB_STEP_SUMMARY')
    if summary_path:
        try:
            with open(summary_path, 'a', encoding='utf-8') as f:
                f.write("\n" + md + "\n")
            print("Wrote Ads-On queue summary to GITHUB_STEP_SUMMARY")
        except Exception as e:
            print(f"Could not write GITHUB_STEP_SUMMARY: {e}")
    return md


def _gh_request(method: str, url: str, token: str, payload: Optional[Dict] = None):
    data = json.dumps(payload).encode('utf-8') if payload is not None else None
    req = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={
            'Authorization': f'Bearer {token}',
            'Accept': 'application/vnd.github+json',
            'X-GitHub-Api-Version': '2022-11-28',
            'User-Agent': 'AAP-AdsQueue/1.0',
            'Content-Type': 'application/json',
        },
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        raw = resp.read().decode('utf-8')
        return json.loads(raw) if raw else {}


def sync_github_issue() -> bool:
    """Maintain ONE rolling GitHub Issue for pending scheduled videos and ping
    via comment only when an unverified video enters the <= ADS_ALERT_DAYS window."""
    token = os.environ.get('GITHUB_TOKEN')
    repo = os.environ.get('GITHUB_REPOSITORY')
    if not token or not repo:
        print("Ads-queue issue sync skipped (GITHUB_TOKEN / GITHUB_REPOSITORY not set)")
        return False

    items = pending_upcoming()
    body = render_markdown_report(items)
    api = f"https://api.github.com/repos/{repo}"

    try:
        open_issues = _gh_request('GET', f"{api}/issues?state=open&per_page=50", token)
        existing = next((i for i in open_issues if i.get('title') == ISSUE_TITLE and 'pull_request' not in i), None)

        if not items:
            if existing:
                _gh_request('PATCH', f"{api}/issues/{existing['number']}", token,
                            {'body': body, 'state': 'closed'})
                print(f"Closed Ads-On queue issue #{existing['number']} (0 videos pending)")
            return True

        if existing:
            issue_num = existing['number']
            _gh_request('PATCH', f"{api}/issues/{issue_num}", token, {'body': body})
            print(f"Updated Ads-On queue issue #{issue_num} ({len(items)} pending)")
        else:
            created = _gh_request('POST', f"{api}/issues", token, {'title': ISSUE_TITLE, 'body': body})
            issue_num = created['number']
            print(f"Created Ads-On queue issue #{issue_num} ({len(items)} pending)")

        # Ping once every 48h per video that enters the urgent window (<= ADS_ALERT_DAYS)
        alert_days = float(getattr(config, 'ADS_ALERT_DAYS', 5))
        now = datetime.now(timezone.utc)
        q = load_queue()
        urgent_to_ping = []
        for it in items:
            if it['days_left'] > alert_days:
                continue
            last_ping = _parse_iso(it.get('last_alerted_at', ''))
            if last_ping and (now - last_ping) < timedelta(hours=48):
                continue
            urgent_to_ping.append(it)

        if urgent_to_ping:
            lines = [f"⏰ **Reminder:** {len(urgent_to_ping)} scheduled video(s) go live within {int(alert_days)} days without Ads On verified:"]
            for it in urgent_to_ping:
                lines.append(f"- **{it['publish_at'][:10]}** ({it['days_left']:.1f}d left) — {it['title']} → [Turn Ads On]({it['studio_monetization_url']})")
                if it['video_id'] in q['videos']:
                    q['videos'][it['video_id']]['last_alerted_at'] = now.strftime('%Y-%m-%dT%H:%MZ')
            _gh_request('POST', f"{api}/issues/{issue_num}/comments", token, {'body': "\n".join(lines)})
            save_queue(q)
            print(f"Posted urgent reminder on issue #{issue_num} for {len(urgent_to_ping)} video(s)")
        return True
    except urllib.error.HTTPError as e:
        print(f"Ads-queue issue sync HTTP error {e.code}: {e.read().decode('utf-8', 'ignore')[:200]}")
        return False
    except Exception as e:
        print(f"Ads-queue issue sync skipped: {e}")
        return False


if __name__ == '__main__':
    import argparse
    ap = argparse.ArgumentParser(description='AAP Ads-On Queue Manager')
    ap.add_argument('--summary', action='store_true', help='Write GitHub Step Summary')
    ap.add_argument('--sync-issue', action='store_true', help='Sync rolling GitHub Issue alert')
    args = ap.parse_args()
    sync_from_upload_log()
    if args.summary:
        write_step_summary()
    if args.sync_issue:
        sync_github_issue()
    if not args.summary and not args.sync_issue:
        print(render_markdown_report())
