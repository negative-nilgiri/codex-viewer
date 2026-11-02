import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import { Virtuoso, type VirtuosoHandle } from 'react-virtuoso'
import {
  archiveSession,
  createSessionAnnotation,
  deleteAnnotation,
  discoverSessions,
  exportBookmarkBackup,
  fetchDocuments,
  fetchMessages,
  fetchSessionAnnotations,
  fetchSessions,
  resetSessionTitle,
  restoreBookmarkBackup,
  searchMessages,
  syncSession,
  updateAnnotation,
  updateSessionVisibility,
  updateSessionTitle,
  type Annotation,
  type AnnotationDraft,
  type DocumentSummary,
  type Message,
  type SessionSummary,
} from './api'
import { AnnotationsPanel, AnnotationsToggle } from './components/AnnotationsPanel'
import { CopyButton } from './components/CopyButton'
import { DocumentViewer } from './DocumentViewer'
import { MessageCard } from './MessageCard'
import './App.css'

const BLOCK_SIZE = 30
const MAX_CACHED_BLOCKS = 7

type BlockStatus = 'loading' | 'error'

type FoldState = {
  defaultCollapsed: boolean
  exceptions: Set<number>
}

type Bookmark = {
  messageIndex: number
  title: string
}

function EyeIcon({ crossed = false }: { crossed?: boolean }) {
  return (
    <svg aria-hidden="true" className="eye-icon" viewBox="0 0 24 24">
      <path d="M2.5 12s3.5-6 9.5-6 9.5 6 9.5 6-3.5 6-9.5 6-9.5-6-9.5-6Z" />
      <circle cx="12" cy="12" r="2.8" />
      {crossed && <path d="m4 4 16 16" />}
    </svg>
  )
}

function displayClockTime(value: string | null) {
  if (!value) return 'Unknown'
  const parsed = new Date(value)
  return Number.isNaN(parsed.valueOf())
    ? value
    : parsed.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
}

function displayDocumentModified(value: string) {
  const parsed = new Date(value)
  return Number.isNaN(parsed.valueOf())
    ? value
    : parsed.toLocaleDateString([], { month: 'short', day: 'numeric', year: 'numeric' })
}

function activityDay(value: string | null) {
  if (!value) return { key: 'unknown', label: 'Unknown activity date' }
  const parsed = new Date(value)
  if (Number.isNaN(parsed.valueOf())) return { key: value, label: value }
  const day = new Date(parsed.getFullYear(), parsed.getMonth(), parsed.getDate())
  const today = new Date()
  const todayStart = new Date(today.getFullYear(), today.getMonth(), today.getDate())
  const difference = Math.round((todayStart.valueOf() - day.valueOf()) / 86_400_000)
  const key = `${day.getFullYear()}-${day.getMonth() + 1}-${day.getDate()}`
  if (difference === 0) return { key, label: 'Today' }
  if (difference === 1) return { key, label: 'Yesterday' }
  return {
    key,
    label: parsed.toLocaleDateString([], {
      weekday: 'long',
      year: 'numeric',
      month: 'short',
      day: 'numeric',
    }),
  }
}

function groupSessions(sessions: SessionSummary[]) {
  const groups: Array<{ key: string; label: string; sessions: SessionSummary[] }> = []
  for (const session of sessions) {
    const day = activityDay(session.last_activity_at ?? session.created_at)
    const current = groups.at(-1)
    if (current?.key === day.key) current.sessions.push(session)
    else groups.push({ ...day, sessions: [session] })
  }
  return groups
}

function sessionIdentity(session: SessionSummary) {
  return `${session.profile}:${session.session_id}`
}

function selectedVisibleSession(
  sessions: SessionSummary[],
  current: SessionSummary | null,
) {
  const visible = sessions.filter((session) => !session.hidden)
  if (!current) return visible[0] ?? null
  return (
    visible.find((item) => sessionIdentity(item) === sessionIdentity(current)) ??
    visible[0] ??
    null
  )
}

function blockStartFor(index: number) {
  return Math.floor(index / BLOCK_SIZE) * BLOCK_SIZE
}

function foldStorageKey(session: SessionSummary) {
  return `codex-sessions-viewer:folds:${sessionIdentity(session)}`
}

function watchStorageKey(session: SessionSummary) {
  return `codex-sessions-viewer:watch:${sessionIdentity(session)}`
}

function bookmarkStorageKey(session: SessionSummary) {
  return `codex-sessions-viewer:bookmarks:${sessionIdentity(session)}`
}

function parseBookmarks(stored: string | null): Bookmark[] {
  if (!stored) return []
  const parsed: unknown = JSON.parse(stored)
  if (!Array.isArray(parsed)) return []
  return parsed
    .filter(
      (item): item is Bookmark =>
        typeof item === 'object' &&
        item !== null &&
        Number.isInteger((item as Bookmark).messageIndex) &&
        (item as Bookmark).messageIndex > 0 &&
        typeof (item as Bookmark).title === 'string',
    )
    .sort((left, right) => left.messageIndex - right.messageIndex)
}

function loadBookmarks(storageKey: string): Bookmark[] {
  try {
    return parseBookmarks(localStorage.getItem(storageKey))
  } catch (error) {
    console.warn('Could not restore message bookmarks', error)
    return []
  }
}

