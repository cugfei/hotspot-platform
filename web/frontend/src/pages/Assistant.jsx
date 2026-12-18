import { useState, useEffect, useRef, useCallback } from 'react';
import { useNavigate } from 'react-router-dom';
import { useOpenArticle } from '../hooks/useOpenArticle';
import {
  Input,
  Button,
  Spin,
  message,
  Tooltip,
  Modal,
} from 'antd';
import {
  Send,
  Square,
  Trash2,
  Bot,
  User,
  Copy,
  Check,
  RefreshCw,
  Menu,
  BookOpen,
  ArrowRight,
} from 'lucide-react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import QuickActions from '../components/assistant/QuickActions';
import PersistentHints from '../components/assistant/PersistentHints';
import Sidebar from '../components/assistant/Sidebar';
import api from '../services/api';
import { getAgentPublic } from '../services/config';
import './Assistant.css';

const { TextArea } = Input;

// ========== 页面状态快照（用于跳出页面/返回时无缝还原） ==========
// 场景：在智能助手页点击文章跳转至详情页，点返回时须还原跳转前的
// 滚动位置、输入框内容、已展开的交互组件、侧边栏状态等，避免数据丢失。
const ASSISTANT_STATE_KEY = 'assistant_page_state_v1';

// 共享的 ReactMarkdown 链接渲染：所有站内/外部链接统一跳热点平台正文，
// 不直接打开原网站。外部 http(s) 链接以 url 作为可解析文章标识跳 /articles/:id。
const markdownLinkComponents = (openArticle, navigate) => ({
  a({ href, children, ...props }) {
    const isArticleLink = href && href.startsWith('/articles/');
    const isInternalLink = href && (href.startsWith('/hotspots') || href.startsWith('/'));
    if (isArticleLink) {
      return (
        <a
          href={href}
          onClick={(e) => {
            e.preventDefault();
            openArticle({ id: decodeURIComponent(href.slice('/articles/'.length)) });
          }}
          style={{ color: '#6366f1', textDecoration: 'none' }}
          {...props}
        >
          {children}
        </a>
      );
    }
    if (isInternalLink) {
      return (
        <a
          href={href}
          onClick={(e) => { e.preventDefault(); navigate(href); }}
          style={{ color: '#6366f1', textDecoration: 'none' }}
          {...props}
        >
          {children}
        </a>
      );
    }
    // 外部链接（原网站 URL）统一改写为站内文章正文跳转，避免跳转到原网站。
    const isExternalHttp = href && /^https?:\/\//i.test(href);
    if (isExternalHttp) {
      return (
        <a
          href={href}
          onClick={(e) => {
            e.preventDefault();
            openArticle({ id: href });
          }}
          style={{ color: '#6366f1', textDecoration: 'none' }}
          {...props}
        >
          {children}
        </a>
      );
    }
    return (
      <a href={href} target="_blank" rel="noopener noreferrer" {...props}>
        {children}
      </a>
    );
  },
});

// 模块级缓存：内存中最快，避免频繁序列化；作为实时兜底。
let pageStateCache = null;
// 节流标志：避免高频写入 sessionStorage 造成卡顿。
let persistScheduled = false;

function readAssistantState() {
  if (pageStateCache) return pageStateCache;
  try {
    const raw = sessionStorage.getItem(ASSISTANT_STATE_KEY);
    if (raw) pageStateCache = JSON.parse(raw);
  } catch (e) {
    pageStateCache = null;
  }
  return pageStateCache;
}

function writeAssistantState(state) {
  pageStateCache = { ...(pageStateCache || {}), ...state };
  if (persistScheduled) return;
  persistScheduled = true;
  // 节流写入 sessionStorage（用于关闭/重开标签页后的还原）。
  setTimeout(() => {
    persistScheduled = false;
    try {
      sessionStorage.setItem(ASSISTANT_STATE_KEY, JSON.stringify(pageStateCache));
    } catch (e) {
      // 存储配额超限时静默忽略，内存缓存仍可保障本次会话还原。
    }
  }, 400);
}

function clearAssistantState() {
  pageStateCache = null;
  try {
    sessionStorage.removeItem(ASSISTANT_STATE_KEY);
  } catch (e) { /* noop */ }
}

/**
 * 智能助手页面 - 现代AI对话界面（DeepSeek/豆包风格）
 */
