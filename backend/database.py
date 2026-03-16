import sqlite3
import os
import json
from datetime import datetime

DB_PATH = os.path.join(os.path.dirname(__file__), "data", "curator.db")


def get_connection():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = get_connection()
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS channels (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            url TEXT NOT NULL,
            description TEXT,
            subscriber_count INTEGER,
            video_count INTEGER,
            avg_view_count INTEGER DEFAULT 0,
            category TEXT,
            thumbnail_url TEXT,
            has_quality_transcripts INTEGER DEFAULT 0,
            transcript_quality_score REAL DEFAULT 0.0,
            jlpt_level TEXT,
            jlpt_details TEXT,
            discovered_at TEXT,
            last_analyzed_at TEXT
        );

        CREATE TABLE IF NOT EXISTS videos (
            id TEXT PRIMARY KEY,
            channel_id TEXT NOT NULL,
            title TEXT NOT NULL,
            url TEXT NOT NULL,
            view_count INTEGER,
            duration_seconds INTEGER,
            published_at TEXT,
            has_manual_transcript INTEGER DEFAULT 0,
            has_auto_transcript INTEGER DEFAULT 0,
            transcript_language TEXT,
            transcript_text TEXT,
            jlpt_level TEXT,
            analyzed_at TEXT,
            FOREIGN KEY (channel_id) REFERENCES channels(id)
        );

        CREATE INDEX IF NOT EXISTS idx_videos_channel ON videos(channel_id);
        CREATE INDEX IF NOT EXISTS idx_channels_category ON channels(category);
        CREATE INDEX IF NOT EXISTS idx_channels_jlpt ON channels(jlpt_level);
    """)
    # Migration: add avg_view_count if missing (for existing DBs)
    try:
        conn.execute("SELECT avg_view_count FROM channels LIMIT 1")
    except sqlite3.OperationalError:
        conn.execute("ALTER TABLE channels ADD COLUMN avg_view_count INTEGER DEFAULT 0")
    conn.commit()
    conn.close()


def upsert_channel(channel_data: dict):
    conn = get_connection()
    conn.execute("""
        INSERT INTO channels (id, name, url, description, subscriber_count, video_count,
                              category, thumbnail_url, discovered_at)
        VALUES (:id, :name, :url, :description, :subscriber_count, :video_count,
                :category, :thumbnail_url, :discovered_at)
        ON CONFLICT(id) DO UPDATE SET
            name=excluded.name,
            description=excluded.description,
            subscriber_count=excluded.subscriber_count,
            video_count=excluded.video_count,
            category=COALESCE(excluded.category, channels.category),
            thumbnail_url=excluded.thumbnail_url
    """, {
        "id": channel_data["id"],
        "name": channel_data["name"],
        "url": channel_data["url"],
        "description": channel_data.get("description", ""),
        "subscriber_count": channel_data.get("subscriber_count", 0),
        "video_count": channel_data.get("video_count", 0),
        "category": channel_data.get("category"),
        "thumbnail_url": channel_data.get("thumbnail_url", ""),
        "discovered_at": datetime.utcnow().isoformat(),
    })
    conn.commit()
    conn.close()


def upsert_video(video_data: dict):
    conn = get_connection()
    conn.execute("""
        INSERT INTO videos (id, channel_id, title, url, view_count, duration_seconds,
                            published_at, has_manual_transcript, has_auto_transcript,
                            transcript_language, transcript_text)
        VALUES (:id, :channel_id, :title, :url, :view_count, :duration_seconds,
                :published_at, :has_manual_transcript, :has_auto_transcript,
                :transcript_language, :transcript_text)
        ON CONFLICT(id) DO UPDATE SET
            title=excluded.title,
            view_count=excluded.view_count,
            has_manual_transcript=excluded.has_manual_transcript,
            has_auto_transcript=excluded.has_auto_transcript,
            transcript_language=excluded.transcript_language,
            transcript_text=COALESCE(excluded.transcript_text, videos.transcript_text)
    """, {
        "id": video_data["id"],
        "channel_id": video_data["channel_id"],
        "title": video_data["title"],
        "url": video_data["url"],
        "view_count": video_data.get("view_count", 0),
        "duration_seconds": video_data.get("duration_seconds", 0),
        "published_at": video_data.get("published_at", ""),
        "has_manual_transcript": video_data.get("has_manual_transcript", 0),
        "has_auto_transcript": video_data.get("has_auto_transcript", 0),
        "transcript_language": video_data.get("transcript_language", ""),
        "transcript_text": video_data.get("transcript_text", ""),
    })
    conn.commit()
    conn.close()


def update_channel_analysis(channel_id: str, jlpt_level: str, jlpt_details: dict,
                            transcript_quality_score: float, has_quality_transcripts: bool):
    conn = get_connection()
    conn.execute("""
        UPDATE channels SET
            jlpt_level = ?,
            jlpt_details = ?,
            transcript_quality_score = ?,
            has_quality_transcripts = ?,
            last_analyzed_at = ?
        WHERE id = ?
    """, (jlpt_level, json.dumps(jlpt_details), transcript_quality_score,
          int(has_quality_transcripts), datetime.utcnow().isoformat(), channel_id))
    conn.commit()
    conn.close()


def update_channel_transcript_quality(channel_id: str, quality_score: float, has_quality: bool):
    conn = get_connection()
    conn.execute(
        "UPDATE channels SET transcript_quality_score = ?, has_quality_transcripts = ? WHERE id = ?",
        (quality_score, int(has_quality), channel_id)
    )
    conn.commit()
    conn.close()


def update_channel_avg_views(channel_id: str):
    conn = get_connection()
    row = conn.execute(
        "SELECT AVG(view_count) as avg_views FROM videos WHERE channel_id = ? AND view_count > 0",
        (channel_id,)
    ).fetchone()
    avg = int(row["avg_views"]) if row["avg_views"] else 0
    conn.execute("UPDATE channels SET avg_view_count = ? WHERE id = ?", (avg, channel_id))
    conn.commit()
    conn.close()


def get_channels(category: str = None, jlpt_level: str = None, sort_by: str = "subscriber_count"):
    conn = get_connection()
    query = "SELECT * FROM channels WHERE has_quality_transcripts = 1"
    params = []
    if category:
        query += " AND category = ?"
        params.append(category)
    if jlpt_level:
        query += " AND jlpt_level = ?"
        params.append(jlpt_level)

    valid_sorts = {"subscriber_count", "transcript_quality_score", "name", "video_count", "avg_view_count"}
    if sort_by not in valid_sorts:
        sort_by = "subscriber_count"
    order_dir = "ASC" if sort_by == "name" else "DESC"
    query += f" ORDER BY {sort_by} {order_dir}"

    rows = conn.execute(query, params).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_all_channels():
    conn = get_connection()
    rows = conn.execute("SELECT * FROM channels ORDER BY subscriber_count DESC").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_channel_videos(channel_id: str):
    conn = get_connection()
    rows = conn.execute(
        "SELECT * FROM videos WHERE channel_id = ? ORDER BY view_count DESC",
        (channel_id,)
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_categories():
    conn = get_connection()
    rows = conn.execute(
        "SELECT DISTINCT category FROM channels WHERE category IS NOT NULL ORDER BY category"
    ).fetchall()
    conn.close()
    return [r["category"] for r in rows]
