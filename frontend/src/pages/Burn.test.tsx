import type { ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { BurnPage } from './Burn';
import { useWorkflowStore } from '../stores/workflowStore';

// Mock html2canvas
vi.mock('html2canvas', () => ({
  default: vi.fn(async () => {
    const canvas = document.createElement('canvas');
    canvas.width = 100;
    canvas.height = 100;
    return canvas;
  }),
}));

function jsonResponse(data: unknown, status = 200): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => data,
    text: async () => JSON.stringify(data),
  } as Response;
}

const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
  const url = String(input);

  if (url.includes('/api/burn/videos')) {
    return jsonResponse({
      videos: [
        {
          path: 'provider/clip.mp4',
          name: 'clip.mp4',
          folder: 'provider',
        },
      ],
    });
  }

  if (url.includes('/api/burn/captions')) {
    return jsonResponse({
      sources: [
        {
          username: 'artist1',
          csv_path: 'projects/quick-test/captions/artist1/captions.csv',
          count: 1,
          captions: [
            {
              text: 'caption text',
              video_id: '1',
              video_url: 'u',
            },
          ],
        },
      ],
    });
  }

  if (url.includes('/api/burn/fonts')) {
    return jsonResponse({
      fonts: [
        { file: 'TikTokSans16pt-Bold.ttf', name: 'TikTok Sans Bold' },
      ],
    });
  }

  if (url.includes('/api/burn/batches')) {
    return jsonResponse({ batches: [] });
  }

  if (url.includes('/api/burn/overlay')) {
    return jsonResponse({ index: 0, ok: true, file: 'batch-1/burned_000.mp4' });
  }

  return jsonResponse({});
});

const defaultFetchImpl = fetchMock.getMockImplementation()!;

beforeEach(() => {
  fetchMock.mockImplementation(defaultFetchImpl);
  vi.stubGlobal('fetch', fetchMock);
  vi.stubGlobal('IntersectionObserver', class {
    observe() {}
    unobserve() {}
    disconnect() {}
  });
  fetchMock.mockClear();
  Object.defineProperty(HTMLCanvasElement.prototype, 'getContext', {
    configurable: true,
    value: vi.fn(() => ({
      clearRect: vi.fn(),
      fillRect: vi.fn(),
      fillText: vi.fn(),
      strokeText: vi.fn(),
      measureText: vi.fn(() => ({ width: 120 })),
    })),
  });
  Object.defineProperty(HTMLCanvasElement.prototype, 'toDataURL', {
    configurable: true,
    value: vi.fn(() => 'data:image/png;base64,AAA='),
  });

  useWorkflowStore.setState({
    activeProjectName: null,
    jobs: {},
    notifications: [],
    recentlyGeneratedVideos: [],
    recentlyScrapedCaptions: [],
    videoRunningCount: 0,
    captionJobActive: false,
    burnReadyCount: 0,
    burnSelection: { videoPaths: ['provider/clip.mp4'], captionSource: 'artist1' },
  });
});

// ---- Out-of-order workspace loads across a project switch ----

type DeferredResponse = { resolve: (r: Response) => void; reject: (e: unknown) => void };

/** One loadData round: the project it was issued for and its four deferred responses. */
type LoadRound = { project: string; responses: DeferredResponse[] };

/**
 * Route every burn fetch to a deferred response we settle by hand. loadData
 * issues videos, captions, fonts and batches synchronously in that order, so
 * each group of four consecutive calls is one load round. Fonts is
 * project-less, which is exactly why a late A response can be mistaken for B's.
 */
function makeProjectFetcher() {
  const rounds: LoadRound[] = [];
  const calls: Array<{ project: string; kind: string }> = [];
  const submittedProjects: string[] = [];
  // The batch id each overlay submission was posted under, in call order.
  const submittedBatchIds: string[] = [];
  // A batch-only refresh (`loadBatches`) issued outside a load round.
  const batchCalls: Array<DeferredResponse & { project: string }> = [];
  const impl = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const kind = ['/api/burn/videos', '/api/burn/captions', '/api/burn/fonts', '/api/burn/batches', '/api/burn/overlay']
      .find((k) => url.includes(k)) ?? 'other';
    if (kind === 'other') return jsonResponse({});
    if (kind === '/api/burn/overlay') {
      const body = JSON.parse(String(init?.body));
      submittedProjects.push(body.project); submittedBatchIds.push(body.batchId);
      return jsonResponse({ index: body.index, ok: true, status: 'queued' });
    }
    const project = new URL(url, 'http://localhost').searchParams.get('project') ?? '';
    calls.push({ project, kind });
    const d = deferred();
    if (kind === '/api/burn/videos') rounds.push({ project, responses: [d] });
    else if (kind === '/api/burn/batches' && rounds[rounds.length - 1]!.responses.length !== 3) {
      // A batch read outside a load round is a batch-only refresh.
      batchCalls.push({ project, ...d });
    } else rounds[rounds.length - 1]!.responses.push(d);
    return d.promise;
  });
  return { impl, rounds, calls, submittedProjects, submittedBatchIds, batchCalls };
}

function deferred(): { promise: Promise<Response> } & DeferredResponse {
  let resolve!: (r: Response) => void;
  let reject!: (e: unknown) => void;
  const promise = new Promise<Response>((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}

const PROJECT_A = 'project-a';
const PROJECT_B = 'project-b';
function videosResponse(folder: string, n: number): Response {
  return jsonResponse({
    videos: Array.from({ length: n }, (_, i) => ({ path: `${folder}/clip${i}.mp4`, name: `clip${i}.mp4`, folder })),
  });
}

function captionsResponse(username: string, text: string): Response {
  return jsonResponse({
    sources: [{ username, csv_path: `projects/x/captions/${username}/captions.csv`, count: 1, captions: [{ text, video_id: '1', video_url: 'u' }] }],
  });
}

/** Resolve one load round with a distinctive workspace (videos, captions, fonts, batches). */
async function settleRound(round: LoadRound, tag: string) {
  const [g, c, fo, b] = round.responses;
  await act(async () => {
    g.resolve(videosResponse(`${tag}-folder`, 2));
    c.resolve(captionsResponse(`${tag}-artist`, `caption from ${tag}`));
    fo.resolve(jsonResponse({ fonts: [{ file: `${tag}-Font16pt-Bold.ttf`, name: `${tag} Font` }] }));
    b.resolve(jsonResponse({ batches: [{ id: `${tag}-batch`, label: `${tag} Batch`, count: 1, created: 1700000000 }] }));
  });
}

/** Let pending promise continuations and React effects run (real timers). */
async function flush() {
  await act(async () => { await new Promise((r) => setTimeout(r, 20)); });
}

/** Switch the active project A -> B and flush B's load request issuance. */
async function switchToProjectB(rerender: (ui: ReactNode) => void) {
  // The mounted page subscribes to the store, so its update belongs inside
  // act; the rerender alone does not cover it.
  await act(async () => {
    useWorkflowStore.setState({ activeProjectName: PROJECT_B });
    rerender(<BurnPage />);
  });
  await flush();
}

const origCreateObjectURL = URL.createObjectURL;
const origRevokeObjectURL = URL.revokeObjectURL;

function mockObjectUrls(href = 'blob:burn-zip') {
  const createObjectURL = vi.fn(() => href);
  const revokeObjectURL = vi.fn();
  Object.defineProperty(URL, 'createObjectURL', { configurable: true, writable: true, value: createObjectURL });
  Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, writable: true, value: revokeObjectURL });
  return { createObjectURL, revokeObjectURL };
}