function defaultBookmarkTitle(message: Message) {
  const excerpt = message.markdown
    .split('\n')
    .map((line) => line.trim())
    .find(Boolean)
    ?.replace(/^#{1,6}\s+/, '')
    .replace(/\s+/g, ' ')
  if (!excerpt) return `Message ${message.message_index}`
  return excerpt.length > 72 ? `${excerpt.slice(0, 71)}…` : excerpt
}

function loadFoldState(session: SessionSummary): FoldState {
  try {
    const stored = localStorage.getItem(foldStorageKey(session))
    if (!stored) return { defaultCollapsed: false, exceptions: new Set() }
    const parsed = JSON.parse(stored) as {
      defaultCollapsed?: unknown
      exceptions?: unknown
    }
    const exceptions = Array.isArray(parsed.exceptions)
      ? parsed.exceptions.filter(
          (value): value is number => Number.isInteger(value) && value > 0,
        )
      : []
    return {
      defaultCollapsed: parsed.defaultCollapsed === true,
      exceptions: new Set(exceptions),
    }
  } catch (error) {
    console.warn('Could not restore folded messages', error)
    return { defaultCollapsed: false, exceptions: new Set() }
  }
}

function Transcript({
  session,
  onSynced,
}: {
  session: SessionSummary
  onSynced: () => Promise<void>
}) {
  const bookmarkKey = bookmarkStorageKey(session)
  const virtuoso = useRef<VirtuosoHandle>(null)
  const searchInput = useRef<HTMLInputElement>(null)
  const blocksRef = useRef(new Map<number, Message[]>())
  const accessOrder = useRef<number[]>([])
  const requests = useRef(new Map<number, AbortController>())
  const syncInFlight = useRef(false)
  const atLiveTail = useRef(false)
  const visibleRangeRef = useRef({ start: 0, end: -1 })
  const mounted = useRef(false)
  const [blocks, setBlocks] = useState(new Map<number, Message[]>())
  const [statuses, setStatuses] = useState(new Map<number, BlockStatus>())
  const [total, setTotal] = useState(session.message_count)
  const [visibleRange, setVisibleRange] = useState({ start: 0, end: -1 })
  const [syncing, setSyncing] = useState(false)
  const [archiving, setArchiving] = useState(false)
  const [editingTitle, setEditingTitle] = useState(false)
  const [titleDraft, setTitleDraft] = useState(session.title)
  const [savingTitle, setSavingTitle] = useState(false)
  const [notice, setNotice] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [newMessages, setNewMessages] = useState(0)
  const [searchOpen, setSearchOpen] = useState(false)
  const [searchQuery, setSearchQuery] = useState('')
  const [searchResults, setSearchResults] = useState<number[]>([])
  const [searchResultIndex, setSearchResultIndex] = useState(-1)
  const [searchTarget, setSearchTarget] = useState<number | null>(null)
  const [searching, setSearching] = useState(false)
  const [searchError, setSearchError] = useState<string | null>(null)
  const [goToValue, setGoToValue] = useState('')
  const [directJumpTarget, setDirectJumpTarget] = useState<number | null>(null)
  const [bookmarks, setBookmarks] = useState<Bookmark[]>(() => loadBookmarks(bookmarkKey))
  const [bookmarkOperation, setBookmarkOperation] = useState<'export' | 'restore' | null>(null)
  const [annotations, setAnnotations] = useState<Annotation[]>([])
  const [focusAnnotationId, setFocusAnnotationId] = useState<number | null>(null)
  const [annotationsOpen, setAnnotationsOpen] = useState(false)
  const [foldState, setFoldState] = useState<FoldState>(() => loadFoldState(session))
  const [watching, setWatching] = useState(
    () => localStorage.getItem(watchStorageKey(session)) === 'true',
  )

  useEffect(() => {
    mounted.current = true
    const activeRequests = requests.current
    return () => {
      mounted.current = false
      activeRequests.forEach((controller) => controller.abort())
      activeRequests.clear()
    }
  }, [])

  useEffect(() => {
    let active = true
    fetchSessionAnnotations(session)
      .then((loaded) => {
        if (active) setAnnotations(loaded)
      })
      .catch((caught: unknown) => {
        if (active) setError(caught instanceof Error ? caught.message : String(caught))
      })
    return () => {
      active = false
    }
  }, [session])

  useEffect(() => {
    if (!notice) return
    const timer = window.setTimeout(() => setNotice(null), 5000)
    return () => window.clearTimeout(timer)
  }, [notice])

  useEffect(() => {
    try {
      localStorage.setItem(
        foldStorageKey(session),
        JSON.stringify({
          defaultCollapsed: foldState.defaultCollapsed,
          exceptions: [...foldState.exceptions],
        }),
      )
    } catch (error) {
      console.warn('Could not persist folded messages', error)
    }
  }, [foldState, session])

  useEffect(() => {
    localStorage.setItem(watchStorageKey(session), String(watching))
  }, [session, watching])

  useEffect(() => {
    try {
      localStorage.setItem(bookmarkKey, JSON.stringify(bookmarks))
    } catch (error) {
      console.warn('Could not persist message bookmarks', error)
    }
  }, [bookmarkKey, bookmarks])

  useEffect(() => {
    function handleBookmarkStorage(event: StorageEvent) {
      if (event.storageArea !== localStorage || event.key !== bookmarkKey) return
      try {
        const incoming = parseBookmarks(event.newValue)
        setBookmarks((current) =>
          JSON.stringify(current) === JSON.stringify(incoming) ? current : incoming,
        )
      } catch (error) {
        console.warn('Could not synchronize message bookmarks', error)
      }
    }

    window.addEventListener('storage', handleBookmarkStorage)
    return () => window.removeEventListener('storage', handleBookmarkStorage)
  }, [bookmarkKey])

  useEffect(() => {
    function handleFindShortcut(event: KeyboardEvent) {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'f') {
        event.preventDefault()
        if (searchOpen) {
          searchInput.current?.focus()
          searchInput.current?.select()
        } else {
          setSearchOpen(true)
        }
      } else if (event.key === 'Escape' && searchOpen) {
        event.preventDefault()
        setSearchOpen(false)
        setSearchTarget(null)
      }
    }

    window.addEventListener('keydown', handleFindShortcut)
    return () => window.removeEventListener('keydown', handleFindShortcut)
  }, [searchOpen])

  useEffect(() => {
    if (!searchOpen) return
    const frame = window.requestAnimationFrame(() => {
      searchInput.current?.focus()
      searchInput.current?.select()
    })
    return () => window.cancelAnimationFrame(frame)
  }, [searchOpen])

  const toggleMessage = useCallback((messageIndex: number) => {
    setFoldState((current) => {
      const exceptions = new Set(current.exceptions)
      if (exceptions.has(messageIndex)) exceptions.delete(messageIndex)
      else exceptions.add(messageIndex)
      return { ...current, exceptions }
    })
  }, [])

  const touchBlock = useCallback((start: number) => {
    accessOrder.current = [
      ...accessOrder.current.filter((candidate) => candidate !== start),
      start,
    ]
  }, [])

  const loadBlock = useCallback(
    (start: number, retry = false) => {
      if (start < 0 || start >= total) return
      if (!retry && blocksRef.current.has(start)) {
        touchBlock(start)
        return
      }
      if (requests.current.has(start)) return

      const controller = new AbortController()
      requests.current.set(start, controller)
      setStatuses((current) => {
        const next = new Map(current)
        next.set(start, 'loading')
        return next
      })

      fetchMessages(session, start, BLOCK_SIZE, controller.signal)
        .then((page) => {
          if (!mounted.current) return
          touchBlock(start)
          const next = new Map(blocksRef.current)
          next.set(start, page.items)
          while (accessOrder.current.length > MAX_CACHED_BLOCKS) {
            const evicted = accessOrder.current.shift()
            if (evicted !== undefined) next.delete(evicted)
          }
          blocksRef.current = next
          setBlocks(next)
          setStatuses((current) => {
            const updated = new Map(current)
            updated.delete(start)
            return updated
          })
        })
        .catch((caught: unknown) => {
          if (!mounted.current || controller.signal.aborted) return
          console.error(`Could not load message block ${start}`, caught)
          setStatuses((current) => {
            const next = new Map(current)
            next.set(start, 'error')
            return next
          })
        })
        .finally(() => {
          if (requests.current.get(start) === controller) {
            requests.current.delete(start)
          }
        })
    },
    [session, total, touchBlock],
  )

  const loadVisibleRange = useCallback(
    ({ startIndex, endIndex }: { startIndex: number; endIndex: number }) => {
      visibleRangeRef.current = { start: startIndex, end: endIndex }
      setVisibleRange({ start: startIndex, end: endIndex })
      if (endIndex >= total - 1) setNewMessages(0)
      const first = blockStartFor(startIndex)
      const last = blockStartFor(endIndex)
      for (let start = first - BLOCK_SIZE; start <= last + BLOCK_SIZE; start += BLOCK_SIZE) {
        if (start >= 0 && start < total) loadBlock(start)
      }
    },
    [loadBlock, total],
  )

  const revealSearchResult = useCallback(
    (messageIndex: number) => {
      const index = messageIndex - 1
      setSearchTarget(messageIndex)
      loadBlock(blockStartFor(index))
      virtuoso.current?.scrollToIndex({ index, align: 'center' })
    },
    [loadBlock],
  )

  useEffect(() => {
    if (!searchOpen || !searchQuery.length) return

    const controller = new AbortController()
    const timer = window.setTimeout(() => {
      setSearching(true)
      setSearchError(null)
      searchMessages(session, searchQuery, controller.signal)
        .then((result) => {
          const firstVisibleMessage = visibleRangeRef.current.start + 1
          const following = result.message_indexes.findIndex(
            (messageIndex) => messageIndex >= firstVisibleMessage,
          )
          const selectedResult = result.total ? (following >= 0 ? following : 0) : -1
          setSearchResults(result.message_indexes)
          setSearchResultIndex(selectedResult)
          if (selectedResult >= 0) revealSearchResult(result.message_indexes[selectedResult])
          else setSearchTarget(null)
        })
        .catch((caught: unknown) => {
          if (caught instanceof DOMException && caught.name === 'AbortError') return
          setSearchResults([])
          setSearchResultIndex(-1)
          setSearchTarget(null)
          setSearchError(caught instanceof Error ? caught.message : String(caught))
        })
        .finally(() => {
          if (!controller.signal.aborted) setSearching(false)
        })
    }, 150)

    return () => {
      window.clearTimeout(timer)
      controller.abort()
    }
  }, [revealSearchResult, searchOpen, searchQuery, session])

  function messageAt(index: number) {
    const start = blockStartFor(index)
    return blocks.get(start)?.[index - start]
  }

  const invalidateFrom = useCallback((start: number) => {
    requests.current.forEach((controller, blockStart) => {
      if (blockStart >= start) {
        controller.abort()
        requests.current.delete(blockStart)
      }
    })
    accessOrder.current = accessOrder.current.filter((blockStart) => blockStart < start)
    const next = new Map(blocksRef.current)
    for (const blockStart of next.keys()) {
      if (blockStart >= start) next.delete(blockStart)
    }
    blocksRef.current = next
    setBlocks(next)
  }, [])

  // Sync only appends, so cached messages stay valid. Fetching the blocks that gained
  // messages before showing them keeps the messages on screen from turning into placeholders.
  const refreshBlocks = useCallback(
    async (starts: number[]) => {
      const unique = [...new Set(starts)]
      unique.forEach((start) => {
        requests.current.get(start)?.abort()
        requests.current.delete(start)
      })
      const pages = await Promise.all(
        unique.map((start) => fetchMessages(session, start, BLOCK_SIZE)),
      )
      if (!mounted.current) return
      const next = new Map(blocksRef.current)
      unique.forEach((start, position) => {
        next.set(start, pages[position].items)
        touchBlock(start)
      })
      blocksRef.current = next
      setBlocks(next)
    },
    [session, touchBlock],
  )

  const synchronize = useCallback(async (automatic = false) => {
    if (syncInFlight.current) return
    syncInFlight.current = true
    if (!automatic) {
      setSyncing(true)
      setNotice(null)
    }
    setError(null)
    try {
      const previousTotal = total
      const result = await syncSession(session)
      const observedNewMessages = Math.max(0, result.message_count - previousTotal)
      const messageCountChanged = result.message_count !== previousTotal
      if (result.rebuilt || result.message_count < previousTotal) {
        invalidateFrom(0)
      } else if (observedNewMessages) {
        await refreshBlocks([
          blockStartFor(previousTotal),
          blockStartFor(result.message_count - 1),
        ])
        // At the bottom with Watch on, Virtuoso's followOutput scrolls to the new messages instead.
        if (!automatic || !atLiveTail.current) {
          setNewMessages((current) => current + observedNewMessages)
        }
      }
      setTotal(result.message_count)
      if (messageCountChanged || result.added_messages || result.rebuilt || !automatic) {
        await onSynced()
      }
      if (!automatic) {
        const availableMessages = observedNewMessages || result.added_messages
        setNotice(
          availableMessages
            ? `${availableMessages} new message${availableMessages === 1 ? '' : 's'} available.`
            : 'Session is already up to date.',
        )
      }
    } catch (caught: unknown) {
      setError(caught instanceof Error ? caught.message : String(caught))
    } finally {
      syncInFlight.current = false
      if (!automatic) setSyncing(false)
    }
  }, [invalidateFrom, onSynced, refreshBlocks, session, total])

  const watchActive = watching && session.indexed && session.source_present

  async function archiveConversation() {
    if (archiving || !session.indexed) return
    const confirmed = window.confirm(
      `Archive ${total} currently indexed message${total === 1 ? '' : 's'}? This does not synchronize the source first, and it overwrites any existing archive for this session.`,
    )
    if (!confirmed) return
    setArchiving(true)
    setError(null)
    try {
      const result = await archiveSession(session)
      setNotice(
        `Archived ${result.message_count} message${result.message_count === 1 ? '' : 's'}.`,
      )
    } catch (caught: unknown) {
      setError(caught instanceof Error ? caught.message : String(caught))
    } finally {
      setArchiving(false)
    }
  }

  useEffect(() => {
    if (!watchActive) return
    const timer = window.setInterval(() => void synchronize(true), 2000)
    return () => window.clearInterval(timer)
  }, [synchronize, watchActive])

  useEffect(() => {
    if (directJumpTarget === null) return
    if (!blocks.has(blockStartFor(directJumpTarget))) return
    const frame = window.requestAnimationFrame(() => {
      virtuoso.current?.scrollToIndex({ index: directJumpTarget, align: 'start' })
      setDirectJumpTarget(null)
    })
    return () => window.cancelAnimationFrame(frame)
  }, [blocks, directJumpTarget])

  function jumpTo(index: number) {
    if (!total) return
    loadBlock(blockStartFor(index))
    virtuoso.current?.scrollToIndex({ index, align: index === 0 ? 'start' : 'end' })
  }

  function jumpToMessage(messageIndex: number) {
    if (messageIndex < 1 || messageIndex > total) return
    const index = messageIndex - 1
    setDirectJumpTarget(index)
    loadBlock(blockStartFor(index))
  }

  function expandMessage(messageIndex: number) {
    setFoldState((current) => {
      const collapsed = current.defaultCollapsed !== current.exceptions.has(messageIndex)
      if (!collapsed) return current
      const exceptions = new Set(current.exceptions)
      if (current.defaultCollapsed) exceptions.add(messageIndex)
      else exceptions.delete(messageIndex)
      return { ...current, exceptions }
    })
  }

  function revealAnnotation(annotation: Annotation) {
    if (annotation.message_index === null) return
    expandMessage(annotation.message_index)
    setFocusAnnotationId(annotation.id)
    jumpToMessage(annotation.message_index)
  }

  const annotateMessage = useCallback(
    async (message: Message, draft: AnnotationDraft) => {
      const created = await createSessionAnnotation(
        session,
        message.message_index,
        draft,
      )
      setAnnotations((current) =>
        [...current, created].sort(
          (left, right) =>
            (left.message_index ?? 0) - (right.message_index ?? 0) ||
            left.start_line - right.start_line,
        ),
      )
    },
    [session],
  )

  async function editAnnotation(annotation: Annotation, note: string) {
    const updated = await updateAnnotation(annotation.id, note)
    setAnnotations((current) =>
      current.map((item) => (item.id === updated.id ? updated : item)),
    )
  }

  async function removeAnnotation(annotation: Annotation) {
    await deleteAnnotation(annotation.id)
    setAnnotations((current) => current.filter((item) => item.id !== annotation.id))
    if (focusAnnotationId === annotation.id) setFocusAnnotationId(null)
  }

  const annotationFocused = useCallback(() => setFocusAnnotationId(null), [])

  function submitGoToMessage(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const messageIndex = Number(goToValue)
    if (!Number.isInteger(messageIndex)) return
    jumpToMessage(messageIndex)
    setGoToValue('')
  }

  const toggleBookmark = useCallback((message: Message) => {
    setBookmarks((current) => {
      const existing = current.some(
        (bookmark) => bookmark.messageIndex === message.message_index,
      )
      if (existing) {
        return current.filter(
          (bookmark) => bookmark.messageIndex !== message.message_index,
        )
      }
      return [
        ...current,
        {
          messageIndex: message.message_index,
          title: defaultBookmarkTitle(message),
        },
      ].sort((left, right) => left.messageIndex - right.messageIndex)
    })
  }, [])

  function updateBookmarkTitle(messageIndex: number, title: string) {
    setBookmarks((current) =>
      current.map((bookmark) =>
        bookmark.messageIndex === messageIndex ? { ...bookmark, title } : bookmark,
      ),
    )
  }

  function removeBookmark(messageIndex: number) {
    setBookmarks((current) =>
      current.filter((bookmark) => bookmark.messageIndex !== messageIndex),
    )
  }

  async function exportBookmarks() {
    if (bookmarkOperation) return
    setBookmarkOperation('export')
    setError(null)
    try {
      const snapshot = await exportBookmarkBackup(
        session,
        bookmarks.map((bookmark) => ({
          message_index: bookmark.messageIndex,
          title: bookmark.title,
        })),
      )
      const count = snapshot.bookmarks.length
      setNotice(`Exported ${count} bookmark${count === 1 ? '' : 's'}.`)
    } catch (caught: unknown) {
      setError(caught instanceof Error ? caught.message : String(caught))
    } finally {
      setBookmarkOperation(null)
    }
  }

  async function restoreBookmarks() {
    if (bookmarkOperation) return
    setBookmarkOperation('restore')
    setError(null)
    try {
      const snapshot = await restoreBookmarkBackup(session)
      const count = snapshot.bookmarks.length
      const confirmed = window.confirm(
        `Replace ${bookmarks.length} local bookmark${bookmarks.length === 1 ? '' : 's'} with ${count} from the backup exported ${new Date(snapshot.exported_at).toLocaleString()}?`,
      )
      if (!confirmed) return
      setBookmarks(
        snapshot.bookmarks.map((bookmark) => ({
          messageIndex: bookmark.message_index,
          title: bookmark.title,
        })),
      )
      setNotice(`Restored ${count} bookmark${count === 1 ? '' : 's'}.`)
    } catch (caught: unknown) {
      setError(caught instanceof Error ? caught.message : String(caught))
    } finally {
      setBookmarkOperation(null)
    }
  }

  function jumpToLatest() {
    setNewMessages(0)
    jumpTo(total - 1)
  }

  function stepSearch(direction: 1 | -1) {
    if (!searchResults.length) return
    const next =
      (searchResultIndex + direction + searchResults.length) % searchResults.length
    setSearchResultIndex(next)
    revealSearchResult(searchResults[next])
  }

  function closeSearch() {
    setSearchOpen(false)
    setSearchTarget(null)
  }

  function updateSearchQuery(query: string) {
    setSearchQuery(query)
    if (query.length) return
    setSearchResults([])
    setSearchResultIndex(-1)
    setSearchTarget(null)
    setSearching(false)
    setSearchError(null)
  }

  async function saveTitle(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const title = titleDraft.trim()
    if (!title || savingTitle) return
    setSavingTitle(true)
    setError(null)
    try {
      await updateSessionTitle(session, title)
      await onSynced()
      setEditingTitle(false)
      setNotice('Session title updated.')
    } catch (caught: unknown) {
      setError(caught instanceof Error ? caught.message : String(caught))
    } finally {
      setSavingTitle(false)
    }
  }

  async function resetTitle() {
    if (savingTitle) return
    setSavingTitle(true)
    setError(null)
    try {
      const restored = await resetSessionTitle(session)
      await onSynced()
      setTitleDraft(restored.title)
      setEditingTitle(false)
      setNotice('Session title reset to the transcript title.')
    } catch (caught: unknown) {
      setError(caught instanceof Error ? caught.message : String(caught))
    } finally {
      setSavingTitle(false)
    }
  }

  function cancelTitleEdit() {
    setTitleDraft(session.title)
    setEditingTitle(false)
  }

  const visibleLabel =
    visibleRange.end >= 0 && total
      ? `${visibleRange.start + 1}–${Math.min(visibleRange.end + 1, total)} of ${total}`
      : 'No visible messages'

  return (
    <>
      <header className="session-header">
        <div className="session-heading">
          <span className="eyebrow">{session.profile}</span>
          {editingTitle ? (
            <form className="session-title-editor" onSubmit={saveTitle}>
              <input
                aria-label="Session title"
                autoFocus
                maxLength={200}
                onChange={(event) => setTitleDraft(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === 'Escape') {
                    event.preventDefault()
                    cancelTitleEdit()
                  }
                }}
                required
                type="text"
                value={titleDraft}
              />
              <button disabled={savingTitle || !titleDraft.trim()} type="submit">
                {savingTitle ? 'Saving…' : 'Save'}
              </button>
              <button disabled={savingTitle} onClick={cancelTitleEdit} type="button">
                Cancel
              </button>
              {session.title_overridden && (
                <button disabled={savingTitle} onClick={() => void resetTitle()} type="button">
                  Reset
                </button>
              )}
            </form>
          ) : (
            <div className="session-title-display">
              <h2>{session.title}</h2>
              <button
                aria-label="Edit session title"
                className="session-title-edit"
                onClick={() => {
                  setTitleDraft(session.title)
                  setEditingTitle(true)
                }}
                title="Edit session title"
                type="button"
              >
                ✎
              </button>
            </div>
          )}
          <p>
            <span className="session-id">
              <code>{session.session_id}</code>
              <CopyButton
                className="copy-button--session"
                label="Copy session ID"
                text={session.session_id}
              />
            </span>
            {session.workspace && <span> · {session.workspace}</span>}
          </p>
        </div>
        {searchOpen ? (
          <div aria-label="Find in session" className="session-search" role="search">
            <input
              aria-label="Find in session"
              maxLength={500}
              onChange={(event) => updateSearchQuery(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === 'Enter') {
                  event.preventDefault()
                  stepSearch(event.shiftKey ? -1 : 1)
                } else if (event.key === 'Escape') {
                  event.preventDefault()
                  closeSearch()
                }
              }}
              placeholder="Find in this session"
              ref={searchInput}
              type="search"
              value={searchQuery}
            />
            <span aria-live="polite" className="search-count" title={searchError ?? undefined}>
              {searchError
                ? 'Search failed'
                : searching
                  ? 'Searching…'
                  : !searchQuery
                    ? '—'
                    : searchResults.length
                      ? `${searchResultIndex + 1} / ${searchResults.length}`
                      : 'No matches'}
            </span>
            <button
              aria-label="Previous match"
              disabled={!searchResults.length}
              onClick={() => stepSearch(-1)}
              title="Previous match (Shift+Enter)"
              type="button"
            >
              ↑
            </button>
            <button
              aria-label="Next match"
              disabled={!searchResults.length}
              onClick={() => stepSearch(1)}
              title="Next match (Enter)"
              type="button"
            >
              ↓
            </button>
            <button aria-label="Close search" onClick={closeSearch} title="Close (Escape)" type="button">
              ×
            </button>
          </div>
        ) : (
          <div className="session-actions">
            <span className="range-indicator">{visibleLabel}</span>
            <button onClick={() => jumpTo(0)} type="button">Beginning</button>
            <span className="latest-control">
              <button onClick={jumpToLatest} type="button">Latest</button>
              {newMessages > 0 && (
                <span
                  aria-label={`${newMessages} new message${newMessages === 1 ? '' : 's'}`}
                  className="latest-indicator"
                  role="status"
                  title={`${newMessages} new message${newMessages === 1 ? '' : 's'}`}
                >
                  !
                </span>
              )}
            </span>
            <form className="go-to-message" onSubmit={submitGoToMessage}>
              <input
                aria-label="Message number"
                inputMode="numeric"
                max={total || undefined}
                min="1"
                onChange={(event) => setGoToValue(event.target.value)}
                placeholder="#"
                required
                type="number"
                value={goToValue}
              />
              <button type="submit">Go</button>
            </form>
            <details className="bookmarks-menu">
              <summary>
                Bookmarks{bookmarks.length ? ` (${bookmarks.length})` : ''}
              </summary>
              <div className="bookmarks-popover">
                {bookmarks.length ? (
                  bookmarks.map((bookmark) => (
                    <div className="bookmark-row" key={bookmark.messageIndex}>
                      <button
                        className="bookmark-index"
                        onClick={() => jumpToMessage(bookmark.messageIndex)}
                        title={`Go to message ${bookmark.messageIndex}`}
                        type="button"
                      >
                        #{bookmark.messageIndex}
                      </button>
                      <input
                        aria-label={`Title for bookmark ${bookmark.messageIndex}`}
                        onChange={(event) =>
                          updateBookmarkTitle(bookmark.messageIndex, event.target.value)
                        }
                        placeholder={`Message ${bookmark.messageIndex}`}
                        type="text"
                        value={bookmark.title}
                      />
                      <button
                        aria-label={`Remove bookmark ${bookmark.messageIndex}`}
                        className="bookmark-remove"
                        onClick={() => removeBookmark(bookmark.messageIndex)}
                        title="Remove bookmark"
                        type="button"
                      >
                        ×
                      </button>
                    </div>
                  ))
                ) : (
                  <p className="bookmarks-empty">
                    Bookmark a message with the star in its header.
                  </p>
                )}
                <div className="bookmark-backup-actions">
                  <button
                    disabled={bookmarkOperation !== null}
                    onClick={() => void exportBookmarks()}
                    type="button"
                  >
                    {bookmarkOperation === 'export' ? 'Exporting…' : 'Export backup'}
                  </button>
                  <button
                    disabled={bookmarkOperation !== null}
                    onClick={() => void restoreBookmarks()}
                    type="button"
                  >
                    {bookmarkOperation === 'restore' ? 'Restoring…' : 'Restore backup'}
                  </button>
                </div>
              </div>
            </details>
            <AnnotationsToggle
              count={annotations.length}
              onToggle={() => setAnnotationsOpen((open) => !open)}
              open={annotationsOpen}
            />
            <button
              onClick={() => setFoldState({ defaultCollapsed: true, exceptions: new Set() })}
              type="button"
            >
              Collapse all
            </button>
            <button
              onClick={() => setFoldState({ defaultCollapsed: false, exceptions: new Set() })}
              type="button"
            >
              Expand all
            </button>
            <button
              disabled={syncing || !session.source_present}
              onClick={() => void synchronize(false)}
              type="button"
            >
              {syncing ? 'Syncing…' : session.indexed ? 'Sync now' : 'Index session'}
            </button>
            <button
              disabled={archiving || !session.indexed}
              onClick={() => void archiveConversation()}
              title="Export the currently indexed conversation to durable JSONL"
              type="button"
            >
              {archiving ? 'Archiving…' : 'Archive'}
            </button>
            <button
              aria-pressed={watchActive}
              className={`watch-toggle${watchActive ? ' watch-toggle--active' : ''}`}
              disabled={!session.indexed || !session.source_present}
              onClick={() => setWatching((current) => !current)}
              title="Watch only this open session"
              type="button"
            >
              <span aria-hidden="true" className="watch-indicator" />
              {watchActive ? 'Watching' : 'Watch'}
            </button>
          </div>
        )}
      </header>

      {error && <div className="status status--error">{error}</div>}
      {notice && <div className="status">{notice}</div>}

      <div className="transcript-body">
        <div className="virtual-transcript">
          {total ? (
            <Virtuoso
              ref={virtuoso}
              totalCount={total}
              atBottomStateChange={(atBottom) => {
                atLiveTail.current = atBottom
              }}
              followOutput={(isAtBottom) => (watchActive && isAtBottom ? 'auto' : false)}
              rangeChanged={loadVisibleRange}
              increaseViewportBy={{ top: 500, bottom: 800 }}
              defaultItemHeight={180}
              computeItemKey={(index) => `${sessionIdentity(session)}:message:${index + 1}`}
              itemContent={(index) => {
                const message = messageAt(index)
                const start = blockStartFor(index)
                const status = statuses.get(start)
                if (!message) {
                  return (
                    <div className="message-slot">
                      <div className={`message-placeholder${status === 'error' ? ' message-placeholder--error' : ''}`}>
                        {status === 'error' ? (
                          <>
                            <span>Messages {start + 1}–{Math.min(start + BLOCK_SIZE, total)} failed to load.</span>
                            <button onClick={() => loadBlock(start, true)} type="button">Retry</button>
                          </>
                        ) : (
                          <span>Loading message {index + 1}…</span>
                        )}
                      </div>
                    </div>
                  )
                }
                const collapsed =
                  foldState.defaultCollapsed !== foldState.exceptions.has(message.message_index)
                return (
                  <div className={`message-slot${searchTarget === message.message_index ? ' message-slot--search-target' : ''}`}>
                    <MessageCard
                      annotations={annotations.filter(
                        (annotation) =>
                          annotation.message_index === message.message_index,
                      )}
                      bookmarked={bookmarks.some(
                        (bookmark) => bookmark.messageIndex === message.message_index,
                      )}
                      collapsed={collapsed}
                      focusAnnotationId={
                        annotations.some(
                          (annotation) =>
                            annotation.id === focusAnnotationId &&
                            annotation.message_index === message.message_index,
                        )
                          ? focusAnnotationId
                          : null
                      }
                      message={message}
                      onAnnotationFocused={annotationFocused}
                      onAnnotate={annotateMessage}
                      onBookmark={toggleBookmark}
                      onToggle={toggleMessage}
                    />
                  </div>
                )
              }}
            />
          ) : !session.source_present ? (
            <div className="empty-transcript">
              <h2>Source unavailable</h2>
              <p>The indexed catalog entry remains, but its rollout file is not currently available.</p>
            </div>
          ) : !session.indexed ? (
            <div className="empty-transcript">
              <h2>Session not indexed</h2>
              <p>Use <strong>Index session</strong> to import its visible messages on demand.</p>
            </div>
          ) : (
            <div className="empty-transcript">
              <h2>No visible messages</h2>
              <p>This transcript has not produced a user or assistant message yet.</p>
            </div>
          )}
        </div>
        {annotationsOpen && (
          <AnnotationsPanel
            annotations={annotations}
            onClose={() => setAnnotationsOpen(false)}
            onDelete={removeAnnotation}
            onNavigate={revealAnnotation}
            onUpdate={editAnnotation}
          />
        )}
      </div>
    </>
  )
}

