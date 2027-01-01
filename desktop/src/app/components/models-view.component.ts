import { CommonModule } from '@angular/common';
import { Component, OnInit, inject, signal } from '@angular/core';
import { ApiService } from '../api.service';
import { EvalRun } from '../models';

interface UntestedModelRow {
  model: string;
  tier: string;
  status: string;
  note: string;
}

@Component({
  selector: 'app-models-view',
  standalone: true,
  imports: [CommonModule],
  templateUrl: './models-view.component.html',
  styleUrl: './models-view.component.css',
})
export class ModelsViewComponent implements OnInit {
  readonly api = inject(ApiService);
  readonly loading = signal(false);
  readonly errorMsg = signal<string | null>(null);
  readonly runs = signal<EvalRun[]>([]);

  readonly unavailableModels: UntestedModelRow[] = [
    {
      model: 'meta-llama/Llama-3.3-70B-Instruct',
      tier: 'public_api (HF Router)',
      status: 'HTTP 403',
      note: 'Token has Hub read scope but lacks Inference Providers scope.',
    },
    {
      model: 'Qwen/Qwen2.5-72B-Instruct',
      tier: 'public_api (HF Router)',
      status: 'HTTP 403',
      note: 'Re-run with GROQ_API_KEY, TOGETHER_API_KEY, or Inference-enabled HF_TOKEN.',
    },
    {
      model: 'deepseek-ai/DeepSeek-V3-0324',
      tier: 'public_api (HF Router)',
      status: 'HTTP 403',
      note: 'Excluded from numeric averages instead of fabricating scores.',
    },
    {
      model: 'Qwen/Qwen3.8-27B-FP8 (10.210.9.107:8000)',
      tier: 'untrusted_last_resort',
      status: 'Unreachable',
      note: 'Private host unreachable during recorded benchmark window.',
    },
    {
      model: 'HauhauCS/Qwen3.6-35B-A3B:IQ3_M (10.210.8.27:8080)',
      tier: 'untrusted_last_resort',
      status: 'Unreachable',
      note: 'Private host unreachable during recorded benchmark window.',
    },
  ];

  ngOnInit(): void {
    void this.refresh();
  }

  async refresh(): Promise<void> {
    this.loading.set(true);
    this.errorMsg.set(null);
    try {
      const [runs] = await Promise.all([this.api.getEvalResults(), this.api.refreshStatus()]);
      this.runs.set(runs);
    } catch (err) {
      this.errorMsg.set(err instanceof Error ? err.message : 'Unable to load evaluation summaries');
    } finally {
      this.loading.set(false);
    }
  }

  semanticPct(r: EvalRun): string {
    const val = r.semantic ? r.semantic.semantic_pass_rate : r.overall_pass_rate;
    return `${(val * 100).toFixed(2)}%`;
  }

  rawPct(r: EvalRun): string {
    return `${(r.overall_pass_rate * 100).toFixed(2)}%`;
  }

  pct(v: number): string {
    return `${(v * 100).toFixed(1)}%`;
  }
}
