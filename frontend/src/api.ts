export type SessionSummary = {
  profile: string
  session_id: string
  title: string
  title_overridden: boolean
  hidden: boolean
  workspace: string | null
  created_at: string | null
  last_activity_at: string | null
  message_count: number
  last_synced_at: string | null
  source_present: boolean
  last_discovered_at: string | null
  indexed: boolean
}

export type Message = {
  message_index: number
  role: 'user' | 'assistant'
  timestamp: string | null
  markdown: string
}

export type MessagePage = {
  start: number
  limit: number
  total: number
  items: Message[]
}

export type SyncResult = {
  profile: string
  session_id: string
  added_messages: number
  message_count: number
  last_complete_offset: number
  up_to_date: boolean
  rebuilt: boolean
}

export type ArchiveResult = {
  profile: string
  session_id: string
  path: string
  message_count: number
  exported_at: string
  sha256: string
}

export type DiscoveryResult = {
  sources: string[]
  found: number
  added: number
  refreshed: number
  unavailable: number
}

export type SearchResult = {
  query: string
  total: number
  message_indexes: number[]
}

export type BookmarkBackupItem = {
  message_index: number
  title: string
}

export type BookmarkBackup = {
  schema_version: 1
  profile: string
  session_id: string
  session_title: string
  exported_at: string
  bookmarks: BookmarkBackupItem[]
}

export type DocumentSummary = {
  id: string
  title: string
  path: string
  modified_at: string
  size: number
}

export type Annotation = {
  id: number
  target_type: 'message' | 'document'
  profile: string | null
  session_id: string | null
  message_index: number | null
  document_id: string | null
  document_path: string | null
  start_line: number
  end_line: number
  selected_text: string
  prefix: string
  suffix: string
  content_hash: string
  note: string
  // Markdown source of the annotated lines and the heading lines above them.
  // null on annotations saved before this was captured, when the source changed.
  source_text: string | null
  source_context: string | null
  // Language of the fenced code block the annotation starts inside ('' if the fence has
  // none); null when it does not start inside a fence or was saved before this existed.
  source_fence: string | null
  created_at: string
  updated_at: string
}

export type AnnotationDraft = {
  start_line: number
  end_line: number
  selected_text: string
  prefix: string
  suffix: string
  note: string
}

export type DeckRun = { kind: string; role: string; project: string }

// What `deck list --json` prints, passed through (run only for a hive run's session).
export type DeckSession = {
  harness: string
  session_id: string
  short_id: string
  title: string
  last_activity: string | null
  issue: string | null
  folder: string | null
  run?: DeckRun
}

export type DeckAction = { at: string | null; line: string }

export type DeckNowSession = {
  harness: string
  session_id: string
  short_id: string
  title: string
  run?: DeckRun & { id: number }
  issue: string | null
  folder: string | null
  last_change: string
  state: string | null
  actions: DeckAction[]
  error?: string
}

export type DeckMidTurn = {
  run: DeckRun & { id: number }
  session_id: string | null
  since: string
  transcript_found: boolean
  call: DeckAction | null
  call_state: 'in_flight' | 'no_result_since' | 'between_calls' | 'not_read' | 'no_call_read' | null
  size: number | null
  error?: string
}

export type DeckNow = {
  minutes: number
  at: string
  sessions: DeckNowSession[]
  mid_turn: DeckMidTurn[]
}

export type DeckSessionFilters = {
  all?: boolean
  harness?: 'claude_code' | 'codex' | 'omp' | 'agy'
  since?: string
  search?: string
}

// The backend refuses writes without this header (SV D9).
const WRITE_HEADERS = { 'X-Viewer-Write': '1' }

const documentCache = new Map<string, string>()

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const write = init?.method !== undefined
  const response = await fetch(
    url,
    write ? { ...init, headers: { ...WRITE_HEADERS, ...init.headers } } : init,
  )
  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`
    try {
      const body = (await response.json()) as { detail?: string }
      detail = body.detail ?? detail
    } catch {
      // Keep the HTTP status when the response has no JSON error body.
    }
    throw new Error(detail)
  }
  return response.json() as Promise<T>
}

function sessionPath(session: SessionSummary) {
  return `/api/sessions/${encodeURIComponent(session.profile)}/${encodeURIComponent(session.session_id)}`
}

export async function fetchSessions(): Promise<SessionSummary[]> {
  const response = await request<{ items: SessionSummary[] }>('/api/sessions?limit=500')
  return response.items
}

export async function fetchDocuments(): Promise<DocumentSummary[]> {
  const response = await request<{ items: DocumentSummary[] }>('/api/documents')
  return response.items
}

export async function fetchDocument(
  document: DocumentSummary,
  force = false,
): Promise<string> {
  const cacheKey = `${document.id}:${document.modified_at}:${document.size}`
  if (!force) {
    const cached = documentCache.get(cacheKey)
    if (cached !== undefined) return cached
  }
  const response = await fetch(`/api/documents/${encodeURIComponent(document.id)}`, {
    cache: force ? 'reload' : 'default',
  })
  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`
    try {
      const body = (await response.json()) as { detail?: string }
      detail = body.detail ?? detail
    } catch {
      // Keep the HTTP status when the response has no JSON error body.
    }
    throw new Error(detail)
  }
  const markdown = await response.text()
  for (const key of documentCache.keys()) {
    if (key.startsWith(`${document.id}:`)) documentCache.delete(key)
  }
  documentCache.set(cacheKey, markdown)
  return markdown
}

