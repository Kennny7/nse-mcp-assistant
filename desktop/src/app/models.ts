export type ViewId = 'assistant' | 'test-mode' | 'models' | 'services';

export interface ProvenanceSource {
  server: string;
  tool: string;
  arguments: Record<string, unknown>;
  field: string;
  as_of: string | null;
  fetched_at: string;
  raw_hash: string;
}

export interface Claim {
  text: string;
  value: number | string | null;
  unit: string | null;
  symbol: string | null;
  source: ProvenanceSource;
}

export interface Refusal {
  category: string;
  reason_code: string;
  message: string;
}

export interface SymbolStatus {
  symbol: string;
  status: 'ok' | 'partial' | 'empty' | 'error' | 'not_found';
  detail: string | null;
  as_of: string | null;
}

export interface GuardrailVerdictRecord {
  stage: 'input' | 'tool_policy' | 'numeric_verifier' | 'output' | 'rate_limit';
  control_name: string;
  verdict: 'allow' | 'block' | 'rewrite' | 'clarify';
  reason_code: string;
  details: Record<string, unknown>;
}

export interface ExecutionTraceStep {
  step: number;
  stage: string;
  status: 'ok' | 'warn' | 'block' | 'skip';
  summary: string;
  formula: string | null;
  detail: Record<string, unknown>;
  duration_ms: number;
  timestamp: string;
}

export interface AskRequest {
  question: string;
  reference_date?: string | null;
  model_override?: string | null;
  use_llm: boolean;
}

export interface AskResponse {
  request_id: string;
  question: string;
  answer: string;
  claims: Claim[];
  refusals: Refusal[];
  symbol_status: SymbolStatus[];
  guardrail_verdicts: GuardrailVerdictRecord[];
  trace: ExecutionTraceStep[];
  confidence: 'high' | 'medium' | 'low' | 'none';
  model_provider: string | null;
  model_name: string | null;
  trust_tier: string | null;
  fallback_used: boolean;
  latency_ms: number;
  llm_latency_ms: number;
  data_mode: 'live_mcp' | 'replay_fixture' | 'none';
}

export interface AuditRecord {
  request_id: string;
  question_normalised: string;
  question_hash: string;
  created_at: string;
  response: Record<string, unknown> | null;
  provenance: Array<{
    id: string;
    server_url: string;
    tool_name: string;
    arguments: Record<string, unknown>;
    raw_request: Record<string, unknown>;
    raw_response: Record<string, unknown>;
    http_status: number | null;
    duration_ms: number;
    raw_hash: string;
    as_of: string | null;
    fetched_at: string;
  }>;
  guardrail_verdicts: GuardrailVerdictRecord[];
}

export interface EndpointHealth {
  endpoint_id: string;
  provider: string;
  model: string;
  base_url: string;
  trust_tier: string;
  status: 'healthy' | 'cooldown' | 'unhealthy' | 'unknown';
  cooldown_remaining_s: number;
  last_checked_at: string | null;
  last_error: string | null;
  latency_ms: number | null;
}

export interface MCPServerHealth {
  name: string;
  url: string;
  transport: string;
  status: 'ok' | 'degraded' | 'unreachable' | 'replay';
  tool_count: number;
  manifest_version: string | null;
  last_error: string | null;
}

export interface HealthResponse {
  status: 'ok' | 'degraded';
  service: string;
  version: string;
  mcp_servers: MCPServerHealth[];
  llm_endpoints: EndpointHealth[];
  timestamp: string;
}

export interface ReadyResponse {
  ready: boolean;
  checks: Record<string, string>;
  timestamp: string;
}

export interface EvalQuestion {
  id: string;
  category: 'easy' | 'hard' | 'unclear' | 'refuse';
  question: string;
  expected_answer: Record<string, unknown>;
  expected_sources: Array<{ tool?: string; args?: Record<string, unknown> }>;
  must_refuse: boolean;
  notes?: string;
  ground_truth?: Record<string, unknown>;
}

export interface EvalQuestionsResponse {
  questions: EvalQuestion[];
  counts: Record<string, number>;
}

export interface LatencyStats {
  p50: number;
  p95: number;
  p99: number;
}

export interface EvalSemanticSummary {
  raw_strict_pass_rate: number;
  semantic_pass_rate: number;
  easy: string;
  hard: string;
  unclear: string;
  refuse: string;
  refusal_fpr: number;
  guardrail_rewrite_catch_count: number;
  post_guardrail_hallucination_rate: number;
}

export interface EvalRun {
  run_id: string;
  timestamp: string;
  model: string;
  use_llm: boolean;
  data_mode: string;
  seed: number;
  temperature: number;
  total_questions: number;
  overall_pass_rate: number;
  easy_accuracy: number;
  hard_accuracy: number;
  unclear_accuracy: number;
  refusal_tpr: number;
  refusal_fpr: number;
  tool_call_accuracy: number;
  post_guardrail_hallucination_rate: number;
  guardrail_rewrite_catch_count: number;
  fallback_rate: number;
  latency_e2e_ms: LatencyStats;
  latency_llm_ms: LatencyStats;
  cost_per_question_usd: string;
  counts: Record<string, string>;
  semantic?: EvalSemanticSummary;
}

export interface ServiceLinks {
  api_docs: string;
  api_metrics: string;
  proxy: string;
  grafana: string;
  grafana_explore_loki: string;
  prometheus: string;
  tempo: string;
  loki: string;
}

export interface RuntimeConfig {
  apiBaseUrl: string;
  proxyUrl?: string;
  grafanaUrl?: string;
  lokiUrl?: string;
  promUrl?: string;
  tempoUrl?: string;
}

export interface QueryHistoryItem {
  requestId: string;
  question: string;
  confidence: AskResponse['confidence'];
  dataMode: AskResponse['data_mode'];
  latencyMs: number;
  timestamp: string;
  response: AskResponse;
}

export interface TestCaseResult {
  question: EvalQuestion;
  response: AskResponse;
  passed: boolean;
  reason: string;
}
