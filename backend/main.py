"""
FastAPI backend for YouTube Curator.
Provides endpoints for channel discovery, transcript analysis, and JLPT classification.
"""

import os
import logging
from contextlib import asynccontextmanager
from dotenv import load_dotenv

from fastapi import FastAPI, HTTPException, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel


class _HealthFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        return "/api/health" not in record.getMessage()


logging.getLogger("uvicorn.access").addFilter(_HealthFilter())

from database import (
    init_db, get_channels, get_all_channels, get_channel_videos,
    get_categories, upsert_channel, get_connection,
)
from scraper import (
    CATEGORIES, discover_channels_for_category, process_channel,
    check_channel_transcripts, fetch_transcript,
)
from classifier import classify_channel, classify_transcript

load_dotenv()


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield

app = FastAPI(title="YouTube Curator API", version="0.1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# --- Status tracking for background tasks ---

_task_status: dict[str, dict] = {}


class DiscoverRequest(BaseModel):
    category: str
    max_channels: int = 10


class AnalyzeChannelRequest(BaseModel):
    channel_url: str
    category: str | None = None


class ClassifyRequest(BaseModel):
    channel_id: str


# --- Endpoints ---

@app.get("/api/health")
def health():
    return {"status": "ok"}


@app.get("/api/categories")
def list_categories():
    """List all available categories."""
    return {"categories": CATEGORIES}


@app.post("/api/reset")
def reset_data():
    """Clear all channels, videos, and task status."""
    conn = get_connection()
    conn.execute("DELETE FROM videos")
    conn.execute("DELETE FROM channels")
    conn.commit()
    conn.close()
    _task_status.clear()
    return {"status": "ok", "message": "All data cleared"}


@app.get("/api/channels")
def list_channels(category: str = None, jlpt_level: str = None, sort_by: str = "subscriber_count"):
    """Get channels filtered by category and/or JLPT level."""
    channels = get_channels(category=category, jlpt_level=jlpt_level, sort_by=sort_by)
    return {"channels": channels, "count": len(channels)}


@app.get("/api/channels/all")
def list_all_channels():
    """Get all channels including those not yet analyzed."""
    channels = get_all_channels()
    return {"channels": channels, "count": len(channels)}


@app.get("/api/channels/{channel_id}")
def get_channel(channel_id: str):
    """Get a specific channel with its videos."""
    conn = get_connection()
    row = conn.execute("SELECT * FROM channels WHERE id = ?", (channel_id,)).fetchone()
    conn.close()
    if not row:
        raise HTTPException(status_code=404, detail="Channel not found")
    videos = get_channel_videos(channel_id)
    return {"channel": dict(row), "videos": videos}


@app.get("/api/channels/{channel_id}/videos")
def list_channel_videos(channel_id: str):
    """Get videos for a specific channel."""
    videos = get_channel_videos(channel_id)
    return {"videos": videos, "count": len(videos)}


@app.post("/api/discover")
def discover_channels(req: DiscoverRequest, background_tasks: BackgroundTasks):
    """
    Discover channels for a category. Runs discovery in background.
    Returns a task ID to check progress.
    """
    if req.category not in CATEGORIES:
        raise HTTPException(status_code=400, detail=f"Invalid category. Valid: {CATEGORIES}")

    task_id = f"discover-{req.category}"
    _task_status[task_id] = {"status": "running", "category": req.category, "channels_found": 0}

    def _run():
        try:
            channels = discover_channels_for_category(req.category, max_channels=req.max_channels)
            _task_status[task_id]["channels_found"] = len(channels)
            _task_status[task_id]["status"] = "processing_transcripts"

            for i, ch in enumerate(channels):
                try:
                    result = process_channel(ch)
                    _task_status[task_id]["processed"] = i + 1
                except Exception as e:
                    print(f"Error processing channel {ch.get('name')}: {e}")

            _task_status[task_id]["status"] = "completed"
        except Exception as e:
            _task_status[task_id]["status"] = "failed"
            _task_status[task_id]["error"] = str(e)

    background_tasks.add_task(_run)
    return {"task_id": task_id, "message": f"Discovery started for {req.category}"}


@app.post("/api/analyze")
def analyze_channel(req: AnalyzeChannelRequest, background_tasks: BackgroundTasks):
    """Analyze a single channel URL for transcripts."""
    task_id = f"analyze-{req.channel_url}"
    _task_status[task_id] = {"status": "running", "channel_url": req.channel_url}

    def _run():
        try:
            from scraper import get_channel_info
            channel_info = get_channel_info(req.channel_url)
            if not channel_info:
                _task_status[task_id] = {"status": "failed", "error": "Could not fetch channel"}
                return

            channel_data = {
                **channel_info,
                "category": req.category,
            }
            result = process_channel(channel_data)
            _task_status[task_id] = {"status": "completed", "result": result}
        except Exception as e:
            _task_status[task_id] = {"status": "failed", "error": str(e)}

    background_tasks.add_task(_run)
    return {"task_id": task_id, "message": "Analysis started"}


@app.post("/api/classify")
def classify_channel_endpoint(req: ClassifyRequest, background_tasks: BackgroundTasks):
    """Classify a channel's JLPT level using GPT."""
    if not os.getenv("OPENAI_API_KEY"):
        raise HTTPException(status_code=400, detail="OPENAI_API_KEY not configured")

    task_id = f"classify-{req.channel_id}"
    _task_status[task_id] = {"status": "running", "channel_id": req.channel_id}

    def _run():
        try:
            result = classify_channel(req.channel_id)
            if result:
                _task_status[task_id] = {"status": "completed", "result": result}
            else:
                _task_status[task_id] = {"status": "failed", "error": "No transcripts to classify"}
        except Exception as e:
            _task_status[task_id] = {"status": "failed", "error": str(e)}

    background_tasks.add_task(_run)
    return {"task_id": task_id, "message": "Classification started"}


@app.post("/api/classify-all")
def classify_all_channels(background_tasks: BackgroundTasks):
    """Classify all channels that have transcripts but no JLPT level yet."""
    if not os.getenv("OPENAI_API_KEY"):
        raise HTTPException(status_code=400, detail="OPENAI_API_KEY not configured")

    task_id = "classify-all"
    _task_status[task_id] = {"status": "running", "classified": 0}

    def _run():
        try:
            conn = get_connection()
            rows = conn.execute(
                "SELECT id FROM channels WHERE jlpt_level IS NULL AND has_quality_transcripts = 1"
            ).fetchall()
            conn.close()

            for i, row in enumerate(rows):
                classify_channel(row["id"])
                _task_status[task_id]["classified"] = i + 1

            _task_status[task_id]["status"] = "completed"
        except Exception as e:
            _task_status[task_id] = {"status": "failed", "error": str(e)}

    background_tasks.add_task(_run)
    return {"task_id": task_id, "message": "Classification started for all unclassified channels"}


@app.get("/api/tasks/{task_id}")
def get_task_status(task_id: str):
    """Check the status of a background task."""
    if task_id not in _task_status:
        raise HTTPException(status_code=404, detail="Task not found")
    return _task_status[task_id]


@app.get("/api/stats")
def get_stats():
    """Get overview statistics."""
    conn = get_connection()
    total = conn.execute("SELECT COUNT(*) as c FROM channels").fetchone()["c"]
    analyzed = conn.execute("SELECT COUNT(*) as c FROM channels WHERE has_quality_transcripts = 1").fetchone()["c"]
    classified = conn.execute("SELECT COUNT(*) as c FROM channels WHERE jlpt_level IS NOT NULL").fetchone()["c"]
    videos = conn.execute("SELECT COUNT(*) as c FROM videos").fetchone()["c"]
    with_transcripts = conn.execute(
        "SELECT COUNT(*) as c FROM videos WHERE transcript_text IS NOT NULL AND transcript_text != ''"
    ).fetchone()["c"]

    level_dist = {}
    rows = conn.execute(
        "SELECT jlpt_level, COUNT(*) as c FROM channels WHERE jlpt_level IS NOT NULL GROUP BY jlpt_level"
    ).fetchall()
    for r in rows:
        level_dist[r["jlpt_level"]] = r["c"]

    cat_dist = {}
    rows = conn.execute(
        "SELECT category, COUNT(*) as c FROM channels WHERE category IS NOT NULL GROUP BY category"
    ).fetchall()
    for r in rows:
        cat_dist[r["category"]] = r["c"]

    conn.close()
    return {
        "total_channels": total,
        "analyzed_channels": analyzed,
        "classified_channels": classified,
        "total_videos": videos,
        "videos_with_transcripts": with_transcripts,
        "jlpt_distribution": level_dist,
        "category_distribution": cat_dist,
    }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