export function discoverSessions(): Promise<DiscoveryResult> {
  return request<DiscoveryResult>('/api/sessions/discover', { method: 'POST' })
}

export function fetchMessages(
  session: SessionSummary,
  start: number,
  limit: number,
  signal?: AbortSignal,
): Promise<MessagePage> {
  const query = new URLSearchParams({ start: String(start), limit: String(limit) })
  return request<MessagePage>(`${sessionPath(session)}/messages?${query}`, { signal })
}

export function syncSession(session: SessionSummary): Promise<SyncResult> {
  return request<SyncResult>(`${sessionPath(session)}/sync`, { method: 'POST' })
}

export function updateSessionTitle(
  session: SessionSummary,
  title: string,
): Promise<SessionSummary> {
  return request<SessionSummary>(`${sessionPath(session)}/title`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ title }),
  })
}

export function resetSessionTitle(session: SessionSummary): Promise<SessionSummary> {
  return request<SessionSummary>(`${sessionPath(session)}/title`, { method: 'DELETE' })
}

export function updateSessionVisibility(
  session: SessionSummary,
  hidden: boolean,
): Promise<SessionSummary> {
  return request<SessionSummary>(`${sessionPath(session)}/visibility`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ hidden }),
  })
}

export function archiveSession(session: SessionSummary): Promise<ArchiveResult> {
  return request<ArchiveResult>(`${sessionPath(session)}/archive`, { method: 'POST' })
}

export function searchMessages(
  session: SessionSummary,
  query: string,
  signal?: AbortSignal,
): Promise<SearchResult> {
  const parameters = new URLSearchParams({ q: query })
  return request<SearchResult>(`${sessionPath(session)}/search?${parameters}`, { signal })
}

export function exportBookmarkBackup(
  session: SessionSummary,
  bookmarks: BookmarkBackupItem[],
): Promise<BookmarkBackup> {
  return request<BookmarkBackup>(`${sessionPath(session)}/bookmarks`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ bookmarks }),
  })
}

export function restoreBookmarkBackup(
  session: SessionSummary,
): Promise<BookmarkBackup> {
  return request<BookmarkBackup>(`${sessionPath(session)}/bookmarks`)
}

export async function fetchSessionAnnotations(
  session: SessionSummary,
): Promise<Annotation[]> {
  const response = await request<{ items: Annotation[] }>(
    `${sessionPath(session)}/annotations`,
  )
  return response.items
}

export function createSessionAnnotation(
  session: SessionSummary,
  messageIndex: number,
  draft: AnnotationDraft,
): Promise<Annotation> {
  return request<Annotation>(`${sessionPath(session)}/annotations`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ...draft, message_index: messageIndex }),
  })
}

export async function fetchDocumentAnnotations(
  document: DocumentSummary,
): Promise<Annotation[]> {
  const response = await request<{ items: Annotation[] }>(
    `/api/documents/${encodeURIComponent(document.id)}/annotations`,
  )
  return response.items
}

export function createDocumentAnnotation(
  document: DocumentSummary,
  draft: AnnotationDraft,
): Promise<Annotation> {
  return request<Annotation>(
    `/api/documents/${encodeURIComponent(document.id)}/annotations`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(draft),
    },
  )
}

export function updateAnnotation(id: number, note: string): Promise<Annotation> {
  return request<Annotation>(`/api/annotations/${id}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ note }),
  })
}

export async function deleteAnnotation(id: number): Promise<void> {
  const response = await fetch(`/api/annotations/${id}`, {
    method: 'DELETE',
    headers: WRITE_HEADERS,
  })
  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`
    try {
      const body = (await response.json()) as { detail?: string }
      detail = body.detail ?? detail
    } catch {
      // Keep the HTTP status when the response has no JSON error body.
    }
    throw new Error(detail)
  }
}

export async function fetchDeckSessions(filters: DeckSessionFilters = {}): Promise<DeckSession[]> {
  const parameters = new URLSearchParams()
  if (filters.all) parameters.set('all', 'true')
  if (filters.harness) parameters.set('harness', filters.harness)
  if (filters.since) parameters.set('since', filters.since)
  if (filters.search) parameters.set('search', filters.search)
  const response = await request<{ sessions: DeckSession[] }>(
    `/api/deck/sessions?${parameters}`,
  )
  return response.sessions
}

export async function fetchDeckNow(minutes?: number): Promise<DeckNow> {
  const query = minutes === undefined ? '' : `?minutes=${minutes}`
  return request<DeckNow>(`/api/deck/now${query}`)
}
