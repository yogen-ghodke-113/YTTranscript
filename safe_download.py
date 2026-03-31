"""
Safe YouTube Transcript Downloader
Sequential downloads with rate-limit protection. No proxies needed.
Use with a VPN (like Windscribe) for IP protection.

Usage:
  python safe_download.py --channel https://www.youtube.com/@ChannelName
  python safe_download.py --playlist https://www.youtube.com/playlist?list=...
  python safe_download.py --video https://www.youtube.com/watch?v=...
  python safe_download.py --resume
"""

import argparse
import json
import logging
import os
import re
import sys
import time
from datetime import datetime, timedelta

import yt_dlp
from youtube_transcript_api import YouTubeTranscriptApi, NoTranscriptFound, TranscriptsDisabled
from youtube_transcript_api._errors import RequestBlocked, IpBlocked

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
OUTPUT_DIR = os.path.join(SCRIPT_DIR, "subtitles")
PROGRESS_FILE = os.path.join(SCRIPT_DIR, ".safe_progress.json")
LOG_DIR = os.path.join(SCRIPT_DIR, "logs")

DELAY_MIN = 3.0
DELAY_MAX = 5.0
BACKOFF_BASE = 15
BACKOFF_MAX = 300

WINDSCRIBE_CLI = r"C:\Program Files\Windscribe\windscribe-cli.exe"
VPN_LOCATIONS = [
    "US Central", "US East", "US West",
    "Canada East", "Canada West",
    "UK", "Netherlands", "Germany", "France", "Switzerland",
    "Norway", "Sweden", "Denmark", "Belgium",
]


def setup_logging(source_name: str = "download") -> logging.Logger:
    os.makedirs(LOG_DIR, exist_ok=True)
    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    safe_name = re.sub(r'[^a-zA-Z0-9_-]', '_', source_name)[:40]
    log_file = os.path.join(LOG_DIR, f"{safe_name}_{timestamp}.log")

    logger = logging.getLogger("yt_safe_dl")
    logger.setLevel(logging.DEBUG)
    logger.handlers.clear()

    fh = logging.FileHandler(log_file, encoding='utf-8')
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(logging.Formatter('%(asctime)s | %(levelname)-7s | %(message)s', datefmt='%H:%M:%S'))
    logger.addHandler(fh)

    ch = logging.StreamHandler(sys.stdout)
    ch.setLevel(logging.INFO)
    ch.setFormatter(logging.Formatter('%(message)s'))
    logger.addHandler(ch)

    logger.info(f"Log file: {log_file}")
    return logger


log: logging.Logger = None


import subprocess
import random

_last_vpn_location = [None]


def windscribe_available() -> bool:
    return os.path.isfile(WINDSCRIBE_CLI)


def vpn_switch_location(exclude: str = None) -> str | None:
    """Switch Windscribe to a random new location. Returns the new location name or None on failure."""
    if not windscribe_available():
        return None

    choices = [loc for loc in VPN_LOCATIONS if loc != exclude]
    location = random.choice(choices)

    try:
        subprocess.run([WINDSCRIBE_CLI, "disconnect"], capture_output=True, timeout=15)
        time.sleep(2)
        result = subprocess.run(
            [WINDSCRIBE_CLI, "connect", location],
            capture_output=True, text=True, timeout=30,
        )
        time.sleep(3)
        _last_vpn_location[0] = location
        return location
    except Exception:
        return None


def vpn_current_location() -> str | None:
    return _last_vpn_location[0]


def sanitize_filename(name: str) -> str:
    sanitized = re.sub(r'[<>:"/\\|?*]', '', name)
    sanitized = re.sub(r'\s+', ' ', sanitized).strip()
    return sanitized[:100]


def get_videos_from_url(url: str, content_type: str = "videos") -> tuple:
    """Fetch video list from channel/playlist/single video URL."""
    ydl_opts = {'extract_flat': True, 'quiet': True, 'no_warnings': True}

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=False)

    source_name = sanitize_filename(info.get('title', info.get('uploader', 'unknown')))
    entries = info.get('entries', None)

    if entries is None:
        return [{'id': info['id'], 'title': info.get('title', 'Unknown')}], source_name

    videos = []
    for entry in entries:
        if entry:
            videos.append({'id': entry['id'], 'title': entry.get('title', 'Unknown')})
    return videos, source_name