function App() {
  const [viewMode, setViewMode] = useState<'sessions' | 'documents'>(() =>
    localStorage.getItem('codex-sessions-viewer:view-mode') === 'documents'
      ? 'documents'
      : 'sessions',
  )
  const [sessions, setSessions] = useState<SessionSummary[]>([])
  const [selected, setSelected] = useState<SessionSummary | null>(null)
  const [documents, setDocuments] = useState<DocumentSummary[]>([])
  const [selectedDocument, setSelectedDocument] = useState<DocumentSummary | null>(null)
  const [documentsLoaded, setDocumentsLoaded] = useState(false)
  const [loadingDocuments, setLoadingDocuments] = useState(viewMode === 'documents')
  const [sessionsLoaded, setSessionsLoaded] = useState(false)
  const [loadingSessions, setLoadingSessions] = useState(viewMode === 'sessions')
  const [discovering, setDiscovering] = useState(false)
  const [hiddenSessionsOpen, setHiddenSessionsOpen] = useState(false)
  const [visibilityOperation, setVisibilityOperation] = useState<string | null>(null)
  const [catalogNotice, setCatalogNotice] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [sidebarCollapsed, setSidebarCollapsed] = useState(
    () => localStorage.getItem('codex-sessions-viewer:sidebar-collapsed') === 'true',
  )

  async function refreshSessions() {
    const loaded = await fetchSessions()
    setSessions(loaded)
    setSessionsLoaded(true)
    setSelected((current) => selectedVisibleSession(loaded, current))
  }

  useEffect(() => {
    if (viewMode !== 'sessions' || sessionsLoaded) return
    let active = true
    discoverSessions()
      .catch((caught: unknown) => {
        if (active) setError(caught instanceof Error ? caught.message : String(caught))
      })
      .then(() => fetchSessions())
      .then((loaded) => {
        if (!active) return
        setSessions(loaded)
        setSelected(selectedVisibleSession(loaded, null))
        setSessionsLoaded(true)
      })
      .catch((caught: unknown) => {
        if (active) setError(caught instanceof Error ? caught.message : String(caught))
      })
      .finally(() => {
        if (active) setLoadingSessions(false)
      })
    return () => {
      active = false
    }
  }, [sessionsLoaded, viewMode])

  useEffect(() => {
    localStorage.setItem('codex-sessions-viewer:view-mode', viewMode)
    if (viewMode !== 'documents' || documentsLoaded) return
    let active = true
    fetchDocuments()
      .then((loaded) => {
        if (!active) return
        setDocuments(loaded)
        setSelectedDocument(loaded[0] ?? null)
        setDocumentsLoaded(true)
        setError(null)
      })
      .catch((caught: unknown) => {
        if (active) setError(caught instanceof Error ? caught.message : String(caught))
      })
      .finally(() => {
        if (active) setLoadingDocuments(false)
      })
    return () => {
      active = false
    }
  }, [documentsLoaded, viewMode])

  useEffect(() => {
    if (!catalogNotice) return
    const timer = window.setTimeout(() => setCatalogNotice(null), 5000)
    return () => window.clearTimeout(timer)
  }, [catalogNotice])

  useEffect(() => {
    if (!hiddenSessionsOpen) return
    function closeOnEscape(event: KeyboardEvent) {
      if (event.key === 'Escape') setHiddenSessionsOpen(false)
    }
    window.addEventListener('keydown', closeOnEscape)
    return () => window.removeEventListener('keydown', closeOnEscape)
  }, [hiddenSessionsOpen])

  useEffect(() => {
    localStorage.setItem(
      'codex-sessions-viewer:sidebar-collapsed',
      String(sidebarCollapsed),
    )
  }, [sidebarCollapsed])

  async function rescanSessions() {
    setDiscovering(true)
    setCatalogNotice(null)
    setError(null)
    try {
      const result = await discoverSessions()
      await refreshSessions()
      setCatalogNotice(
        `Found ${result.found} session${result.found === 1 ? '' : 's'} · ` +
        `${result.added} new · ${result.unavailable} unavailable.`,
      )
    } catch (caught: unknown) {
      setError(caught instanceof Error ? caught.message : String(caught))
    } finally {
      setDiscovering(false)
    }
  }

  async function refreshDocuments() {
    setLoadingDocuments(true)
    setCatalogNotice(null)
    setError(null)
    try {
      const loaded = await fetchDocuments()
      setDocuments(loaded)
      setSelectedDocument((current) =>
        loaded.find((document) => document.id === current?.id) ?? loaded[0] ?? null,
      )
      setDocumentsLoaded(true)
      setCatalogNotice(
        `Found ${loaded.length} Markdown document${loaded.length === 1 ? '' : 's'}.`,
      )
    } catch (caught: unknown) {
      setError(caught instanceof Error ? caught.message : String(caught))
    } finally {
      setLoadingDocuments(false)
    }
  }

  function showDocuments() {
    if (!documentsLoaded) setLoadingDocuments(true)
    setCatalogNotice(null)
    setError(null)
    setViewMode('documents')
  }

  function showSessions() {
    if (!sessionsLoaded) setLoadingSessions(true)
    setCatalogNotice(null)
    setError(null)
    setViewMode('sessions')
  }

  async function changeSessionVisibility(session: SessionSummary, hidden: boolean) {
    const identity = sessionIdentity(session)
    if (visibilityOperation) return
    setVisibilityOperation(identity)
    setError(null)
    try {
      await updateSessionVisibility(session, hidden)
      await refreshSessions()
      setCatalogNotice(hidden ? 'Session hidden.' : 'Session restored.')
    } catch (caught: unknown) {
      setError(caught instanceof Error ? caught.message : String(caught))
    } finally {
      setVisibilityOperation(null)
    }
  }

  const visibleSessions = sessions.filter((session) => !session.hidden)
  const hiddenSessions = sessions.filter((session) => session.hidden)
  const sessionGroups = groupSessions(visibleSessions)

  return (
    <main className={`app-shell${sidebarCollapsed ? ' app-shell--sidebar-collapsed' : ''}`}>
      <aside className={`session-sidebar${sidebarCollapsed ? ' session-sidebar--collapsed' : ''}`}>
        <div className="sidebar-heading">
          {!sidebarCollapsed && (
            <div aria-label="Content type" className="sidebar-mode-switch" role="tablist">
              <button
                aria-selected={viewMode === 'sessions'}
                className={viewMode === 'sessions' ? 'sidebar-mode--active' : ''}
                onClick={showSessions}
                role="tab"
                type="button"
              >
                Sessions
              </button>
              <button
                aria-selected={viewMode === 'documents'}
                className={viewMode === 'documents' ? 'sidebar-mode--active' : ''}
                onClick={showDocuments}
                role="tab"
                type="button"
              >
                Documents
              </button>
            </div>
          )}
          <div className="sidebar-heading-actions">
            {!sidebarCollapsed && viewMode === 'sessions' && (
              <button
                aria-label="Hidden sessions"
                className="hidden-sessions-trigger"
                onClick={() => setHiddenSessionsOpen(true)}
                title="Hidden sessions"
                type="button"
              >
                <EyeIcon crossed />
              </button>
            )}
            {!sidebarCollapsed && (
              <button
                aria-label={viewMode === 'sessions' ? 'Rescan sessions' : 'Refresh documents'}
                disabled={viewMode === 'sessions' ? discovering : loadingDocuments}
                onClick={() =>
                  void (viewMode === 'sessions' ? rescanSessions() : refreshDocuments())
                }
                title={viewMode === 'sessions' ? 'Rescan sessions' : 'Refresh documents'}
                type="button"
              >
                {(viewMode === 'sessions' ? discovering : loadingDocuments) ? '…' : '↻'}
              </button>
            )}
            <button
              aria-expanded={!sidebarCollapsed}
              aria-label={sidebarCollapsed ? 'Expand sidebar' : 'Collapse sidebar'}
              onClick={() => setSidebarCollapsed((current) => !current)}
              title={sidebarCollapsed ? 'Expand sidebar' : 'Collapse sidebar'}
              type="button"
            >
              {sidebarCollapsed ? '›' : '‹'}
            </button>
          </div>
        </div>
        {!sidebarCollapsed && (
          <>
            {error && <div className="status status--error">{error}</div>}
            {catalogNotice && <div className="status">{catalogNotice}</div>}
            {viewMode === 'documents' ? (
              documents.length === 0 && loadingDocuments ? (
                <div className="empty-sidebar">Reading the document directory…</div>
              ) : documents.length === 0 ? (
                <div className="empty-sidebar">
                  <p>No Markdown documents found.</p>
                  <code>Copy .md files into the configured documents directory.</code>
                </div>
              ) : (
                <nav aria-label="Markdown documents">
                  {documents.map((document) => (
                    <button
                      className={`session-link${selectedDocument?.id === document.id ? ' session-link--active' : ''}`}
                      key={document.id}
                      onClick={() => setSelectedDocument(document)}
                      type="button"
                    >
                      <strong>{document.title}</strong>
                      <div className="session-meta">
                        <span title={document.path}>{document.path}</span>
                        <time>{displayDocumentModified(document.modified_at)}</time>
                      </div>
                    </button>
                  ))}
                </nav>
              )
            ) : sessions.length === 0 && loadingSessions ? (
              <div className="empty-sidebar">Scanning sessions…</div>
            ) : sessions.length === 0 ? (
              <div className="empty-sidebar">
                <p>No session transcripts were discovered.</p>
                <code>viewer discover</code>
              </div>
            ) : visibleSessions.length === 0 ? (
              <div className="empty-sidebar">
                <p>All discovered sessions are hidden.</p>
                <button onClick={() => setHiddenSessionsOpen(true)} type="button">
                  View hidden sessions
                </button>
              </div>
            ) : (
              <nav aria-label="Recently active sessions">
                {sessionGroups.map((group) => (
                  <section className="session-day" key={group.key}>
                    <h2>{group.label}</h2>
                    {group.sessions.map((session) => {
                      const active = selected && sessionIdentity(selected) === sessionIdentity(session)
                      return (
                        <div className="session-link-row" key={sessionIdentity(session)}>
                          <button
                            className={`session-link${active ? ' session-link--active' : ''}`}
                            onClick={() => setSelected(session)}
                            type="button"
                          >
                            <strong>{session.title}</strong>
                            <div className="session-meta">
                              <span className={!session.source_present ? 'session-state--unavailable' : ''}>
                                {session.profile} ·{' '}
                                {!session.source_present
                                  ? 'Unavailable'
                                  : session.indexed
                                    ? `${session.message_count} messages`
                                    : 'Not indexed'}
                              </span>
                              <time>{displayClockTime(session.last_activity_at)}</time>
                            </div>
                          </button>
                          <button
                            aria-label={`Hide ${session.title}`}
                            className="session-visibility-action"
                            disabled={visibilityOperation === sessionIdentity(session)}
                            onClick={() => void changeSessionVisibility(session, true)}
                            title="Hide session"
                            type="button"
                          >
                            <EyeIcon crossed />
                          </button>
                        </div>
                      )
                    })}
                  </section>
                ))}
              </nav>
            )}
          </>
        )}
      </aside>

      <section className="transcript">
        {viewMode === 'documents' ? (
          selectedDocument ? (
            <DocumentViewer document={selectedDocument} key={selectedDocument.id} />
          ) : (
            <div className="empty-transcript">
              <h2>Add a Markdown document to begin</h2>
              <p>Documents are read directly from the configured host directory.</p>
            </div>
          )
        ) : selected ? (
          <Transcript
            key={sessionIdentity(selected)}
            session={selected}
            onSynced={refreshSessions}
          />
        ) : (
          <div className="empty-transcript">
            <h2>Import a session to begin</h2>
            <p>The viewer only reads sessions you explicitly synchronize.</p>
          </div>
        )}
      </section>

      {hiddenSessionsOpen && (
        <div
          className="hidden-sessions-backdrop"
          onMouseDown={(event) => {
            if (event.target === event.currentTarget) setHiddenSessionsOpen(false)
          }}
        >
          <section
            aria-labelledby="hidden-sessions-title"
            aria-modal="true"
            className="hidden-sessions-dialog"
            role="dialog"
          >
            <header>
              <div>
                <h2 id="hidden-sessions-title">Hidden sessions</h2>
                <p>Hidden sessions remain indexed and can be restored at any time.</p>
              </div>
              <button
                aria-label="Close hidden sessions"
                onClick={() => setHiddenSessionsOpen(false)}
                type="button"
              >
                ×
              </button>
            </header>
            <div className="hidden-sessions-list">
              {hiddenSessions.length === 0 ? (
                <p className="hidden-sessions-empty">No hidden sessions.</p>
              ) : (
                hiddenSessions.map((session) => (
                  <div className="hidden-session-row" key={sessionIdentity(session)}>
                    <div>
                      <strong>{session.title}</strong>
                      <span>
                        {session.profile} · {session.message_count} messages ·{' '}
                        {displayClockTime(session.last_activity_at)}
                      </span>
                    </div>
                    <button
                      disabled={visibilityOperation === sessionIdentity(session)}
                      onClick={() => void changeSessionVisibility(session, false)}
                      type="button"
                    >
                      <EyeIcon />
                      Restore
                    </button>
                  </div>
                ))
              )}
            </div>
          </section>
        </div>
      )}
    </main>
  )
}

export default App
