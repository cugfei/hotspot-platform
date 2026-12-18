import { useState } from "react";
import { motion } from "framer-motion";
import { X } from "lucide-react";
import type { RssFeed, SourceType } from "../types";
import { SOURCE_LABELS } from "../types";
import type { FeedPayload } from "../api";

interface Props {
  feed: RssFeed | null; // null = 新增
  onClose: () => void;
  onSave: (p: FeedPayload) => Promise<void>;
}

const EMPTY = {
  name: "",
  url: "",
  source_type: "custom_rss" as SourceType,
  max_age_days: 7,
  crawl_interval_seconds: 3600,
  enabled: true,
  browser_profile_id: "",
  filter_rules: "",
};

export default function FeedDrawer({ feed, onClose, onSave }: Props) {
  const extra = (feed?.extra ?? {}) as Record<string, unknown>;
  const [form, setForm] = useState({
    name: feed?.name ?? EMPTY.name,
    url: feed?.url ?? EMPTY.url,
    source_type: feed?.source_type ?? EMPTY.source_type,
    max_age_days: feed?.max_age_days ?? EMPTY.max_age_days,
    crawl_interval_seconds: feed?.crawl_interval_seconds ?? EMPTY.crawl_interval_seconds,
    enabled: feed?.enabled ?? EMPTY.enabled,
    browser_profile_id: (extra.browser_profile_id as string) ?? EMPTY.browser_profile_id,
    filter_rules: (extra.filter_rules as string) ?? EMPTY.filter_rules,
  });
  const [saving, setSaving] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const set = <K extends keyof typeof form>(k: K, v: (typeof form)[K]) =>
    setForm((f) => ({ ...f, [k]: v }));

  async function handleSave() {
    if (!form.name.trim() || !form.url.trim()) {
      setErr("名称与 RSS 地址均为必填");
      return;
    }
    setSaving(true);
    setErr(null);
    try {
      const extraObj: Record<string, unknown> = {};
      if (form.browser_profile_id.trim()) extraObj.browser_profile_id = form.browser_profile_id.trim();
      if (form.filter_rules.trim()) extraObj.filter_rules = form.filter_rules.trim();
      const payload: FeedPayload = {
        name: form.name.trim(),
        url: form.url.trim(),
        source_type: form.source_type,
        max_age_days: form.max_age_days,
        crawl_interval_seconds: form.crawl_interval_seconds,
        enabled: form.enabled,
        extra: Object.keys(extraObj).length ? extraObj : null,
      };
      await onSave(payload);
      onClose();
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <motion.div
      className="fixed inset-0 z-40 flex justify-end"
      initial={{ opacity: 0 }}
      animate={{ opacity: 1 }}
      exit={{ opacity: 0 }}
    >
      <div className="absolute inset-0 bg-black/50" onClick={onClose} />
      <motion.aside
        className="glass relative w-full max-w-md h-full overflow-y-auto p-6"
        initial={{ x: "100%" }}
        animate={{ x: 0 }}
        exit={{ x: "100%" }}
        transition={{ type: "tween", duration: 0.28 }}
      >
        <div className="flex items-center justify-between mb-5">
          <h2 className="text-lg font-semibold">
            {feed ? "编辑订阅源" : "新增 RSS 订阅"}
          </h2>
          <button className="btn btn-ghost" onClick={onClose}>
            <X size={16} />
          </button>
        </div>

        <div className="space-y-4">
          <Field label="名称">
            <input
              className="input-base"
              placeholder="例如：阮一峰的网络日志"
              value={form.name}
              onChange={(e) => set("name", e.target.value)}
            />
          </Field>

          <Field label="RSS / Atom 地址">
            <input
              className="input-base"
              placeholder="https://www.ruanyifeng.com/blog/atom.xml"
              value={form.url}
              onChange={(e) => set("url", e.target.value)}
            />
          </Field>

          <Field label="类型">
            <select
              className="input-base"
              value={form.source_type}
              onChange={(e) => set("source_type", e.target.value as SourceType)}
            >
              {(Object.keys(SOURCE_LABELS) as SourceType[]).map((t) => (
                <option key={t} value={t}>
                  {SOURCE_LABELS[t]}
                </option>
              ))}
            </select>
          </Field>

          <div className="grid grid-cols-2 gap-3">
            <Field label="抓取间隔(秒)">
              <input
                type="number"
                min={30}
                className="input-base"
                value={form.crawl_interval_seconds}
                onChange={(e) => set("crawl_interval_seconds", Number(e.target.value))}
              />
            </Field>
            <Field label="最大保留天数">
              <input
                type="number"
                min={1}
                className="input-base"
                value={form.max_age_days ?? 7}
                onChange={(e) => set("max_age_days", Number(e.target.value))}
              />
            </Field>
          </div>

          <Field label="浏览器/代理配置 ID（可选，反爬站点用）">
            <input
              className="input-base"
              placeholder="留空"
              value={form.browser_profile_id}
              onChange={(e) => set("browser_profile_id", e.target.value)}
            />
          </Field>

          <Field label="关键词过滤（可选，逗号分隔）">
            <input
              className="input-base"
              placeholder="留空"
              value={form.filter_rules}
              onChange={(e) => set("filter_rules", e.target.value)}
            />
          </Field>

          <label className="flex items-center gap-2 cursor-pointer">
            <input
              type="checkbox"
              checked={form.enabled}
              onChange={(e) => set("enabled", e.target.checked)}
              className="accent-primary"
            />
            <span className="text-sm text-ink-600">启用该订阅源</span>
          </label>

          {err && <p className="text-sm text-err">{err}</p>}

          <div className="flex gap-3 pt-2">
            <button className="btn btn-primary flex-1" onClick={handleSave} disabled={saving}>
              {saving ? "保存中…" : feed ? "保存修改" : "创建订阅"}
            </button>
            <button className="btn btn-ghost" onClick={onClose}>
              取消
            </button>
          </div>
        </div>
      </motion.aside>
    </motion.div>
  );
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div>
      <label className="block text-xs text-ink-600 mb-1.5">{label}</label>
      {children}
    </div>
  );
}
