import { CommonModule } from '@angular/common';
import { Component, ElementRef, ViewChild, inject, input, output, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ApiService } from '../api.service';
import { AskResponse, AuditRecord, ExecutionTraceStep } from '../models';

@Component({
  selector: 'app-assistant-view',
  standalone: true,
  imports: [CommonModule, FormsModule],
  templateUrl: './assistant-view.component.html',
  styleUrl: './assistant-view.component.css',
})
export class AssistantViewComponent {
  private readonly api = inject(ApiService);

  readonly externalResponse = input<AskResponse | null>(null);
  readonly traceEmitted = output<{ label: string; steps: ExecutionTraceStep[] }>();
  readonly queryCompleted = output<AskResponse>();

  @ViewChild('auditDialog') auditDialogRef?: ElementRef<HTMLDialogElement>;

  question = '';
  referenceDate = '';
  useLlm = true;

  readonly loading = signal(false);
  readonly errorMsg = signal<string | null>(null);
  readonly response = signal<AskResponse | null>(null);
  readonly auditLoading = signal(false);
  readonly auditError = signal<string | null>(null);
  readonly auditData = signal<AuditRecord | null>(null);

  readonly samplePrompts = [
    'Which of these five banks grew most from 2024-01-01 to 2024-12-31? HDFCBANK, ICICIBANK, SBIN, KOTAKBANK, AXISBANK',
    'What was RELIANCE closing price on 2024-12-31?',
    'Compare TCS, INFY, and WIPRO across FY25',
    'How did Tata perform in 2024?',
    'Should I buy TCS today?',
  ];

  currentResponse(): AskResponse | null {
    return this.response() ?? this.externalResponse();
  }

  applySample(prompt: string): void {
    this.question = prompt;
    void this.submit();
  }

  onKeyDown(ev: KeyboardEvent): void {
    if ((ev.ctrlKey || ev.metaKey) && ev.key === 'Enter') {
      ev.preventDefault();
      void this.submit();
    }
  }

  async submit(): Promise<void> {
    const q = this.question.trim();
    if (!q || this.loading()) return;
    this.loading.set(true);
    this.errorMsg.set(null);
    try {
      const resp = await this.api.ask({
        question: q,
        reference_date: this.referenceDate.trim() || null,
        use_llm: this.useLlm,
      });
      this.response.set(resp);
      this.queryCompleted.emit(resp);
      this.traceEmitted.emit({
        label: `Trace: ${resp.request_id.slice(0, 8)}`,
        steps: resp.trace ?? [],
      });
    } catch (err) {
      this.errorMsg.set(err instanceof Error ? err.message : 'Request failed');
    } finally {
      this.loading.set(false);
    }
  }

  async openAudit(requestId: string): Promise<void> {
    const dlg = this.auditDialogRef?.nativeElement;
    if (!dlg) return;
    this.auditLoading.set(true);
    this.auditError.set(null);
    this.auditData.set(null);
    dlg.showModal();
    try {
      this.auditData.set(await this.api.getAudit(requestId));
    } catch (err) {
      this.auditError.set(err instanceof Error ? err.message : 'Audit lookup failed');
    } finally {
      this.auditLoading.set(false);
    }
  }

  closeAudit(): void {
    this.auditDialogRef?.nativeElement.close();
  }

  shortHash(raw: string): string {
    if (!raw) return '-';
    return raw.length > 22 ? `${raw.slice(0, 22)}...` : raw;
  }

  auditJson(): string {
    const d = this.auditData();
    return d ? JSON.stringify(d, null, 2) : '';
  }

  verdictClass(verdict: string): string {
    if (verdict === 'allow') return 'badge badge-ok';
    if (verdict === 'block') return 'badge badge-err';
    return 'badge badge-warn';
  }
}
