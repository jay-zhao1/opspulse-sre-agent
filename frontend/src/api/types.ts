export type Role = "admin" | "engineer" | "viewer";
export interface User { id: number; email: string; full_name: string; role: Role; is_active: boolean; created_at: string }
export interface Page<T> { items: T[]; total: number; page: number; page_size: number }

export interface IncidentEvent { id: number; ts: string; event_type: string; message: string; actor: string; data: Record<string, any> }
export interface Incident {
  id: string; title: string; description: string; service: string; affected_services: string[];
  severity: "P1" | "P2" | "P3" | "P4"; status: string; source: string; started_at: string; detected_at: string | null;
  resolved_at: string | null; root_cause: string | null; resolution_summary: string | null; labels: Record<string, any>;
  created_by: number | null; created_at: string; updated_at: string; investigation_count: number;
  latest_investigation: { id: string; status: string; mode: string; root_cause: string | null; confidence: string | null; created_at: string } | null;
  events?: IncidentEvent[];
}

export interface Hypothesis {
  id: string; title: string; category: string; service: string; description: string; confidence: number;
  status: "active" | "supported" | "refuted" | "uncertain"; supporting_evidence: string[]; contradicting_evidence: string[]; next_checks: string[];
}

export interface Report {
  executive_summary: string;
  timeline: { time: string; event: string; evidence_ids: string[] }[];
  probable_root_cause: { title: string; category: string; service: string; description: string; evidence_ids: string[]; confidence: number };
  alternative_hypotheses: { title: string; category: string; service: string; reason_less_likely: string; confidence: number; evidence_ids: string[] }[];
  supporting_evidence: { evidence_id: string; explanation: string }[];
  contradicting_evidence: { evidence_id: string; explanation: string }[];
  confidence_level: "high" | "medium" | "low";
  recommended_diagnostic_checks: string[];
  recommended_corrective_actions: string[];
  missing_information: string[];
  uncertainty_statement: string;
  termination_reason?: string;
  strategy_notes?: string[];
  validation?: { cited_evidence: number; valid_citations: number; invalid_evidence_ids: string[]; evidence_validity: number | null; warnings: string[] };
}

export interface Investigation {
  id: string; incident_id: string; mode: "agent" | "baseline"; llm_provider: string; model_name: string; status: string;
  termination_reason: string | null; created_by: number | null; created_at: string; started_at: string | null; completed_at: string | null;
  tool_budget: number; tool_calls_used: number; input_tokens: number; output_tokens: number; cost_usd: number; latency_ms: number | null;
  attempts: number; cancel_requested: boolean; error: string | null; hypotheses: Hypothesis[]; missing_information: string[];
  report: Report | null; evaluation_run_id: string | null; incident_title?: string; incident_severity?: string;
}

export interface AgentStep {
  id?: number; seq: number; node: string; step_type: string; summary: string; details: Record<string, any>;
  input_tokens: number; output_tokens: number; cost_usd: number; duration_ms: number; created_at: string;
}

export interface Evidence {
  id: number; evidence_id: string; tool_execution_id: number | null; source_type: string; service: string | null;
  title: string; summary: string; signals: any[]; data: Record<string, any>; created_at: string;
}

export interface ToolExecution {
  id: number; iteration: number; tool_name: string; arguments: Record<string, any>; status: string; result: any;
  error: string | null; attempts: number; duration_ms: number; evidence_ids: string[]; rationale: string; started_at: string; finished_at: string | null;
}

export interface SystemInfo {
  app: string; version: string; mode: "demo" | "ai"; mode_label: string; llm_provider: string; model: string;
  embedding_model: string; ai_key_configured: boolean; requested_mode: string; pricing_model: string; agent: Record<string, number>; queue: string; data_as_of: string | null;
}
