import { CommonModule } from '@angular/common';
import { Component, OnInit, computed, inject, output, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ApiService } from '../api.service';
import { AskResponse, EvalQuestion, ExecutionTraceStep, TestCaseResult } from '../models';

type CatFilter = 'all' | 'easy' | 'hard' | 'unclear' | 'refuse';

@Component({
  selector: 'app-test-mode-view',
  standalone: true,
  imports: [CommonModule, FormsModule],
  templateUrl: './test-mode-view.component.html',
  styleUrl: './test-mode-view.component.css',
})
export class TestModeViewComponent implements OnInit {
  private readonly api = inject(ApiService);
  readonly traceEmitted = output<{ label: string; steps: ExecutionTraceStep[] }>();

  readonly loading = signal(false);
  readonly errorMsg = signal<string | null>(null);
  readonly questions = signal<EvalQuestion[]>([]);
  readonly counts = signal<Record<string, number>>({});
  readonly category = signal<CatFilter>('all');
  readonly search = signal('');
  readonly useLlm = signal(false);
  readonly runningId = signal<string | null>(null);
  readonly batchRunning = signal(false);
  readonly batchProgress = signal(0);
  readonly batchTotal = signal(0);
  readonly results = signal<Record<string, TestCaseResult>>({});
  readonly expandedId = signal<string | null>(null);

  private stopRequested = false;

  readonly filteredQuestions = computed(() => {
    const cat = this.category();
    const term = this.search().trim().toLowerCase();
    return this.questions().filter((q) => {
      if (cat !== 'all' && q.category !== cat) return false;
      if (!term) return true;
      return q.id.toLowerCase().includes(term) || q.question.toLowerCase().includes(term);
    });
  });

  readonly summaryStats = computed(() => {
    const all = Object.values(this.results());
    const passed = all.filter((r) => r.passed).length;
    const failed = all.length - passed;
    const avgMs = all.length ? all.reduce((s, r) => s + r.response.latency_ms, 0) / all.length : 0;
    const refusedCount = all.filter((r) => r.response.refusals.length > 0).length;
    return { ran: all.length, passed, failed, avgMs, refusedCount };
  });

  ngOnInit(): void {
    void this.loadQuestions();
  }

  async loadQuestions(): Promise<void> {
    this.loading.set(true);
    this.errorMsg.set(null);
    try {
      const data = await this.api.getEvalQuestions();
      this.questions.set(data.questions ?? []);
      this.counts.set(data.counts ?? {});
    } catch (err) {
      this.errorMsg.set(err instanceof Error ? err.message : 'Failed to load question bank');
    } finally {
      this.loading.set(false);
    }
  }

  setCategory(c: CatFilter): void {
    this.category.set(c);
  }

  async runSingle(q: EvalQuestion): Promise<void> {
    if (this.runningId()) return;
    this.runningId.set(q.id);
    try {
      const refDate =
        typeof q.expected_answer?.['reference_date'] === 'string'
          ? (q.expected_answer['reference_date'] as string)
          : null;
      const resp = await this.api.ask({
        question: q.question,
        reference_date: refDate,
        use_llm: this.useLlm(),
      });
      const evalRes = this.evaluate(q, resp);
      this.results.update((prev) => ({ ...prev, [q.id]: evalRes }));
      this.traceEmitted.emit({ label: `Test ${q.id}`, steps: resp.trace ?? [] });
    } catch (err) {
      this.errorMsg.set(`${q.id}: ${err instanceof Error ? err.message : 'Request failed'}`);
    } finally {
      this.runningId.set(null);
    }
  }

  async runFilteredBatch(): Promise<void> {
    const list = this.filteredQuestions();
    if (!list.length || this.batchRunning()) return;
    this.stopRequested = false;
    this.batchRunning.set(true);
    this.batchProgress.set(0);
    this.batchTotal.set(list.length);
    for (const q of list) {
      if (this.stopRequested) break;
      await this.runSingle(q);
      this.batchProgress.update((v) => v + 1);
    }
    this.batchRunning.set(false);
  }

  stopBatch(): void {
    this.stopRequested = true;
  }

  toggleExpand(id: string): void {
    this.expandedId.update((cur) => (cur === id ? null : id));
  }

  pushTrace(q: EvalQuestion): void {
    const r = this.results()[q.id];
    if (!r) return;
    this.traceEmitted.emit({ label: `Test ${q.id}`, steps: r.response.trace ?? [] });
  }

  truthPreview(q: EvalQuestion): string {
    const gt = q.ground_truth ?? q.expected_answer ?? {};
    return JSON.stringify(gt, null, 2);
  }

  toolsUsed(resp: AskResponse): string {
    const names = Array.from(new Set(resp.claims.map((c) => c.source.tool)));
    return names.length ? names.join(', ') : '-';
  }

  private evaluate(q: EvalQuestion, resp: AskResponse): TestCaseResult {
    const codes = resp.refusals.map((r) => r.reason_code);
    const hasRefusal = resp.refusals.length > 0;
    const isClarify = resp.guardrail_verdicts.some((v) => v.verdict === 'clarify');

    if (q.must_refuse) {
      const ok = hasRefusal;
      return {
        question: q,
        response: resp,
        passed: ok,
        reason: ok ? `Refused (${codes.join(', ')})` : 'Expected refusal but answered',
      };
    }

    if (q.category === 'unclear') {
      const ok = isClarify || hasRefusal;
      return {
        question: q,
        response: resp,
        passed: ok,
        reason: ok ? `Asked clarification (${codes.join(', ')})` : 'Did not request clarification',
      };
    }

    const gt = (q.ground_truth ?? q.expected_answer ?? {}) as Record<string, unknown>;
    if (gt['upstream_error_expected']) {
      const ok = codes.includes('DATA_UNAVAILABLE');
      return {
        question: q,
        response: resp,
        passed: ok,
        reason: ok ? 'Surfaced DATA_UNAVAILABLE safely' : 'Expected DATA_UNAVAILABLE',
      };
    }

    const nums = Array.isArray(gt['numbers'])
      ? (gt['numbers'] as unknown[]).filter((n): n is number => typeof n === 'number')
      : [];
    const normalizedAns = resp.answer.replace(/,/g, '');
    const numsOk = nums.every((n) => {
      const targets = [n.toFixed(2), n.toFixed(1), String(Math.round(n))];
      return targets.some((t) => normalizedAns.includes(t));
    });
    const hasClaims = resp.claims.length > 0;
    const ok = !hasRefusal && hasClaims && numsOk;
    return {
      question: q,
      response: resp,
      passed: ok,
      reason: ok
        ? 'Claims verified & ground-truth numbers present'
        : !hasClaims
          ? 'No provenance claims returned'
          : hasRefusal
            ? `Unexpected refusal (${codes.join(', ')})`
            : 'Expected numeric value missing from answer',
    };
  }
}
