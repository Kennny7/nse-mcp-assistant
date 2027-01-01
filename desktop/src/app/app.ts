import { CommonModule } from '@angular/common';
import {
  Component,
  HostListener,
  OnDestroy,
  OnInit,
  computed,
  inject,
  signal,
} from '@angular/core';
import { ApiService } from './api.service';
import { AssistantViewComponent } from './components/assistant-view.component';
import { ModelsViewComponent } from './components/models-view.component';
import { ServicesViewComponent } from './components/services-view.component';
import { TestModeViewComponent } from './components/test-mode-view.component';
import { TraceTerminalComponent } from './components/trace-terminal.component';
import { AskResponse, ExecutionTraceStep, QueryHistoryItem, ViewId } from './models';

const THEME_STORAGE_KEY = 'color-scheme';

interface NavTab {
  id: ViewId;
  label: string;
}

@Component({
  selector: 'app-root',
  standalone: true,
  imports: [
    CommonModule,
    AssistantViewComponent,
    TestModeViewComponent,
    ModelsViewComponent,
    ServicesViewComponent,
    TraceTerminalComponent,
  ],
  templateUrl: './app.html',
  styleUrl: './app.css',
})
export class App implements OnInit, OnDestroy {
  readonly api = inject(ApiService);

  readonly tabs: NavTab[] = [
    { id: 'assistant', label: 'Assistant' },
    { id: 'test-mode', label: 'Test Mode' },
    { id: 'models', label: 'Models & Safety' },
    { id: 'services', label: 'Services' },
  ];

  readonly activeView = signal<ViewId>('assistant');
  readonly sidebarOpen = signal<boolean>(true);

  readonly terminalOpen = signal<boolean>(true);
  readonly terminalCollapsed = signal<boolean>(false);
  readonly terminalExpanded = signal<boolean>(false);
  readonly terminalHeight = signal<number>(210);

  readonly traceLabel = signal<string>('Execution Trace');
  readonly traceSteps = signal<ExecutionTraceStep[]>([]);
  readonly history = signal<QueryHistoryItem[]>([]);
  readonly selectedHistoryResponse = signal<AskResponse | null>(null);

  readonly storedTheme = signal<'light' | 'dark' | null>(null);
  readonly themeLabel = computed(() => {
    const stored = this.storedTheme();
    return stored ? `Theme: ${stored} (pinned)` : 'Theme: system';
  });

  readonly activeModelLabel = computed(() => {
    const h = this.history()[0]?.response;
    if (h?.model_name) return h.model_name;
    const ep = this.api.health()?.llm_endpoints?.find((e) => e.status === 'healthy');
    return ep ? ep.model : 'deterministic-ready';
  });

  private dragging = false;
  private dragStartY = 0;
  private dragStartHeight = 210;
  private readonly onStorageBound = (ev: StorageEvent) => this.handleStorage(ev);

  ngOnInit(): void {
    if (typeof window !== 'undefined' && window.innerWidth < 900) {
      this.sidebarOpen.set(false);
    }
    this.readStoredTheme();
    window.addEventListener('storage', this.onStorageBound);
    void this.api.init();
  }

  ngOnDestroy(): void {
    window.removeEventListener('storage', this.onStorageBound);
  }

  @HostListener('window:keydown', ['$event'])
  handleGlobalKeys(ev: KeyboardEvent): void {
    if ((ev.ctrlKey || ev.metaKey) && ev.key === '`') {
      ev.preventDefault();
      this.toggleTerminal();
    }
  }

  @HostListener('window:pointermove', ['$event'])
  onPointerMove(ev: PointerEvent): void {
    if (!this.dragging) return;
    const delta = this.dragStartY - ev.clientY;
    const maxH = Math.max(240, Math.floor(window.innerHeight * 0.72));
    const next = Math.min(maxH, Math.max(110, this.dragStartHeight + delta));
    this.terminalHeight.set(next);
    this.terminalExpanded.set(false);
    this.terminalCollapsed.set(false);
  }

  @HostListener('window:pointerup')
  onPointerUp(): void {
    this.dragging = false;
  }

  startResize(ev: PointerEvent): void {
    if (!this.terminalOpen() || this.terminalCollapsed()) return;
    ev.preventDefault();
    this.dragging = true;
    this.dragStartY = ev.clientY;
    this.dragStartHeight = this.terminalHeight();
  }

  selectView(id: ViewId, btn?: HTMLElement | null): void {
    this.activeView.set(id);
    if (btn) {
      btn.scrollIntoView({ block: 'nearest', inline: 'nearest' });
    }
  }

