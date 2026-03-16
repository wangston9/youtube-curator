"""
YouTube channel discovery and transcript scraping module.
Uses yt-dlp for metadata and youtube-transcript-api for transcripts.
No official YouTube API key required.
"""

import json
import re
import subprocess
import unicodedata
from concurrent.futures import ThreadPoolExecutor, as_completed
from youtube_transcript_api import YouTubeTranscriptApi

from database import upsert_channel, upsert_video, update_channel_avg_views, update_channel_transcript_quality

ytt_api = YouTubeTranscriptApi()


def is_japanese_text(text: str, threshold: float = 0.15) -> bool:
    """
    Check if text contains enough hiragana/katakana to be considered Japanese.
    Chinese text uses kanji but has no hiragana/katakana, so this distinguishes them.
    threshold: minimum ratio of hiragana+katakana characters (0.15 = 15%)
    """
    if not text:
        return False
    jp_chars = 0
    total_chars = 0
    for ch in text:
        if ch.isspace():
            continue
        total_chars += 1
        # Hiragana: U+3040-U+309F, Katakana: U+30A0-U+30FF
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

# Seed search queries per category to discover Japanese channels
CATEGORY_SEARCH_QUERIES = {
    "Travel": ["日本旅行 vlog", "旅行チャンネル", "観光地 紹介"],
    "Cooking & Food": ["料理 レシピ", "日本料理 作り方", "クッキング チャンネル"],
    "Variety & Entertainment": ["バラエティ", "おもしろ動画", "エンタメ チャンネル"],
    "News & Current Events": ["ニュース 解説", "時事問題", "日本ニュース"],
    "Education & How-to": ["勉強法", "解説チャンネル", "知識 教育"],
    "Gaming": ["ゲーム実況", "ゲームチャンネル", "プレイ動画"],
    "Technology & Reviews": ["テクノロジー レビュー", "ガジェット 紹介", "テック チャンネル"],
    "Beauty & Fashion": ["メイク チュートリアル", "ファッション コーデ", "美容 チャンネル"],
    "Sports & Fitness": ["筋トレ", "スポーツ チャンネル", "フィットネス"],
    "Music": ["音楽チャンネル", "歌ってみた", "弾いてみた"],
    "Comedy & Skit": ["コント", "お笑い チャンネル", "面白い動画"],
    "Daily Life & Vlog": ["日常vlog", "暮らし チャンネル", "ルーティン"],
    "Business & Finance": ["ビジネス 解説", "投資 チャンネル", "お金 勉強"],
    "Anime & Manga": ["アニメ 考察", "漫画 レビュー", "アニメチャンネル"],
    "Wristwatch": ["腕時計 レビュー", "時計 コレクション", "高級時計 紹介"],
    "Cars & Bikes": ["車 レビュー", "バイク チャンネル", "カーライフ ドライブ"],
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


def has_japanese_transcript(video_id: str) -> dict | None:
    """
    Quick check: does this video have Japanese transcripts?
    Returns metadata (type: manual/auto) without fetching full text.
    """
    try:
        transcript_list = ytt_api.list(video_id)
        for t in transcript_list:
            if t.language_code == "ja" or t.language_code.startswith("ja"):
                return {
                    "type": "manual" if not t.is_generated else "auto",
                    "language": t.language_code,
                }
        return None
    except Exception:
        return None


def fetch_transcript(video_id: str) -> dict | None:
    """
    Fetch Japanese transcript for a video.
    Returns dict with transcript text, type (manual/auto), and language.
    """
    try:
        transcript_list = ytt_api.list(video_id)

        # Try manual Japanese transcript first
        try:
            transcript = transcript_list.find_manually_created_transcript(["ja"])
            snippets = transcript.fetch()
            text = "\n".join(s.text for s in snippets)
            return {
                "text": text,
                "type": "manual",
                "language": "ja",
            }
        except Exception:
            pass

        # Fall back to auto-generated Japanese
        try:
            transcript = transcript_list.find_generated_transcript(["ja"])
            snippets = transcript.fetch()
            text = "\n".join(s.text for s in snippets)
            return {
                "text": text,
                "type": "auto",
                "language": "ja",
            }
        except Exception:
            pass

        return None
    except Exception as e:
        print(f"Error fetching transcript for {video_id}: {e}")
        return None


def _check_single_video(video_id: str, video_title: str) -> dict | None:
    """Check one video for transcript availability and fetch text if available."""
    availability = has_japanese_transcript(video_id)
    if not availability:
        return None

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
    Uses parallel checks for speed. Only fetches full text for videos that have transcripts.

    video_ids: list of {"id": ..., "title": ..., "view_count": ...}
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


def discover_channels_for_category(category: str, max_channels: int = 10) -> list[dict]:
    """
    Discover Japanese YouTube channels for a given category.
    Uses search results directly — no extra yt-dlp call per channel.
    """
    queries = CATEGORY_SEARCH_QUERIES.get(category, [])
    if not queries:
        return []

    seen_channels = set()
    discovered = []

    for query in queries:
        if len(discovered) >= max_channels:
            break

        search_results = search_youtube_channels(query, max_results=15)
        for entry in search_results:
            channel_id = entry.get("channel_id")
            if not channel_id or channel_id in seen_channels:
                continue

            seen_channels.add(channel_id)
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
                # Keep video info from search for transcript checking
                "sample_videos": [{
                    "id": entry.get("id"),
                    "title": entry.get("title", ""),
                    "view_count": entry.get("view_count", 0),
                    "duration_seconds": entry.get("duration", 0),
                }],
            })

            if len(discovered) >= max_channels:
                break

    # Merge sample videos for channels that appeared multiple times in search
    # (different queries may find different videos from same channel)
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
    Optimized: uses search metadata directly, only fetches more videos if needed.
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
        # Find matching video metadata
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
