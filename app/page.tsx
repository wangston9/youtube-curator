"use client";

import { useState, useEffect, useCallback } from "react";

const API_BASE = "http://localhost:8000";

type Channel = {
  id: string;
  name: string;
  url: string;
  description: string;
  subscriber_count: number;
  video_count: number;
  avg_view_count: number;
  category: string | null;
  thumbnail_url: string;
  has_quality_transcripts: number;
  transcript_quality_score: number;
  jlpt_level: string | null;
  jlpt_details: string | null;
  discovered_at: string;
  last_analyzed_at: string | null;
};

type Stats = {
  total_channels: number;
  analyzed_channels: number;
  classified_channels: number;
  total_videos: number;
  videos_with_transcripts: number;
  jlpt_distribution: Record<string, number>;
  category_distribution: Record<string, number>;
};

const CATEGORIES = [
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
];

const JLPT_LEVELS = ["N5", "N4", "N3", "N2", "N1"];

const JLPT_COLORS: Record<string, string> = {
  N5: "bg-green-600",
  N4: "bg-blue-500",
  N3: "bg-yellow-500",
  N2: "bg-orange-500",
  N1: "bg-red-500",
};

const JLPT_LABELS: Record<string, string> = {
  N5: "Beginner",
  N4: "Elementary",
  N3: "Intermediate",
  N2: "Upper Intermediate",
  N1: "Advanced",
};

