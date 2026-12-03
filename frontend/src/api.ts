export const API_BASE = (import.meta.env.VITE_API_BASE_URL || '/api').replace(/\/$/, '')

export type UserRole = 'ADMIN' | 'FACULTY' | 'STAFF' | 'VIEWER' | 'STUDENT'

export type AuthUser = {
  id: string
  username: string
  display_name: string
  role: UserRole
  roll_number: string | null
  active: boolean
  identity_verified: boolean
  created_at: string
}

export type LoginResponse = {
  access_token: string
  token_type: string
  expires_in: number
  user: AuthUser
}

export type HealthResponse = {
  status: string
  database: string
  worker_queue: { queued_jobs: number; active_jobs: number }
  intelligence_ready: boolean
  intelligence_components: {
    module: boolean
    tesseract: boolean
    spacy_model: boolean
    minilm_model: boolean
  }
}

export type VersionOut = {
  id: string
  document_id: string
  version_number: number
  original_filename: string
  mime_type: string
  size_bytes: number
  sha256: string
  uploaded_by: string
  created_at: string
  job_id: string | null
  job_status: string | null
}

export type DocumentOut = {
  id: string
  owner_id: string
  title: string
  category: string
  group: string
  sensitivity: string
  sensitivity_flags: unknown[]
  status: string
  review_reasons: unknown[]
  classification_score: number | null
  category_scores: Record<string, number>
  classification_evidence: unknown[]
  field_evidence: Record<string, unknown>
  metadata: Record<string, unknown>
  document_date: string | null
  amount: string | null
  reference_number: string | null
  student_roll: string | null
  active_version_id: string | null
  pending_version_id: string | null
  active_version: VersionOut | null
  archived_at: string | null
  student_visible: boolean
  created_at: string
  updated_at: string
}

export type DocumentListResponse = {
  items: DocumentOut[]
  total: number
  limit: number
  offset: number
}

export type JobOut = {
  id: string
  document_id: string
  version_id: string
  status: string
  progress: number
  document_status: string
  error_code: string | null
  error_message: string | null
}

export type PageEntity = {
  entity_id: string
  type: string
  label: string
  evidence: string
  confidence: number
  status: string
}

export type PageOut = {
  document_id: string
  version_id: string
  page_number: intNumber
  text: string
  ocr_confidence: number | null
  method: string
  entities: PageEntity[]
}
type intNumber = number

export type UploadItemResult = {
  filename: string
  document_id?: string
  version_id?: string
  job_id?: string
  status: string
  duplicate_warning?: boolean
  duplicate_document_id?: string
  error_code?: string
  error_message?: string
}

export type SearchResultItem = {
  document_id: string
  title: string
  category: string
  group: string
  sensitivity: string
  status: string
  student_roll: string | null
  document_date: string | null
  amount: string | null
  reference_number: string | null
  original_filename: string | null
  matched_page: number | null
  snippet: string | null
  score: number
  created_at: string
}

export type SearchResponse = {
  items: SearchResultItem[]
  total: number
  limit: number
  offset: number
  semantic_requested: boolean
  semantic_used: boolean
  semantic_fallback: boolean
  semantic_status: string
  semantic_message: string | null
}

export type AuditLogOut = {
  id: string
  actor_id: string | null
  actor_label: string
  action: string
  document_id: string | null
  version_id: string | null
  sensitivity_snapshot: string | null
  details: Record<string, unknown>
  created_at: string
}

export type AuditListResponse = {
  items: AuditLogOut[]
  total: number
  limit: number
  offset: number
}

export type GraphNodeOut = {
  id: string
  type: string
  label: string
  identifier?: string | null
  document_ids?: string[]
}
export type GraphSearchResultOut = {
  node_id: string
  type: string
  label: string
  identifier?: string | null
  category?: string | null
  distinction?: string | null
  match_type: string
  score: number
  document_ids: string[]
  document_title?: string | null
  filename?: string | null
}
export type GraphSearchPathOut = {
  id: string
  label: string
  node_ids: string[]
  edge_ids: string[]
  relation_types: string[]
  target_node_id: string
  confirmed: boolean
}
export type GraphSearchResponse = {
  query: string
  results: GraphSearchResultOut[]
  paths: GraphSearchPathOut[]
  semantic_used: boolean
}
export type GraphEvidenceOut = { document_id: string; page: number; text: string }
export type GraphEdgeOut = {
  id: string
  source: string
  target: string
  type: string
  confidence: number
  status: string
  evidence: GraphEvidenceOut[]
}
export type GraphResponse = { nodes: GraphNodeOut[]; edges: GraphEdgeOut[] }

