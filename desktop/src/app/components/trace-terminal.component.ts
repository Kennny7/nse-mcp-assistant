import { CommonModule } from '@angular/common';
import { Component, computed, input, output, signal } from '@angular/core';
import { ExecutionTraceStep } from '../models';

type TraceFilter = 'all' | 'mcp' | 'math' | 'safety' | 'llm';

@Component({
  selector: 'app-trace-terminal',
  standalone: true,
  imports: [CommonModule],
  templateUrl: './trace-terminal.component.html',
  styleUrl: './trace-terminal.component.css',
})
export class TraceTerminalComponent {
  readonly steps = input<ExecutionTraceStep[]>([]);
  readonly label = input<string>('Execution Trace');
  readonly lokiUrl = input<string>('http://localhost:3000/explore');
  readonly collapsed = input<boolean>(false);
  readonly expanded = input<boolean>(false);

  readonly toggleCollapse = output<void>();
  readonly toggleExpand = output<void>();
  readonly closePanel = output<void>();
  readonly clearTrace = output<void>();

  readonly activeFilter = signal<TraceFilter>('all');
  readonly expandedStepIds = signal<Set<number>>(new Set());

  readonly filteredSteps = computed(() => {
    const f = this.activeFilter();
    const all = this.steps();
    if (f === 'all') return all;
    return all.filter((s) => this.categoryOf(s.stage) === f);
  });

  readonly totalMs = computed(() =>
    this.steps().reduce((acc, s) => acc + (s.duration_ms || 0), 0),
  );

  setFilter(f: TraceFilter): void {
    this.activeFilter.set(f);
  }

  toggleStepDetail(stepNo: number): void {
    this.expandedStepIds.update((prev) => {
      const next = new Set(prev);
      if (next.has(stepNo)) next.delete(stepNo);
      else next.add(stepNo);
      return next;
    });
  }

  hasDetail(step: ExecutionTraceStep): boolean {
    return Object.keys(step.detail ?? {}).length > 0;
  }

  formatDetail(detail: Record<string, unknown>): string {
    return JSON.stringify(detail, null, 2);
  }

  categoryOf(stage: string): TraceFilter {
    if (stage.includes('mcp') || stage.includes('tool_policy')) return 'mcp';
    if (stage.includes('analytics') || stage.includes('planner')) return 'math';
    if (stage.includes('llm')) return 'llm';
    return 'safety';
  }
}