def fetch_transcript(video_id: str) -> dict:
    """Fetch transcript for a single video. Returns result dict."""
    ytt_api = YouTubeTranscriptApi()

    try:
        transcript_list = ytt_api.list(video_id)
    except TranscriptsDisabled:
        return {'transcript': None, 'language': None, 'status': 'no_transcript'}
    except (RequestBlocked, IpBlocked) as e:
        return {'transcript': None, 'language': None, 'status': 'blocked', 'error': str(e)}
    except Exception as e:
        return {'transcript': None, 'language': None, 'status': 'error', 'error': str(e)}

    # Priority: English manual > English auto > any translatable to English > any available
    transcript_obj = None
    lang_info = None

    try:
        t = transcript_list.find_transcript(['en'])
        transcript_obj = t
        lang_info = f"English ({'auto' if t.is_generated else 'manual'})"
    except NoTranscriptFound:
        for t in transcript_list:
            if t.is_translatable:
                codes = [lang.language_code for lang in t.translation_languages]
                if 'en' in codes:
                    transcript_obj = t.translate('en')
                    lang_info = f"Translated from {t.language}"
                    break
        if transcript_obj is None:
            available = list(transcript_list)
            if available:
                transcript_obj = available[0]
                lang_info = f"{available[0].language} (no English)"

    if transcript_obj is None:
        return {'transcript': None, 'language': None, 'status': 'no_transcript'}

    try:
        fetched = transcript_obj.fetch()
        text = ' '.join(snippet.text for snippet in fetched)
        return {'transcript': text, 'language': lang_info, 'status': 'success'}
    except (RequestBlocked, IpBlocked) as e:
        return {'transcript': None, 'language': None, 'status': 'blocked', 'error': str(e)}
    except Exception as e:
        return {'transcript': None, 'language': None, 'status': 'error', 'error': str(e)}