export type RelatedDocumentOut = {
  document_id: string
  title: string
  category: string
  group: string
  document_date: string | null
  shared_entities: {
    id: string
    type: string
    label: string
    page_number: number
    evidence: string
  }[]
}

export class ApiError extends Error {
  status: number
  code: string
  payload: Record<string, unknown>

  constructor(status: number, code: string, detail: string, payload: Record<string, unknown> = {}) {
    super(detail)
    this.status = status
    this.code = code
    this.payload = payload
  }
}

function buildQuery(params: Record<string, string | number | boolean | undefined | null>) {
  const sp = new URLSearchParams()
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && v !== '') sp.set(k, String(v))
  }
  const qs = sp.toString()
  return qs ? `?${qs}` : ''
}

async function requestJson<T>(
  path: string,
  options: {
    method?: string
    token?: string
    body?: unknown
    formData?: FormData
  } = {},
): Promise<T> {
  const headers: Record<string, string> = {}
  if (options.token) headers.Authorization = `Bearer ${options.token}`
  let body: BodyInit | undefined
  if (options.formData) {
    body = options.formData
  } else if (options.body !== undefined) {
    headers['Content-Type'] = 'application/json'
    body = JSON.stringify(options.body)
  }

  const response = await fetch(`${API_BASE}${path}`, {
    method: options.method || 'GET',
    headers,
    body,
  })
  const text = await response.text()
  const data = text ? (JSON.parse(text) as Record<string, unknown>) : {}
  if (!response.ok) {
    const detail = typeof data.detail === 'string' ? data.detail : `Request failed (${response.status})`
    const code = typeof data.code === 'string' ? data.code : 'REQUEST_FAILED'
    throw new ApiError(response.status, code, detail, data)
  }
  return data as T
}

async function requestBlob(path: string, token: string): Promise<{ blob: Blob; filename: string | null }> {
  const response = await fetch(`${API_BASE}${path}`, {
    headers: { Authorization: `Bearer ${token}` },
  })
  if (!response.ok) {
    const text = await response.text().catch(() => '')
    let parsed: Record<string, unknown> = {}
    try {
      parsed = text ? (JSON.parse(text) as Record<string, unknown>) : {}
    } catch {
      parsed = {}
    }
    const detail = typeof parsed.detail === 'string' ? parsed.detail : `Download failed (${response.status})`
    const code = typeof parsed.code === 'string' ? parsed.code : 'DOWNLOAD_FAILED'
    throw new ApiError(response.status, code, detail, parsed)
  }
  const disposition = response.headers.get('Content-Disposition') || ''
  const match = /filename="([^"]+)"/i.exec(disposition)
  return { blob: await response.blob(), filename: match ? match[1] : null }
}

export function triggerBlobDownload(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  link.click()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}

