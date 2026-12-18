export type SourceType = "custom_rss" | "trendradar_rss" | "wechat";

export interface RssFeed {
  id: string;
  name: string;
  url: string;
  source_type: SourceType;
  max_age_days: number | null;
  crawl_interval_seconds: number;
  enabled: boolean;
  status: "idle" | "ok" | "error";
  error_msg: string | null;
  last_fetch_at: string | null;
  created_at: string | null;
  extra: Record<string, unknown> | null;
}

export interface RssArticle {
  id: number;
  feed_id: string;
  guid: string;
  title: string;
  url: string;
  summary: string | null;
  author: string | null;
  publish_time: string | null;
  crawl_status: "pending" | "success" | "failed";
  crawl_error: string | null;
  has_content: boolean;
  content: string | null;
  created_at: string | null;
}

export interface Preset {
  name: string;
  url: string;
  source_type: SourceType;
  crawl_interval_seconds: number;
  max_age_days: number | null;
}

export interface RssStatus {
  daemon_running: boolean;
  poll_interval_seconds: number | null;
  feeds_total: number;
  feeds_enabled: number;
  articles_total: number;
  articles_crawled: number;
}

export const SOURCE_LABELS: Record<SourceType, string> = {
  custom_rss: "通用 RSS",
  trendradar_rss: "TrendRadar",
  wechat: "微信公众号",
};
