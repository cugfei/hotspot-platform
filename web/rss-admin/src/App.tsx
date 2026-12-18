import { useCallback, useEffect, useState } from "react";
import { AnimatePresence } from "framer-motion";
import { Rss, Plus, RefreshCw, Edit2, Trash2, Zap, FileText, LayoutDashboard } from "lucide-react";
import { api, type FeedPayload } from "./api";
import type { RssFeed, RssStatus, SourceType } from "./types";
import { SOURCE_LABELS } from "./types";
import FeedDrawer from "./components/FeedDrawer";
import PresetModal from "./components/PresetModal";
import ArticlesDrawer from "./components/ArticlesDrawer";

const TYPE_TAG: Record<SourceType, string> = {
  custom_rss: "bg-primary/10 text-primary-dark",
  trendradar_rss: "bg-amber-100 text-amber-700",
  wechat: "bg-emerald-100 text-emerald-700",
};

export default function App() {
  const [feeds, setFeeds] = useState<RssFeed[]>([]);
  const [status, setStatus] = useState<RssStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [filter, setFilter] = useState<SourceType | "">("");
  const [drawerFeed, setDrawerFeed] = useState<RssFeed | null | undefined>(undefined); // null=create, feed=edit, undefined=closed
  const [presetOpen, setPresetOpen] = useState(false);
  const [articles, setArticles] = useState<{ id: string; name: string } | null>(null);
  const [toast, setToast] = useState<string | null>(null);

  const flash = (m: string) => {
    setToast(m);
    setTimeout(() => setToast(null), 2200);
  };

  const loadFeeds = useCallback(async () => {
    try {
      const r = await api.listFeeds(filter || undefined);
      setFeeds(r.feeds);
    } finally {
      setLoading(false);
    }
  }, [filter]);

  const loadStatus = useCallback(async () => {
    try {
      setStatus(await api.status());
    } catch {
      /* ignore */
    }
  }, []);

  useEffect(() => {
    loadFeeds();
    loadStatus();
    const t = setInterval(loadStatus, 15000);
    return () => clearInterval(t);
  }, [loadFeeds, loadStatus]);

  async function handleSave(p: FeedPayload) {
    if (drawerFeed) await api.updateFeed(drawerFeed.id, p);
    else await api.createFeed(p);
    flash(drawerFeed ? "已保存修改" : "已新增订阅");
    loadFeeds();
    loadStatus();
  }

  async function handleDelete(f: RssFeed) {
    if (!confirm(`确认删除订阅「${f.name}」？`)) return;
    await api.deleteFeed(f.id);
    flash("已删除订阅");
    loadFeeds();
    loadStatus();
  }

  async function handleTrigger() {
    try {
      await api.trigger();
      flash("已触发一轮 RSS 同步");
      setTimeout(loadStatus, 1500);
    } catch (e) {
      flash((e as Error).message);
    }
  }

  const StatCard = ({ label, value, sub }: { label: string; value: string; sub?: string }) => (
    <div className="glass rounded-2xl p-4 flex-1 min-w-[150px]">
      <div className="text-xs text-ink-600">{label}</div>
      <div className="text-2xl font-semibold mt-1 text-ink-900">{value}</div>
      {sub && <div className="text-xs text-ink-600 mt-0.5">{sub}</div>}
    </div>
  );

  return (
    <div className="min-h-full">
      {/* 顶部导航 */}
      <header className="fixed top-0 inset-x-0 z-30 glass border-b border-[#E8D8D0]">
        <div className="mx-auto max-w-6xl h-14 px-5 flex items-center justify-between">
          <div className="flex items-center gap-2 text-ink-900 font-semibold">
            <Rss className="text-primary" size={20} /> RSS 订阅管理
          </div>
          <nav className="flex items-center gap-1 text-sm">
            <span className="px-3 py-1.5 rounded-lg bg-primary/10 text-primary-dark">数据源 / RSS</span>
          </nav>
        </div>
      </header>

      <main className="mx-auto max-w-6xl px-5 pt-20 pb-16">
        {/* 概览 */}
        <section className="flex flex-wrap gap-3 mb-6 animate-fade-up">
          <StatCard label="总订阅数" value={String(status?.feeds_total ?? "—")} sub={`启用 ${status?.feeds_enabled ?? 0}`} />
          <StatCard label="文章总数" value={String(status?.articles_total ?? "—")} sub={`已爬正文 ${status?.articles_crawled ?? 0}`} />
          <StatCard
            label="守护进程"
            value={status?.daemon_running ? "运行中" : "未运行"}
            sub={`轮询 ${status?.poll_interval_seconds ?? "—"}s`}
          />
          <StatCard label="最近同步" value={feeds.find((f) => f.last_fetch_at)?.last_fetch_at?.slice(11, 16) ?? "—"} sub="本轮最后抓取时间" />
        </section>

        {/* 工具栏 */}
        <section className="flex flex-wrap items-center gap-3 mb-5">
          <button className="btn btn-primary" onClick={() => setPresetOpen(true)}>
            <Plus size={16} /> 批量订阅常见源
          </button>
          <button className="btn btn-ghost" onClick={() => setDrawerFeed(null)}>
            <Plus size={16} /> 新增订阅
          </button>
          <button className="btn btn-ghost" onClick={handleTrigger}>
            <Zap size={16} /> 立即同步
          </button>
          <button className="btn btn-ghost" onClick={() => { loadFeeds(); loadStatus(); }}>
            <RefreshCw size={16} /> 刷新
          </button>
          <select
            className="input-base !w-auto ml-auto"
            value={filter}
            onChange={(e) => setFilter(e.target.value as SourceType | "")}
          >
            <option value="">全部类型</option>
            {(Object.keys(SOURCE_LABELS) as SourceType[]).map((t) => (
              <option key={t} value={t}>
                {SOURCE_LABELS[t]}
              </option>
            ))}
          </select>
        </section>

        {/* 订阅源列表 */}
        <section className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3">
          {loading && <p className="text-ink-600 text-sm">加载中…</p>}
          {!loading && !feeds.length && (
            <p className="text-ink-600 text-sm">还没有订阅源，点击「批量订阅常见源」或「新增订阅」开始。</p>
          )}
          {feeds.map((f) => (
            <div key={f.id} className="glass rounded-2xl p-4 hover:shadow-glow transition">
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0">
                  <div className="text-sm font-semibold text-ink-900 truncate">{f.name}</div>
                  <div className="text-xs text-ink-600 truncate">{f.url}</div>
                </div>
                <span className={`text-[11px] px-2 py-0.5 rounded-full ${TYPE_TAG[f.source_type]}`}>
                  {SOURCE_LABELS[f.source_type]}
                </span>
              </div>
              <div className="flex items-center gap-2 mt-3 text-xs text-ink-600">
                <span
                  className={`w-2 h-2 rounded-full ${
                    f.status === "ok" ? "bg-ok" : f.status === "error" ? "bg-err animate-breathe" : "bg-ink-600"
                  }`}
                />
                {f.status}
                <span className="ml-auto">每 {f.crawl_interval_seconds}s</span>
              </div>
              <div className="flex items-center gap-1 mt-3">
                <button className="btn btn-ghost !px-2 !py-1.5" title="编辑" onClick={() => setDrawerFeed(f)}>
                  <Edit2 size={14} />
                </button>
                <button className="btn btn-ghost !px-2 !py-1.5" title="删除" onClick={() => handleDelete(f)}>
                  <Trash2 size={14} />
                </button>
                <button
                  className="btn btn-ghost !px-2 !py-1.5"
                  title="查看文章"
                  onClick={() => setArticles({ id: f.id, name: f.name })}
                >
                  <FileText size={14} />
                </button>
                <span className="ml-auto text-[11px] text-ink-600">
                  {f.last_fetch_at ? f.last_fetch_at.slice(0, 16).replace("T", " ") : "未同步"}
                </span>
              </div>
            </div>
          ))}
        </section>
      </main>

      <footer className="fixed bottom-0 inset-x-0 z-20 glass border-t border-[#E8D8D0]">
        <div className="mx-auto max-w-6xl px-5 h-10 flex items-center justify-between text-xs text-ink-600">
          <span>热点发现平台 · RSS 订阅管理</span>
          <LayoutDashboard size={14} />
        </div>
      </footer>

      {/* 抽屉 / 弹窗 */}
      <AnimatePresence>
        {drawerFeed !== undefined && (
          <FeedDrawer feed={drawerFeed || null} onClose={() => setDrawerFeed(undefined)} onSave={handleSave} />
        )}
      </AnimatePresence>
      <AnimatePresence>
        {presetOpen && <PresetModal onClose={() => setPresetOpen(false)} onSubscribed={loadFeeds} />}
      </AnimatePresence>
      <AnimatePresence>
        {articles && (
          <ArticlesDrawer feedId={articles.id} feedName={articles.name} onClose={() => setArticles(null)} />
        )}
      </AnimatePresence>

      {toast && (
        <div className="fixed bottom-16 left-1/2 -translate-x-1/2 z-50 glass px-4 py-2 rounded-xl text-sm text-primary-dark shadow-glow animate-fade-up">
          {toast}
        </div>
      )}
    </div>
  );
}
