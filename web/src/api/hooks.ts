import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from 'react-router-dom'
import { api, ApiError, type Me, type RunStatus, type SearchRequest } from './client'

export const ME_KEY = ['auth', 'me'] as const
/** Set when a protected call returned 401, so /login can say the session ended. */
export const EXPIRED_KEY = ['auth', 'expired'] as const

export const useLive = () => useQuery({ queryKey: ['health', 'live'], queryFn: api.live, retry: 1 })

export const useReady = () =>
  useQuery({ queryKey: ['health', 'ready'], queryFn: api.ready, retry: false, staleTime: 60_000 })

export const useSearch = () => useMutation({ mutationFn: (body: SearchRequest) => api.search(body) })

/** Current session. `data` is the user, `null` when signed out; pending only on the first check. */
export const useMe = () =>
  useQuery<Me | null>({ queryKey: ME_KEY, queryFn: api.me, staleTime: 5 * 60_000, retry: 1 })

export const useAuthConfig = () =>
  useQuery({ queryKey: ['auth', 'config'], queryFn: api.authConfig, staleTime: Infinity, retry: 1 })

export function useLogout() {
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  return useMutation({
    mutationFn: api.logout,
    onSettled: () => {
      // Drop every cached private response before leaving the app.
      queryClient.clear()
      queryClient.setQueryData(ME_KEY, null)
      navigate('/login', { replace: true })
    },
  })
}

const TERMINAL = new Set(['completed', 'partial', 'empty', 'failed', 'cancelled'])
export const isTerminal = (run?: RunStatus) => !!run && TERMINAL.has(run.state)
export const hasResults = (run?: RunStatus) => !!run && ['completed', 'partial', 'empty'].includes(run.state)

/** Polls a run at the server-suggested interval (1 s → 5 s) and stops when it finishes. */
export const useRun = (id: string) =>
  useQuery({
    queryKey: ['runs', id],
    queryFn: () => api.getRun(id),
    refetchInterval: (query) => query.state.data?.poll_after_ms ?? false,
    retry: (count, error) => !(error instanceof ApiError && [404, 410].includes(error.status)) && count < 3,
  })

export const useRunResults = (id: string, enabled: boolean) =>
  useInfiniteQuery({
    queryKey: ['runs', id, 'results'],
    queryFn: ({ pageParam }) => api.getResults(id, pageParam),
    initialPageParam: 0,
    getNextPageParam: (page) => page.next_cursor ?? undefined,
    enabled,
    staleTime: Infinity, // published results never change
  })

export const useRunList = (saved: boolean | undefined) =>
  useInfiniteQuery({
    queryKey: ['runs', 'list', saved ?? 'all'],
    queryFn: ({ pageParam }) => api.listRuns({ saved, cursor: pageParam }),
    initialPageParam: null as string | null,
    getNextPageParam: (page) => page.next_cursor ?? undefined,
  })

export const useBookmarks = () => useQuery({ queryKey: ['bookmarks'], queryFn: api.bookmarks, staleTime: 60_000 })

/** Save/unsave; refreshes the run and the lists. */
export function useSaveRun() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ id, saved }: { id: string; saved: boolean }) => api.saveRun(id, saved),
    onSuccess: (run) => {
      queryClient.setQueryData(['runs', run.run_id], run)
      queryClient.invalidateQueries({ queryKey: ['runs', 'list'] })
    },
  })
}

export function useDeleteRun() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (id: string) => api.deleteRun(id),
    onSuccess: (_r, id) => {
      queryClient.removeQueries({ queryKey: ['runs', id] })
      queryClient.invalidateQueries({ queryKey: ['runs', 'list'] })
    },
  })
}

export function useToggleBookmark() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ snapshot, chunkId, on }: { snapshot: string; chunkId: string; on: boolean }) =>
      on ? api.addBookmark(snapshot, chunkId) : api.removeBookmark(snapshot, chunkId),
    onSettled: () => queryClient.invalidateQueries({ queryKey: ['bookmarks'] }),
  })
}

// ---------------------------------------------------------------------------- patients and sessions
export const PATIENTS_KEY = ['patients'] as const

export const usePatients = () => useQuery({ queryKey: PATIENTS_KEY, queryFn: api.patients, staleTime: 30_000 })

export const usePatient = (id: string) =>
  useQuery({ queryKey: ['patients', id], queryFn: () => api.getPatient(id), retry: (n, e) => !(e instanceof ApiError && e.status === 404) && n < 2 })

export const useSessions = (patientId: string) =>
  useQuery({ queryKey: ['patients', patientId, 'sessions'], queryFn: () => api.sessions(patientId) })

/** A session with its queries; polls while any query is still running. */
export const useSession = (id: string) =>
  useQuery({
    queryKey: ['sessions', id],
    queryFn: () => api.getSession(id),
    refetchInterval: (query) => (query.state.data?.items.some((q) => q.state === 'queued' || q.state === 'running') ? 1500 : false),
    retry: (n, e) => !(e instanceof ApiError && e.status === 404) && n < 2,
  })
