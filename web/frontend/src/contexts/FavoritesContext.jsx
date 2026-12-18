import { createContext, useContext, useEffect, useMemo, useRef, useState } from 'react';
import { message } from 'antd';
import { useAuth } from './AuthContext';
import api from '../services/api';

// 游客收藏专用 key（与账号数据彻底分离）
const GUEST_KEY = 'hotspot-favorites:guest';
// 历史版本的全局 key：仅作为一次性迁移来源，不再作为任何身份的展示数据源
const LEGACY_KEY = 'hotspot-favorites';
// 与 services/api.js 保持一致的登录令牌 key
const TOKEN_KEY = 'trendradar_token';

// 平台 ID → 中文名称映射表（同时导出供详情页等显示具体来源名称）
export const PLATFORM_LABELS = {
  'cls-hot': '微博',
  'wallstreetcn-hot': '华尔街见闻',
  'thepaper': '澎湃新闻',
  'ifeng': '凤凰网',
  'weibo': '微博',
  'zhihu': '知乎',
  'toutiao': '今日头条',
  'douyin': '抖音',
  'bilibili': 'B站',
};

// 判断是否为热榜平台（热点聚合类）
const HOTSPOT_PLATFORM_IDS = new Set([
  'cls-hot',
  'wallstreetcn-hot',
  'thepaper',
  'ifeng',
  'weibo',
  'zhihu',
  'toutiao',
  'douyin',
  'bilibili',
]);

const FavoritesContext = createContext(null);

// 轻量字符串哈希：用于 clip 去重指纹，避免不同摘录恰好前 40 字相同导致误判
function hashStr(s) {
  let h = 0;
  for (let i = 0; i < s.length; i++) {
    h = (h << 5) - h + s.charCodeAt(i);
    h |= 0;
  }
  return (h >>> 0).toString(36);
}

