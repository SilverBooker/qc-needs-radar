import {
  App,
  applyDocumentTheme,
  applyHostStyleVariables,
} from '@modelcontextprotocol/ext-apps';
import type { DashboardState } from './types';

declare global {
  interface Window {
    __QC_WEB_BRIDGE__?: {
      mode: 'web';
      token: string;
    };
  }
}

export type RuntimeMode = 'mcp-app' | 'web';
export type SurfaceMode = 'mcp-app-chat' | 'mcp-app-global' | 'web';

export interface HostAdapter {
  mode: RuntimeMode;
  surface: SurfaceMode;
  canMessageHost: boolean;
  canUpdateContext: boolean;
  callTool: (name: string, args?: Record<string, unknown>) => Promise<Record<string, unknown>>;
  openLink: (url: string) => Promise<void>;
  openWebWorkbench: () => Promise<{ ok: boolean; url?: string; browserOpened?: boolean }>;
  sendToChat: (text: string) => Promise<{ sent: boolean; copied?: boolean; fallbackText?: string }>;
  attachContext: (text: string) => Promise<boolean>;
}

function extractStructured(result: unknown): Record<string, unknown> {
  if (!result || typeof result !== 'object') return {};
  const r = result as Record<string, unknown>;
  if (r.structuredContent && typeof r.structuredContent === 'object') {
    return r.structuredContent as Record<string, unknown>;
  }
  return r;
}