const Assistant = () => {
  // ========== 状态定义 ==========
  const navigate = useNavigate();
  const openArticle = useOpenArticle();

  // 从状态快照恢复（从文章详情等页面返回时无缝还原）
  const savedState = readAssistantState() || {};
  const [messages, setMessages] = useState(() => savedState.messages || []);
  const [inputValue, setInputValue] = useState(() => savedState.inputValue || '');
  const [sidebarCollapsed, setSidebarCollapsed] = useState(() =>
    savedState.sidebarCollapsed != null ? savedState.sidebarCollapsed : false
  );
  const [restoredScrollTop, setRestoredScrollTop] = useState(
    savedState.scrollTop != null ? savedState.scrollTop : 0
  );
  const [loading, setLoading] = useState(false);
  const [streamingContent, setStreamingContent] = useState('');
  const [isStreaming, setIsStreaming] = useState(false);
  const [sessionId, setSessionId] = useState(() => {
    if (typeof window !== 'undefined') {
      return (
        savedState.sessionId ||
        localStorage.getItem('assistant_session_id') ||
        null
      );
    }
    return null;
  });
  const [copiedId, setCopiedId] = useState(null);

  // 智能体（广电采编助手）对外配置：欢迎语 + 写稿辅助示例问题
  const [welcomeMessage, setWelcomeMessage] = useState('');
  const [exampleQuestions, setExampleQuestions] = useState([]);
  // 快捷问答：由后端按各数据源真实可用性过滤后下发，避免文案与数据脱节
  const [quickActionList, setQuickActionList] = useState([]);
  const [kbDataStatus, setKbDataStatus] = useState(null);

  const [sessions, setSessions] = useState([]);

  const messagesEndRef = useRef(null);
  const messagesContainerRef = useRef(null);
  const inputRef = useRef(null);
  const currentSessionIdRef = useRef(sessionId);
  const messageIdCounter = useRef(0);
  const lastSessionsLoadTime = useRef(0); // 防抖：记录上次loadSessions调用时间
  const isRestoringRef = useRef(true); // 首次挂载正在恢复滚动位置，期间抑制自动滚到底部

  // ========== 核心方法 ==========

  /** 加载历史记录 */
  const loadHistory = useCallback(async (sid) => {
    try {
      const response = await api.get('/assistant/history', {
        params: { session_id: sid, limit: 50 },
      });
      if (response.success && response.data) {
        setMessages(response.data.items || []);
      }
    } catch (error) {
      console.error('加载历史记录失败:', error);
    }
  }, []);

  /** 加载会话列表（带防抖，1秒内不重复请求） */
  const loadSessions = useCallback(async () => {
    const now = Date.now();
    if (now - lastSessionsLoadTime.current < 1000) return; // 1秒防抖
    lastSessionsLoadTime.current = now;
    try {
      const response = await api.get('/assistant/sessions', { params: { limit: 50 } });
      if (response.success && response.data) {
        setSessions(response.data.items || []);
      }
    } catch (error) {
      console.error('加载会话列表失败:', error);
    }
  }, []);

  /** 切换会话 */
  const handleSwitchSession = useCallback((session) => {
    setSessionId(session.id);
    localStorage.setItem('assistant_session_id', session.id);
    currentSessionIdRef.current = session.id;
    setMessages([]);
    loadHistory(session.id);
  }, [loadHistory]);

  /** 新建对话 */
  const handleNewChat = useCallback(() => {
    const newSessionId = `sess_${Date.now()}_${Math.random().toString(36).substr(2, 9)}`;
    localStorage.setItem('assistant_session_id', newSessionId);
    currentSessionIdRef.current = newSessionId;
    setSessionId(newSessionId);
    setMessages([]);
    setStreamingContent('');
    setIsStreaming(false);
    setLoading(false);
    setInputValue('');
    clearAssistantState(); // 新建对话为全新状态，清除跳转前的页面快照
    message.success('已新建对话');
    setTimeout(() => {
      if (inputRef.current) inputRef.current.focus();
    }, 100);
  }, []);

  /** 删除单个会话 */
  const handleDeleteSession = useCallback(async (sessionToDeleteId) => {
    try {
      await api.delete(`/assistant/sessions/${sessionToDeleteId}`);
      setSessions((prev) => prev.filter((s) => s.id !== sessionToDeleteId));
      if (sessionToDeleteId === currentSessionIdRef.current) {
        const remaining = sessions.filter((s) => s.id !== sessionToDeleteId);
        if (remaining.length > 0) {
          handleSwitchSession(remaining[0]);
        } else {
          handleNewChat();
        }
      }
      message.success('会话已删除');
    } catch (error) {
      console.error('删除会话失败:', error);
      message.error('删除失败');
    }
  }, [sessions, handleSwitchSession]);

  /** 批量删除会话 */
  const handleBatchDeleteSessions = useCallback(async (ids) => {
    try {
      const response = await api.post('/assistant/sessions/batch-delete', {
        session_ids: ids,
      });
      const deletedCount = response?.data?.deleted_count ?? ids.length;
      setSessions((prev) => prev.filter((s) => !ids.includes(s.id)));
      // 若当前会话被删除，切换到剩余会话或新建
      if (ids.includes(currentSessionIdRef.current)) {
        const remaining = sessions.filter((s) => !ids.includes(s.id));
        if (remaining.length > 0) {
          handleSwitchSession(remaining[0]);
        } else {
          handleNewChat();
        }
      }
      message.success(`已删除 ${deletedCount} 个会话`);
    } catch (error) {
      console.error('批量删除会话失败:', error);
      message.error('批量删除失败');
      throw error;
    }
  }, [sessions, handleSwitchSession, handleNewChat]);

  /** 滚动到底部 */
  const scrollToBottom = useCallback(() => {
    setTimeout(() => {
      if (messagesEndRef.current) {
        messagesEndRef.current.scrollIntoView({ behavior: 'smooth', block: 'end' });
      }
    }, 50);
  }, []);

  // ========== 初始化 ==========
  useEffect(() => {
    loadSessions();
    // 从文章详情等页面返回时，快照已含完整消息，跳过重复拉取历史以免覆盖已还原状态。
    if (savedState.messages && savedState.messages.length > 0 && savedState.sessionId === sessionId) {
      setRestoredScrollTop(savedState.scrollTop || 0);
      // 标记恢复完成（等待一帧后放开自动滚动）
      setTimeout(() => { isRestoringRef.current = false; }, 300);
    } else if (sessionId) {
      currentSessionIdRef.current = sessionId;
      const timer = setTimeout(() => loadHistory(sessionId), 0);
      setTimeout(() => { isRestoringRef.current = false; }, 300);
      return () => clearTimeout(timer);
    } else {
      setTimeout(() => { isRestoringRef.current = false; }, 300);
    }
    setTimeout(() => {
      if (inputRef.current) inputRef.current.focus();
    }, 100);
    // 若本次是从文章详情返回（快照来自返回），直接清除返回标记，避免再次误判
    if (pageStateCache && pageStateCache.fromReturn) {
      pageStateCache.fromReturn = false;
    }
  }, [sessionId, loadHistory, loadSessions]); // eslint-disable-line react-hooks/exhaustive-deps

  // 恢复滚动位置：组件挂载并渲染消息后，将滚动容器定位到跳转前位置
  useEffect(() => {
    if (!messagesContainerRef.current) return;
    if (restoredScrollTop > 0) {
      try {
        messagesContainerRef.current.scrollTop = restoredScrollTop;
      } catch (e) { /* noop */ }
    }
  }, [restoredScrollTop]);

  useEffect(() => {
    // 恢复期间（从文章详情返回）不触发自动滚到底部，保留用户原有阅读位置
    if (isRestoringRef.current) return;
    scrollToBottom();
  }, [messages, streamingContent, scrollToBottom]);

  // ========== 状态快照持久化（跳转文章详情页后再返回可无缝还原） ==========
  // 跟随交互状态变化，实时缓存最新页面状态。
  useEffect(() => {
    if (isRestoringRef.current) {
      // 恢复阶段暂不覆盖快照，由恢复 effect 统一处理
      return;
    }
    writeAssistantState({
      messages,
      inputValue,
      sidebarCollapsed,
      sessionId,
      scrollTop: messagesContainerRef.current ? messagesContainerRef.current.scrollTop : restoredScrollTop,
    });
  }, [messages, inputValue, sidebarCollapsed, sessionId]); // eslint-disable-line react-hooks/exhaustive-deps

  // 组件卸载（如跳转至文章详情页）前，强制落盘一次完整快照，确保返回时不丢状态。
  useEffect(() => {
    return () => {
      writeAssistantState({
        messages,
        inputValue,
        sidebarCollapsed,
        sessionId,
        scrollTop: messagesContainerRef.current ? messagesContainerRef.current.scrollTop : restoredScrollTop,
        fromReturn: true,
      });
      // 立即同步落盘（卸载时不再节流）
      try {
        sessionStorage.setItem(ASSISTANT_STATE_KEY, JSON.stringify(pageStateCache));
      } catch (e) { /* noop */ }
    };
  }, [messages, inputValue, sidebarCollapsed, sessionId]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    currentSessionIdRef.current = sessionId;
  }, [sessionId]);

  // 加载智能体公开配置（欢迎语 + 写稿辅助示例问题），无需登录
  useEffect(() => {
    (async () => {
      try {
        const res = await getAgentPublic();
        if (res?.success && res.data) {
          if (res.data.welcome_message) setWelcomeMessage(res.data.welcome_message);
          if (Array.isArray(res.data.example_questions)) {
            setExampleQuestions(res.data.example_questions);
          }
          if (Array.isArray(res.data.actions)) {
            setQuickActionList(res.data.actions);
          }
          if (res.data.data_status) {
            setKbDataStatus(res.data.data_status);
          }
        }
      } catch (e) {
        // 公开端点失败不影响主流程，使用默认文案
        console.error('加载智能体公开配置失败:', e);
      }
    })();
  }, []);

  // 由公开欢迎语派生标题与描述（无数据时回退默认文案）
  const welcomeLines = (welcomeMessage || '')
    .split('\n')
    .map((s) => s.trim())
    .filter(Boolean);
  const welcomeTitle = welcomeLines[0] || '你好，我是广电采编助手';
  const welcomeDesc =
    welcomeLines.slice(1).join('\n') ||
    '我可以帮助你发现热点选题、获取报道角度与内容框架，并检索知识库与实时热榜。';

  // ========== 发送消息 ==========
  const handleSend = async (presetText) => {
    const text = (presetText ?? inputValue).trim();
    if (!text || loading) return;

    setInputValue('');
    messageIdCounter.current += 1;
    const userMessage = {
      id: `user_${messageIdCounter.current}`,
      role: 'user',
      content: text,
      created_at: new Date().toISOString(),
      timestamp: new Date().toISOString(),
    };
    setMessages((prev) => [...prev, userMessage]);
    setLoading(true);
    setIsStreaming(true);
    setStreamingContent('');

    const sidForRequest = currentSessionIdRef.current;
    try {
      await sendStreamMessage(text, sidForRequest);
    } catch (error) {
      console.error('发送消息失败:', error);
      message.error('发送失败，请重试');
      setMessages((prev) => [
        ...prev,
        {
          id: `err_${Date.now()}`,
          role: 'assistant',
          content: '抱歉，处理您的请求时出现了错误。请稍后重试。',
          created_at: new Date().toISOString(),
          timestamp: new Date().toISOString(),
          isError: true,
        },
      ]);
    } finally {
      setLoading(false);
      setIsStreaming(false);
      setStreamingContent('');
      setTimeout(() => {
        if (inputRef.current) inputRef.current.focus();
      }, 100);
    }
  };

  /** 流式消息发送 */
  const sendStreamMessage = async (text, existingSessionId) => {
    let assignedSessionId = existingSessionId;
    let fullContent = '';
    let finalSources = null;
    let streamBroken = false;

    try {
      const token = localStorage.getItem('trendradar_token');
      const userStr = localStorage.getItem('trendradar_user');
      let username = '';
      try {
        if (userStr) {
          const userInfo = JSON.parse(userStr);
          username = userInfo.username || '';
        }
      } catch {
        // ignore
      }

      const response = await fetch('/api/assistant/chat', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...(token ? { 'X-Session-Token': token } : {}),
          ...(username ? { 'X-Username': username } : {}),
        },
        body: JSON.stringify({
          message: text,
          session_id: assignedSessionId,
          stream: true,
        }),
      });

      if (!response.ok) {
        throw new Error(`HTTP error! status: ${response.status}`);
      }

      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = '';

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;

        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split('\n');
        buffer = lines.pop() || '';

        for (const line of lines) {
          // 忽略 SSE 心跳/注释行（如 ": ping"），仅处理 data: 事件
          if (!line.startsWith('data: ')) continue;
          try {
            const data = JSON.parse(line.slice(6));

            if (data.event === 'start' && data.session_id) {
              assignedSessionId = data.session_id;
              currentSessionIdRef.current = data.session_id;
              setSessionId(data.session_id);
              localStorage.setItem('assistant_session_id', data.session_id);
              // 不在此处调用loadSessions，由useEffect(sessionId变化)统一处理
            }

            if (data.event === 'message') {
              if (typeof data.delta === 'string') {
                fullContent += data.delta;
              } else if (typeof data.content === 'string') {
                fullContent = data.content;
              }
              setStreamingContent(fullContent);
            }

            if (data.event === 'done') {
              // 知识库检索来源（来自后端 RAG 检索）
              if (Array.isArray(data.sources) && data.sources.length > 0) {
                finalSources = data.sources;
              }
            }
          } catch {
            // ignore parse errors
          }
        }
      }
    } catch (error) {
      // 读流中断（网络抖动 / 代理超时等）：先记录，流结束后尽量保留已收到内容
      streamBroken = true;
      console.error('流式请求中断:', error);
    }

    // 流正常结束或中断后：若已收到部分内容，仍渲染，避免一次抖动就丢失结果
    if (fullContent || finalSources) {
      messageIdCounter.current += 1;
      const assistantMessage = {
        id: `assistant_${messageIdCounter.current}`,
        role: 'assistant',
        content: fullContent,
        sources: finalSources,
        created_at: new Date().toISOString(),
        timestamp: new Date().toISOString(),
      };
      setMessages((prev) => [...prev, assistantMessage]);
      if (streamBroken) {
        message.warning('连接中断，已显示已接收的部分内容');
      }
      return;
    }

    // 完全无内容且流已中断：抛出，交由 handleSend 展示错误兜底
    if (streamBroken) {
      throw new Error('stream interrupted before any content');
    }
  };

  /** 快捷操作选择 */
  const handleQuickActionSelect = (text) => {
    handleSend(text);
  };

  /** 清空对话 */
  const handleClearChat = () => {
    Modal.confirm({
      title: '确认清空',
      content: '确定要清空当前对话的所有历史消息吗？此操作不可撤销。',
      okText: '确认清空',
      cancelText: '取消',
      okButtonProps: { danger: true },
      onOk: async () => {
        setMessages([]);
        setStreamingContent('');
        setIsStreaming(false);
        setLoading(false);

        const currentSid = currentSessionIdRef.current;
        if (currentSid) {
          try {
            await api.post('/assistant/history/clear', { session_id: currentSid });
            message.success('对话已清空');
          } catch (error) {
            console.error('清空历史记录失败:', error);
            message.warning('对话已在本地清空');
          }
        } else {
          message.success('对话已清空');
        }
      },
    });
  };

  /** 复制消息 */
  const handleCopy = async (content, id) => {
    try {
      await navigator.clipboard.writeText(content);
      setCopiedId(id);
      message.success('已复制到剪贴板');
      setTimeout(() => setCopiedId(null), 2000);
    } catch (error) {
      console.error('复制失败:', error);
      message.error('复制失败');
    }
  };

  /** 重新生成回复 */
  const handleRegenerate = async (index) => {
    if (index <= 0) return;
    const userMessage = messages[index - 1];
    if (!userMessage || userMessage.role !== 'user') return;
    setMessages((prev) => prev.slice(0, index - 1));
    setTimeout(() => handleSend(userMessage.content), 100);
  };

  /** 停止生成 */
  const handleStopGeneration = () => {
    setLoading(false);
    setIsStreaming(false);
    if (streamingContent) {
      const partialMessage = {
        id: Date.now(),
        role: 'assistant',
        content: streamingContent + '\n\n*(回复被中断)*',
        created_at: new Date().toISOString(),
        timestamp: new Date().toISOString(),
      };
      setMessages((prev) => [...prev, partialMessage]);
    }
    setStreamingContent('');
    message.info('已停止生成');
  };

  /** 键盘事件 */
  const handleKeyDown = (e) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      handleSend();
    }
  };

  // ========== 渲染方法 ==========

  const renderMessage = (msg, index) => {
    const isUser = msg.role === 'user';
    const isAssistant = msg.role === 'assistant';
    const isError = msg.isError;

    return (
      <div
        key={msg.id}
        className={`message-item ${isUser ? 'message-user' : ''} ${isAssistant ? 'message-assistant' : ''} ${isError ? 'message-error' : ''}`}
      >
        <div className="message-avatar">
          {isUser ? <User size={18} /> : <Bot size={18} />}
        </div>
        <div className="message-body">
          <div className={`message-content ${isUser ? 'content-user' : 'content-assistant'}`}>
            {isAssistant ? (
              <ReactMarkdown
                remarkPlugins={[remarkGfm]}
                components={{
                  ...markdownLinkComponents(openArticle, navigate),
                  code({ inline, className, children, ...props }) {
                    const match = /language-(\w+)/.exec(className || '');
                    const language = match ? match[1] : '';
                    if (!inline && language) {
                      return (
                        <code className={className} {...props}>
                          {children}
                        </code>
                      );
                    }
                    return (
                      <code className={className} {...props}>
                        {children}
                      </code>
                    );
                  },
                }}
              >
                {msg.content}
              </ReactMarkdown>
            ) : (
              <p>{msg.content}</p>
            )}
          </div>

          {isAssistant && Array.isArray(msg.sources) && msg.sources.length > 0 && (
            <div className="kb-sources">
              <div className="kb-sources-header">
                <BookOpen size={14} />
                <span>参考来源</span>
                <span className="kb-sources-count">{msg.sources.length}</span>
              </div>
              <ul className="kb-sources-list">
                {msg.sources.map((s, i) => {
                  // 参考来源一律跳站内 /articles/:id 详情页（产品需求：统一站内跳转）。
                  // 后端已把 source.id 统一为可解析形态：wechat-<aid> / rss-<aid> / 平台 url；
                  // useOpenArticle 钩子已支持这三类路由解析。id 为空（如纯外链热榜且无
                  // 站内 news id 映射）时渲染为不可点，避免跳到空白详情页。
                  const detailId = s.id || '';
                  const hasDetail = !!detailId;
                  return (
                    <li
                      key={s.id || s.url || `src-${i}`}
                      className="kb-source-item"
                    >
                      <a
                        href={hasDetail ? `/articles/${encodeURIComponent(detailId)}` : undefined}
                        onClick={
                          hasDetail
                            ? (e) => {
                                e.preventDefault();
                                openArticle({ id: detailId, title: s.title, platform: s.source });
                              }
                            : undefined
                        }
                        className="kb-source-link"
                        style={
                          hasDetail
                            ? { cursor: 'pointer' }
                            : {
                                cursor: 'default',
                                textDecoration: 'none',
                                color: 'inherit',
                                pointerEvents: 'none',
                              }
                        }
                      >
                        <span className="kb-source-index">{s.heat_rank ?? i + 1}</span>
                        <span className="kb-source-main">
                          <span className="kb-source-title">
                            {s.title || s.source || '未知来源'}
                          </span>
                          {(s.source || s.date) && (
                            <span className="kb-source-meta">
                              {[s.source, s.date].filter(Boolean).join(' · ')}
                            </span>
                          )}
                        </span>
                        {hasDetail && (
                          <span className="kb-source-action" title="查看文章详情">
                            <ArrowRight size={13} />
                          </span>
                        )}
                      </a>
                    </li>
                  );
                })}
              </ul>
            </div>
          )}

          {isAssistant && !isError && (
            <div className="message-actions">
              <Tooltip title="复制">
                <button className="action-btn" onClick={() => handleCopy(msg.content, msg.id)}>
                  {copiedId === msg.id ? <Check size={14} /> : <Copy size={14} />}
                </button>
              </Tooltip>
              <Tooltip title="重新生成">
                <button className="action-btn" onClick={() => handleRegenerate(index)}>
                  <RefreshCw size={14} />
                </button>
              </Tooltip>
            </div>
          )}
        </div>
      </div>
    );
  };

  // ========== 主渲染 ==========
  return (
    <div className={`assistant-page ${sidebarCollapsed ? 'sidebar-collapsed' : ''}`}>
      {/* 侧边栏 */}
      <Sidebar
        sessions={sessions}
        activeSessionId={sessionId}
        onSessionSelect={handleSwitchSession}
        onNewChat={handleNewChat}
        onDeleteSession={handleDeleteSession}
        onBatchDeleteSessions={handleBatchDeleteSessions}
        collapsed={sidebarCollapsed}
        onToggleCollapse={() => setSidebarCollapsed(!sidebarCollapsed)}
      />

      {/* 主聊天区域 */}
      <div className="chat-area">
        {/* 聊天头部 */}
        <div className="chat-header">
          <div className="chat-header-left">
            <button
              className="sidebar-toggle-btn"
              onClick={() => setSidebarCollapsed(!sidebarCollapsed)}
              title={sidebarCollapsed ? '展开侧边栏' : '收起侧边栏'}
            >
              <Menu size={20} />
            </button>
            <h2 className="chat-title">智能助手</h2>
          </div>
          <div className="chat-header-right">
            <Tooltip title="清空当前对话">
              <Button
                type="text"
                icon={<Trash2 size={16} />}
                onClick={handleClearChat}
                disabled={messages.length === 0}
                className="header-action-btn"
              />
            </Tooltip>
          </div>
        </div>

        {/* 消息区域 */}
        <div
          className="messages-container"
          ref={messagesContainerRef}
          onScroll={(e) => {
            if (!isRestoringRef.current && e.currentTarget) {
              writeAssistantState({ scrollTop: e.currentTarget.scrollTop });
            }
          }}
        >
          <div className="messages-list">
            {messages.length === 0 && !isStreaming ? (
              /* 空状态 */
              <div className="welcome-section">
                <div className="welcome-icon">
                  <Bot size={48} />
                </div>
                <h2 className="welcome-title">{welcomeTitle}</h2>
                <p className="welcome-description" style={{ whiteSpace: 'pre-line' }}>
                  {welcomeDesc}
                </p>
                <QuickActions
                  onSelect={handleQuickActionSelect}
                  writingExamples={exampleQuestions}
                  quickActions={quickActionList}
                  dataStatus={kbDataStatus}
                />
              </div>
            ) : (
              <>
                {/* 对话中常驻提示：开始提问后仍可见「可以怎样问」 */}
                <PersistentHints
                  onSelect={handleQuickActionSelect}
                  writingExamples={exampleQuestions}
                  quickActions={quickActionList}
                  dataStatus={kbDataStatus}
                />

                {/* 历史消息 */}
                {messages.map((msg, index) => renderMessage(msg, index))}

                {/* 流式输出中的消息 */}
                {isStreaming && streamingContent && (
                  <div className="message-item message-assistant streaming">
                    <div className="message-avatar">
                      <Bot size={18} />
                    </div>
                    <div className="message-body">
                      <div className="message-content content-assistant">
                        <ReactMarkdown
                          remarkPlugins={[remarkGfm]}
                          components={markdownLinkComponents(openArticle, navigate)}
                        >
                          {streamingContent}
                        </ReactMarkdown>
                        <span className="cursor-blink" />
                      </div>
                    </div>
                  </div>
                )}

                {/* 加载指示器 */}
                {loading && !streamingContent && (
                  <div className="message-item message-assistant loading">
                    <div className="message-avatar">
                      <Bot size={18} />
                    </div>
                    <div className="message-body">
                      <div className="loading-indicator">
                        <Spin size="small" />
                        <span>思考中...</span>
                      </div>
                    </div>
                  </div>
                )}
              </>
            )}

            {/* 滚动锚点 */}
            <div ref={messagesEndRef} />
          </div>
        </div>

        {/* 输入区域 */}
        <div className="input-area">
          {loading && (
            <div className="stop-button-wrapper">
              <Button type="primary" danger icon={<Square size={16} />} onClick={handleStopGeneration}>
                停止生成
              </Button>
            </div>
          )}

          <div className="input-container">
            <TextArea
              ref={inputRef}
              value={inputValue}
              onChange={(e) => setInputValue(e.target.value)}
              onKeyDown={handleKeyDown}
              placeholder={
                messages.length === 0
                  ? '输入你的问题，例如："帮我给某个热点一个报道选题角度" 或 "今天最热的10条新闻"'
                  : '继续对话...'
              }
              autoSize={{ minRows: 1, maxRows: 6 }}
              disabled={loading}
              className="chat-input"
            />

            <Button
              type="primary"
              icon={<Send size={18} />}
              onClick={() => handleSend()}
              disabled={!inputValue.trim() || loading}
              className="send-button"
            />
          </div>

          <div className="input-footer">
            <span className="footer-hint">按 Enter 发送 · Shift+Enter 换行 · 可问知识库内容或实时热榜</span>
          </div>
        </div>
      </div>
    </div>
  );
};

export default Assistant;