afterEach(() => {
  cleanup();
  Object.defineProperty(URL, 'createObjectURL', { configurable: true, writable: true, value: origCreateObjectURL });
  Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, writable: true, value: origRevokeObjectURL });
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
  vi.restoreAllMocks();
});

/** Hold the next PATCH (a rename) so the test settles it by hand. */
function makeDeferredPatch() {
  const d = deferred();
  const bodies: Array<Record<string, unknown>> = [];
  const impl = vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
    bodies.push(JSON.parse(String(init?.body)));
    return d.promise;
  });
  return { impl, bodies, ...d };
}

/** Route burn fetches to `f`, except PATCHes, which go to `patch`. */
function stubFetchWithPatch(f: ReturnType<typeof makeProjectFetcher>, patch: ReturnType<typeof makeDeferredPatch>) {
  vi.stubGlobal('fetch', (input: RequestInfo | URL, init?: RequestInit) =>
    (init?.method === 'PATCH' ? patch.impl(input, init) : f.impl(input, init)));
}

/** Fire the page's own refresh event and let the new load round be issued. */
async function requestRefresh() {
  act(() => { window.dispatchEvent(new Event('burn:refresh-request')); });
  await flush();
}

function renamedBatchResponse(): Response {
  return jsonResponse({ batches: [{ id: 'B-batch', label: 'B Batch Renamed', count: 1, created: 1700000000 }] });
}

/**
 * Project B is loaded, a full refresh is in flight and a batch rename's PATCH
 * is held. Returns the fetcher and the deferred PATCH.
 */
async function refreshOverlappingBatchRename() {
  const f = makeProjectFetcher();
  vi.stubGlobal('fetch', f.impl);
  useWorkflowStore.setState({ activeProjectName: PROJECT_B, burnSelection: { videoPaths: [], captionSource: null } });
  render(<BurnPage />);
  await settleRound(f.rounds[0], 'B');
  await waitFor(() => expect(screen.getByText('B Batch')).toBeTruthy());
  const patch = makeDeferredPatch();
  stubFetchWithPatch(f, patch);
  await requestRefresh();
  expect(f.rounds.map((r) => r.project)).toEqual([PROJECT_B, PROJECT_B]);
  fireEvent.click(screen.getByTitle('Click to rename'));
  const input = screen.getByDisplayValue('B Batch');
  fireEvent.change(input, { target: { value: 'B Batch Renamed' } });
  fireEvent.keyDown(input, { key: 'Enter' });
  await flush();
  expect(patch.bodies).toEqual([{ label: 'B Batch Renamed' }]);
  // The rename succeeds: its batch-only refresh is issued and held.
  await act(async () => { patch.resolve(jsonResponse({ ok: true })); });
  await flush();
  expect(f.batchCalls).toHaveLength(1);
  return f;
}