export async function initTransport(handlers: {
  onDashboard: (data: DashboardState, fromToolResult?: boolean) => void;
  onTheme?: (theme: 'light' | 'dark') => void;
  onToolLoading?: (loading: boolean, label?: string) => void;
}): Promise<HostAdapter> {
  const webBridge = window.__QC_WEB_BRIDGE__;

  // Mode B: Localhost 127.0.0.1 Web Fallback (WorkBuddy / CLI / Wide-screen users)
  if (webBridge?.mode === 'web') {
    let savedTheme: 'light' | 'dark' | null = null;
    try {
      const raw = window.localStorage.getItem('qc_needs_radar_theme');
      if (raw === 'light' || raw === 'dark') savedTheme = raw;
    } catch {
      // Ignore storage access errors
    }
    const prefersDark = window.matchMedia?.('(prefers-color-scheme: dark)').matches;
    const initialTheme: 'light' | 'dark' = savedTheme || (prefersDark ? 'dark' : 'light');
    document.documentElement.setAttribute('data-theme', initialTheme);
    handlers.onTheme?.(initialTheme);

    const callTool = async (name: string, args: Record<string, unknown> = {}) => {
      const resp = await fetch(`/api/tool/${encodeURIComponent(name)}`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-Workbench-Token': webBridge.token,
        },
        body: JSON.stringify(args),
      });
      const json = await resp.json();
      return extractStructured(json);
    };

    const initial = await callTool('app_get_dashboard', { active_tab: 'radar', auto_seed: true });
    if (initial.app === 'qc-needs-radar') {
      handlers.onDashboard(initial as unknown as DashboardState, false);
    }

    // Auto-sync SQLite state when user switches back to browser after running AI tools in CLI/IDE
    let lastFocusSync = Date.now();
    const syncOnFocus = async () => {
      if (document.visibilityState === 'hidden') return;
      const now = Date.now();
      if (now - lastFocusSync < 2500) return;
      lastFocusSync = now;
      try {
        const fresh = await callTool('app_get_dashboard', { auto_seed: false });
        if (fresh.app === 'qc-needs-radar') {
          handlers.onDashboard(fresh as unknown as DashboardState, false);
        }
      } catch {
        // Ignore background refresh error
      }
    };
    window.addEventListener('focus', syncOnFocus);
    document.addEventListener('visibilitychange', syncOnFocus);

    return {
      mode: 'web',
      surface: 'web',
      canMessageHost: false,
      canUpdateContext: false,
      callTool,
      openLink: async (url: string) => {
        window.open(url, '_blank', 'noopener,noreferrer');
      },
      openWebWorkbench: async () => ({ ok: true, url: window.location.href, browserOpened: true }),
      sendToChat: async (text: string) => {
        try {
          await navigator.clipboard.writeText(text);
          return { sent: false, copied: true };
        } catch {
          return { sent: false, copied: false, fallbackText: text };
        }
      },
      attachContext: async () => false,
    };
  }

  // Mode A: Native SEP-1865 MCP App (Antigravity / Cursor / Claude / ChatGPT / VS Code)
  const app = new App({ name: 'qc-needs-radar', version: '0.1.0' }, {});
  let receivedToolResult = false;

  app.ontoolinput = () => {
    handlers.onToolLoading?.(true, '正在同步最新数据...');
  };

  app.ontoolcancelled = () => {
    handlers.onToolLoading?.(false);
  };

  app.ontoolresult = (result: unknown) => {
    handlers.onToolLoading?.(false);
    const structured = extractStructured(result);
    if (structured.app === 'qc-needs-radar') {
      receivedToolResult = true;
      handlers.onDashboard(structured as unknown as DashboardState, true);
    } else if (structured.dashboard && typeof structured.dashboard === 'object') {
      receivedToolResult = true;
      handlers.onDashboard(structured.dashboard as DashboardState, true);
    }
  };

  app.onhostcontextchanged = (ctx) => {
    if (ctx.theme) {
      applyDocumentTheme(ctx.theme);
      document.documentElement.setAttribute('data-theme', ctx.theme);
      handlers.onTheme?.(ctx.theme);
    }
    if (ctx.styles?.variables) {
      applyHostStyleVariables(ctx.styles.variables);
    }
  };

  await app.connect();

  const ctx = app.getHostContext();
  const theme: 'light' | 'dark' = ctx?.theme === 'dark' ? 'dark' : 'light';
  applyDocumentTheme(theme);
  document.documentElement.setAttribute('data-theme', theme);
  handlers.onTheme?.(theme);
  if (ctx?.styles?.variables) {
    applyHostStyleVariables(ctx.styles.variables);
  }

  const caps = (app.getHostCapabilities?.() || {}) as Record<string, unknown>;
  const canMessageHost = Boolean(caps.message);
  const canUpdateContext = Boolean(caps.updateModelContext);
  const canOpenLinks = Boolean(caps.openLinks);
  const surface: SurfaceMode = canMessageHost || canUpdateContext ? 'mcp-app-chat' : 'mcp-app-global';

  const callTool = async (name: string, args: Record<string, unknown> = {}) => {
    const res = await app.callServerTool({ name, arguments: args });
    return extractStructured(res);
  };

  // Race-safe fallback hydrate (only if host didn't deliver ontoolresult within 650ms)
  setTimeout(async () => {
    if (receivedToolResult) return;
    try {
      const dash = await callTool('app_get_dashboard', { active_tab: 'radar', auto_seed: true });
      if (!receivedToolResult && dash.app === 'qc-needs-radar') {
        handlers.onDashboard(dash as unknown as DashboardState, false);
      }
    } catch {
      // Ignore transient init error
    }
  }, 650);

  return {
    mode: 'mcp-app',
    surface,
    canMessageHost,
    canUpdateContext,
    callTool,
    openLink: async (url: string) => {
      if (canOpenLinks && typeof app.openLink === 'function') {
        await app.openLink({ url });
      } else {
        window.open(url, '_blank', 'noopener,noreferrer');
      }
    },
    openWebWorkbench: async () => {
      try {
        const res = await callTool('app_open_web', { launch_browser: true });
        const url = typeof res.url === 'string' ? res.url : undefined;
        const browserOpened = Boolean(res.browser_opened);
        if (!browserOpened && url) {
          if (canOpenLinks && typeof app.openLink === 'function') {
            await app.openLink({ url });
          } else {
            window.open(url, '_blank', 'noopener,noreferrer');
          }
        }
        return { ok: Boolean(res.ok), url, browserOpened };
      } catch {
        return { ok: false };
      }
    },
    sendToChat: async (text: string) => {
      if (canMessageHost && typeof app.sendMessage === 'function') {
        await app.sendMessage({
          role: 'user',
          content: [{ type: 'text', text }],
        });
        return { sent: true };
      }
      try {
        await navigator.clipboard.writeText(text);
        return { sent: false, copied: true };
      } catch {
        return { sent: false, copied: false, fallbackText: text };
      }
    },
    attachContext: async (text: string) => {
      if (!canUpdateContext || typeof app.updateModelContext !== 'function') return false;
      try {
        await app.updateModelContext({
          content: [{ type: 'text', text }],
        });
        return true;
      } catch {
        return false;
      }
    },
  };
}