export const api = {
  health: () => requestJson<HealthResponse>('/health'),

  login: (username: string, password: string) =>
    requestJson<LoginResponse>('/auth/login', { method: 'POST', body: { username, password } }),

  signup: (payload: { username: string; password: string; display_name: string; roll_number: string }) =>
    requestJson<LoginResponse>('/auth/signup', {
      method: 'POST',
      body: { ...payload, portal: 'STUDENT' },
    }),

  me: (token: string) => requestJson<AuthUser>('/auth/me', { token }),

  listUsers: (token: string) => requestJson<AuthUser[]>('/users', { token }),

  createUser: (
    token: string,
    payload: { username: string; password: string; display_name: string; role: UserRole; roll_number?: string | null; active?: boolean; identity_verified?: boolean },
  ) => requestJson<AuthUser>('/users', { method: 'POST', token, body: payload }),

  updateUser: (
    token: string,
    userId: string,
    payload: { display_name?: string; role?: UserRole; roll_number?: string | null; active?: boolean; identity_verified?: boolean; password?: string },
  ) => requestJson<AuthUser>(`/users/${encodeURIComponent(userId)}`, { method: 'PATCH', token, body: payload }),

  uploadDocuments: async (token: string, files: File[], allowDuplicate = false): Promise<{ items: UploadItemResult[] }> => {
    const formData = new FormData()
    for (const file of files) formData.append('files', file)
    if (allowDuplicate) formData.append('allow_duplicate', 'true')
    const response = await fetch(`${API_BASE}/documents/upload${allowDuplicate ? '?allow_duplicate=true' : ''}`, {
      method: 'POST',
      headers: { Authorization: `Bearer ${token}` },
      body: formData,
    })
    const data = await response.json().catch(() => ({}))
    if (!response.ok && !Array.isArray(data?.items)) {
      throw new ApiError(
        response.status,
        typeof data?.code === 'string' ? data.code : 'UPLOAD_FAILED',
        typeof data?.detail === 'string' ? data.detail : `Upload failed (${response.status})`,
        data,
      )
    }
    return { items: Array.isArray(data?.items) ? data.items : [] }
  },

  getJob: (token: string, jobId: string) => requestJson<JobOut>(`/jobs/${encodeURIComponent(jobId)}`, { token }),

  retryJob: (token: string, jobId: string) =>
    requestJson<JobOut>(`/jobs/${encodeURIComponent(jobId)}/retry`, { method: 'POST', token }),

  listDocuments: (
    token: string,
    params: {
      category?: string
      group?: string
      status?: string
      sensitivity?: string
      student_roll?: string
      include_archived?: boolean
      limit?: number
      offset?: number
    } = {},
  ) => requestJson<DocumentListResponse>(`/documents${buildQuery(params)}`, { token }),

  getDocument: (token: string, docId: string, includeArchived = false) =>
    requestJson<DocumentOut>(`/documents/${encodeURIComponent(docId)}${buildQuery({ include_archived: includeArchived || undefined })}`, { token }),

  fetchDocumentFile: (token: string, docId: string, opts: { version_id?: string; download?: boolean } = {}) =>
    requestBlob(`/documents/${encodeURIComponent(docId)}/file${buildQuery(opts)}`, token),

  getDocumentPage: (token: string, docId: string, pageNumber: number, versionId?: string) =>
    requestJson<PageOut>(`/documents/${encodeURIComponent(docId)}/pages/${pageNumber}${buildQuery({ version_id: versionId })}`, { token }),

  fetchDocumentPageImage: (token: string, docId: string, pageNumber: number, versionId?: string) =>
    requestBlob(`/documents/${encodeURIComponent(docId)}/pages/${pageNumber}/image${buildQuery({ version_id: versionId })}`, token),

  updateMetadata: (
    token: string,
    docId: string,
    payload: {
      expected_updated_at: string
      reason: string
      title?: string
      category?: string
      student_roll?: string | null
      document_date?: string | null
      amount?: string | null
      reference_number?: string | null
      metadata?: Record<string, unknown>
    },
  ) => requestJson<DocumentOut>(`/documents/${encodeURIComponent(docId)}/metadata`, { method: 'PATCH', token, body: payload }),

  reviewDocument: (
    token: string,
    docId: string,
    payload: {
      expected_updated_at: string
      reason: string
      status?: 'READY' | 'NEEDS_REVIEW'
      category?: string
      student_roll?: string | null
      sensitivity?: string
      clear_sensitivity_flags?: boolean
      student_visible?: boolean
    },
  ) => requestJson<DocumentOut>(`/documents/${encodeURIComponent(docId)}/review`, { method: 'POST', token, body: payload }),

  listVersions: (token: string, docId: string) =>
    requestJson<VersionOut[]>(`/documents/${encodeURIComponent(docId)}/versions`, { token }),

  uploadVersion: (token: string, docId: string, file: File) => {
    const formData = new FormData()
    formData.append('file', file)
    return requestJson<{ filename: string; document_id: string; version_id: string; version_number: number; job_id: string; status: string }>(
      `/documents/${encodeURIComponent(docId)}/versions`,
      { method: 'POST', token, formData },
    )
  },

  deleteVersion: (token: string, docId: string, versionId: string) =>
    requestJson<{ deleted_version_id: string; document_id: string }>(
      `/documents/${encodeURIComponent(docId)}/versions/${encodeURIComponent(versionId)}`,
      { method: 'DELETE', token },
    ),

  archiveDocument: (token: string, docId: string) =>
    requestJson<DocumentOut>(`/documents/${encodeURIComponent(docId)}/archive`, { method: 'POST', token }),

  restoreDocument: (token: string, docId: string) =>
    requestJson<DocumentOut>(`/documents/${encodeURIComponent(docId)}/restore`, { method: 'POST', token }),

  deleteDocument: (token: string, docId: string, reason: string) =>
    requestJson<{ deleted_document_id: string; deleted_versions: number }>(
      `/documents/${encodeURIComponent(docId)}`,
      { method: 'DELETE', token, body: { confirm: true, reason } },
    ),

  search: (
    token: string,
    params: {
      q?: string
      category?: string
      group?: string
      date_from?: string
      date_to?: string
      amount_min?: string
      amount_max?: string
      roll?: string
      filename?: string
      reference_number?: string
      status?: string
      semantic?: boolean
      sort?: string
      include_archived?: boolean
      limit?: number
      offset?: number
    } = {},
  ) => requestJson<SearchResponse>(`/search${buildQuery(params)}`, { token }),

  exportSearchCsv: (token: string, params: Record<string, string | number | boolean | undefined> = {}) =>
    requestBlob(`/search/export${buildQuery(params)}`, token),

  listAuditLogs: (
    token: string,
    params: { action?: string; document_id?: string; actor_id?: string; date_from?: string; date_to?: string; limit?: number; offset?: number } = {},
  ) => requestJson<AuditListResponse>(`/audit${buildQuery(params)}`, { token }),

  exportAuditCsv: (token: string, params: Record<string, string | undefined> = {}) =>
    requestBlob(`/audit/export${buildQuery(params)}`, token),

  getGraph: (token: string, params: { document_id?: string; depth?: number; max_nodes?: number } = {}) =>
    requestJson<GraphResponse>(`/graph${buildQuery(params)}`, { token }),

  searchGraph: (token: string, q: string, limit = 20) =>
    requestJson<GraphSearchResponse>(`/graph/search${buildQuery({ q, limit })}`, { token }),

  getRelatedDocuments: (token: string, docId: string, limit = 20) =>
    requestJson<RelatedDocumentOut[]>(`/documents/${encodeURIComponent(docId)}/related${buildQuery({ limit })}`, { token }),

  queryAssistant: (
    token: string,
    payload: {
      question: string
      document_ids: string[]
      include_connected_documents?: boolean
      history?: { role: 'user' | 'assistant'; content: string; document_ids?: string[] }[]
    },
  ) =>
    requestJson<AssistantQueryResponse>('/assistant/query', {
      method: 'POST',
      token,
      body: payload,
    }),

  // --- Two-Way Routing & Notifications ---
  listNotifications: (token: string, unreadOnly = false) =>
    requestJson<NotificationListResponse>(`/notifications${buildQuery({ unread_only: unreadOnly || undefined })}`, { token }),

  markNotificationRead: (token: string, notificationId: string) =>
    requestJson<NotificationItem>(`/notifications/${encodeURIComponent(notificationId)}/read`, { method: 'POST', token }),

  markAllNotificationsRead: (token: string) =>
    requestJson<{ updated: number }>('/notifications/read-all', { method: 'POST', token }),

  getStudentSummary: (token: string) =>
    requestJson<StudentSummaryOut>('/student/summary', { token }),

  listStudentDocuments: (token: string, category?: string) =>
    requestJson<RoutingDocumentOut[]>(`/student/documents${buildQuery({ category: category || undefined })}`, { token }),

  listStudentSubmissions: (token: string) =>
    requestJson<StudentSubmissionOut[]>('/student/submissions', { token }),

  submitStudentDocument: (
    token: string,
    payload: { file: File; category?: string; intended_recipient?: string; title?: string; notes?: string },
  ) => {
    const form = new FormData()
    form.append('file', payload.file)
    if (payload.category) form.append('category', payload.category)
    if (payload.intended_recipient) form.append('intended_recipient', payload.intended_recipient)
    if (payload.title) form.append('title', payload.title)
    if (payload.notes) form.append('notes', payload.notes)
    return requestJson<{ document: StudentSubmissionOut; job_id: string }>('/student/submissions', {
      method: 'POST',
      token,
      body: form,
    })
  },

  resubmitStudentCorrection: (token: string, docId: string, file: File, notes?: string) => {
    const form = new FormData()
    form.append('file', file)
    if (notes) form.append('notes', notes)
    return requestJson<{ document: StudentSubmissionOut; job_id: string }>(
      `/student/submissions/${encodeURIComponent(docId)}/resubmit`,
      { method: 'POST', token, body: form },
    )
  },

  fetchStudentSubmissionFile: (token: string, docId: string, versionId?: string) =>
    requestBlob(`/student/submissions/${encodeURIComponent(docId)}/file${buildQuery({ version_id: versionId })}`, token),

  searchStudents: (token: string, q?: string) =>
    requestJson<StudentDirectoryItem[]>(`/routing/students${buildQuery({ q: q || undefined })}`, { token }),

  getRoutingSummary: (token: string) =>
    requestJson<RoutingSummaryOut>('/routing/summary', { token }),

  listIncomingSubmissions: (token: string, params: { review_status?: string; category?: string } = {}) =>
    requestJson<RoutingDocumentOut[]>(`/routing/incoming-submissions${buildQuery(params)}`, { token }),

  listStudentDistribution: (token: string, routing_status?: string) =>
    requestJson<RoutingDocumentOut[]>(`/routing/student-distribution${buildQuery({ routing_status: routing_status || undefined })}`, { token }),

  listUnassignedDocuments: (token: string) =>
    requestJson<RoutingDocumentOut[]>('/routing/unassigned', { token }),

  assignDocumentStudent: (
    token: string,
    docId: string,
    payload: { student_id?: string; student_roll?: string; reason: string; approve_publication?: boolean },
  ) =>
    requestJson<RoutingDocumentOut>(`/routing/documents/${encodeURIComponent(docId)}/assign-student`, {
      method: 'POST',
      token,
      body: payload,
    }),

  publishDocumentToStudent: (
    token: string,
    docId: string,
    payload: { reason: string; student_id?: string; student_roll?: string },
  ) =>
    requestJson<RoutingDocumentOut>(`/routing/documents/${encodeURIComponent(docId)}/publish`, {
      method: 'POST',
      token,
      body: payload,
    }),

  withdrawDocumentFromStudent: (token: string, docId: string, reason: string) =>
    requestJson<RoutingDocumentOut>(`/routing/documents/${encodeURIComponent(docId)}/withdraw`, {
      method: 'POST',
      token,
      body: { reason },
    }),

  reviewStudentSubmission: (
    token: string,
    docId: string,
    payload: {
      action: 'APPROVE' | 'REJECT' | 'REQUEST_CORRECTION' | 'UNDER_REVIEW'
      remarks?: string
      internal_remarks?: string
      category?: string
      publish_to_student?: boolean
      assigned_reviewer_id?: string
    },
  ) =>
    requestJson<RoutingDocumentOut>(`/routing/submissions/${encodeURIComponent(docId)}/review`, {
      method: 'POST',
      token,
      body: payload,
    }),

  uploadDocumentsForStudent: (
    token: string,
    files: File[],
    opts: { recipient_student_id?: string; student_roll?: string; allow_duplicate?: boolean } = {},
  ) => {
    const form = new FormData()
    files.forEach(f => form.append('files', f))
    form.append('intended_recipient_type', 'STUDENT')
    if (opts.recipient_student_id) form.append('recipient_student_id', opts.recipient_student_id)
    if (opts.student_roll) form.append('student_roll', opts.student_roll)
    if (opts.allow_duplicate) form.append('allow_duplicate', 'true')
    return requestJson<{ items: UploadItemResult[] }>('/documents/upload', {
      method: 'POST',
      token,
      body: form,
    })
  },
}

