"""
YouTube channel discovery and transcript scraping module.
Uses yt-dlp for metadata and youtube-transcript-api for transcripts.
No official YouTube API key required.
"""

import re
import json
import subprocess
import httpx
from bs4 import BeautifulSoup
from youtube_transcript_api import YouTubeTranscriptApi

from database import upsert_channel, upsert_video

ytt_api = YouTubeTranscriptApi()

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
}


def search_youtube_channels(query: str, max_results: int = 10) -> list[dict]:
    """Search YouTube for channels using yt-dlp search."""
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


def get_channel_info(channel_url: str) -> dict | None:
    """Get channel metadata using yt-dlp."""
    try:
        result = subprocess.run(
            [
                "yt-dlp",
                channel_url,
                "--dump-json",
                "--playlist-items", "1:5",
                "--no-download",
            ],
            capture_output=True,
            text=True,
            timeout=120,
        )
        entries = []
        channel_info = None
        for line in result.stdout.strip().split("\n"):
            if line.strip():
                try:
                    data = json.loads(line)
                    entries.append(data)
                    if not channel_info and data.get("channel_id"):
                        channel_info = {
                            "id": data["channel_id"],
                            "name": data.get("channel", data.get("uploader", "Unknown")),
                            "url": data.get("channel_url", channel_url),
                            "description": data.get("description", ""),
                            "subscriber_count": data.get("channel_follower_count", 0),
                            "video_count": 0,
                            "thumbnail_url": data.get("channel_url", ""),
                        }
                except json.JSONDecodeError:
                    continue
        if channel_info:
            channel_info["recent_videos"] = entries
        return channel_info
    except (subprocess.TimeoutExpired, FileNotFoundError) as e:
        print(f"Error getting channel info: {e}")
        return None


def get_video_metadata(video_url: str) -> dict | None:
    """Get video metadata using yt-dlp."""
    try:
        result = subprocess.run(
            [
                "yt-dlp",
                video_url,
                "--dump-json",
                "--no-download",
            ],
            capture_output=True,
            text=True,
            timeout=60,
        )
        if result.stdout.strip():
            return json.loads(result.stdout.strip().split("\n")[0])
        return None
    except (subprocess.TimeoutExpired, FileNotFoundError, json.JSONDecodeError) as e:
        print(f"Error getting video metadata: {e}")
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


def check_channel_transcripts(channel_url: str, sample_size: int = 5) -> dict:
    """
    Check a channel's videos for Japanese transcript availability and quality.
    Returns summary of transcript quality across sampled videos.
    """
    channel_info = get_channel_info(channel_url)
    if not channel_info:
        return {"error": "Could not fetch channel info"}

    results = {
        "channel": channel_info,
        "videos_checked": 0,
        "manual_transcripts": 0,
        "auto_transcripts": 0,
        "no_transcripts": 0,
        "transcripts": [],
    }

    recent_videos = channel_info.get("recent_videos", [])[:sample_size]
    for video in recent_videos:
        video_id = video.get("id")
        if not video_id:
            continue

        results["videos_checked"] += 1
        transcript = fetch_transcript(video_id)

        if transcript:
            if transcript["type"] == "manual":
                results["manual_transcripts"] += 1
            else:
                results["auto_transcripts"] += 1
            results["transcripts"].append({
                "video_id": video_id,
                "video_title": video.get("title", ""),
                "transcript_type": transcript["type"],
                "transcript_preview": transcript["text"][:500],
                "full_text": transcript["text"],
            })
        else:
            results["no_transcripts"] += 1

    # Calculate quality score (manual=1.0, auto=0.6, none=0.0)
    if results["videos_checked"] > 0:
        score = (results["manual_transcripts"] * 1.0 + results["auto_transcripts"] * 0.6) / results["videos_checked"]
        results["quality_score"] = round(score, 2)
    else:
        results["quality_score"] = 0.0

    return results


def discover_channels_for_category(category: str, max_channels: int = 10) -> list[dict]:
    """
    Discover Japanese YouTube channels for a given category.
    Searches using category-specific Japanese queries.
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
                "video_id_sample": entry.get("id"),
            })

            if len(discovered) >= max_channels:
                break

    return discovered


def process_channel(channel_data: dict) -> dict:
    """
    Full pipeline for a single channel: save to DB, check transcripts, save videos.
    Returns the transcript check results.
    """
    upsert_channel(channel_data)

    channel_url = channel_data["url"]
    transcript_results = check_channel_transcripts(channel_url)

    # Save video data
    for t in transcript_results.get("transcripts", []):
        video_data = {
            "id": t["video_id"],
            "channel_id": channel_data["id"],
            "title": t.get("video_title", ""),
            "url": f"https://www.youtube.com/watch?v={t['video_id']}",
            "view_count": 0,
            "duration_seconds": 0,
            "has_manual_transcript": 1 if t["transcript_type"] == "manual" else 0,
            "has_auto_transcript": 1 if t["transcript_type"] == "auto" else 0,
            "transcript_language": "ja",
            "transcript_text": t.get("full_text", ""),
        }
        upsert_video(video_data)

    return transcript_results
