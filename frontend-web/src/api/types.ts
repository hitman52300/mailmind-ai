// Shapes returned by the MailMind FastAPI backend (backend/api/*.py).

export type Priority = 'Critical' | 'High' | 'Medium' | 'Low'
export type ItemStatus = 'Pending' | 'Completed' | 'Dismissed'
export type SecurityLabel = 'Spam' | 'Phishing' | 'Promotional' | 'Legitimate' | 'Suspicious'

export interface EmailSummary {
  id: number
  message_id: string
  subject: string
  sender: string
  received_at: string
  received_human: string
  category: string
  priority: Priority
  importance_score: number
  summary: string
  security: SecurityLabel | string
  security_class: string
  risk_level: string
  spam_probability: number
  needs_reply: boolean
  is_read: boolean
  is_demo: boolean
  required_action: string
  importance_reasons: string[]
  status: string
}

export interface Deadline {
  id: number
  title: string
  description: string
  deadline: string | null
  deadline_human: string | null
  relative: string
  kind: 'deadline' | 'event' | string
  type: string
  priority: Priority
  category: string
  confidence: number
  evidence: string
  status: string
  action_required: boolean
  needs_verification: boolean
  verification_reason: string
  change_type: string | null
  supersedes_id: number | null
  source_email_id: number
  source_subject: string
  source_sender: string
  source_received: string
  calendar_status: string | null
}

export interface Task {
  id: number
  title: string
  description: string
  action_type: string
  mandatory: boolean
  deadline: string | null
  deadline_human: string | null
  relative: string
  priority: Priority
  status: ItemStatus
  reason: string
  confidence: number
  evidence: string
  completed_evidence: string
  source_email_id: number
  source_subject: string
  source_email_ids: number[]
  deadline_id: number | null
  overdue: boolean
}

export interface EmailDetail extends EmailSummary {
  body: string
  recipient: string
  attachments: { filename?: string; name?: string; mime_type?: string; size?: number }[]
  links: { url: string; text: string }[]
  classification_reason: string
  category_confidence: number
  importance_factors: Record<string, number>
  security_reasons: string[]
  security_recommendation: string
  security_confidence: number
  user_category_override: string | null
  user_security_override: string | null
  processing_error: string
  thread_id: string
  deadlines: Deadline[]
  tasks: Task[]
  changes: { type: string; note: string }[]
}

export interface RankedTask {
  task_id: number
  email_id: number
  title: string
  why: string
  deadline: string | null
  deadline_human: string | null
  bucket: string
  score: number
  urgency_label: string
  factors: Record<string, number>
  source_subject: string
  source_sender: string
  suggested_next_step: string
  action_type: string
  mandatory: boolean
  needs_clarification_reason: string
  source_email_ids: number[]
}

export interface Ranked {
  items: RankedTask[]
  groups: Record<string, RankedTask[]>
  recommendation: string
  weights: Record<string, number>
}

export interface Dashboard {
  now: string
  stats: {
    total_processed: number
    important: number
    critical: number
    spam: number
    suspicious: number
    promotional: number
    pending_tasks: number
    overdue_tasks: number
    upcoming_deadlines: number
    unanswered: number
    failed: number
  }
  critical_notices: EmailSummary[]
  upcoming: Deadline[]
  next_actions: RankedTask[]
  recommendation: string
  recent: EmailSummary[]
  categories: Record<string, number>
  priorities: Record<string, number>
}

export interface DeadlineChange {
  type: string
  note: string
  old: Deadline | null
  new: Deadline | null
  old_value: string | null
  new_value: string | null
}

export interface ThreatEmail extends EmailSummary {
  body?: string
  links?: { url: string; text: string }[]
  security_reasons?: string[]
  security_recommendation?: string
}

export interface SecurityOverview {
  total_spam: number
  suspicious: number
  low_risk?: number
  phishing: number
  promotional: number
  threats: ThreatEmail[]
  promotions: EmailSummary[]
  low_risk_flags: EmailSummary[]
}

export interface Status {
  user: { id: number; email: string; name: string; mode: string }
  mode: 'demo' | 'live' | string
  gmail_connected: boolean
  /** The Gmail inbox MailMind reads, when connected (can differ from the login email). */
  gmail_address?: string | null
  login_method?: 'demo' | 'email' | 'google'
  gmail_scopes: string[]
  oauth_configured: boolean
  calendar_write_enabled: boolean
  calendar_available: boolean
  llm: string
  llm_available: boolean
  embedder: string
  vector_store: string
  sync: { status: string; last_sync: string | null; error: string; emails_fetched: number }
  timezone: string
  now: string
}

export interface Citation {
  email_id: number
  subject: string
  sender: string
  received_at: string
  snippet: string
  score: number
}

export interface AskAction {
  type: string
  label: string
  payload: { deadline_id?: number; email_id?: number; task_id?: number; status?: string }
}

export interface AskResponse {
  question: string
  intent: string
  answer: string
  citations: Citation[]
  actions: AskAction[]
  grounded: boolean
  generator: string
}

export interface CalendarPreview {
  duplicate: boolean
  deadline_id: number
  confirmation_token: string
  title: string
  start: string
  end: string
  timezone: string
  description: string
  source_email?: { id: number; subject: string; sender: string }
  [key: string]: unknown
}

export interface DraftReply {
  email_id: number
  intent: string
  subject: string
  to: string
  draft: string
  summary: string
  generator: string
  sent: boolean
  note: string
}

export interface Briefing {
  kind: string
  generated_at: string
  period: string
  text: string
  recommendation: string
  [key: string]: unknown
}

export const CATEGORIES = [
  'Academic',
  'Examination',
  'Assignment',
  'Placement and Internship',
  'Meetings and Events',
  'Administrative',
  'College Notices',
  'Personal',
  'Promotional',
  'Spam or Unimportant',
] as const

export const PRIORITIES: Priority[] = ['Critical', 'High', 'Medium', 'Low']