def save_progress(data: dict):
    with open(PROGRESS_FILE, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def load_progress() -> dict | None:
    if os.path.exists(PROGRESS_FILE):
        try:
            with open(PROGRESS_FILE, 'r', encoding='utf-8') as f:
                return json.load(f)
        except (json.JSONDecodeError, IOError):
            return None
    return None


def create_markdown(videos_data: list, source_name: str) -> str:
    lines = [
        f"# {source_name}",
        "",
        f"**Total Videos:** {len(videos_data)}",
        f"**With Transcripts:** {sum(1 for v in videos_data if v.get('transcript'))}",
        f"**Downloaded:** {datetime.now().strftime('%Y-%m-%d %H:%M')}",
        "", "---", "",
        "## Table of Contents", "",
    ]

    for i, v in enumerate(videos_data, 1):
        if v.get('transcript'):
            anchor = re.sub(r'[^a-z0-9\s-]', '', v['title'].lower())
            anchor = re.sub(r'\s+', '-', anchor)
            lines.append(f"{i}. [{v['title']}](#{anchor})")

    lines.extend(["", "---", ""])

    for i, v in enumerate(videos_data, 1):
        lines.append(f"## {i}. {v['title']}")
        lines.append("")
        lines.append(f"**Video ID:** {v['id']}")
        lines.append(f"**URL:** https://www.youtube.com/watch?v={v['id']}")
        if v.get('language'):
            lines.append(f"**Transcript Language:** {v['language']}")
        lines.append("")

        if v.get('transcript'):
            lines.append("### Transcript")
            lines.append("")
            lines.append(v['transcript'])
        else:
            lines.append("*No transcript available.*")

        lines.extend(["", "---", ""])

    return '\n'.join(lines)


def format_duration(seconds: float) -> str:
    if seconds < 60:
        return f"{seconds:.0f}s"
    m, s = divmod(int(seconds), 60)
    if m < 60:
        return f"{m}m {s}s"
    h, m = divmod(m, 60)
    return f"{h}h {m}m {s}s"


def print_progress_bar(done: int, total: int, success: int, no_trans: int, failed: int,
                       elapsed: float, prefix: str = ""):
    pct = (done / total * 100) if total else 0
    filled = int(pct / 2.5)
    bar = f"[{'#' * filled}{'-' * (40 - filled)}]"

    # ETA calculation
    if done > 0:
        avg_per_item = elapsed / done
        eta_sec = avg_per_item * (total - done)
        eta_str = format_duration(eta_sec)
    else:
        eta_str = "..."

    line = (
        f"\r  {bar} {pct:5.1f}%  "
        f"({done}/{total})  "
        f"OK:{success} Skip:{no_trans} Fail:{failed}  "
        f"Elapsed:{format_duration(elapsed)} ETA:{eta_str}  "
    )
    sys.stdout.write(line)
    sys.stdout.flush()


def run_download(videos: list, source_name: str, completed_data: list = None, completed_ids: set = None):
    """Download transcripts sequentially with rate-limit protection."""
    os.makedirs(OUTPUT_DIR, exist_ok=True)

    completed_data = completed_data or []
    completed_ids = completed_ids or set()

    # Retry videos that were blocked/errored in previous runs
    retry_ids = set()
    kept_data = []
    for entry in completed_data:
        if entry.get('status') in ('blocked', 'error'):
            retry_ids.add(entry['id'])
            completed_ids.discard(entry['id'])
        else:
            kept_data.append(entry)
    completed_data = kept_data

    if retry_ids:
        log.info(f"  Retrying {len(retry_ids)} previously failed/blocked videos")

    remaining = [v for v in videos if v['id'] not in completed_ids]

    total = len(videos)
    success_count = sum(1 for v in completed_data if v.get('transcript'))
    no_transcript_count = sum(1 for v in completed_data if v.get('status') == 'no_transcript')
    fail_count = 0
    consecutive_blocks = 0
    start_time = time.time()

    log.info("=" * 60)
    log.info(f"  Downloading: {source_name}")
    log.info(f"  Total: {total} | Already done: {len(completed_ids)} | Remaining: {len(remaining)}")
    log.info("=" * 60)

    print()  # blank line before progress bar
    print_progress_bar(len(completed_ids), total, success_count, no_transcript_count, fail_count, 0)

    for i, video in enumerate(remaining):
        idx = len(completed_ids) + 1
        title_short = video['title'][:50] + "..." if len(video['title']) > 50 else video['title']

        log.debug(f"[{idx}/{total}] Fetching: {video['title']} (id={video['id']})")

        fetch_start = time.time()
        result = fetch_transcript(video['id'])
        fetch_dur = time.time() - fetch_start

        if result['status'] == 'success':
            chars = len(result.get('transcript', ''))
            log.debug(f"  OK ({result['language']}, {chars} chars, {fetch_dur:.1f}s)")
            success_count += 1
            consecutive_blocks = 0

        elif result['status'] == 'no_transcript':
            log.debug(f"  No transcript ({fetch_dur:.1f}s)")
            no_transcript_count += 1
            consecutive_blocks = 0

        elif result['status'] == 'blocked':
            consecutive_blocks += 1
            fail_count += 1

            entry = {'id': video['id'], 'title': video['title'], **result}
            completed_data.append(entry)
            completed_ids.add(video['id'])
            _save_progress_snapshot(source_name, videos, completed_data, completed_ids, finished=False)

            # Auto-switch VPN if Windscribe is available
            if windscribe_available():
                old_loc = vpn_current_location() or "unknown"
                print()
                log.info(f"  Rate limited! Auto-switching VPN (was: {old_loc})...")
                new_loc = vpn_switch_location(exclude=old_loc)
                if new_loc:
                    log.info(f"  Switched VPN to: {new_loc}. Waiting 10s...")
                    time.sleep(10)
                    consecutive_blocks = 0  # reset streak after VPN switch
                else:
                    log.warning(f"  VPN switch failed. Backing off {BACKOFF_BASE}s...")
                    time.sleep(BACKOFF_BASE)
            else:
                backoff = min(BACKOFF_BASE * (2 ** (consecutive_blocks - 1)), BACKOFF_MAX)
                log.warning(f"  RATE LIMITED (streak: {consecutive_blocks}). Backing off {backoff}s...")

                if consecutive_blocks >= 5:
                    elapsed = time.time() - start_time
                    print()
                    log.warning("5 consecutive blocks. Stopping to protect your IP.")
                    log.warning("Switch VPN server, then run: python safe_download.py --resume")
                    _print_summary(total, success_count, no_transcript_count, fail_count, elapsed)
                    return completed_data, success_count, True

                print()
                log.info(f"  Rate limited - waiting {backoff}s... (switch VPN + --resume if stuck)")
                time.sleep(backoff)

            print_progress_bar(idx, total, success_count, no_transcript_count, fail_count,
                               time.time() - start_time)
            continue

        else:
            err = result.get('error', 'unknown')[:80]
            log.debug(f"  Error: {err} ({fetch_dur:.1f}s)")
            fail_count += 1
            consecutive_blocks = 0

        entry = {'id': video['id'], 'title': video['title'], **result}
        completed_data.append(entry)
        completed_ids.add(video['id'])

        elapsed = time.time() - start_time
        print_progress_bar(idx, total, success_count, no_transcript_count, fail_count, elapsed)

        if idx % 10 == 0:
            _save_progress_snapshot(source_name, videos, completed_data, completed_ids, finished=False)
            log.debug(f"  [progress saved at {idx}/{total}]")

        if i < len(remaining) - 1:
            delay = DELAY_MIN + (DELAY_MAX - DELAY_MIN) * (i % 10) / 10
            time.sleep(delay)

    _save_progress_snapshot(source_name, videos, completed_data, completed_ids, finished=True)

    elapsed = time.time() - start_time
    print()  # newline after progress bar
    _print_summary(total, success_count, no_transcript_count, fail_count, elapsed)

    return completed_data, success_count, False


def _save_progress_snapshot(source_name, videos, completed_data, completed_ids, finished):
    save_progress({
        'source_name': source_name,
        'videos': videos,
        'completed_data': completed_data,
        'completed_ids': list(completed_ids),
        'finished': finished,
    })


def _print_summary(total, success, no_trans, failed, elapsed):
    log.info("")
    log.info("=" * 60)
    log.info(f"  SUMMARY")
    log.info(f"  Total videos:      {total}")
    log.info(f"  With transcript:   {success}")
    log.info(f"  No transcript:     {no_trans}")
    log.info(f"  Failed/blocked:    {failed}")
    log.info(f"  Elapsed time:      {format_duration(elapsed)}")
    if success + no_trans + failed > 0:
        log.info(f"  Avg per video:     {elapsed / (success + no_trans + failed):.1f}s")
    log.info("=" * 60)


def finalize_output(videos_data: list, source_name: str, success_count: int):
    """Write the markdown output file."""
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    filename = sanitize_filename(f"{source_name}_{timestamp}.md")
    filepath = os.path.join(OUTPUT_DIR, filename)

    content = create_markdown(videos_data, source_name)
    with open(filepath, 'w', encoding='utf-8') as f:
        f.write(content)

    log.info(f"\n  Output: {filepath}")
    log.info(f"  Videos with transcripts: {success_count}/{len(videos_data)}")

    if os.path.exists(PROGRESS_FILE):
        os.remove(PROGRESS_FILE)


def check_ffmpeg() -> bool:
    """Check if ffmpeg is available."""
    try:
        result = subprocess.run(['ffmpeg', '-version'], capture_output=True, timeout=5)
        return result.returncode == 0
    except Exception:
        return False


def download_videos(videos: list, source_name: str, downloaded_ids: set = None):
    """Download videos sequentially with rate-limit protection."""
    video_dir = os.path.join(OUTPUT_DIR, sanitize_filename(source_name), "videos")
    os.makedirs(video_dir, exist_ok=True)

    downloaded_ids = downloaded_ids or set()
    remaining = [v for v in videos if v['id'] not in downloaded_ids]

    total = len(videos)
    downloaded_count = len(downloaded_ids)
    failed_count = 0
    consecutive_errors = 0
    start_time = time.time()

    if not check_ffmpeg():
        log.warning("ffmpeg not found. Video+audio merging may fail.")
        log.warning("Install ffmpeg: https://ffmpeg.org/download.html")
        time.sleep(3)

    log.info("=" * 60)
    log.info(f"  Downloading Videos: {source_name}")
    log.info(f"  Total: {total} | Already done: {downloaded_count} | Remaining: {len(remaining)}")
    log.info(f"  Output: {video_dir}")
    log.info("=" * 60)

    ydl_opts = {
        'format': 'bv*+ba/b',
        'outtmpl': os.path.join(video_dir, '%(title)s.%(ext)s'),
        'quiet': True,
        'no_warnings': True,
        'retries': 3,
        'fragment_retries': 3,
        'ignoreerrors': False,
    }

    print()
    print_progress_bar(downloaded_count, total, downloaded_count, 0, failed_count, 0)

    for i, video in enumerate(remaining):
        idx = downloaded_count + 1
        title_short = video['title'][:50] + "..." if len(video['title']) > 50 else video['title']

        log.debug(f"[{idx}/{total}] Downloading: {video['title']} (id={video['id']})")

        download_start = time.time()
        url = f"https://www.youtube.com/watch?v={video['id']}"

        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                ydl.download([url])

            download_dur = time.time() - download_start
            log.debug(f"  OK ({download_dur:.1f}s)")
            downloaded_ids.add(video['id'])
            downloaded_count += 1
            consecutive_errors = 0

        except Exception as e:
            error_msg = str(e)
            download_dur = time.time() - download_start
            
            # Check for rate limit / blocking
            if '429' in error_msg or 'Too Many Requests' in error_msg or 'unable to download' in error_msg.lower():
                consecutive_errors += 1
                log.warning(f"  Rate limited/blocked on {video['id']}! (streak: {consecutive_errors})")

                if windscribe_available():
                    old_loc = vpn_current_location() or "unknown"
                    print()
                    log.info(f"  Auto-switching VPN (was: {old_loc})...")
                    new_loc = vpn_switch_location(exclude=old_loc)
                    if new_loc:
                        log.info(f"  Switched VPN to: {new_loc}. Waiting 10s...")
                        time.sleep(10)
                        consecutive_errors = 0
                    else:
                        log.warning(f"  VPN switch failed. Backing off 30s...")
                        time.sleep(30)
                else:
                    backoff = min(30 * (2 ** (consecutive_errors - 1)), 180)
                    log.warning(f"  Backing off {backoff}s...")
                    time.sleep(backoff)

                if consecutive_errors >= 5:
                    print()
                    log.warning("5 consecutive errors. Stopping video download.")
                    log.info("Switch VPN server, then --resume to continue")
                    _save_video_progress(source_name, videos, downloaded_ids)
                    return downloaded_count, failed_count, True

                _save_video_progress(source_name, videos, downloaded_ids)
                print_progress_bar(downloaded_count, total, downloaded_count, 0, failed_count,
                                 time.time() - start_time)
                continue
            else:
                log.debug(f"  Error: {error_msg[:80]} ({download_dur:.1f}s)")
                failed_count += 1
                consecutive_errors = 0

        elapsed = time.time() - start_time
        print_progress_bar(downloaded_count, total, downloaded_count, 0, failed_count, elapsed)

        if (downloaded_count + failed_count) % 5 == 0:
            _save_video_progress(source_name, videos, downloaded_ids)
            log.debug(f"  [video progress saved at {downloaded_count}/{total}]")

        if i < len(remaining) - 1:
            time.sleep(5.0)

    _save_video_progress(source_name, videos, downloaded_ids)

    elapsed = time.time() - start_time
    print()
    log.info("")
    log.info("=" * 60)
    log.info(f"  VIDEO DOWNLOAD SUMMARY")
    log.info(f"  Total videos:      {total}")
    log.info(f"  Downloaded:        {downloaded_count}")
    log.info(f"  Failed:            {failed_count}")
    log.info(f"  Elapsed time:      {format_duration(elapsed)}")
    if downloaded_count > 0:
        log.info(f"  Avg per video:     {elapsed / downloaded_count:.1f}s")
    log.info("=" * 60)

    return downloaded_count, failed_count, False


def _save_video_progress(source_name, videos, downloaded_ids):
    progress = load_progress()
    if progress:
        progress['downloaded_video_ids'] = list(downloaded_ids)
        save_progress(progress)


def normalize_channel_url(url: str) -> str:
    url = url.rstrip('/')
    for suffix in ['/videos', '/shorts', '/streams', '/playlists', '/community', '/channels', '/about', '/featured']:
        if url.endswith(suffix):
            url = url[:-len(suffix)]
            break
    return url


def main():
    global log

    parser = argparse.ArgumentParser(description="Safe YouTube Transcript Downloader")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--channel', help='YouTube channel URL')
    group.add_argument('--playlist', help='YouTube playlist URL')
    group.add_argument('--video', help='YouTube video URL or ID')
    group.add_argument('--resume', action='store_true', help='Resume last interrupted download')
    parser.add_argument('--shorts', action='store_true', help='Include shorts (for channels)')
    parser.add_argument('--download-videos', action='store_true', help='Download videos (best quality)')

    args = parser.parse_args()

    if args.resume:
        progress = load_progress()
        if not progress:
            print("No saved progress found.")
            return

        source_name = progress['source_name']
        log = setup_logging(source_name)

        videos = progress['videos']
        completed_data = progress.get('completed_data', [])
        completed_ids = set(progress.get('completed_ids', []))
        downloaded_video_ids = set(progress.get('downloaded_video_ids', []))
        download_videos_requested = progress.get('download_videos_requested', False)

        log.info(f"Resuming: {source_name}")
        log.info(f"Transcript progress: {len(completed_ids)}/{len(videos)}")
        if download_videos_requested:
            log.info(f"Video progress: {len(downloaded_video_ids)}/{len(videos)}")

        # Resume transcripts if not finished
        if not progress.get('finished', False):
            videos_data, success_count, interrupted = run_download(
                videos, source_name, completed_data, completed_ids
            )
            if interrupted:
                return
            finalize_output(videos_data, source_name, success_count)

        # Resume video downloads if requested
        if download_videos_requested:
            log.info("\nResuming video downloads...")
            downloaded_count, failed_count, interrupted = download_videos(
                videos, source_name, downloaded_video_ids
            )
            if not interrupted:
                log.info(f"\nAll done! Videos saved to: {os.path.join(OUTPUT_DIR, sanitize_filename(source_name), 'videos')}")
                if os.path.exists(PROGRESS_FILE):
                    os.remove(PROGRESS_FILE)
        return

    # Fetch video list
    videos = []
    source_name = ""

    if args.channel:
        url = normalize_channel_url(args.channel)
        print(f"Fetching videos from channel...")
        videos, source_name = get_videos_from_url(url + "/videos")
        print(f"Found {len(videos)} videos")

        if args.shorts:
            print(f"Fetching shorts...")
            try:
                shorts, _ = get_videos_from_url(url + "/shorts")
                print(f"Found {len(shorts)} shorts")
                videos.extend(shorts)
            except Exception as e:
                print(f"Could not fetch shorts: {e}")

    elif args.playlist:
        print(f"Fetching playlist...")
        videos, source_name = get_videos_from_url(args.playlist)
        print(f"Found {len(videos)} videos")

    elif args.video:
        vid = args.video
        if 'youtube.com' not in vid and 'youtu.be' not in vid:
            vid = f"https://www.youtube.com/watch?v={vid}"
        print(f"Fetching video info...")
        videos, source_name = get_videos_from_url(vid)
        print(f"Video: {source_name}")

    if not videos:
        print("No videos found.")
        return

    log = setup_logging(source_name)

    log.info(f"Source: {source_name}")
    log.info(f"Total videos: {len(videos)}")
    
    if args.download_videos:
        est_video_time = len(videos) * 15
        log.info(f"Estimated video download time: ~{format_duration(est_video_time)} (at ~15s per video)")

    try:
        # Phase 1: Download transcripts
        est_time = len(videos) * 5
        log.info(f"Estimated transcript time: ~{format_duration(est_time)} (at ~5s per video)")
        
        videos_data, success_count, interrupted = run_download(videos, source_name)
        
        if interrupted:
            # Save that video download was requested so resume knows to continue
            if args.download_videos:
                progress = load_progress()
                if progress:
                    progress['download_videos_requested'] = True
                    save_progress(progress)
            return
        
        finalize_output(videos_data, source_name, success_count)

        # Phase 2: Download videos (if requested)
        if args.download_videos:
            log.info("\nStarting video download phase...")
            
            # Save flag to progress in case this phase gets interrupted
            save_progress({
                'source_name': source_name,
                'videos': videos,
                'completed_data': videos_data,
                'completed_ids': [v['id'] for v in videos_data],
                'downloaded_video_ids': [],
                'finished': True,
                'download_videos_requested': True,
            })
            
            downloaded_count, failed_count, video_interrupted = download_videos(videos, source_name)
            
            if not video_interrupted:
                log.info(f"\nAll done! Videos saved to: {os.path.join(OUTPUT_DIR, sanitize_filename(source_name), 'videos')}")
                if os.path.exists(PROGRESS_FILE):
                    os.remove(PROGRESS_FILE)

    except KeyboardInterrupt:
        print("\n")
        log.warning("Interrupted by user. Progress saved.")
        log.info("Resume with: python safe_download.py --resume")


if __name__ == "__main__":
    main()
