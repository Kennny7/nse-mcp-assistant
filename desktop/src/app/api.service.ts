import { Injectable, computed, signal } from '@angular/core';
import {
  AskRequest,
  AskResponse,
  AuditRecord,
  EvalQuestionsResponse,
  EvalRun,
  HealthResponse,
  ReadyResponse,
  RuntimeConfig,
  ServiceLinks,
} from './models';

const STORAGE_API_KEY = 'nse_api_base_url';

@Injectable({ providedIn: 'root' })
export class ApiService {
  readonly apiBaseUrl = signal<string>('http://localhost:8000');
  readonly runtimeLinks = signal<ServiceLinks>({
    api_docs: 'http://localhost:8000/docs',
    api_metrics: 'http://localhost:8000/metrics',
    proxy: 'http://localhost:8080',
    grafana: 'http://localhost:3000/d/nse-mcp-assistant-overview',
    grafana_explore_loki: 'http://localhost:3000/explore',
    prometheus: 'http://localhost:9090',
    tempo: 'http://localhost:3200/ready',
    loki: 'http://localhost:3100/ready',
  });
  readonly health = signal<HealthResponse | null>(null);
  readonly ready = signal<ReadyResponse | null>(null);
  readonly online = signal<boolean>(false);
  readonly lastError = signal<string | null>(null);
  readonly checking = signal<boolean>(false);

  readonly totalMcpTools = computed(() =>
    (this.health()?.mcp_servers ?? []).reduce((sum, s) => sum + s.tool_count, 0),
  );

  readonly primaryDataMode = computed(() => {
    const servers = this.health()?.mcp_servers ?? [];
    if (servers.some((s) => s.status === 'replay')) return 'replay_fixture';
    if (servers.some((s) => s.status === 'ok')) return 'live_mcp';
    return 'offline';
  });

  async init(): Promise<void> {
    let base = 'http://localhost:8000';
    try {
      const cfgResp = await fetch('/runtime-config.json', { cache: 'no-store' });
      if (cfgResp.ok) {
        const cfg = (await cfgResp.json()) as RuntimeConfig;
        if (cfg.apiBaseUrl) base = cfg.apiBaseUrl.replace(/\/+$/, '');
        this.runtimeLinks.set({
          api_docs: `${base}/docs`,
          api_metrics: `${base}/metrics`,
          proxy: cfg.proxyUrl || 'http://localhost:8080',
          grafana: cfg.grafanaUrl || 'http://localhost:3000/d/nse-mcp-assistant-overview',
          grafana_explore_loki: cfg.lokiUrl || 'http://localhost:3000/explore',
          prometheus: cfg.promUrl || 'http://localhost:9090',
          tempo: cfg.tempoUrl || 'http://localhost:3200/ready',
          loki: cfg.lokiUrl
            ? cfg.lokiUrl.replace(/\/explore$/, '').replace(':3000', ':3100') + '/ready'
            : 'http://localhost:3100/ready',
        });
      }
    } catch {
      // Default localhost ports remain active when runtime-config.json is absent.
    }

    try {
      const saved = localStorage.getItem(STORAGE_API_KEY);
      if (saved && saved.trim()) base = saved.trim().replace(/\/+$/, '');
    } catch {
      // Ignore storage access errors.
    }

    this.apiBaseUrl.set(base);
    await this.refreshStatus();
  }

  setApiBaseUrl(url: string): void {
    const cleaned = url.trim().replace(/\/+$/, '') || 'http://localhost:8000';
    this.apiBaseUrl.set(cleaned);
    try {
      localStorage.setItem(STORAGE_API_KEY, cleaned);
    } catch {
      // Ignore storage access errors.
    }
  }

  async refreshStatus(): Promise<void> {
    this.checking.set(true);
    const base = this.apiBaseUrl();
    try {
      const [hResp, rResp, lResp] = await Promise.all([
        fetch(`${base}/healthz`),
        fetch(`${base}/readyz`).catch(() => null),
        fetch(`${base}/config/links`).catch(() => null),
      ]);
      if (!hResp.ok) throw new Error(`HTTP ${hResp.status} from /healthz`);
      const h = (await hResp.json()) as HealthResponse;
      this.health.set(h);
      this.online.set(true);
      this.lastError.set(null);

      if (rResp) {
        this.ready.set((await rResp.json()) as ReadyResponse);
      }
      if (lResp && lResp.ok) {
        const serverLinks = (await lResp.json()) as ServiceLinks;
        this.runtimeLinks.update((cur) => ({ ...cur, ...serverLinks }));
      }
    } catch (err) {
      this.online.set(false);
      this.health.set(null);
      this.lastError.set(err instanceof Error ? err.message : 'API unreachable');
    } finally {
      this.checking.set(false);
    }
  }

  async ask(payload: AskRequest): Promise<AskResponse> {
    const resp = await fetch(`${this.apiBaseUrl()}/ask`, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify(payload),
    });
    if (!resp.ok) {
      const detail = await resp.text();
      throw new Error(`API ${resp.status}: ${detail || resp.statusText}`);
    }
    return (await resp.json()) as AskResponse;
  }

  async getAudit(requestId: string): Promise<AuditRecord> {
    const resp = await fetch(`${this.apiBaseUrl()}/audit/${encodeURIComponent(requestId)}`);
    if (!resp.ok) throw new Error(`Audit lookup failed (HTTP ${resp.status})`);
    return (await resp.json()) as AuditRecord;
  }

  async getEvalQuestions(category?: string): Promise<EvalQuestionsResponse> {
    const qs = category && category !== 'all' ? `?category=${encodeURIComponent(category)}` : '';
    const resp = await fetch(`${this.apiBaseUrl()}/eval/questions${qs}`);
    if (!resp.ok) throw new Error(`Failed to load questions (HTTP ${resp.status})`);
    return (await resp.json()) as EvalQuestionsResponse;
  }

  async getEvalResults(): Promise<EvalRun[]> {
    const resp = await fetch(`${this.apiBaseUrl()}/eval/results`);
    if (!resp.ok) throw new Error(`Failed to load evaluation runs (HTTP ${resp.status})`);
    const data = (await resp.json()) as { runs: EvalRun[] };
    return data.runs ?? [];
  }
}
