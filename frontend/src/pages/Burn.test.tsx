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
});
