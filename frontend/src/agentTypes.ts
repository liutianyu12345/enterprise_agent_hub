import type { Status } from './api'

export interface Plan {
  action: 'scale' | 'inspect' | null
  environment: string | null
  service: string | null
  replicas: number | null
  timeout_seconds: number | null
}

export interface Rule {
  id: string
  severity: 'BLOCK' | 'INFO'
  path: string
  passed: boolean
  reason: string
}

export interface DryRun {
  status: 'PASSED' | 'FAILED' | 'SKIPPED' | 'UNAVAILABLE' | 'TIMED_OUT'
  code: string
  output: string
  before?: number
  after?: number
  isolation?: Record<string, unknown>
}

export interface Attempt {
  number: number
  checks: Rule[]
  sandbox: DryRun
  diff: string
  parameter_diff?: {field: string; before: unknown; after: unknown}[]
}

export interface ToolEvidence {
  tool: string
  source: string
  status: string
  collected_at: string
  observed_at?: string
  data?: Record<string, unknown>
}

export interface Report {
  scope: {environment: string; service: string}
  model_source: 'model' | 'fixture'
  evidence: ToolEvidence[]
  observations: {metric: string; actual: number; threshold: string; source: string; abnormal: boolean; evidence: string}[]
  hypotheses: {description: string; status: string; evidence: string}[]
  recommendation: string
  promotable: boolean
}

export interface Diagnostic {
  id: string
  prompt: string
  report: Report
}

export interface PlanMaterial {
  source: 'model' | 'fixture' | 'unavailable'
  requested_by: string
  plan?: Plan
  rationale?: string
  manifest?: string
  refs?: {id: string; version: string; clause: string; summary: string}[]
  norm_issues?: string[]
  evidence?: {
    replicas?: number; revision?: number; monitoring?: boolean; source?: string; status?: string;
    observed_at?: string; collected_at?: string; events?: {reason: string; count: number; message: string}[]
    history?: {handler: string | null; status: Status; finished_at: string}[]
  }
  rounds?: Attempt[]
  brief?: {
    summary: string; expected_impact?: string; observation?: string; validated?: string
    remaining_risk?: string; pending: string[]; links?: string[]
    citations?: Record<string, string[]>
  }
  diagnosis?: Diagnostic | null
}

export interface PlanVersion {
  version: number
  digest: string
  executable: boolean
  material: PlanMaterial
}

export interface ChangeReview {
  version: number
  plan_digest: string | null
  decision: 'approve' | 'reject' | 'return'
  reviewer: string
  comment: string
  decided_at: string
}

export interface Execution {
  version: number
  plan_digest: string
  handler: 'scale' | 'inspect' | null
  status: Status
}

export interface Change {
  inputs: string[]
  intent: Plan
  questions: string[]
  current_version: number | null
  versions: PlanVersion[]
  reviews: ChangeReview[]
  diagnosis: Diagnostic | null
  execution: Execution | null
  reconciliations: {
    id: number; version: number; actor: string; created_at: string
    observation: {source: string; expected_replicas: number | null; observed_replicas: number | null; status: string}
  }[]
}
