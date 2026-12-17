"""
Local human-in-the-loop helper for turning Ads Off -> Ads On in YouTube Studio.

Zero headless bots, zero stolen cookies, zero CAPTCHA bypass: opens your real
browser straight to YouTube Studio so you can batch-enable monetization in
~60 seconds once a week, then marks the queue verified and pushes the updated
state back to GitHub so the rolling Ads-On alert clears automatically.

Usage:
  python scripts/ads_queue.py status
  python scripts/ads_queue.py open              # opens YouTube Studio Videos page
  python scripts/ads_queue.py open --each       # opens each pending /monetization tab (2.5s apart)
  python scripts/ads_queue.py mark-on --all --push
  python scripts/ads_queue.py mark-on --through 2026-12-30 --push
  python scripts/ads_queue.py mark-on --ids ID1 ID2 --push
"""

import argparse
import os
import subprocess
import sys
import time
import webbrowser

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
os.environ.setdefault('GITHUB_ACTIONS', 'true')  # read/write repo-local seed_data/

import monetization_queue as mq  # noqa: E402


def cmd_status():
    items = mq.pending_upcoming()
    if not items:
        print("All upcoming scheduled long-form videos are verified Ads On!")
        return
    print(f"\nUpcoming scheduled long-form videos awaiting Ads On ({len(items)}):\n")
    for idx, it in enumerate(items, 1):
        flag = "URGENT" if it['days_left'] <= 5 else "QUEUED"
        print(f"  {idx:2d}. [{flag:6s}] {it['publish_at'][:10]} ({it['days_left']:4.1f}d) "
              f"{it['video_id']}  {it['title'][:60]}")
        print(f"      -> {it['studio_monetization_url']}")
    print(f"\nStudio Queue: {mq.studio_videos_url()}")
    print("Tip: Filter by 'Visibility: Has schedule' + 'Ads monetization: Not monetized'.\n")


def cmd_open(each: bool, limit: int):
    items = mq.pending_upcoming()
    if not items:
        print("Nothing pending — all scheduled videos are marked Ads On.")
        return
    if not each:
        url = mq.studio_videos_url()
        print(f"Opening YouTube Studio queue: {url}")
        print("Filter by: Visibility -> Has schedule, Ads monetization -> Not monetized")
        webbrowser.open(url)
        return
    batch = items[:limit]
    print(f"Opening {len(batch)} monetization tab(s) in your browser at a gentle pace...")
    for idx, it in enumerate(batch, 1):
        print(f"  [{idx}/{len(batch)}] {it['publish_at'][:10]} — {it['title'][:55]}")
        webbrowser.open_new_tab(it['studio_monetization_url'])
        if idx < len(batch):
            time.sleep(2.5)
    print("\nWhen finished turning Ads On, run:")
    print("  python scripts/ads_queue.py mark-on --all --push")


def cmd_mark_on(ids, mark_all: bool, through: str, push: bool):
    marked = mq.mark_ads_enabled(video_ids=ids, mark_all=mark_all, through_date=through)
    if not marked:
        print("No matching pending videos found to mark Ads On.")
        return
    print(f"Marked {len(marked)} video(s) as Ads On verified: {', '.join(marked)}")
    if push:
        subprocess.run(['git', '-C', HERE, 'add', 'seed_data/monetization_queue.json'], check=True)
        diff = subprocess.run(['git', '-C', HERE, 'diff', '--cached', '--quiet'])
        if diff.returncode != 0:
            subprocess.run(
                ['git', '-C', HERE, 'commit', '-m', f'chore: mark {len(marked)} scheduled video(s) ads-on [skip ci]'],
                check=True,
            )
            subprocess.run(['git', '-C', HERE, 'pull', '--rebase', '--autostash', 'origin', 'master'], check=False)
            subprocess.run(['git', '-C', HERE, 'push', 'origin', 'HEAD:master'], check=True)
            print("Pushed updated monetization queue to GitHub.")


def main():
    ap = argparse.ArgumentParser(description='AAP Local Ads-On Queue Helper')
    sub = ap.add_subparsers(dest='cmd', required=True)

    sub.add_parser('status', help='List upcoming scheduled videos needing Ads On')

    p_open = sub.add_parser('open', help='Open YouTube Studio in your default browser')
    p_open.add_argument('--each', action='store_true', help='Open individual /monetization tabs')
    p_open.add_argument('--limit', type=int, default=8, help='Max tabs to open at once (default 8)')

    p_mark = sub.add_parser('mark-on', help='Mark videos as Ads On verified')
    p_mark.add_argument('--all', action='store_true', dest='mark_all', help='Mark all pending videos verified')
    p_mark.add_argument('--ids', nargs='+', help='Specific video IDs to mark verified')
    p_mark.add_argument('--through', type=str, default='', help='Mark all videos scheduled on/before YYYY-MM-DD')
    p_mark.add_argument('--push', action='store_true', help='Commit & push seed_data/monetization_queue.json')

    args = ap.parse_args()
    if args.cmd == 'status':
        cmd_status()
    elif args.cmd == 'open':
        cmd_open(args.each, args.limit)
    elif args.cmd == 'mark-on':
        if not (args.mark_all or args.ids or args.through):
            ap.error('Specify --all, --ids, or --through YYYY-MM-DD')
        cmd_mark_on(args.ids, args.mark_all, args.through, args.push)


if __name__ == '__main__':
    main()
