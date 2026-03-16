"""
YouTube channel discovery and transcript scraping module.
Uses yt-dlp for everything — metadata, subtitle checking, and transcript fetching.
No official YouTube API key required.
"""

import json
import os
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed

from database import upsert_channel, upsert_video, update_channel_avg_views, update_channel_transcript_quality


def is_japanese_text(text: str, threshold: float = 0.15) -> bool:
    """
    Check if text contains enough hiragana/katakana to be considered Japanese.
    Chinese text uses kanji but has no hiragana/katakana, so this distinguishes them.
    """
    if not text:
        return False
    jp_chars = 0
    total_chars = 0
    for ch in text:
        if ch.isspace():
            continue
        total_chars += 1
        cp = ord(ch)
        if 0x3040 <= cp <= 0x309F or 0x30A0 <= cp <= 0x30FF:
            jp_chars += 1
    if total_chars == 0:
        return False
    return (jp_chars / total_chars) >= threshold


CATEGORIES = [
    "Travel",
    "Cooking & Food",
    "Variety & Entertainment",
    "News & Current Events",
    "Education & How-to",
    "Gaming",
    "Technology & Reviews",
    "Beauty & Fashion",
    "Sports & Fitness",
    "Music",
    "Comedy & Skit",
    "Daily Life & Vlog",
    "Business & Finance",
    "Anime & Manga",
    "Wristwatch",
    "Cars & Bikes",
]

# Seed search queries per category — focused on Japanese-speaking content
CATEGORY_SEARCH_QUERIES = {
    "Travel": ["旅行vlog 日本人", "一人旅 日本", "観光 おすすめ 紹介してみた"],
    "Cooking & Food": ["料理 作ってみた", "レシピ 簡単 おすすめ", "料理vlog 日本"],
    "Variety & Entertainment": ["バラエティ やってみた", "おもしろ 企画 チャンネル", "エンタメ 日本"],
    "News & Current Events": ["ニュース 解説 日本語", "時事ネタ 解説", "最新ニュース まとめ"],
    "Education & How-to": ["勉強法 おすすめ", "解説 わかりやすい", "教育 チャンネル 日本語"],
    "Gaming": ["ゲーム実況 日本語", "実況プレイ おすすめ", "ゲーム やってみた"],
    "Technology & Reviews": ["ガジェット レビュー おすすめ", "テック 紹介 日本語", "開封 レビュー"],
    "Beauty & Fashion": ["メイク やり方 日本", "コスメ レビュー おすすめ", "ファッション コーデ 紹介"],
    "Sports & Fitness": ["筋トレ やり方", "トレーニング ルーティン", "スポーツ 日本語 解説"],
    "Music": ["歌ってみた", "弾いてみた ギター ピアノ", "音楽 チャンネル 日本"],
    "Comedy & Skit": ["コント おもしろ", "お笑い ネタ", "面白い やってみた"],
    "Daily Life & Vlog": ["日常vlog 日本人", "暮らし ルーティン 日本", "一日密着 vlog"],
    "Business & Finance": ["ビジネス 解説 日本語", "投資 初心者 おすすめ", "お金 勉強 日本語"],
    "Anime & Manga": ["アニメ 考察 日本語", "漫画 レビュー おすすめ", "アニメ 感想 まとめ"],
    "Wristwatch": ["腕時計 レビュー おすすめ", "時計 コレクション 紹介", "高級時計 開封"],
    "Cars & Bikes": ["車 レビュー 日本語", "バイク ツーリング vlog", "納車 レビュー"],
}


def search_youtube_channels(query: str, max_results: int = 10) -> list[dict]:
    """Search YouTube for channels using yt-dlp search. Metadata only, no downloads."""
    try:
        result = subprocess.run(
            [
                "yt-dlp",
                f"ytsearch{max_results}:{query}",
                "--dump-json",
                "--flat-playlist",
                "--no-download",
            ],
            capture_output=True,
            text=True,
            timeout=60,
        )
        entries = []
        for line in result.stdout.strip().split("\n"):
            if line.strip():
                try:
                    entries.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        return entries
    except (subprocess.TimeoutExpired, FileNotFoundError) as e:
        print(f"Error searching YouTube: {e}")
        return []


