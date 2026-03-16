"""
JLPT level classification using OpenAI GPT.
Analyzes Japanese transcripts to determine difficulty level (N5-N1).
"""

import os
import json
from openai import OpenAI

from database import update_channel_analysis, get_channel_videos

client = None


def get_client():
    global client
    if client is None:
        api_key = os.getenv("OPENAI_API_KEY")
        if not api_key:
            raise ValueError("OPENAI_API_KEY environment variable not set")
        client = OpenAI(api_key=api_key)
    return client


JLPT_PROMPT = """You are a Japanese language expert specializing in JLPT (Japanese Language Proficiency Test) level assessment.

Analyze the following Japanese transcript from a YouTube video and determine its JLPT level.

Consider these factors:
1. **Vocabulary complexity** - Are the words common (N5/N4) or specialized/literary (N2/N1)?
2. **Grammar patterns** - Simple patterns (N5: です/ます) vs complex (N1: ～ものを, ～にもまして)
3. **Kanji usage** - Basic kanji (N5: 日,月,水) vs advanced (N1: 憂鬱, 曖昧)
4. **Sentence structure** - Simple vs compound/complex sentences
5. **Formality level** - Casual speech vs formal/keigo
6. **Topic complexity** - Daily life vs abstract/technical subjects

JLPT Levels:
- N5: Very basic. Simple greetings, numbers, basic daily expressions. ~100 kanji, ~800 vocabulary.
- N4: Basic. Simple conversations about daily topics. ~300 kanji, ~1500 vocabulary.
- N3: Intermediate. Everyday situations, some abstract topics. ~650 kanji, ~3750 vocabulary.
- N2: Upper intermediate. Complex topics, news, formal writing. ~1000 kanji, ~6000 vocabulary.
- N1: Advanced. Nuanced expression, literary/academic language. ~2000 kanji, ~10000 vocabulary.

Transcript to analyze:
---
{transcript}
---

Respond in JSON format:
{{
    "jlpt_level": "N5" | "N4" | "N3" | "N2" | "N1",
    "confidence": 0.0-1.0,
    "reasoning": "Brief explanation of why this level was assigned",
    "vocabulary_level": "N5" | "N4" | "N3" | "N2" | "N1",
    "grammar_level": "N5" | "N4" | "N3" | "N2" | "N1",
    "sample_advanced_words": ["word1", "word2", "word3"],
    "sample_grammar_patterns": ["pattern1", "pattern2"]
}}"""


def classify_transcript(transcript_text: str) -> dict | None:
    """Classify a single transcript's JLPT level using GPT."""
    if not transcript_text or len(transcript_text.strip()) < 50:
        return None

    # Use a sample if transcript is very long (save tokens)
    sample = transcript_text[:3000] if len(transcript_text) > 3000 else transcript_text

    try:
        response = get_client().chat.completions.create(
            model="gpt-4o-mini",
            messages=[
                {"role": "system", "content": "You are a JLPT assessment expert. Always respond with valid JSON."},
                {"role": "user", "content": JLPT_PROMPT.format(transcript=sample)},
            ],
            temperature=0.3,
            max_tokens=500,
        )
        content = response.choices[0].message.content.strip()
        # Strip markdown code fences if present
        if content.startswith("```"):
            content = content.split("\n", 1)[1]
            content = content.rsplit("```", 1)[0]
        return json.loads(content)
    except Exception as e:
        print(f"Error classifying transcript: {e}")
        return None


def classify_channel(channel_id: str) -> dict | None:
    """
    Classify a channel's overall JLPT level by analyzing its video transcripts.
    Returns aggregated classification results.
    """
    videos = get_channel_videos(channel_id)
    if not videos:
        return None

    classifications = []
    for video in videos:
        text = video.get("transcript_text", "")
        if not text:
            continue

        result = classify_transcript(text)
        if result:
            result["video_id"] = video["id"]
            result["video_title"] = video["title"]
            classifications.append(result)

    if not classifications:
        return None

    # Determine overall level by majority vote
    level_counts = {}
    for c in classifications:
        level = c.get("jlpt_level", "N3")
        level_counts[level] = level_counts.get(level, 0) + 1

    overall_level = max(level_counts, key=level_counts.get)
    avg_confidence = sum(c.get("confidence", 0.5) for c in classifications) / len(classifications)

    # Calculate transcript quality score
    transcript_videos = [v for v in videos if v.get("transcript_text")]
    manual_count = sum(1 for v in videos if v.get("has_manual_transcript"))
    auto_count = sum(1 for v in videos if v.get("has_auto_transcript"))
    total = len(videos) if videos else 1
    quality_score = (manual_count * 1.0 + auto_count * 0.6) / total

    details = {
        "overall_level": overall_level,
        "confidence": round(avg_confidence, 2),
        "level_distribution": level_counts,
        "videos_analyzed": len(classifications),
        "per_video": classifications,
    }

    update_channel_analysis(
        channel_id=channel_id,
        jlpt_level=overall_level,
        jlpt_details=details,
        transcript_quality_score=quality_score,
        has_quality_transcripts=quality_score >= 0.4,
    )

    return details
