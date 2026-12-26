export type ReplyStatus = 'ULAŞILMADI' | 'CEVAP BEKLENİYOR' | 'OLUMLU' | 'OLUMSUZ'
export type FlowStatus =
  | 'YENİ' | 'KISA LİSTE' | 'ENRICH EDİLDİ' | 'TASLAK HAZIR'
  | 'ONAY BEKLİYOR' | 'GÖNDERİLDİ' | 'MANUEL İNCELEME' | 'TAMAMLANDI' | 'HATA'
export type Channel = 'E-POSTA' | 'LINKEDIN'

export interface Campaign {
  campaign_id: string
  name: string
  description: string
  event_date: string | null
  location: string
  target_areas: string[]
  target_titles: string[]
  seniorities: string[]
  target_locations: string[]
  area_quotas: Record<string, number>
  signature: string
  followup_days: number[]
  created_at?: string
  updated_at?: string
}

export interface Candidate {
  candidate_id: string
  campaign_id?: string
  first_name: string
  last_name: string
  title: string
  organization: string
  area: string
  location: string
  apollo_id?: string | null
  linkedin_url?: string | null
  email?: string | null
  fit_score?: number | null
  fit_reason?: string | null
  first_channel?: Channel | null
  last_channel?: Channel | null
  response_status: ReplyStatus
  workflow_status: FlowStatus
  first_contact_at?: string | null
  last_contact_at?: string | null
  last_reply_at?: string | null
  next_followup_at?: string | null
  manual_review: boolean
  notes?: string | null
  created_at?: string
  updated_at?: string
}

export interface Communication {
  communication_id: string
  candidate_id: string
  campaign_id?: string
  candidate_name?: string
  organization?: string
  title?: string
  linkedin_url?: string | null
  channel: Channel
  direction: 'GİDEN' | 'GELEN'
  message_type: 'İLK DAVET' | 'TAKİP 1' | 'TAKİP 2' | 'YANIT'
  subject?: string | null
  content: string
  approval_status?: 'TASLAK' | 'ONAY BEKLİYOR' | 'ONAYLANDI' | 'REDDEDİLDİ' | 'GÖNDERİLDİ'
  delivery_status?: string | null
  drafted_at?: string | null
  approved_at?: string | null
  sent_at?: string | null
  received_at?: string | null
  outlook_message_id?: string | null
  outlook_conversation_id?: string | null
  internet_message_id?: string | null
  reply_classification?: ReplyStatus | null
  confidence?: number | null
  created_at?: string
  updated_at?: string
}

export interface DashboardSummary {
  total_candidates: number
  shortlisted: number
  awaiting_approval: number
  waiting_reply: number
  positive: number
  negative: number
  manual_review: number
  due_followups: number
  by_area: Record<string, number>
  by_workflow: Record<string, number>
}

export interface ActivityItem {
  activity_id: string
  candidate_id: string
  candidate_name: string
  channel: Channel
  event: string
  occurred_at: string
  status: string
}

export interface IntegrationHealth {
  name: string
  status: 'healthy' | 'warning' | 'error' | 'unconfigured'
  description: string
  checked_at?: string | null
  detail?: Record<string, string | number | boolean | null>
}

export interface HealthResponse {
  status: 'ok' | 'degraded'
  excel: boolean
  redis: boolean
  ai: boolean
  apollo: boolean
  outlook: boolean
  details: Record<string, unknown>
}

export interface OutlookOAuthStatus {
  provider?: 'outlook' | 'gmail'
  mode: 'delegated' | 'application'
  authorization_ready: boolean
  connected: boolean
  start_url?: string | null
}

export interface AgentSearchPlan {
  objective: string
  campaign_name: string
  target_names: string[]
  target_areas: string[]
  target_titles: string[]
  target_locations: string[]
  seniorities: string[]
  max_results: number
  minimum_fit_score: number
  explanation: string
}

export interface AgentExecutionResult {
  campaign: Campaign
  job: Job
}

export interface IssueItem {
  issue_id: string
  kind: 'OUTLOOK_EŞLEŞME' | 'ADAY_HATASI' | 'MANUEL_İNCELEME'
  title: string
  description: string
  candidate_id?: string | null
  occurred_at?: string | null
}

export interface Job {
  job_id?: string
  task_id?: string
  status?: 'queued' | 'running' | 'completed' | 'failed'
  progress?: number
  message?: string
}

export interface CandidateFilters {
  search?: string
  area?: string
  response_status?: string
  status?: string
  campaign_id?: string
  page?: number
  page_size?: number
}

export interface Paginated<T> { items: T[]; total: number; page: number; page_size: number }
export type CampaignInput = Omit<Campaign, 'campaign_id' | 'created_at' | 'updated_at'>
export interface DraftInput { channel: Channel; message_type?: Communication['message_type'] }