function formatCount(n: number): string {
  if (!n) return "—";
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}K`;
  return n.toString();
}

export default function Home() {
  const [channels, setChannels] = useState<Channel[]>([]);
  const [stats, setStats] = useState<Stats | null>(null);
  const [selectedCategory, setSelectedCategory] = useState<string | null>(null);
  const [selectedJlpt, setSelectedJlpt] = useState<string | null>(null);
  const [sortBy, setSortBy] = useState("subscriber_count");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [discoverStatus, setDiscoverStatus] = useState<string | null>(null);
  const [view, setView] = useState<"browse" | "discover">("browse");
  const [backendOnline, setBackendOnline] = useState(false);

  const checkBackend = useCallback(async () => {
    try {
      const res = await fetch(`${API_BASE}/api/health`);
      setBackendOnline(res.ok);
    } catch {
      setBackendOnline(false);
    }
  }, []);

  const fetchChannels = useCallback(async () => {
    if (!backendOnline) return;
    setLoading(true);
    setError(null);
    try {
      const params = new URLSearchParams();
      if (selectedCategory) params.set("category", selectedCategory);
      if (selectedJlpt) params.set("jlpt_level", selectedJlpt);
      params.set("sort_by", sortBy);

      const res = await fetch(`${API_BASE}/api/channels?${params}`);
      const data = await res.json();
      setChannels(data.channels);
    } catch (e) {
      setError("Failed to fetch channels. Is the backend running?");
    } finally {
      setLoading(false);
    }
  }, [backendOnline, selectedCategory, selectedJlpt, sortBy]);

  const fetchStats = useCallback(async () => {
    if (!backendOnline) return;
    try {
      const res = await fetch(`${API_BASE}/api/stats`);
      setStats(await res.json());
    } catch {
      // ignore
    }
  }, [backendOnline]);

  useEffect(() => {
    checkBackend();
  }, [checkBackend]);

  useEffect(() => {
    fetchChannels();
    fetchStats();
  }, [fetchChannels, fetchStats]);

  const handleDiscover = async (category: string) => {
    setDiscoverStatus(`Discovering channels for ${category}...`);
    try {
      const res = await fetch(`${API_BASE}/api/discover`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ category, max_channels: 10 }),
      });
      const data = await res.json();
      setDiscoverStatus(`Task started: ${data.task_id}. This may take a few minutes.`);

      // Poll for completion
      const poll = setInterval(async () => {
        try {
          const statusRes = await fetch(`${API_BASE}/api/tasks/${data.task_id}`);
          const status = await statusRes.json();
          if (status.status === "completed") {
            clearInterval(poll);
            setDiscoverStatus(`Done! Found and processed channels for ${category}.`);
            fetchChannels();
            fetchStats();
          } else if (status.status === "failed") {
            clearInterval(poll);
            setDiscoverStatus(`Failed: ${status.error}`);
          } else {
            setDiscoverStatus(
              `Processing... ${status.processed || 0}/${status.channels_found || "?"} channels`
            );
          }
        } catch {
          clearInterval(poll);
          setDiscoverStatus("Lost connection to backend.");
        }
      }, 5000);
    } catch {
      setDiscoverStatus("Failed to start discovery. Is the backend running?");
    }
  };

  const handleClassifyAll = async () => {
    setDiscoverStatus("Starting JLPT classification for all channels...");
    try {
      const res = await fetch(`${API_BASE}/api/classify-all`, { method: "POST" });
      const data = await res.json();
      setDiscoverStatus(`Classification started: ${data.task_id}`);

      const poll = setInterval(async () => {
        try {
          const statusRes = await fetch(`${API_BASE}/api/tasks/${data.task_id}`);
          const status = await statusRes.json();
          if (status.status === "completed") {
            clearInterval(poll);
            setDiscoverStatus("Classification complete!");
            fetchChannels();
            fetchStats();
          } else if (status.status === "failed") {
            clearInterval(poll);
            setDiscoverStatus(`Classification failed: ${status.error}`);
          } else {
            setDiscoverStatus(`Classifying... ${status.classified || 0} channels done`);
          }
        } catch {
          clearInterval(poll);
        }
      }, 5000);
    } catch {
      setDiscoverStatus("Failed to start classification.");
    }
  };

  const handleReset = async () => {
    if (!confirm("Clear all discovered channels and videos? This cannot be undone.")) return;
    try {
      await fetch(`${API_BASE}/api/reset`, { method: "POST" });
      setChannels([]);
      setStats(null);
      setDiscoverStatus(null);
      fetchChannels();
      fetchStats();
    } catch {
      setDiscoverStatus("Failed to reset.");
    }
  };

  return (
    <div className="min-h-screen">
      {/* Header */}
      <header className="border-b border-border-custom bg-bg-secondary px-6 py-4">
        <div className="mx-auto flex max-w-7xl items-center justify-between">
          <div>
            <h1 className="text-2xl font-bold">
              <span className="text-accent">YouTube</span> Curator
            </h1>
            <p className="text-sm text-text-secondary">
              Japanese channels with quality transcripts, ranked by JLPT level
            </p>
          </div>
          <div className="flex items-center gap-4">
            <span
              className={`inline-block h-2 w-2 rounded-full ${
                backendOnline ? "bg-green-500" : "bg-red-500"
              }`}
            />
            <span className="text-xs text-text-secondary">
              {backendOnline ? "Backend online" : "Backend offline"}
            </span>
            <div className="flex rounded-lg border border-border-custom overflow-hidden">
              <button
                onClick={() => setView("browse")}
                className={`px-4 py-1.5 text-sm transition-colors ${
                  view === "browse"
                    ? "bg-accent text-white"
                    : "bg-bg-card text-text-secondary hover:bg-bg-hover"
                }`}
              >
                Browse
              </button>
              <button
                onClick={() => setView("discover")}
                className={`px-4 py-1.5 text-sm transition-colors ${
                  view === "discover"
                    ? "bg-accent text-white"
                    : "bg-bg-card text-text-secondary hover:bg-bg-hover"
                }`}
              >
                Discover
              </button>
            </div>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-7xl px-6 py-6">
        {!backendOnline && (
          <div className="mb-6 rounded-lg border border-yellow-500/30 bg-yellow-500/10 p-4 text-yellow-200">
            <p className="font-medium">Backend is offline</p>
            <p className="mt-1 text-sm text-yellow-300/70">
              Start the backend with:{" "}
              <code className="rounded bg-black/30 px-2 py-0.5 font-mono text-xs">
                cd backend && pip install -r requirements.txt && python main.py
              </code>
            </p>
          </div>
        )}

        {/* Stats Bar */}
        {stats && (
          <div className="mb-6 grid grid-cols-2 gap-3 sm:grid-cols-5">
            {[
              { label: "Channels", value: stats.total_channels },
              { label: "With Transcripts", value: stats.analyzed_channels },
              { label: "JLPT Classified", value: stats.classified_channels },
              { label: "Videos", value: stats.total_videos },
              { label: "Transcripts", value: stats.videos_with_transcripts },
            ].map((s) => (
              <div key={s.label} className="rounded-lg border border-border-custom bg-bg-card p-3">
                <p className="text-xs text-text-secondary">{s.label}</p>
                <p className="text-xl font-bold">{s.value}</p>
              </div>
            ))}
          </div>
        )}

        {view === "discover" ? (
          /* Discover View */
          <div>
            <h2 className="mb-4 text-lg font-semibold">Discover Channels by Category</h2>
            {discoverStatus && (
              <div className="mb-4 rounded-lg border border-accent/30 bg-accent/10 p-3 text-sm">
                {discoverStatus}
              </div>
            )}
            <div className="mb-4 flex gap-3">
              <button
                onClick={handleClassifyAll}
                disabled={!backendOnline}
                className="rounded-lg bg-accent px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-accent-hover disabled:opacity-50"
              >
                Classify All (JLPT)
              </button>
              <button
                onClick={handleReset}
                disabled={!backendOnline}
                className="rounded-lg border border-red-500/50 bg-red-500/10 px-4 py-2 text-sm font-medium text-red-400 transition-colors hover:bg-red-500/20 disabled:opacity-50"
              >
                Reset All Data
              </button>
            </div>
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
              {CATEGORIES.map((cat) => (
                <button
                  key={cat}
                  onClick={() => handleDiscover(cat)}
                  disabled={!backendOnline}
                  className="rounded-lg border border-border-custom bg-bg-card p-4 text-left transition-colors hover:bg-bg-hover disabled:opacity-50"
                >
                  <p className="font-medium">{cat}</p>
                  <p className="mt-1 text-xs text-text-secondary">
                    {stats?.category_distribution[cat]
                      ? `${stats.category_distribution[cat]} channels found`
                      : "Click to discover"}
                  </p>
                </button>
              ))}
            </div>
          </div>
        ) : (
          /* Browse View */
          <div>
            {/* Filters */}
            <div className="mb-6 flex flex-wrap items-center gap-3">
              <select
                value={selectedCategory || ""}
                onChange={(e) => setSelectedCategory(e.target.value || null)}
                className="rounded-lg border border-border-custom bg-bg-card px-3 py-2 text-sm text-text-primary"
              >
                <option value="">All Categories</option>
                {CATEGORIES.map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
              </select>

              <div className="flex gap-1 rounded-lg border border-border-custom overflow-hidden">
                <button
                  onClick={() => setSelectedJlpt(null)}
                  className={`px-3 py-1.5 text-xs transition-colors ${
                    !selectedJlpt ? "bg-accent text-white" : "bg-bg-card text-text-secondary hover:bg-bg-hover"
                  }`}
                >
                  All
                </button>
                {JLPT_LEVELS.map((level) => (
                  <button
                    key={level}
                    onClick={() => setSelectedJlpt(level)}
                    className={`px-3 py-1.5 text-xs transition-colors ${
                      selectedJlpt === level
                        ? "bg-accent text-white"
                        : "bg-bg-card text-text-secondary hover:bg-bg-hover"
                    }`}
                  >
                    {level}
                  </button>
                ))}
              </div>

              <select
                value={sortBy}
                onChange={(e) => setSortBy(e.target.value)}
                className="rounded-lg border border-border-custom bg-bg-card px-3 py-2 text-sm text-text-primary"
              >
                <option value="subscriber_count">Most Subscribers</option>
                <option value="avg_view_count">Most Viewed (avg)</option>
                <option value="transcript_quality_score">Best Transcripts</option>
                <option value="name">Name (A-Z)</option>
              </select>
            </div>

            {/* Channel List */}
            {loading ? (
              <div className="py-12 text-center text-text-secondary">Loading channels...</div>
            ) : error ? (
              <div className="py-12 text-center text-red-400">{error}</div>
            ) : channels.length === 0 ? (
              <div className="py-12 text-center">
                <p className="text-text-secondary">No channels found yet.</p>
                <p className="mt-2 text-sm text-text-secondary">
                  Go to the <button onClick={() => setView("discover")} className="text-accent hover:underline">Discover</button> tab to find channels.
                </p>
              </div>
            ) : (
              <div className="grid gap-3">
                {channels.map((ch) => (
                  <ChannelCard key={ch.id} channel={ch} />
                ))}
              </div>
            )}
          </div>
        )}
      </main>
    </div>
  );
}

function ChannelCard({ channel }: { channel: Channel }) {
  const [expanded, setExpanded] = useState(false);
  const jlptDetails = channel.jlpt_details ? JSON.parse(channel.jlpt_details) : null;

  return (
    <div className="rounded-lg border border-border-custom bg-bg-card transition-colors hover:bg-bg-hover">
      <div
        className="flex cursor-pointer items-center gap-4 p-4"
        onClick={() => setExpanded(!expanded)}
      >
        {/* Rank / JLPT Badge */}
        <div className="flex flex-col items-center gap-1">
          {channel.jlpt_level ? (
            <span
              className={`rounded px-2 py-1 text-xs font-bold text-white ${
                JLPT_COLORS[channel.jlpt_level] || "bg-gray-500"
              }`}
            >
              {channel.jlpt_level}
            </span>
          ) : (
            <span className="rounded bg-gray-700 px-2 py-1 text-xs text-gray-400">—</span>
          )}
          <span className="text-[10px] text-text-secondary">
            {channel.jlpt_level ? JLPT_LABELS[channel.jlpt_level] : "Unrated"}
          </span>
        </div>

        {/* Channel Info */}
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <h3 className="truncate font-semibold">{channel.name}</h3>
            {channel.category && (
              <span className="shrink-0 rounded-full bg-accent/20 px-2 py-0.5 text-[10px] text-accent">
                {channel.category}
              </span>
            )}
          </div>
          <p className="mt-0.5 truncate text-sm text-text-secondary">
            {channel.description || "No description"}
          </p>
        </div>

        {/* Stats */}
        <div className="flex shrink-0 items-center gap-6 text-sm">
          <div className="text-center">
            <p className="font-medium">{formatCount(channel.subscriber_count)}</p>
            <p className="text-[10px] text-text-secondary">subs</p>
          </div>
          <div className="text-center">
            <p className="font-medium">{formatCount(channel.avg_view_count)}</p>
            <p className="text-[10px] text-text-secondary">avg views</p>
          </div>
          <div className="text-center">
            <p className="font-medium">
              {channel.transcript_quality_score
                ? `${Math.round(channel.transcript_quality_score * 100)}%`
                : "—"}
            </p>
            <p className="text-[10px] text-text-secondary">quality</p>
          </div>
          <span className="text-text-secondary">{expanded ? "▲" : "▼"}</span>
        </div>
      </div>

      {expanded && (
        <div className="border-t border-border-custom px-4 py-3">
          <div className="flex gap-4 text-sm">
            <a
              href={channel.url}
              target="_blank"
              rel="noopener noreferrer"
              className="text-accent hover:text-accent-hover"
            >
              View on YouTube →
            </a>
          </div>
          {jlptDetails && (
            <div className="mt-3 text-sm">
              <p className="text-text-secondary">
                JLPT Analysis — Confidence: {Math.round(jlptDetails.confidence * 100)}%
              </p>
              {jlptDetails.level_distribution && (
                <div className="mt-2 flex gap-2">
                  {Object.entries(jlptDetails.level_distribution).map(([level, count]) => (
                    <span key={level} className="rounded bg-bg-primary px-2 py-1 text-xs">
                      {level}: {count as number} video{(count as number) !== 1 ? "s" : ""}
                    </span>
                  ))}
                </div>
              )}
              {jlptDetails.per_video && (
                <div className="mt-2 space-y-1">
                  {jlptDetails.per_video.map((v: { video_title: string; jlpt_level: string; reasoning: string }, i: number) => (
                    <div key={i} className="rounded bg-bg-primary p-2 text-xs">
                      <span className="font-medium">{v.video_title}</span>
                      <span className={`ml-2 rounded px-1.5 py-0.5 text-white ${JLPT_COLORS[v.jlpt_level] || "bg-gray-500"}`}>
                        {v.jlpt_level}
                      </span>
                      {v.reasoning && (
                        <p className="mt-1 text-text-secondary">{v.reasoning}</p>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