describe('BurnPage', () => {
  it('shows empty-state when no project is selected', () => {
    render(<BurnPage />);
    expect(screen.getByText('No Project Selected')).toBeTruthy();
  });

  it('loads project data and shows sidebar controls', async () => {
    useWorkflowStore.setState({
      activeProjectName: 'quick-test',
    });

    render(<BurnPage />);

    await waitFor(() => {
      expect(screen.getByText('Caption Burner')).toBeTruthy();
      // Caption sources are in a Radix Select (options not in DOM when closed).
      // Verify data loaded by checking the captions fetch was made.
      const urls = fetchMock.mock.calls.map(([u]) => String(u));
      expect(urls.some((u) => u.includes('/api/burn/captions'))).toBe(true);
    });
  });

  it('fetches videos, captions, fonts, and batches on mount', async () => {
    useWorkflowStore.setState({
      activeProjectName: 'quick-test',
    });

    render(<BurnPage />);

    await waitFor(() => {
      const urls = fetchMock.mock.calls.map(([u]) => String(u));
      expect(urls.some((u) => u.includes('/api/burn/videos'))).toBe(true);
      expect(urls.some((u) => u.includes('/api/burn/captions'))).toBe(true);
      expect(urls.some((u) => u.includes('/api/burn/fonts'))).toBe(true);
      expect(urls.some((u) => u.includes('/api/burn/batches'))).toBe(true);
    });
  });

  it('shows color correction sliders', async () => {
    useWorkflowStore.setState({
      activeProjectName: 'quick-test',
    });

    render(<BurnPage />);

    await waitFor(() => {
      expect(screen.getByText('Brightness')).toBeTruthy();
      expect(screen.getByText('Contrast')).toBeTruthy();
      expect(screen.getByText('Saturation')).toBeTruthy();
      expect(screen.getByText('Temperature')).toBeTruthy();
    });
  });

  it('downloads batch ZIP with x-api-key header on 200', async () => {
    vi.stubEnv('VITE_APP_API_KEY', 'burn-api-key');
    const zipBytes = new Uint8Array([80, 75, 3, 4]);
    const customFetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      void init;
      const url = String(input);
      if (url.includes('/api/burn/batches')) {
        return jsonResponse({
          batches: [{ id: 'batch-42', label: 'Morning Batch', count: 3, created: 1700000000 }],
        });
      }
      if (url.includes('/api/burn/zip/batch-42')) {
        return new Response(zipBytes, {
          status: 200,
          headers: { 'Content-Type': 'application/zip' },
        });
      }
      return fetchMock(input);
    });
    vi.stubGlobal('fetch', customFetch);

    const { createObjectURL, revokeObjectURL } = mockObjectUrls('blob:burn-zip');
    const clicked: Array<{ href: string; download: string }> = [];
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
      clicked.push({ href: this.href, download: this.download });
    });

    useWorkflowStore.setState({ activeProjectName: 'quick-test' });
    render(<BurnPage />);

    const zipBtn = await screen.findByRole('button', { name: 'ZIP' });
    fireEvent.click(zipBtn);

    await waitFor(() => {
      expect(clickSpy).toHaveBeenCalledTimes(1);
    });

    const zipCall = customFetch.mock.calls.find(([u]) => String(u).includes('/api/burn/zip/batch-42'));
    expect(zipCall).toBeTruthy();
    expect(new Headers(zipCall?.[1]?.headers).get('x-api-key')).toBe('burn-api-key');
    expect(createObjectURL).toHaveBeenCalledTimes(1);
    expect(Object.prototype.toString.call((createObjectURL.mock.calls as unknown[][])[0][0])).toBe('[object Blob]');
    expect(clicked).toEqual([{ href: 'blob:burn-zip', download: 'burned_batch-42.zip' }]);
    expect(revokeObjectURL).toHaveBeenCalledWith('blob:burn-zip');
    expect(useWorkflowStore.getState().notifications.some((n) => n.type === 'error')).toBe(false);
  });

  it('shows an error notification and skips download when batch ZIP returns 401', async () => {
    vi.stubEnv('VITE_APP_API_KEY', 'burn-api-key');
    const customFetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      void init;
      const url = String(input);
      if (url.includes('/api/burn/batches')) {
        return jsonResponse({
          batches: [{ id: 'batch-42', label: 'Morning Batch', count: 3, created: 1700000000 }],
        });
      }
      if (url.includes('/api/burn/zip/batch-42')) {
        return new Response(JSON.stringify({ detail: 'Invalid or missing API key' }), {
          status: 401,
          headers: { 'Content-Type': 'application/json' },
        });
      }
      return fetchMock(input);
    });
    vi.stubGlobal('fetch', customFetch);

    const { createObjectURL } = mockObjectUrls('blob:unused');
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});

    useWorkflowStore.setState({ activeProjectName: 'quick-test' });
    render(<BurnPage />);

    const zipBtn = await screen.findByRole('button', { name: 'ZIP' });
    fireEvent.click(zipBtn);

    await waitFor(() => {
      const errors = useWorkflowStore.getState().notifications.filter((n) => n.type === 'error');
      expect(errors).toHaveLength(1);
      expect(errors[0].message).toBe('Invalid or missing API key');
    });

    const zipCall = customFetch.mock.calls.find(([u]) => String(u).includes('/api/burn/zip/batch-42'));
    expect(zipCall).toBeTruthy();
    expect(new Headers(zipCall?.[1]?.headers).get('x-api-key')).toBe('burn-api-key');
    expect(createObjectURL).not.toHaveBeenCalled();
    expect(clickSpy).not.toHaveBeenCalled();
  });

  it('stops polling once every accepted submission is done and shows the failed pair\'s submit error', async () => {
    useWorkflowStore.setState({
      activeProjectName: 'quick-test',
      burnSelection: { videoPaths: ['provider/clip.mp4', 'provider/gone.mp4'], captionSource: 'artist1' },
    });
    let statusPolls = 0;
    fetchMock.mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.includes('/api/burn/videos')) {
        return jsonResponse({
          videos: [
            { path: 'provider/clip.mp4', name: 'clip.mp4', folder: 'provider' },
            { path: 'provider/gone.mp4', name: 'gone.mp4', folder: 'provider' },
          ],
        });
      }
      if (url.includes('/api/burn/overlay')) {
        const body = JSON.parse(String(init?.body));
        if (body.index === 1) return jsonResponse({ error: 'Video not found: provider/gone.mp4' }, 400);
        return jsonResponse({ index: 0, ok: true, status: 'queued' });
      }
      if (url.includes('/api/burn/batch-status/')) {
        statusPolls++;
        return jsonResponse({
          items: { '0': { index: 0, ok: true, file: 'batch-1/burned_000.mp4', status: 'done' } },
          total: 1, done: 1, ok: 1, failed: 0,
        });
      }
      return defaultFetchImpl(input);
    });

    render(<BurnPage />);
    const align = await screen.findByText('Align & Preview');
    await waitFor(() => expect((align.closest('button') as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(align);
    const burn = await screen.findByText('Burn All');

    vi.useFakeTimers({ shouldAdvanceTime: true });
    fireEvent.click(burn);
    // Without the fix the loop would run all 600 polls (20 minutes); allow only a few intervals.
    await act(async () => { await vi.advanceTimersByTimeAsync(6000); });
    vi.useRealTimers();

    await waitFor(() => expect(screen.getByText('Burn All')).toBeTruthy());
    expect(statusPolls).toBeGreaterThan(0);
    expect(statusPolls).toBeLessThanOrEqual(3);
    expect(screen.getByText('Done! 1/2 burned.')).toBeTruthy();
    expect(screen.getAllByTitle('Video not found: provider/gone.mp4').length).toBeGreaterThan(0);
    expect(screen.queryByTitle('No status returned')).toBeNull();
  });

  it('stops polling after a bounded run of empty status responses', async () => {
    useWorkflowStore.setState({ activeProjectName: 'quick-test' });
    let statusPolls = 0;
    fetchMock.mockImplementation(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/api/burn/overlay')) return jsonResponse({ index: 0, ok: true, status: 'queued' });
      if (url.includes('/api/burn/batch-status/')) {
        statusPolls++;
        return jsonResponse({ items: {}, total: 0, done: 0, ok: 0, failed: 0 });
      }
      return defaultFetchImpl(input);
    });

    render(<BurnPage />);
    const align = await screen.findByText('Align & Preview');
    await waitFor(() => expect((align.closest('button') as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(align);
    const burn = await screen.findByText('Burn All');

    vi.useFakeTimers({ shouldAdvanceTime: true });
    fireEvent.click(burn);
    await act(async () => { await vi.advanceTimersByTimeAsync(30000); });
    vi.useRealTimers();

    await waitFor(() => expect(screen.getByText('Burn All')).toBeTruthy());
    expect(statusPolls).toBe(10);
    expect(screen.getAllByTitle('No status returned').length).toBeGreaterThan(0);
  });

  async function renderAlignedPairAndStartBurn(): Promise<void> {
    useWorkflowStore.setState({ activeProjectName: 'quick-test' });
    render(<BurnPage />);
    const align = await screen.findByText('Align & Preview');
    await waitFor(() => expect((align.closest('button') as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(align);
    const burnButton = (await screen.findByRole('button', { name: 'Burn All' })) as HTMLButtonElement;
    expect(burnButton.disabled).toBe(false);

    vi.useFakeTimers();
    fireEvent.click(burnButton);
    // Flush overlay capture and /api/burn/overlay submission so the first 2000ms poll timer is scheduled.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
  }

  it('stops polling after 10 consecutive HTTP error status responses', async () => {
    let statusPolls = 0;
    fetchMock.mockImplementation(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/api/burn/overlay')) return jsonResponse({ index: 0, ok: true, status: 'queued' });
      if (url.includes('/api/burn/batch-status/')) {
        statusPolls++;
        return jsonResponse({ detail: 'Service Unavailable' }, 503);
      }
      return defaultFetchImpl(input);
    });

    await renderAlignedPairAndStartBurn();

    await act(async () => { await vi.advanceTimersByTimeAsync(18_000); });
    expect(statusPolls).toBe(9);
    expect((screen.getByRole('button', { name: 'Burning...' }) as HTMLButtonElement).disabled).toBe(true);

    await act(async () => { await vi.advanceTimersByTimeAsync(2_000); });
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    expect(statusPolls).toBe(10);

    const restoredBurnButton = screen.getByRole('button', { name: 'Burn All' }) as HTMLButtonElement;
    expect(restoredBurnButton.disabled).toBe(false);
    expect(screen.getByText('Done! 0/1 burned.')).toBeTruthy();
    expect(screen.getAllByTitle('No status returned').length).toBeGreaterThan(0);
    expect(useWorkflowStore.getState().notifications.some((n) => n.type === 'error' && n.message === 'Burn 0/1')).toBe(true);

    const fetchCountAfterStop = fetchMock.mock.calls.length;
    await act(async () => { await vi.advanceTimersByTimeAsync(20_000); });
    expect(vi.getTimerCount()).toBe(0);
    expect(statusPolls).toBe(10);
    expect(fetchMock.mock.calls.length).toBe(fetchCountAfterStop);
  });

  it('stops polling after 10 consecutive rejected fetch status requests', async () => {
    let statusPolls = 0;
    fetchMock.mockImplementation(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/api/burn/overlay')) return jsonResponse({ index: 0, ok: true, status: 'queued' });
      if (url.includes('/api/burn/batch-status/')) {
        statusPolls++;
        throw new TypeError('Failed to fetch');
      }
      return defaultFetchImpl(input);
    });

    await renderAlignedPairAndStartBurn();

    await act(async () => { await vi.advanceTimersByTimeAsync(18_000); });
    expect(statusPolls).toBe(9);
    expect((screen.getByRole('button', { name: 'Burning...' }) as HTMLButtonElement).disabled).toBe(true);

    await act(async () => { await vi.advanceTimersByTimeAsync(2_000); });
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    expect(statusPolls).toBe(10);

    const restoredBurnButton = screen.getByRole('button', { name: 'Burn All' }) as HTMLButtonElement;
    expect(restoredBurnButton.disabled).toBe(false);
    expect(screen.getByText('Done! 0/1 burned.')).toBeTruthy();
    expect(screen.getAllByTitle('No status returned').length).toBeGreaterThan(0);
    expect(useWorkflowStore.getState().notifications.some((n) => n.type === 'error' && n.message === 'Burn 0/1')).toBe(true);

    const fetchCountAfterStop = fetchMock.mock.calls.length;
    await act(async () => { await vi.advanceTimersByTimeAsync(20_000); });
    expect(vi.getTimerCount()).toBe(0);
    expect(statusPolls).toBe(10);
    expect(fetchMock.mock.calls.length).toBe(fetchCountAfterStop);
  });

  it('stops polling after 10 consecutive malformed status JSON responses', async () => {
    let statusPolls = 0;
    fetchMock.mockImplementation(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/api/burn/overlay')) return jsonResponse({ index: 0, ok: true, status: 'queued' });
      if (url.includes('/api/burn/batch-status/')) {
        statusPolls++;
        return new Response('<html>Bad Gateway</html>', {
          status: 200,
          headers: { 'Content-Type': 'text/html' },
        });
      }
      return defaultFetchImpl(input);
    });

    await renderAlignedPairAndStartBurn();

    await act(async () => { await vi.advanceTimersByTimeAsync(18_000); });
    expect(statusPolls).toBe(9);
    expect((screen.getByRole('button', { name: 'Burning...' }) as HTMLButtonElement).disabled).toBe(true);

    await act(async () => { await vi.advanceTimersByTimeAsync(2_000); });
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    expect(statusPolls).toBe(10);

    const restoredBurnButton = screen.getByRole('button', { name: 'Burn All' }) as HTMLButtonElement;
    expect(restoredBurnButton.disabled).toBe(false);
    expect(screen.getByText('Done! 0/1 burned.')).toBeTruthy();
    expect(screen.getAllByTitle('No status returned').length).toBeGreaterThan(0);
    expect(useWorkflowStore.getState().notifications.some((n) => n.type === 'error' && n.message === 'Burn 0/1')).toBe(true);

    const fetchCountAfterStop = fetchMock.mock.calls.length;
    await act(async () => { await vi.advanceTimersByTimeAsync(20_000); });
    expect(vi.getTimerCount()).toBe(0);
    expect(statusPolls).toBe(10);
    expect(fetchMock.mock.calls.length).toBe(fetchCountAfterStop);
  });

  it('resets consecutive poll failures after an in-progress burning status and recovers to completion', async () => {
    vi.stubEnv('VITE_API_URL', '');
    let statusPolls = 0;
    const makeTransientFailure = (step: number): Response => {
      switch (step % 4) {
        case 0:
          return jsonResponse({ detail: 'Temporary upstream error' }, 503);
        case 1:
          throw new TypeError('Failed to fetch');
        case 2:
          return new Response('{', {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          });
        default:
          return jsonResponse({ items: {}, total: 0, done: 0, ok: 0, failed: 0 });
      }
    };

    fetchMock.mockImplementation(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/api/burn/overlay')) return jsonResponse({ index: 0, ok: true, status: 'queued' });
      if (url.includes('/api/burn/batch-status/')) {
        statusPolls++;
        if (statusPolls <= 9) {
          return makeTransientFailure(statusPolls - 1);
        }
        if (statusPolls === 10) {
          return jsonResponse({
            items: { '0': { status: 'burning' } },
            total: 1,
            done: 0,
            ok: 0,
            failed: 0,
          });
        }
        if (statusPolls <= 19) {
          return makeTransientFailure(statusPolls - 11);
        }
        return jsonResponse({
          items: { '0': { index: 0, ok: true, file: 'batch-1/burned_000.mp4', status: 'done' } },
          total: 1,
          done: 1,
          ok: 1,
          failed: 0,
        });
      }
      return defaultFetchImpl(input);
    });

    await renderAlignedPairAndStartBurn();

    // First 9 consecutive failures do not abort the poll loop.
    await act(async () => { await vi.advanceTimersByTimeAsync(18_000); });
    expect(statusPolls).toBe(9);
    expect((screen.getByRole('button', { name: 'Burning...' }) as HTMLButtonElement).disabled).toBe(true);

    // Poll 10 returns the backend's in-progress burning item, resetting badPolls back to 0.
    await act(async () => { await vi.advanceTimersByTimeAsync(2_000); });
    expect(statusPolls).toBe(10);
    expect(screen.getByText('Burned 0/1 (0 OK)...')).toBeTruthy();
    expect((screen.getByRole('button', { name: 'Burning...' }) as HTMLButtonElement).disabled).toBe(true);

    // Next 9 consecutive failures still do not abort because the counter was reset.
    await act(async () => { await vi.advanceTimersByTimeAsync(18_000); });
    expect(statusPolls).toBe(19);
    expect((screen.getByRole('button', { name: 'Burning...' }) as HTMLButtonElement).disabled).toBe(true);

    // Poll 20 completes the burn with the final artifact.
    await act(async () => { await vi.advanceTimersByTimeAsync(2_000); });
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    expect(statusPolls).toBe(20);

    const restoredBurnButton = screen.getByRole('button', { name: 'Burn All' }) as HTMLButtonElement;
    expect(restoredBurnButton.disabled).toBe(false);
    expect(screen.getByText('Done! 1/1 burned.')).toBeTruthy();
    expect(screen.getByText('Burned')).toBeTruthy();
    expect(screen.getByText('1 burned')).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Download All Burned' })).toBeTruthy();
    expect(screen.queryByTitle('No status returned')).toBeNull();
    expect(useWorkflowStore.getState().notifications.some((n) => n.type === 'success' && n.message === 'Burn complete: 1/1')).toBe(true);
    expect(useWorkflowStore.getState().notifications.some((n) => n.type === 'error')).toBe(false);

    // Selecting the card renders LazyVideo with the burned artifact URL.
    fireEvent.click(screen.getByText('clip.mp4'));
    const video = document.querySelector('video');
    expect(video?.getAttribute('src')).toBe('/projects/quick-test/burned/batch-1/burned_000.mp4#t=0.001');

    const fetchCountAfterDone = fetchMock.mock.calls.length;
    await act(async () => { await vi.advanceTimersByTimeAsync(20_000); });
    expect(vi.getTimerCount()).toBe(0);
    expect(statusPolls).toBe(20);
    expect(fetchMock.mock.calls.length).toBe(fetchCountAfterDone);
  });

  describe('out-of-order workspace loads across a project switch', () => {
    it('keeps B loaded and loading false when A resolves after B', async () => {
      const f = makeProjectFetcher();
      vi.stubGlobal('fetch', f.impl);
      useWorkflowStore.setState({ activeProjectName: PROJECT_A, burnSelection: { videoPaths: [], captionSource: null } });
      const { rerender } = render(<BurnPage />);
      await switchToProjectB(rerender);
      expect(f.rounds.map((r) => r.project)).toEqual([PROJECT_A, PROJECT_B]);
      const [roundA, roundB] = f.rounds;

      // B lands first: loading ends and B's workspace shows.
      await settleRound(roundB, 'B');
      await waitFor(() => expect(screen.getByText('B Batch')).toBeTruthy());
      expect(screen.getByText('B-folder (2)')).toBeTruthy();
      expect((screen.getByText('Align & Preview').closest('button') as HTMLButtonElement).disabled).toBe(false);
      expect(useWorkflowStore.getState().notifications.filter((n) => n.type === 'error')).toHaveLength(0);

      // A's slow response lands late: B's workspace must survive untouched.
      await settleRound(roundA, 'A');
      await flush();
      expect(screen.getByText('B Batch')).toBeTruthy();
      expect(screen.queryByText('A Batch')).toBeNull();
      expect(screen.getByText('B-folder (2)')).toBeTruthy();
      expect(screen.queryByText('A-folder (2)')).toBeNull();
      // Font list follows B too.
      expect(screen.getByText('B Font')).toBeTruthy();
      expect(screen.queryByText('A Font')).toBeNull();
      // Still loaded, not stuck loading, no error.
      expect((screen.getByText('Align & Preview').closest('button') as HTMLButtonElement).disabled).toBe(false);
      expect(useWorkflowStore.getState().notifications.filter((n) => n.type === 'error')).toHaveLength(0);
    });

    it('keeps B assets, selected source and submission project when A resolves late', async () => {
      const f = makeProjectFetcher();
      vi.stubGlobal('fetch', f.impl);
      useWorkflowStore.setState({ activeProjectName: PROJECT_A, burnSelection: { videoPaths: [], captionSource: null } });
      const { rerender } = render(<BurnPage />);
      await switchToProjectB(rerender);
      const [roundA, roundB] = f.rounds;

      await settleRound(roundB, 'B');
      await waitFor(() => expect((screen.getByText('Align & Preview').closest('button') as HTMLButtonElement).disabled).toBe(false));
      // B's folder is auto-selected; the operator picks B's caption source.
      expect((screen.getByLabelText('Select folder B-folder (2)') as HTMLInputElement).checked).toBe(true);
      fireEvent.click(screen.getByText('@B-artist (1)'));
      fireEvent.click(screen.getByText('Align & Preview').closest('button') as HTMLElement);
      await waitFor(() => expect(screen.getByText('Burn All')).toBeTruthy());
      expect(screen.getAllByText('caption from B').length).toBeGreaterThan(0);

      // Now A resolves late.
      await settleRound(roundA, 'A');
      await flush();

      expect(screen.getAllByText('caption from B').length).toBeGreaterThan(0);
      expect(screen.queryByText('caption from A')).toBeNull();
      expect(screen.getByText('@B-artist (1)')).toBeTruthy();
      expect(screen.getByText('B-folder (2)')).toBeTruthy();
      expect(screen.queryByText('A-folder (2)')).toBeNull();

      // Submission after the race must still target project B.
      const burnBtn = screen.getByText('Burn All').closest('button') as HTMLButtonElement;
      expect(burnBtn.disabled).toBe(false);
      vi.useFakeTimers({ shouldAdvanceTime: true });
      fireEvent.click(burnBtn);
      await act(async () => { await vi.advanceTimersByTimeAsync(6000); });
      vi.useRealTimers();

      await waitFor(() => expect(f.submittedProjects.length).toBeGreaterThan(0));
      expect(f.submittedProjects.every((p) => p === PROJECT_B)).toBe(true);
    });

    it('keeps B loaded when A rejects after B succeeded', async () => {
      const f = makeProjectFetcher();
      vi.stubGlobal('fetch', f.impl);
      useWorkflowStore.setState({ activeProjectName: PROJECT_A, burnSelection: { videoPaths: [], captionSource: null } });
      const { rerender } = render(<BurnPage />);
      await switchToProjectB(rerender);
      const [roundA, roundB] = f.rounds;

      await settleRound(roundB, 'B');
      await waitFor(() => expect(screen.getByText('B Batch')).toBeTruthy());
      expect((screen.getByText('Align & Preview').closest('button') as HTMLButtonElement).disabled).toBe(false);

      // A's request fails late: it must not clear B's data or raise an error.
      const [g, c, fo, b] = roundA.responses;
      await act(async () => {
        g.reject(new Error('project A blew up'));
        c.resolve(jsonResponse({ sources: [] }));
        fo.resolve(jsonResponse({ fonts: [] }));
        b.resolve(jsonResponse({ batches: [] }));
      });
      await flush();

      expect(screen.getByText('B Batch')).toBeTruthy();
      expect(screen.getByText('B-folder (2)')).toBeTruthy();
      expect(screen.queryByText('project A blew up')).toBeNull();
      expect((screen.getByText('Align & Preview').closest('button') as HTMLButtonElement).disabled).toBe(false);
      expect(useWorkflowStore.getState().notifications.filter((n) => n.type === 'error')).toHaveLength(0);
    });

    it('publishes nothing from A while B is still loading, then shows B', async () => {
      const f = makeProjectFetcher();
      vi.stubGlobal('fetch', f.impl);
      useWorkflowStore.setState({ activeProjectName: PROJECT_A, burnSelection: { videoPaths: [], captionSource: null } });
      const { rerender } = render(<BurnPage />);
      await switchToProjectB(rerender);
      const [roundA, roundB] = f.rounds;

      // A settles first while B is in flight: nothing of A may publish and
      // the stale completion must not end B's loading state.
      await settleRound(roundA, 'A');
      await flush();
      expect((screen.getByText('Align & Preview').closest('button') as HTMLButtonElement).disabled).toBe(true);
      expect(screen.queryByText('A Batch')).toBeNull();
      expect(screen.queryByText('A-folder (2)')).toBeNull();

      // B lands: loading ends and B's workspace shows.
      await settleRound(roundB, 'B');
      await waitFor(() => expect((screen.getByText('Align & Preview').closest('button') as HTMLButtonElement).disabled).toBe(false));
      expect(screen.getByText('B Batch')).toBeTruthy();
      expect(screen.queryByText('A Batch')).toBeNull();
      expect(useWorkflowStore.getState().notifications.filter((n) => n.type === 'error')).toHaveLength(0);
    });

    it('keeps B loading when a stale A refresh lands first, with videos already selected', async () => {
      // A populated workspace with A's folder selected first, so only
      // `isLoading` can disable `Align & Preview` while B is in flight.
      const f = makeProjectFetcher();
      vi.stubGlobal('fetch', f.impl);
      useWorkflowStore.setState({ activeProjectName: PROJECT_A, burnSelection: { videoPaths: [], captionSource: null } });
      const { rerender } = render(<BurnPage />);
      await settleRound(f.rounds[0], 'A');
      await waitFor(() => expect(screen.getByText('A Batch')).toBeTruthy());
      expect((screen.getByText('Align & Preview').closest('button') as HTMLButtonElement).disabled).toBe(false);

      // A full refresh of A is in flight when the operator switches to B.
      await requestRefresh();
      expect(f.rounds.map((r) => r.project)).toEqual([PROJECT_A, PROJECT_A]);
      await switchToProjectB(rerender);
      expect(f.rounds.map((r) => r.project)).toEqual([PROJECT_A, PROJECT_A, PROJECT_B]);

      // The stale A refresh settles while B is still loading: nothing of it
      // may publish, and it must not end B's loading state. A's videos are
      // still selected, so an enabled button would mean isLoading was cleared.
      await settleRound(f.rounds[1], 'A2');
      await flush();
      expect((screen.getByText('Align & Preview').closest('button') as HTMLButtonElement).disabled).toBe(true);
      expect(screen.queryByText('A2 Batch')).toBeNull();
      expect(screen.queryByText('A2-folder (2)')).toBeNull();

      // B lands: loading ends and B's workspace shows.
      await settleRound(f.rounds[2], 'B');
      await waitFor(() => expect(screen.getByText('B Batch')).toBeTruthy());
      expect((screen.getByText('Align & Preview').closest('button') as HTMLButtonElement).disabled).toBe(false);
      expect(screen.queryByText('A2 Batch')).toBeNull();
      expect(screen.queryByText('A Batch')).toBeNull();
      expect(useWorkflowStore.getState().notifications.filter((n) => n.type === 'error')).toHaveLength(0);
    });

    it('ignores a folder rename that completes after a switch to another project', async () => {
      const f = makeProjectFetcher();
      vi.stubGlobal('fetch', f.impl);
      useWorkflowStore.setState({ activeProjectName: PROJECT_A, burnSelection: { videoPaths: [], captionSource: null } });
      const { rerender } = render(<BurnPage />);
      await settleRound(f.rounds[0], 'A');
      await waitFor(() => expect(screen.getByText('A Batch')).toBeTruthy());

      // Rename a folder in A; the PATCH is held.
      const patch = makeDeferredPatch();
      stubFetchWithPatch(f, patch);
      fireEvent.click(screen.getByLabelText('Rename folder A-folder (2)'));
      const input = screen.getByDisplayValue('A-folder');
      fireEvent.change(input, { target: { value: 'A-renamed' } });
      fireEvent.keyDown(input, { key: 'Enter' });
      await flush();
      expect(patch.bodies).toEqual([{ folder: 'A-folder', new_name: 'A-renamed' }]);

      // The operator switches to B, then A's rename succeeds. It must neither
      // rewrite B's workspace nor start a reload of A.
      await switchToProjectB(rerender);
      expect(f.rounds.map((r) => r.project)).toEqual([PROJECT_A, PROJECT_B]);
      await act(async () => { patch.resolve(jsonResponse({ ok: true, old_folder: 'A-folder', new_folder: 'A-renamed' })); });
      await flush();
      // The rename still reports success; it just does not touch B's workspace
      // or start a reload of A.
      expect(useWorkflowStore.getState().notifications.some((n) => n.message.includes('A-renamed'))).toBe(true);
      expect(f.rounds.map((r) => r.project)).toEqual([PROJECT_A, PROJECT_B]);
      expect(f.batchCalls).toEqual([]);

      // B lands and stays the workspace.
      await settleRound(f.rounds[1], 'B');
      await waitFor(() => expect(screen.getByText('B Batch')).toBeTruthy());
      expect(screen.getByText('B-folder (2)')).toBeTruthy();
      expect(screen.queryByText('A-renamed (2)')).toBeNull();
      expect(screen.queryByText('A Batch')).toBeNull();
      expect(useWorkflowStore.getState().notifications.filter((n) => n.type === 'error')).toHaveLength(0);
    });

    it('ignores a batch rename that completes after a switch to another project', async () => {
      const f = makeProjectFetcher();
      vi.stubGlobal('fetch', f.impl);
      useWorkflowStore.setState({ activeProjectName: PROJECT_A, burnSelection: { videoPaths: [], captionSource: null } });
      const { rerender } = render(<BurnPage />);
      await settleRound(f.rounds[0], 'A');
      await waitFor(() => expect(screen.getByText('A Batch')).toBeTruthy());
      const patch = makeDeferredPatch();
      stubFetchWithPatch(f, patch);
      fireEvent.click(screen.getByTitle('Click to rename'));
      const input = screen.getByDisplayValue('A Batch');
      fireEvent.change(input, { target: { value: 'A Batch Renamed' } });
      fireEvent.keyDown(input, { key: 'Enter' });
      await flush();
      expect(patch.bodies).toEqual([{ label: 'A Batch Renamed' }]);

      // Switch to B, then A's rename succeeds: no batch refresh of A is issued.
      await switchToProjectB(rerender);
      await act(async () => { patch.resolve(jsonResponse({ ok: true })); });
      await flush();
      expect(f.batchCalls).toEqual([]);
      expect(useWorkflowStore.getState().notifications.filter((n) => n.type === 'error')).toHaveLength(0);

      await settleRound(f.rounds[1], 'B');
      await waitFor(() => expect(screen.getByText('B Batch')).toBeTruthy());
      expect(screen.queryByText('A Batch Renamed')).toBeNull();
      expect(screen.queryByText('A Batch')).toBeNull();
    });

    it('does not let a batch rename cancel a full workspace refresh', async () => {
      const f = await refreshOverlappingBatchRename();

      // The refresh lands first: it still publishes its assets and ends
      // loading, but must not overwrite the pending batch refresh.
      await settleRound(f.rounds[1], 'B2');
      await waitFor(() => expect(screen.getByText('B2-folder (2)')).toBeTruthy());
      expect((screen.getByText('Align & Preview').closest('button') as HTMLButtonElement).disabled).toBe(false);
      expect(screen.queryByText('B2 Batch')).toBeNull();

      // The batch refresh lands: the renamed batch shows.
      await act(async () => { f.batchCalls[0].resolve(renamedBatchResponse()); });
      await waitFor(() => expect(screen.getByText('B Batch Renamed')).toBeTruthy());
      expect(screen.queryByText('B2 Batch')).toBeNull();
      expect(screen.getByText('B2-folder (2)')).toBeTruthy();
      expect((screen.getByText('Align & Preview').closest('button') as HTMLButtonElement).disabled).toBe(false);
    });

    it('keeps a batch rename that lands before an in-flight workspace refresh', async () => {
      const f = await refreshOverlappingBatchRename();

      // The batch refresh lands first: the renamed batch shows.
      await act(async () => { f.batchCalls[0].resolve(renamedBatchResponse()); });
      await waitFor(() => expect(screen.getByText('B Batch Renamed')).toBeTruthy());

      // The refresh lands last: its assets publish and loading ends, but its
      // older batch list must not undo the rename.
      await settleRound(f.rounds[1], 'B2');
      await waitFor(() => expect(screen.getByText('B2-folder (2)')).toBeTruthy());
      expect((screen.getByText('Align & Preview').closest('button') as HTMLButtonElement).disabled).toBe(false);
      expect(screen.getByText('B Batch Renamed')).toBeTruthy();
      expect(screen.queryByText('B2 Batch')).toBeNull();
    });

    it('does not show A batches while B is reloading after a switch away and back', async () => {
      // A batch rename starts in B, the operator loads A and returns to B, and
      // the rename's batch-only refresh lands during B's reload.
      const f = makeProjectFetcher();
      vi.stubGlobal('fetch', f.impl);
      useWorkflowStore.setState({ activeProjectName: PROJECT_B, burnSelection: { videoPaths: [], captionSource: null } });
      const { rerender } = render(<BurnPage />);
      await settleRound(f.rounds[0], 'B');
      await waitFor(() => expect(screen.getByText('B Batch')).toBeTruthy());

      // Start a batch rename in B; its PATCH is held.
      const patch = makeDeferredPatch();
      stubFetchWithPatch(f, patch);
      fireEvent.click(screen.getByTitle('Click to rename'));
      const input = screen.getByDisplayValue('B Batch');
      fireEvent.change(input, { target: { value: 'B Batch Renamed' } });
      fireEvent.keyDown(input, { key: 'Enter' });
      await flush();
      expect(patch.bodies).toEqual([{ label: 'B Batch Renamed' }]);

      // Switch to A, which loads, then back to B, whose reload is held.
      await act(async () => {
        useWorkflowStore.setState({ activeProjectName: PROJECT_A });
        rerender(<BurnPage />);
      });
      await flush();
      await settleRound(f.rounds[1], 'A');
      await waitFor(() => expect(screen.getByText('A Batch')).toBeTruthy());
      await switchToProjectB(rerender);
      await flush();
      expect(f.rounds.map((r) => r.project)).toEqual([PROJECT_B, PROJECT_A, PROJECT_B]);
      // A's batches must be gone the moment the workspace leaves A, before B
      // has loaded anything.
      expect(screen.queryByText('A Batch')).toBeNull();
      expect(screen.queryByText('No batches yet')).toBeTruthy();

      // The rename succeeds while B's reload is in flight. Its batch-only
      // refresh is issued and held.
      await act(async () => { patch.resolve(jsonResponse({ ok: true })); });
      await flush();
      expect(f.batchCalls).toHaveLength(1);

      // B's reload lands first. The rename's refresh owns the list, but B
      // shows none of its own yet, so the reload's batch read stands in
      // until it lands. A's batches stay gone.
      await settleRound(f.rounds[2], 'B2');
      await waitFor(() => expect(screen.getByText('B2-folder (2)')).toBeTruthy());
      expect((screen.getByText('Align & Preview').closest('button') as HTMLButtonElement).disabled).toBe(false);
      expect(screen.queryByText('A Batch')).toBeNull();
      expect(screen.getByText('B2 Batch')).toBeTruthy();

      // The batch refresh lands: the renamed batch replaces the stand-in.
      await act(async () => { f.batchCalls[0].resolve(renamedBatchResponse()); });
      await waitFor(() => expect(screen.getByText('B Batch Renamed')).toBeTruthy());
      expect(screen.queryByText('B2 Batch')).toBeNull();
      expect(screen.getByText('B2-folder (2)')).toBeTruthy();
      expect(useWorkflowStore.getState().notifications.filter((n) => n.type === 'error')).toHaveLength(0);
    });

    it('keeps the last valid batch list when a batch-only refresh fails', async () => {
      // A batch rename's refresh fails while a full workspace refresh overlaps
      // it: the valid batch list stays instead of a misleading empty state.
      const f = await refreshOverlappingBatchRename();

      // The rename's batch-only read fails first: the list B already had stays.
      await act(async () => { f.batchCalls[0].reject(new Error('batch read failed')); });
      await flush();
      expect(screen.getByText('B Batch')).toBeTruthy();
      expect(screen.queryByText('No batches yet')).toBeNull();

      // The overlapping full refresh lands: it publishes its assets, and
      // because its batch read predates the failed refresh it does not
      // publish the stale list either; B's valid list remains.
      await settleRound(f.rounds[1], 'B2');
      await waitFor(() => expect(screen.getByText('B2-folder (2)')).toBeTruthy());
      expect((screen.getByText('Align & Preview').closest('button') as HTMLButtonElement).disabled).toBe(false);
      expect(screen.getByText('B Batch')).toBeTruthy();
      expect(screen.queryByText('B2 Batch')).toBeNull();
      expect(screen.queryByText('No batches yet')).toBeNull();
      expect(useWorkflowStore.getState().notifications.filter((n) => n.type === 'error')).toHaveLength(0);
    });

    it('asks to align again instead of submitting stale previews after a rename away', async () => {
      // Clips are aligned in A, their folder is renamed, the operator switches
      // to B before the PATCH completes and then returns to A. The old preview
      // paths point at moved files, so they are not submitted.
      const f = makeProjectFetcher();
      vi.stubGlobal('fetch', f.impl);
      useWorkflowStore.setState({ activeProjectName: PROJECT_A, burnSelection: { videoPaths: [], captionSource: null } });
      const { rerender } = render(<BurnPage />);
      await settleRound(f.rounds[0], 'A');
      await waitFor(() => expect((screen.getByText('Align & Preview').closest('button') as HTMLButtonElement).disabled).toBe(false));
      fireEvent.click(screen.getByText('@A-artist (1)'));
      fireEvent.click(screen.getByText('Align & Preview').closest('button') as HTMLElement);
      await waitFor(() => expect(screen.getByText('Burn All')).toBeTruthy());

      // Rename A's folder; the PATCH is held.
      const patch = makeDeferredPatch();
      stubFetchWithPatch(f, patch);
      fireEvent.click(screen.getByLabelText('Rename folder A-folder (2)'));
      const input = screen.getByDisplayValue('A-folder');
      fireEvent.change(input, { target: { value: 'A-renamed' } });
      fireEvent.keyDown(input, { key: 'Enter' });
      await flush();
      expect(patch.bodies).toEqual([{ folder: 'A-folder', new_name: 'A-renamed' }]);

      // Switch to B, then let A's rename complete away, then return to A.
      await switchToProjectB(rerender);
      expect(f.rounds.map((r) => r.project)).toEqual([PROJECT_A, PROJECT_B]);
      await act(async () => { patch.resolve(jsonResponse({ ok: true, old_folder: 'A-folder', new_folder: 'A-renamed' })); });
      await flush();
      await settleRound(f.rounds[1], 'B');
      await waitFor(() => expect(screen.getByText('B Batch')).toBeTruthy());
      // Back to A, whose load is held and then settles with the renamed folder.
      await act(async () => {
        useWorkflowStore.setState({ activeProjectName: PROJECT_A });
        rerender(<BurnPage />);
      });
      await flush();
      // A's reload reflects the rename that completed while away.
      const [g, c, fo, b] = f.rounds[2].responses;
      await act(async () => {
        g.resolve(videosResponse('A-renamed', 2));
        c.resolve(captionsResponse('A-artist', 'caption from A'));
        fo.resolve(jsonResponse({ fonts: [{ file: 'A-Font16pt-Bold.ttf', name: 'A Font' }] }));
        b.resolve(jsonResponse({ batches: [{ id: 'A-batch', label: 'A Batch', count: 1, created: 1700000000 }] }));
      });
      await waitFor(() => expect((screen.getByText('Align & Preview').closest('button') as HTMLButtonElement).disabled).toBe(false));
      await waitFor(() => expect(screen.getByText('A Batch')).toBeTruthy());

      // A's renamed folder shows, and the stale previews are gone: Burn All
      // is not offered until the operator aligns again.
      expect(screen.getByText('A-renamed (2)')).toBeTruthy();
      expect(screen.queryByText('Burn All')).toBeNull();
      expect(screen.getByText('No Pairs Yet')).toBeTruthy();
      expect(f.submittedProjects).toEqual([]);
    });

    it('keeps a finished burn readable after a switch away and back during its poll', async () => {
      // A burn starts in A, the operator switches to B and returns before the
      // batch finishes. The switch invalidates the editable previews, but the
      // completed results must still show which clip failed and why.
      const f = makeProjectFetcher();
      vi.stubGlobal('fetch', (input: RequestInfo | URL, init?: RequestInit) => {
        if (!String(input).includes('/api/burn/batch-status/')) return f.impl(input, init);
        return Promise.resolve(jsonResponse({
          items: {
            '0': { index: 0, ok: true, file: 'burned/burned_000.mp4', status: 'done' },
            '1': { index: 1, ok: false, error: 'No such video: A-folder/clip1.mp4', status: 'error' },
          },
          total: 2, done: 2, ok: 1, failed: 1,
        }));
      });
      useWorkflowStore.setState({ activeProjectName: PROJECT_A, burnSelection: { videoPaths: [], captionSource: null } });
      const { rerender } = render(<BurnPage />);
      await settleRound(f.rounds[0], 'A');
      await waitFor(() => expect((screen.getByText('Align & Preview').closest('button') as HTMLButtonElement).disabled).toBe(false));
      fireEvent.click(screen.getByText('@A-artist (1)'));
      fireEvent.click(screen.getByText('Align & Preview').closest('button') as HTMLElement);
      await waitFor(() => expect(screen.getByText('Burn All')).toBeTruthy());

      // Start the burn: both submissions are accepted and the poll waits.
      fireEvent.click(screen.getByText('Burn All'));
      await waitFor(() => expect(f.submittedProjects).toEqual([PROJECT_A, PROJECT_A]));
      const aBatchId = f.submittedBatchIds[0]!;
      await flush();

      // Switch to B and come back to A before the first poll answers. A
      // second alignment would only be offered after the switch clears the
      // previews, so the clock stays real and the 2s poll cannot land yet.
      await act(async () => { useWorkflowStore.setState({ activeProjectName: PROJECT_B }); rerender(<BurnPage />); });
      await flush();
      await settleRound(f.rounds[1], 'B');
      expect(f.rounds.map((r) => r.project)).toEqual([PROJECT_A, PROJECT_B]);
      await act(async () => { useWorkflowStore.setState({ activeProjectName: PROJECT_A }); rerender(<BurnPage />); });
      await flush();
      expect(f.rounds.map((r) => r.project)).toEqual([PROJECT_A, PROJECT_B, PROJECT_A]);
      await settleRound(f.rounds[2], 'A2');
      // While A is away the burn reports only its progress; no result is shown.
      expect(screen.queryByText(/Last burn:/)).toBeNull();

      // The burn finishes while A is shown again.
      await waitFor(() => expect(screen.getByText('Last burn: 1/2 burned')).toBeTruthy(), { timeout: 4000 });
      expect(screen.getByText('Done! 1/2 burned.')).toBeTruthy();
      expect(screen.queryByText('No Pairs Yet')).toBeNull();
      expect(screen.getAllByTitle('No such video: A-folder/clip1.mp4').length).toBeGreaterThan(0);
      expect(screen.getByText(aBatchId)).toBeTruthy();
      // The invalidated previews are not resurrected as a submission source.
      expect(screen.queryByText('Burn All')).toBeNull();
      expect(f.submittedProjects).toEqual([PROJECT_A, PROJECT_A]);
    });

    it('keeps the reload\'s batch list when a rename\'s batch refresh fails after a switch back', async () => {
      // A rename starts in B, the operator visits A and returns, and the
      // rename completes during B's reload. B's reload publishes its batch
      // list as the fallback; when the rename's own refresh then fails, that
      // list must stay instead of a false "No batches yet".
      const f = makeProjectFetcher();
      vi.stubGlobal('fetch', f.impl);
      useWorkflowStore.setState({ activeProjectName: PROJECT_B, burnSelection: { videoPaths: [], captionSource: null } });
      const { rerender } = render(<BurnPage />);
      await settleRound(f.rounds[0], 'B');
      await waitFor(() => expect(screen.getByText('B Batch')).toBeTruthy());

      // Start a batch rename in B; its PATCH is held.
      const patch = makeDeferredPatch();
      stubFetchWithPatch(f, patch);
      fireEvent.click(screen.getByTitle('Click to rename'));
      const input = screen.getByDisplayValue('B Batch');
      fireEvent.change(input, { target: { value: 'B Batch Renamed' } });
      fireEvent.keyDown(input, { key: 'Enter' });
      await flush();
      expect(patch.bodies).toEqual([{ label: 'B Batch Renamed' }]);

      // Visit A, which loads, then return to B, whose reload is held. The
      // switch cleared B's list, so there is no same-project list to keep.
      await act(async () => { useWorkflowStore.setState({ activeProjectName: PROJECT_A }); rerender(<BurnPage />); });
      await flush();
      await settleRound(f.rounds[1], 'A');
      await waitFor(() => expect(screen.getByText('A Batch')).toBeTruthy());
      await switchToProjectB(rerender);
      expect(f.rounds.map((r) => r.project)).toEqual([PROJECT_B, PROJECT_A, PROJECT_B]);
      expect(screen.queryByText('A Batch')).toBeNull();
      expect(screen.getByText('No batches yet')).toBeTruthy();

      // The rename completes while B's reload is in flight: its batch-only
      // refresh is issued and held.
      await act(async () => { patch.resolve(jsonResponse({ ok: true })); });
      await flush();
      expect(f.batchCalls).toHaveLength(1);

      // B's reload lands first. The refresh owns the list, but with nothing
      // else to show the reload's own batch read stands in for it.
      await settleRound(f.rounds[2], 'B2');
      await waitFor(() => expect(screen.getByText('B2-folder (2)')).toBeTruthy());
      expect(screen.getByText('B2 Batch')).toBeTruthy();
      expect(screen.queryByText('No batches yet')).toBeNull();

      // The refresh fails: the stand-in list stays, not a false empty state.
      await act(async () => { f.batchCalls[0].reject(new Error('batch read failed')); });
      await flush();
      expect(screen.getByText('B2 Batch')).toBeTruthy();
      expect(screen.queryByText('No batches yet')).toBeNull();
      expect(screen.queryByText('A Batch')).toBeNull();
    });
  });
});