function readKey(key) {
  try {
    const raw = localStorage.getItem(key);
    const parsed = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

function getToken() {
  try {
    return localStorage.getItem(TOKEN_KEY) || null;
  } catch {
    return null;
  }
}

// 游客数据源（仅未登录时读写）
function loadGuestFavorites() {
  return readKey(GUEST_KEY);
}

function persistGuest(favs) {
  try {
    localStorage.setItem(GUEST_KEY, JSON.stringify(favs));
  } catch {
    /* ignore quota errors */
  }
}

// 待迁移数据：仅当前浏览器的游客态收藏（GUEST_KEY），按 id 去重。
// ⚠️ 不再迁移 LEGACY_KEY（旧版全局收藏 'hotspot-favorites'）：
// 旧版收藏写入的是跨用户共享的全局 key，无法归属到单一登录用户；
// 若自动迁移给任意登录账号，新建账号会"继承"他人收藏（串号问题）。
// 如需导入历史收藏，应提供明确的用户主动操作，而非登录即迁移。
function collectMigratable() {
  const merged = loadGuestFavorites();
  const seen = new Set();
  return merged.filter((f) => {
    const id = f && (f.id || f.url_norm || f.url);
    if (!id || seen.has(id)) return false;
    seen.add(id);
    return true;
  });
}

function clearMigrationSources() {
  try {
    // 仅清除已成功迁移的游客收藏，保留 LEGACY_KEY 不被误删
    // （其数据不再自动迁移，见 collectMigratable 说明）。
    localStorage.removeItem(GUEST_KEY);
  } catch {
    /* ignore */
  }
}

function resolveTypeAndPlatform(item) {
  // 通过 platform_id 判断（文章详情页 / RSS 列表传过来的数据）。
  // 优先于 platform_name，确保「带有 feed 名称的 RSS 文章」仍归类为 rss 而非 hotspot。
  const pid = (item.platform_id || '').toLowerCase();
  if (pid) {
    if (pid.includes('wechat') || pid.includes('mp-')) {
      return { type: 'wechat', platform: item.platform_name || PLATFORM_LABELS[pid] || '微信公众号' };
    }
    if (HOTSPOT_PLATFORM_IDS.has(pid)) {
      return { type: 'hotspot', platform: item.platform_name || PLATFORM_LABELS[pid] || item.platform_id };
    }
    if (pid === 'rss' || pid.includes('rss')) {
      // 优先使用具体订阅源名称（如「36氪」「少数派」），否则回退到 RSS。
      return { type: 'rss', platform: item.platform_name || 'RSS' };
    }
  }

  // 显式声明 type=wechat（历史数据兼容）
  if (item.platform === 'wechat') {
    return { type: 'wechat', platform: item.platform_name || '微信公众号' };
  }

  // 仅有 platform_name（热榜页传过来的数据）
  if (item.platform_name) {
    return { type: 'hotspot', platform: item.platform_name };
  }

  // 有 content 或 markdown 字段，视为热榜文章（历史数据兼容）
  if (item.platform || item.platform_id) {
    const p = item.platform || item.platform_id;
    return { type: 'hotspot', platform: PLATFORM_LABELS[p.toLowerCase()] || p };
  }

  // 无法判断，默认文章
  return { type: 'article', platform: item.platform || '未知平台' };
}

// 将内部 favorite 对象转换为后端收藏接口请求体
function toPayload(fav) {
  return {
    item_type: fav.type,
    item_id: String(fav.id),
    title: fav.title ?? null,
    url: fav.url || fav.url_norm || null,
    cover: fav.cover || null,
    tags: fav.tags || [],
    remark: fav.remark || '',
    payload: fav,
  };
}

export function FavoritesProvider({ children }) {
  const { user } = useAuth();
  const username = user?.username || null;
  const token = getToken();
  // 有 token 即视为登录态：真实身份由后端按 token 解析，
  // 避免 user 尚未加载完成时被误判为游客而把收藏写进本地（会造成跨账号可见）。
  const authed = !!(username || token);
  // 身份指纹：账号或 token 任一变化都要重新加载数据源
  const identity = username || (token ? `token:${token.slice(0, 12)}` : 'guest');

  // 初始值恒为空：数据源在确定身份后由下方 effect 决定，
  // 绝不让本地残留数据在登录态下被展示。
  const [favorites, setFavorites] = useState([]);
  const [loading, setLoading] = useState(false);
  // 请求序号：身份切换后丢弃旧请求结果，防止竞态回填上一个用户的收藏
  const reqSeq = useRef(0);

  useEffect(() => {
    const seq = ++reqSeq.current;

    // 身份切换第一步：立即清空，确保任何情况下都不会看到上一身份的收藏
    setFavorites([]);

    if (!authed) {
      setFavorites(loadGuestFavorites());
      setLoading(false);
      return;
    }

    (async () => {
      setLoading(true);
      try {
        // 游客/历史本地收藏 → 当前账号（幂等 upsert），成功后清空本地来源
        const pending = collectMigratable();
        if (pending.length > 0) {
          try {
            await api.post('/favorites/batch', { items: pending.map(toPayload) });
            clearMigrationSources();
          } catch (e) {
            console.warn('[Favorites] 本地收藏迁移失败，保留本地数据待下次重试:', e);
          }
        }

        const res = await api.get('/favorites');
        if (seq !== reqSeq.current) return; // 身份已变，丢弃过期响应
        setFavorites(res && res.success ? res.data || [] : []);
      } catch (e) {
        if (seq !== reqSeq.current) return;
        // 失败时保持为空：宁可不显示，也不能回退到本地数据（否则会跨账号串号）
        console.error('[Favorites] 拉取云端收藏失败:', e);
        setFavorites([]);
        message.error('收藏加载失败，请刷新重试');
      } finally {
        if (seq === reqSeq.current) setLoading(false);
      }
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [identity]);

  // 按 id / url / url_norm 定位收藏项（用于取 type 与精确删除）
  const findById = (id) =>
    favorites.find((f) => f.id === id || f.url === id || f.url_norm === id);

  // 添加收藏（支持标签和备注）
  // opts.silent=true 时抑制内部 toast，交由调用方统一提示（用于批量收藏场景）
  const addFavorite = (item, tags = [], remark = '', opts = {}) => {
    const { type, platform } = resolveTypeAndPlatform(item);
    const newFavorite = {
      ...item,
      id: item.id || item.url_norm || item.url,
      title: item.title || item.title_snapshot,
      type,
      platform,
      platform_id: item.platform_id,
      content: item.content || item.markdown,
      tags,
      remark,
      addedAt: new Date().toISOString(),
      url_norm: item.url_norm,
      url: item.url_norm || item.url,
    };

    const exists = favorites.some((fav) => fav.id === newFavorite.id);
    if (exists) {
      if (!opts.silent) message.warning('该内容已收藏');
      return false;
    }

    // 乐观更新
    setFavorites((prev) => [newFavorite, ...prev.filter((f) => f.id !== newFavorite.id)]);
    if (!opts.silent) message.success('收藏成功');

    if (authed) {
      api
        .post('/favorites', toPayload(newFavorite))
        .then((res) => {
          if (res && res.success) {
            // 用服务端返回（含 addedAt）替换乐观项
            setFavorites((prev) =>
              prev.map((f) => (f.id === newFavorite.id ? res.data : f)),
            );
          }
        })
        .catch((e) => {
          console.error('[Favorites] 收藏同步失败:', e);
          message.error('收藏同步失败，请稍后重试');
        });
    } else {
      persistGuest([newFavorite, ...favorites.filter((f) => f.id !== newFavorite.id)]);
    }
    return true;
  };

  // 收藏正文片段（clip）：从正文中摘录的文字，作为「素材片段」存入素材中心
  const addClip = ({ sourceUrl, sourceTitle, excerpt, tags = [], remark = '' }) => {
    const clean = (excerpt || '').trim();
    if (!clean) {
      message.warning('请先选中正文文字');
      return false;
    }
    const id = `clip-${hashStr(sourceUrl || 'x')}-${hashStr(clean)}`;
    const exists = favorites.some((fav) => fav.id === id);
    if (exists) {
      message.warning('该片段已收藏');
      return false;
    }
    const newClip = {
      id,
      type: 'clip',
      platform: '素材片段',
      title: clean.length > 40 ? `${clean.slice(0, 40)}…` : clean,
      content: clean,
      excerpt: clean,
      sourceUrl,
      sourceTitle,
      tags,
      remark,
      addedAt: new Date().toISOString(),
      url: sourceUrl,
      url_norm: sourceUrl,
    };
    setFavorites((prev) => [newClip, ...prev]);
    message.success('片段已收藏到素材中心');

    if (authed) {
      api
        .post('/favorites', toPayload(newClip))
        .then((res) => {
          if (res && res.success) {
            setFavorites((prev) => prev.map((f) => (f.id === id ? res.data : f)));
          }
        })
        .catch((e) => {
          console.error('[Favorites] 片段收藏同步失败:', e);
          message.error('收藏同步失败，请稍后重试');
        });
    } else {
      persistGuest([newClip, ...favorites]);
    }
    return true;
  };

  // 移除收藏
  const removeFavorite = (id) => {
    const target = findById(id);
    if (!target) return;
    setFavorites((prev) => prev.filter((fav) => fav.id !== target.id));
    message.success('已取消收藏');

    if (authed) {
      api
        .delete(`/favorites/${encodeURIComponent(target.type)}/${encodeURIComponent(target.id)}`)
        .catch((e) => {
          console.error('[Favorites] 取消收藏同步失败:', e);
          message.error('取消收藏同步失败，请稍后重试');
        });
    } else {
      persistGuest(favorites.filter((fav) => fav.id !== target.id));
    }
  };

  // 撤销删除：把被删对象按原索引精确还原（越界则插到队首）
  const restoreFavorite = (item, index) => {
    if (!item) return;
    const next = [...favorites];
    const idx =
      typeof index === 'number' && index >= 0 && index <= next.length ? index : 0;
    next.splice(idx, 0, item);
    setFavorites(next);
    if (authed) {
      api
        .post('/favorites', toPayload(item))
        .catch((e) => console.error('[Favorites] 恢复收藏同步失败:', e));
    } else {
      persistGuest(next);
    }
  };

  // 检查是否已收藏
  const isFavorite = (id) => {
    return favorites.some((fav) => fav.id === id || fav.url === id || fav.url_norm === id);
  };

  // 更新收藏备注
  const updateRemark = (id, remark) => {
    const target = findById(id);
    if (!target) return;
    setFavorites((prev) => prev.map((fav) => (fav.id === target.id ? { ...fav, remark } : fav)));
    message.success('备注已更新');

    if (authed) {
      api
        .put(`/favorites/${encodeURIComponent(target.type)}/${encodeURIComponent(target.id)}`, {
          remark,
        })
        .catch((e) => console.error('[Favorites] 备注同步失败:', e));
    } else {
      persistGuest(favorites.map((fav) => (fav.id === target.id ? { ...fav, remark } : fav)));
    }
  };

  // 更新收藏标签
  const updateTags = (id, tags) => {
    const target = findById(id);
    if (!target) return;
    setFavorites((prev) => prev.map((fav) => (fav.id === target.id ? { ...fav, tags } : fav)));
    message.success('标签已更新');

    if (authed) {
      api
        .put(`/favorites/${encodeURIComponent(target.type)}/${encodeURIComponent(target.id)}`, {
          tags,
        })
        .catch((e) => console.error('[Favorites] 标签同步失败:', e));
    } else {
      persistGuest(favorites.map((fav) => (fav.id === target.id ? { ...fav, tags } : fav)));
    }
  };

  const value = useMemo(
    () => ({
      favorites,
      loading,
      addFavorite,
      addClip,
      removeFavorite,
      restoreFavorite,
      isFavorite,
      updateRemark,
      updateTags,
    }),
    [favorites, loading],
  );

  return <FavoritesContext.Provider value={value}>{children}</FavoritesContext.Provider>;
}

export function useFavorites() {
  const ctx = useContext(FavoritesContext);
  if (!ctx) throw new Error('useFavorites must be used within FavoritesProvider');
  return ctx;
}
