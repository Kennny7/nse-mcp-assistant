import { CommonModule } from '@angular/common';
import { Component, OnInit, computed, inject } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ApiService } from '../api.service';

interface ServiceCard {
  name: string;
  role: string;
  url: string;
  note: string;
}

@Component({
  selector: 'app-services-view',
  standalone: true,
  imports: [CommonModule, FormsModule],
  templateUrl: './services-view.component.html',
  styleUrl: './services-view.component.css',
})
export class ServicesViewComponent implements OnInit {
  readonly api = inject(ApiService);
  apiInput = '';

  readonly cards = computed<ServiceCard[]>(() => {
    const l = this.api.runtimeLinks();
    return [
      {
        name: 'Grafana Overview Dashboard',
        role: 'Metrics & SLOs',
        url: l.grafana,
        note: 'Provisioned panels for request rate, latency percentiles, guardrail catches, and MCP errors.',
      },
      {
        name: 'Grafana Explore (Loki & Tempo)',
        role: 'Logs & Traces',
        url: l.grafana_explore_loki,
        note: 'Raw container logs and OpenTelemetry distributed spans live here instead of duplicating them in this UI.',
      },
      {
        name: 'Prometheus',
        role: 'Time-Series Store',
        url: l.prometheus,
        note: 'Direct PromQL queries, scrape target health, and raw series inspection.',
      },
      {
        name: 'FastAPI OpenAPI Docs',
        role: 'REST Schema',
        url: l.api_docs,
        note: 'Interactive Swagger UI for POST /ask, GET /audit/{id}, /eval/jobs, /healthz, and /readyz.',
      },
      {
        name: 'Prometheus Metrics Endpoint',
        role: 'Exporter',
        url: l.api_metrics,
        note: 'Raw Prometheus text exposition served directly by FastAPI.',
      },
      {
        name: 'Caddy Reverse Proxy',
        role: 'Edge Proxy',
        url: l.proxy,
        note: 'Production-parity ingress proxy in front of the FastAPI service.',
      },
      {
        name: 'Tempo Readiness',
        role: 'Trace Backend',
        url: l.tempo,
        note: 'Grafana Tempo ingestion and HTTP readiness check.',
      },
      {
        name: 'Loki Readiness',
        role: 'Log Backend',
        url: l.loki,
        note: 'Grafana Loki readiness endpoint.',
      },
    ];
  });

  ngOnInit(): void {
    this.apiInput = this.api.apiBaseUrl();
  }

  applyApiUrl(): void {
    this.api.setApiBaseUrl(this.apiInput);
    void this.api.refreshStatus();
  }

  readyEntries(): Array<{ key: string; val: string }> {
    const checks = this.api.ready()?.checks ?? {};
    return Object.entries(checks).map(([key, val]) => ({ key, val }));
  }
}