export type AssistantCitation = {
  document_id: string
  filename: string
  title: string
  page_number: number
  excerpt: string
  source_type: 'ocr' | 'metadata' | 'graph' | string
  relationship_status?: string | null
}

export type AssistantToolStep = {
  tool: string
  summary: string
  result_count: number
}

export type AssistantDocumentRef = {
  id: string
  title: string
  filename: string
  category: string
  group: string
  source: 'selected' | 'graph_connected' | string
}

export type AssistantStructuredComparison = {
  documents: {
    document_id: string
    filename: string
    title: string
    category: string
    status: string
  }[]
  fields: {
    name: string
    has_conflict?: boolean
    values: {
      document_id: string
      value: string | null
      citations?: { document_id: string; filename: string; page_number: number; excerpt: string }[]
    }[]
  }[]
}

export type AssistantStructuredSummary = {
  documents: {
    document_id: string
    filename: string
    title: string
    category: string
    status: string
    overview?: string | null
    key_findings?: string[]
    methodology?: string | null
    metadata?: { label: string; value: string }[]
  }[]
}

export type AssistantStructuredExtraction = {
  items: {
    document_id: string
    filename: string
    fields: { label: string; value: string; page_number: number }[]
  }[]
}

export type AssistantQueryResponse = {
  answer: string
  intent: string
  answer_type?: 'summary' | 'comparison' | 'factual' | 'extraction' | 'graph' | 'insufficient' | string
  verification_status?: 'verified_evidence' | 'source_backed' | 'needs_verification' | 'student_rbac' | string
  insufficient_evidence: boolean
  citations: AssistantCitation[]
  tool_trace: AssistantToolStep[]
  scoped_documents: AssistantDocumentRef[]
  provider: string
  structured?: AssistantStructuredComparison | AssistantStructuredSummary | AssistantStructuredExtraction | Record<string, unknown> | null
  limitations?: string[]
  scope?: {
    selected_document_ids: string[]
    included_graph_document_ids: string[]
    graph_expansion_enabled: boolean
  }
}

