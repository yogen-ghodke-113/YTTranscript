# Safe YouTube Downloader - Usage Guide

Safe sequential downloader with VPN auto-switching for transcripts and videos.

## Prerequisites

1. **Windscribe VPN** installed with CLI enabled
2. **Python 3.10+** with venv created (`setup.bat` already ran)
3. **ffmpeg** installed for video downloading (optional, will warn if missing)

## Commands

### Download Transcripts Only (Current Channels)

```powershell
# Owen Cook Free Tour (227 videos) - DONE
# Output: subtitles/Owen Cook - Videos_<timestamp>.md

# Owen Cook Self Help
venv\Scripts\python safe_download.py --channel https://www.youtube.com/@OwenCookSelfHelp --shorts

# Xlabelz
venv\Scripts\python safe_download.py --channel https://www.youtube.com/@Xlabelz --shorts
```

### Download Videos + Transcripts

```powershell
# Download everything: transcripts first, then videos
venv\Scripts\python safe_download.py --channel https://www.youtube.com/@OwenCookFreeTour --shorts --download-videos
```

### Download Videos Only (Skip Transcripts)

```powershell
# Just the videos, no transcripts
venv\Scripts\python safe_download.py --channel https://www.youtube.com/@Xlabelz --download-videos
```

### Resume Interrupted Download

```powershell
# Picks up where it left off (transcripts and/or videos)
venv\Scripts\python safe_download.py --resume
```

## Output Structure

```
subtitles/
  Owen Cook - Videos_20260330_222441.md         (transcript markdown)
  Owen Cook - Videos/
    videos/
      How To Be More Confident.mp4
      The Secret To Social Skills.mp4
      ...
  
logs/
  Owen_Cook_-_Videos_20260330_222548.log        (detailed log with timing)
```

## Safety Features

- Sequential downloads (no parallel hammering)
- 3-5s delays between transcript requests
- 5s delays between video downloads
- Auto VPN switching on rate limits (cycles through 14 locations)
- Auto-stops after 5 consecutive blocks
- Progress saved every 5 items + on interruption
- Failed/blocked items retried on --resume

## Rate Limit Handling

If you see rate limits:
1. Script auto-switches VPN location
2. If 5 consecutive blocks, it stops
3. Manually switch Windscribe location
4. Run `--resume` to continue

## Logs

Check `logs/` folder for detailed debug info:
- Every video attempt with timing
- VPN switches
- Errors and rate limit events
- Full summary stats