  onTabKeyDown(ev: KeyboardEvent, idx: number): void {
    let targetIdx: number | null = null;
    if (ev.key === 'ArrowRight') targetIdx = (idx + 1) % this.tabs.length;
    else if (ev.key === 'ArrowLeft') targetIdx = (idx - 1 + this.tabs.length) % this.tabs.length;
    else if (ev.key === 'Home') targetIdx = 0;
    else if (ev.key === 'End') targetIdx = this.tabs.length - 1;
    if (targetIdx === null) return;
    ev.preventDefault();
    const tab = this.tabs[targetIdx];
    this.selectView(tab.id);
    const el = document.getElementById(`tab-${tab.id}`);
    el?.focus();
  }

  toggleSidebar(): void {
    this.sidebarOpen.update((v) => !v);
  }

  toggleTerminal(): void {
    if (!this.terminalOpen()) {
      this.terminalOpen.set(true);
      this.terminalCollapsed.set(false);
    } else if (this.terminalCollapsed()) {
      this.terminalCollapsed.set(false);
    } else {
      this.terminalOpen.set(false);
    }
  }

  toggleTerminalCollapse(): void {
    this.terminalCollapsed.update((v) => !v);
    if (this.terminalCollapsed()) this.terminalExpanded.set(false);
  }

  toggleTerminalExpand(): void {
    this.terminalCollapsed.set(false);
    this.terminalExpanded.update((v) => !v);
  }

  closeTerminal(): void {
    this.terminalOpen.set(false);
  }

  onTraceEmitted(payload: { label: string; steps: ExecutionTraceStep[] }): void {
    this.traceLabel.set(payload.label);
    this.traceSteps.set(payload.steps);
    if (!this.terminalOpen()) this.terminalOpen.set(true);
    this.terminalCollapsed.set(false);
  }

  clearTrace(): void {
    this.traceLabel.set('Execution Trace');
    this.traceSteps.set([]);
  }

  onQueryCompleted(resp: AskResponse): void {
    this.selectedHistoryResponse.set(resp);
    const item: QueryHistoryItem = {
      requestId: resp.request_id,
      question: resp.question,
      confidence: resp.confidence,
      dataMode: resp.data_mode,
      latencyMs: resp.latency_ms,
      timestamp: new Date().toLocaleTimeString(),
      response: resp,
    };
    this.history.update((prev) => [item, ...prev.slice(0, 14)]);
  }

  restoreHistory(item: QueryHistoryItem): void {
    this.selectedHistoryResponse.set(item.response);
    this.traceLabel.set(`Trace: ${item.requestId.slice(0, 8)}`);
    this.traceSteps.set(item.response.trace ?? []);
    this.activeView.set('assistant');
  }

  panelHeightPx(): string {
    if (!this.terminalOpen()) return '0px';
    if (this.terminalCollapsed()) return '31px';
    if (this.terminalExpanded()) return '56dvb';
    return `${this.terminalHeight()}px`;
  }

  toggleTheme(): void {
    const osDark = window.matchMedia('(prefers-color-scheme: dark)').matches;
    const systemScheme: 'light' | 'dark' = osDark ? 'dark' : 'light';
    const currentRendered: 'light' | 'dark' = this.storedTheme() ?? systemScheme;
    const target: 'light' | 'dark' = currentRendered === 'dark' ? 'light' : 'dark';

    const meta = document.querySelector<HTMLMetaElement>('meta[name="color-scheme"]');
    if (target === systemScheme) {
      try {
        localStorage.removeItem(THEME_STORAGE_KEY);
      } catch {
        // Ignore storage errors.
      }
      this.storedTheme.set(null);
      if (meta) meta.content = 'light dark';
    } else {
      try {
        localStorage.setItem(THEME_STORAGE_KEY, target);
      } catch {
        // Ignore storage errors.
      }
      this.storedTheme.set(target);
      if (meta) meta.content = target;
    }
  }

  private readStoredTheme(): void {
    try {
      const val = localStorage.getItem(THEME_STORAGE_KEY);
      if (val === 'light' || val === 'dark') {
        this.storedTheme.set(val);
      } else {
        this.storedTheme.set(null);
      }
    } catch {
      this.storedTheme.set(null);
    }
  }

  private handleStorage(ev: StorageEvent): void {
    if (ev.key !== THEME_STORAGE_KEY) return;
    const meta = document.querySelector<HTMLMetaElement>('meta[name="color-scheme"]');
    if (ev.newValue === 'light' || ev.newValue === 'dark') {
      this.storedTheme.set(ev.newValue);
      if (meta) meta.content = ev.newValue;
    } else {
      this.storedTheme.set(null);
      if (meta) meta.content = 'light dark';
    }
  }
}