export type NotificationItem = {
  id: string
  user_id: string
  document_id: string | null
  type: string
  title: string
  message: string
  is_read: boolean
  created_at: string
}

export type NotificationListResponse = {
  items: NotificationItem[]
  unread_count: number
  total: number
}

export type StudentDirectoryItem = {
  id: string
  username: string
  display_name: string
  roll_number: string | null
  identity_verified: boolean
  active: boolean
}

export type RoutingDocumentOut = {
  id: string
  title: string
  filename: string
  category: string
  group: string
  sensitivity: string
  status: string
  student_roll: string | null
  student_name: string | null
  uploaded_by: string | null
  uploader_name: string | null
  uploader_role: string | null
  owner_student_id: string | null
  recipient_student_id: string | null
  intended_recipient_type: string
  submission_type: string
  routing_status: string
  review_status: string
  review_remarks: string | null
  internal_remarks: string | null
  assigned_reviewer_id: string | null
  assigned_reviewer_name: string | null
  approved_by: string | null
  approved_at: string | null
  published_at: string | null
  student_visible: boolean
  detected_student_rolls: string[]
  review_reasons: unknown[]
  active_version_id: string | null
  pending_version_id: string | null
  version_count: number
  is_new: boolean
  created_at: string
  updated_at: string
}

export type StudentSubmissionOut = {
  id: string
  title: string
  filename: string
  category: string
  submission_type: string
  intended_recipient_type: string
  routing_status: string
  review_status: string
  review_remarks: string | null
  student_roll: string | null
  student_visible: boolean
  ai_status: string
  versions: VersionOut[]
  created_at: string
  updated_at: string
}

export type RoutingSummaryOut = {
  incoming_submissions: number
  pending_reviews: number
  published_student_documents: number
  unassigned_documents: number
  correction_requests: number
}

export type StudentSummaryOut = {
  my_documents: number
  my_submissions: number
  pending_corrections: number
  new_documents: number
  unread_notifications: number
}
