import type {
  ActivityItem,
  AgentExecutionResult,
  AgentSearchPlan,
  Campaign,
  CampaignInput,
  Candidate,
  CandidateFilters,
  Channel,
  Communication,
  DashboardSummary,
  DraftInput,
  IntegrationHealth,
  IssueItem,
  HealthResponse,
  Job,
  OutlookOAuthStatus,
  Paginated,
} from '../types'

const API_BASE = (import.meta.env.VITE_API_BASE_URL || '/api').replace(/\/$/, '')

const AI_PROVIDER_LABELS: Record<string, string> = {
  vertex_model_garden: 'Google Vertex AI',
  gemini_api: 'Gemini API',
  zai_api: 'Z.AI',
  openrouter: 'OpenRouter',
}

function aiLabel(provider: unknown) {
  const label = typeof provider === 'string' ? AI_PROVIDER_LABELS[provider] : undefined
  return label ? `Yapay zekâ (${label})` : 'Yapay zekâ'
}

export class ApiError extends Error {
  constructor(public status: number, message: string, public detail?: unknown) {
    super(message)
  }
}

function idempotencyKey() {
  return globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random()}`
}

async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const headers = new Headers(options.headers)
  if (options.body && !(options.body instanceof FormData)) headers.set('Content-Type', 'application/json')
  if (options.method && options.method !== 'GET') headers.set('Idempotency-Key', idempotencyKey())

  const response = await fetch(`${API_BASE}${path}`, { ...options, headers })
  if (!response.ok) {
    let detail: unknown
    try { detail = await response.json() } catch { detail = await response.text() }
    const message = typeof detail === 'object' && detail && 'detail' in detail
      ? String((detail as { detail: unknown }).detail)
      : `İstek başarısız (${response.status})`
    throw new ApiError(response.status, message, detail)
  }
  if (response.status === 204) return undefined as T
  return response.json() as Promise<T>
}

function unwrapList<T>(value: T[] | Paginated<T> | { data: T[] }): T[] {
  if (Array.isArray(value)) return value
  if ('items' in value) return value.items
  return value.data
}

function queryString(params: Record<string, string | number | undefined>) {
  const query = new URLSearchParams()
  Object.entries(params).forEach(([key, value]) => {
    if (value !== undefined && value !== '') query.set(key, String(value))
  })
  const encoded = query.toString()
  return encoded ? `?${encoded}` : ''
}

export const api = {
  baseUrl: API_BASE,

  dashboard: () => request<DashboardSummary>('/dashboard'),
  activity: (limit = 12) => request<ActivityItem[]>(`/activity?limit=${limit}`),
  issues: (limit = 50) => request<IssueItem[]>(`/issues?limit=${limit}`),
  planAgentCommand: (command: string) => request<AgentSearchPlan>('/agent/plan', { method: 'POST', body: JSON.stringify({ command }) }),
  executeAgentPlan: (plan: AgentSearchPlan) => request<AgentExecutionResult>('/agent/execute', { method: 'POST', body: JSON.stringify(plan) }),
  job: (id: string) => request<{ job_id: string; status: string; error?: string }>(`/jobs/${id}`),

  campaigns: async () => unwrapList(await request<Campaign[] | Paginated<Campaign> | { data: Campaign[] }>('/campaigns')),
  createCampaign: (input: CampaignInput) => request<Campaign>('/campaigns', { method: 'POST', body: JSON.stringify(input) }),
  updateCampaign: (id: string, input: Partial<CampaignInput>) => request<Campaign>(`/campaigns/${id}`, { method: 'PATCH', body: JSON.stringify(input) }),
  searchCandidates: (id: string, maxResults = 100) => request<Job>(`/campaigns/${id}/discover`, { method: 'POST', body: JSON.stringify({ max_results: maxResults }) }),

  candidates: async (filters: CandidateFilters = {}): Promise<Paginated<Candidate>> => {
    const response = await request<Candidate[] | Paginated<Candidate> | { data: Candidate[] }>(`/candidates${queryString(Object.fromEntries(Object.entries(filters)))}`)
    if (Array.isArray(response)) return { items: response, total: response.length, page: filters.page ?? 1, page_size: filters.page_size ?? 25 }
    if ('items' in response) return response
    return { items: response.data, total: response.data.length, page: filters.page ?? 1, page_size: filters.page_size ?? 25 }
  },
  candidate: (id: string) => request<Candidate>(`/candidates/${id}`),
  updateCandidate: (id: string, input: Partial<Candidate>) => request<Candidate>(`/candidates/${id}`, { method: 'PATCH', body: JSON.stringify(input) }),
  shortlist: (id: string) => request<Candidate>(`/candidates/${id}/shortlist`, { method: 'POST' }),
  removeFromShortlist: (id: string) => request<Candidate>(`/candidates/${id}/shortlist`, { method: 'DELETE' }),
  enrich: (id: string) => request<Job>(`/candidates/${id}/enrich`, { method: 'POST' }),
  createDraft: (id: string, input: DraftInput) => request<Job>(`/candidates/${id}/drafts`, { method: 'POST', body: JSON.stringify(input) }),

  communications: async (params: { approval_status?: string; channel?: Channel; candidate_id?: string } = {}) =>
    unwrapList(await request<Communication[] | Paginated<Communication> | { data: Communication[] }>(`/communications${queryString(params)}`)),
  updateCommunication: (id: string, input: Pick<Communication, 'subject' | 'content'>) =>
    request<Communication>(`/communications/${id}`, { method: 'PATCH', body: JSON.stringify(input) }),
  approve: (id: string, input?: { subject?: string; content?: string }) => request<Job>(`/communications/${id}/approve`, { method: 'POST', body: JSON.stringify(input ?? {}) }),
  reject: (id: string) => request<Job>(`/communications/${id}/reject`, { method: 'POST' }),
  markLinkedInSent: (candidateId: string, content: string) => request<Communication>(`/candidates/${candidateId}/linkedin`, { method: 'POST', body: JSON.stringify({ kind: 'SENT', content }) }),
  recordLinkedInReply: (candidateId: string, content: string) =>
    request<Communication>(`/candidates/${candidateId}/linkedin`, { method: 'POST', body: JSON.stringify({ kind: 'REPLY', content }) }),

  integrations: async (): Promise<IntegrationHealth[]> => {
    const result = await request<HealthResponse | IntegrationHealth[] | { data: IntegrationHealth[] }>('/health?live=true')
    if (Array.isArray(result) || 'data' in result) return unwrapList(result)
    const names: Array<[keyof Pick<HealthResponse, 'excel' | 'redis' | 'ai' | 'apollo' | 'outlook'>, string]> = [
      ['excel', 'Excel veri deposu'], ['redis', 'Redis görev kuyruğu'], ['ai', aiLabel(result.details?.ai_provider)], ['apollo', 'Apollo'], ['outlook', result.details?.email_provider === 'gmail' ? 'Gmail' : 'Microsoft Outlook'],
    ]
    return names.map(([key, name]): IntegrationHealth => ({
      name,
      status: result[key] ? 'healthy' as const : key === 'ai' && result.details?.ai_mode === 'live' ? 'warning' as const : (key === 'ai' || key === 'apollo' || key === 'outlook' ? 'unconfigured' as const : 'error' as const),
      description: String(result.details?.[key] ?? (result[key] ? 'Bağlantı hazır ve kullanılabilir.' : 'Bağlantı yapılandırılmamış veya erişilemiyor.')),
    }))
  },
  outlookOAuthStatus: () => request<OutlookOAuthStatus>('/integrations/outlook/oauth/status'),
  syncOutlook: () => request<Job>('/integrations/outlook/sync', { method: 'POST' }),
  renewOutlookSubscription: () => request<Job>('/integrations/outlook/subscription', { method: 'POST' }),
  runFollowups: () => request<Job>('/integrations/followups/run', { method: 'POST' }),
  downloadExcel: async () => {
    const response = await fetch(`${API_BASE}/export`)
    if (!response.ok) throw new ApiError(response.status, 'Excel dosyası indirilemedi')
    return response.blob()
  },
}