def _fetch_subs_with_ytdlp(video_id: str, auto: bool = True) -> str | None:
    """
    Fetch Japanese subtitles using yt-dlp (same approach as tsudoku-jp).
    Tries manual subs first, falls back to auto-generated.
    Returns the subtitle text or None.
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        output_path = os.path.join(tmpdir, "subs")
        subs_flag = "--write-auto-subs" if auto else "--write-subs"

        try:
            result = subprocess.run(
                [
                    "yt-dlp",
                    "--skip-download",
                    subs_flag,
                    "--sub-format", "json3",
                    "--sub-langs", "ja",
                    "--remote-components", "ejs:github",
                    "--impersonate", "chrome",
                    "-o", output_path,
                    f"https://www.youtube.com/watch?v={video_id}",
                ],
                capture_output=True,
                text=True,
                timeout=30,
            )
        except subprocess.TimeoutExpired:
            return None

        # Look for the subtitle file
        sub_file = os.path.join(tmpdir, "subs.ja.json3")
        if not os.path.exists(sub_file):
            return None

        try:
            with open(sub_file, "r", encoding="utf-8") as f:
                data = json.load(f)

            # Parse json3 format — extract text from events
            texts = []
            for event in data.get("events", []):
                segs = event.get("segs", [])
                for seg in segs:
                    text = seg.get("utf8", "").strip()
                    if text and text != "\n":
                        texts.append(text)

            return " ".join(texts) if texts else None
        except (json.JSONDecodeError, KeyError):
            return None


def fetch_transcript(video_id: str) -> dict | None:
    """
    Fetch Japanese transcript for a video using yt-dlp.
    Tries manual subs first, falls back to auto-generated.
    """
    # Try manual subtitles first
    text = _fetch_subs_with_ytdlp(video_id, auto=False)
    if text:
        return {"text": text, "type": "manual", "language": "ja"}

    # Fall back to auto-generated
    text = _fetch_subs_with_ytdlp(video_id, auto=True)
    if text:
        return {"text": text, "type": "auto", "language": "ja"}

    return None


def _check_single_video(video_id: str, video_title: str) -> dict | None:
    """Check one video for Japanese transcript and fetch text."""
    transcript = fetch_transcript(video_id)
    if not transcript:
        return None

    # Verify transcript is actually Japanese (not Chinese with kanji only)
    if not is_japanese_text(transcript["text"]):
        return None

    return {
        "video_id": video_id,
        "video_title": video_title,
        "transcript_type": transcript["type"],
        "transcript_preview": transcript["text"][:500],
        "full_text": transcript["text"],
    }


def check_channel_transcripts(video_ids: list[dict], sample_size: int = 3) -> dict:
    """
    Check videos for Japanese transcript availability and quality.
    Uses parallel checks for speed.
    """
    results = {
        "videos_checked": 0,
        "manual_transcripts": 0,
        "auto_transcripts": 0,
        "no_transcripts": 0,
        "transcripts": [],
    }

    samples = video_ids[:sample_size]
    if not samples:
        results["quality_score"] = 0.0
        return results

    # Check transcripts in parallel
    with ThreadPoolExecutor(max_workers=3) as executor:
        futures = {
            executor.submit(_check_single_video, v["id"], v.get("title", "")): v
            for v in samples
        }
        for future in as_completed(futures):
            results["videos_checked"] += 1
            result = future.result()
            if result:
                if result["transcript_type"] == "manual":
                    results["manual_transcripts"] += 1
                else:
                    results["auto_transcripts"] += 1
                results["transcripts"].append(result)
            else:
                results["no_transcripts"] += 1

    # Quality score: manual=1.0, auto=0.6, none=0.0
    if results["videos_checked"] > 0:
        score = (results["manual_transcripts"] * 1.0 + results["auto_transcripts"] * 0.6) / results["videos_checked"]
        results["quality_score"] = round(score, 2)
    else:
        results["quality_score"] = 0.0

    return results


def _quick_has_ja_subs(video_id: str) -> bool:
    """Quick check if a video has Japanese subtitles using yt-dlp --list-subs."""
    try:
        result = subprocess.run(
            [
                "yt-dlp",
                "--list-subs",
                "--no-download",
                "--remote-components", "ejs:github",
                f"https://www.youtube.com/watch?v={video_id}",
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
        output = result.stdout + result.stderr
        # Look for "ja" in the subtitle listing
        for line in output.split("\n"):
            stripped = line.strip()
            if stripped.startswith("ja ") or stripped.startswith("ja\t"):
                return True
        return False
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return False


def discover_channels_for_category(category: str, max_channels: int = 10) -> list[dict]:
    """
    Discover Japanese YouTube channels for a given category.
    Pre-checks each channel's video for Japanese subtitles before including it.
    """
    queries = CATEGORY_SEARCH_QUERIES.get(category, [])
    if not queries:
        return []

    seen_channels = set()
    discovered = []

    for query in queries:
        if len(discovered) >= max_channels:
            break

        search_results = search_youtube_channels(query, max_results=20)
        for entry in search_results:
            if len(discovered) >= max_channels:
                break

            channel_id = entry.get("channel_id")
            if not channel_id or channel_id in seen_channels:
                continue

            seen_channels.add(channel_id)

            # Quick pre-check: does this video have Japanese subtitles?
            video_id = entry.get("id")
            if video_id:
                if not _quick_has_ja_subs(video_id):
                    print(f"  Skipping {entry.get('channel', '?')} — no Japanese subtitles")
                    continue

            channel_url = entry.get("channel_url", f"https://www.youtube.com/channel/{channel_id}")

            discovered.append({
                "id": channel_id,
                "name": entry.get("channel", entry.get("uploader", "Unknown")),
                "url": channel_url,
                "description": entry.get("description", ""),
                "subscriber_count": entry.get("channel_follower_count", 0),
                "video_count": 0,
                "category": category,
                "thumbnail_url": "",
                "sample_videos": [{
                    "id": video_id,
                    "title": entry.get("title", ""),
                    "view_count": entry.get("view_count", 0),
                    "duration_seconds": entry.get("duration", 0),
                }],
            })
            print(f"  Found: {entry.get('channel', '?')} ({channel_id})")

    return discovered


def _get_more_videos(channel_url: str, count: int = 3) -> list[dict]:
    """Fetch a few recent video IDs from a channel using yt-dlp."""
    try:
        result = subprocess.run(
            [
                "yt-dlp",
                channel_url,
                "--flat-playlist",
                "--dump-json",
                "--playlist-items", f"1:{count}",
                "--no-download",
            ],
            capture_output=True,
            text=True,
            timeout=60,
        )
        videos = []
        for line in result.stdout.strip().split("\n"):
            if line.strip():
                try:
                    data = json.loads(line)
                    videos.append({
                        "id": data.get("id"),
                        "title": data.get("title", ""),
                        "view_count": data.get("view_count", 0),
                        "duration_seconds": data.get("duration", 0),
                    })
                except json.JSONDecodeError:
                    continue
        return videos
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return []


def process_channel(channel_data: dict) -> dict:
    """
    Full pipeline for a single channel: save to DB, check transcripts, save videos.
    """
    upsert_channel(channel_data)

    # Get video samples — use what we have from search, fetch more if needed
    sample_videos = channel_data.get("sample_videos", [])
    if len(sample_videos) < 3:
        more = _get_more_videos(channel_data["url"], count=6)
        existing_ids = {v["id"] for v in sample_videos}
        for v in more:
            if v["id"] not in existing_ids:
                sample_videos.append(v)

    # Filter to videos <= 30 minutes (keep videos with unknown duration=0)
    MAX_DURATION = 30 * 60
    sample_videos = [v for v in sample_videos if v.get("duration_seconds", 0) == 0 or v["duration_seconds"] <= MAX_DURATION]

    transcript_results = check_channel_transcripts(sample_videos, sample_size=3)

    # Save video data
    for t in transcript_results.get("transcripts", []):
        video_meta = next((v for v in sample_videos if v["id"] == t["video_id"]), {})
        video_data = {
            "id": t["video_id"],
            "channel_id": channel_data["id"],
            "title": t.get("video_title", ""),
            "url": f"https://www.youtube.com/watch?v={t['video_id']}",
            "view_count": video_meta.get("view_count", 0),
            "duration_seconds": video_meta.get("duration_seconds", 0),
            "has_manual_transcript": 1 if t["transcript_type"] == "manual" else 0,
            "has_auto_transcript": 1 if t["transcript_type"] == "auto" else 0,
            "transcript_language": "ja",
            "transcript_text": t.get("full_text", ""),
        }
        upsert_video(video_data)

    # Update channel stats
    quality_score = transcript_results.get("quality_score", 0.0)
    update_channel_transcript_quality(
        channel_data["id"],
        quality_score=quality_score,
        has_quality=quality_score >= 0.4,
    )
    update_channel_avg_views(channel_data["id"])

    return transcript_results
