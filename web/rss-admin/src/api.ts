import type { Preset, RssArticle, RssFeed, RssStatus, SourceType } from "./types";

const BASE = "/api/rss";

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(BASE + path, {
    headers: { "Content-Type": "application/json" },
    ...init,
  });
  if (!res.ok) {
    const detail = await res.json().catch(() => ({}));
    throw new Error(detail.detail || `请求失败 (${res.status})`);
  }
  return res.json() as Promise<T>;
}

export interface FeedPayload {
  name: string;
  url: string;
  source_type: SourceType;
  max_age_days?: number | null;
  crawl_interval_seconds?: number;
  enabled?: boolean;
  extra?: Record<string, unknown> | null;
}

export const api = {
  listFeeds: (source_type?: string, enabled?: boolean) =>
    req<{ feeds: RssFeed[] }>(
      `/feeds${source_type ? `?source_type=${source_type}` : ""}${
        enabled !== undefined ? `${source_type ? "&" : "?"}enabled=${enabled}` : ""
      }`
    ),
  createFeed: (p: FeedPayload) => req<{ feed: RssFeed }>("/feeds", { method: "POST", body: JSON.stringify(p) }),
  updateFeed: (id: string, p: Partial<FeedPayload>) =>
    req<{ feed: RssFeed }>(`/feeds/${id}`, { method: "PUT", body: JSON.stringify(p) }),
  deleteFeed: (id: string) => req<{ ok: boolean; id: string }>(`/feeds/${id}`, { method: "DELETE" }),
  bulkSubscribe: (feeds: FeedPayload[]) =>
    req<{ created: string[]; skipped: string[]; created_count: number; skipped_count: number }>(
      "/feeds/bulk",
      { method: "POST", body: JSON.stringify({ feeds }) }
    ),
  presets: () => req<{ presets: Preset[] }>("/presets"),
  trigger: () => req<{ ok: boolean; triggered: boolean }>("/trigger", { method: "POST" }),
  status: () => req<RssStatus>("/status"),
  articles: (feedId: string, limit = 50) =>
    req<{ feed: RssFeed; articles: RssArticle[] }>(`/feeds/${feedId}/articles?limit=${limit}`),
};
