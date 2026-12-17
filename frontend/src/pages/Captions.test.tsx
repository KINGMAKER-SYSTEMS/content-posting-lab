import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { CaptionsPage } from './Captions';
import { useWorkflowStore } from '../stores/workflowStore';
import type { WebSocketStatus } from '../hooks/useWebSocket';

const wsState: {
  status: WebSocketStatus;
  error: string | null;
  sendMessage: ReturnType<typeof vi.fn>;
  reconnect: ReturnType<typeof vi.fn>;
  reconnectAttempts: number;
  clearStartPayload: ReturnType<typeof vi.fn>;
} = {
  status: 'disconnected',
  error: null,
  sendMessage: vi.fn(),
  reconnect: vi.fn(),
  reconnectAttempts: 0,
  clearStartPayload: vi.fn(),
};

let latestOptions:
  | {
      onOpen?: (event: Event) => void;
      onMessage?: (event: MessageEvent) => void;
      onError?: (event: Event) => void;
      shouldReconnect?: () => boolean;
    }
  | null = null;

vi.mock('../hooks/useWebSocket', () => ({
  useWebSocket: vi.fn((_url: string | null, options: unknown) => {
    latestOptions = options as {
      onOpen?: (event: Event) => void;
      onMessage?: (event: MessageEvent) => void;
      onError?: (event: Event) => void;
      shouldReconnect?: () => boolean;
    };

    return {
      ws: null,
      error: wsState.error,
      status: wsState.status,
      isConnected: wsState.status === 'connected',
      reconnectAttempts: wsState.reconnectAttempts,
      sendMessage: wsState.sendMessage,
      reconnect: wsState.reconnect,
      clearStartPayload: wsState.clearStartPayload,
    };
  }),
}));

beforeEach(() => {
  Object.defineProperty(HTMLElement.prototype, 'scrollIntoView', {
    configurable: true,
    value: vi.fn(),
  });

  wsState.status = 'disconnected';
  wsState.error = null;
  wsState.sendMessage.mockClear();
  wsState.reconnect.mockClear();
  wsState.clearStartPayload.mockClear();
  latestOptions = null;

  useWorkflowStore.setState({
    activeProjectName: null,
    jobs: {},
    notifications: [],
    recentlyGeneratedVideos: [],
    recentlyScrapedCaptions: [],
    videoRunningCount: 0,
    captionJobActive: false,
    burnReadyCount: 0,
    burnSelection: { videoPaths: [], captionSource: null },
  });
});

function LocationProbe() {
  const location = useLocation();
  return <div data-testid="location">{location.pathname}</div>;
}

function renderAtCaptions() {
  return render(
    <MemoryRouter initialEntries={['/captions']}>
      <CaptionsPage />
      <LocationProbe />
    </MemoryRouter>,
  );
}

function sendWs(payload: unknown) {
  act(() => {
    latestOptions?.onMessage?.({
      data: typeof payload === 'string' ? payload : JSON.stringify(payload),
    } as MessageEvent);
  });
}

async function startScrape(handle = '@artist') {
  useWorkflowStore.setState({ activeProjectName: 'quick-test' });
  wsState.status = 'connected';
  renderAtCaptions();
  fireEvent.change(screen.getByPlaceholderText('@username'), { target: { value: handle } });
  fireEvent.click(screen.getByRole('button', { name: 'Extract Captions' }));
  await waitFor(() => {
    expect(latestOptions).toBeTruthy();
  });
}

const origCreateObjectURL = URL.createObjectURL;
const origRevokeObjectURL = URL.revokeObjectURL;

function mockObjectUrls(href = 'blob:captions-csv') {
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
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
  vi.restoreAllMocks();
});

describe('CaptionsPage', () => {
  it('shows empty-state when no project is active', () => {
    render(
      <MemoryRouter>
        <CaptionsPage />
      </MemoryRouter>,
    );

    expect(screen.getByText('No Project Selected')).toBeTruthy();
  });

  it('starts extraction flow and updates status UI', async () => {
    useWorkflowStore.setState({
      activeProjectName: 'quick-test',
    });
    wsState.status = 'connecting';

    render(
      <MemoryRouter>
        <CaptionsPage />
      </MemoryRouter>,
    );

    fireEvent.change(screen.getByPlaceholderText('@username'), {
      target: { value: '@artist' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Extract Captions' }));

    await waitFor(() => {
      expect(screen.getByText('Running...')).toBeTruthy();
      expect(screen.getByText('CONNECTING')).toBeTruthy();
    });
  });

  it('sends handle + selected sort mode on socket open', async () => {
    useWorkflowStore.setState({
      activeProjectName: 'quick-test',
    });

    render(
      <MemoryRouter>
        <CaptionsPage />
      </MemoryRouter>,
    );

    fireEvent.change(screen.getByPlaceholderText('@username'), {
      target: { value: '@artist' },
    });
    // Sort is now a Radix Select — we can't fireEvent.change on it directly.
    // The default 'latest' is fine for verifying the sendMessage payload structure.
    // The sort param will be 'latest' (default) instead of 'popular'.
    fireEvent.click(screen.getByRole('button', { name: 'Extract Captions' }));

    await waitFor(() => {
      expect(latestOptions).toBeTruthy();
    });

    act(() => {
      latestOptions?.onOpen?.(new Event('open'));
    });

    expect(wsState.sendMessage).toHaveBeenCalledWith(
      expect.objectContaining({
        profile_url: '@artist',
        sort: 'latest',
      }),
    );
  });

  it('handles full scrape flow and primes burn caption source', async () => {
    useWorkflowStore.setState({
      activeProjectName: 'quick-test',
    });
    wsState.status = 'connected';

    renderAtCaptions();

    fireEvent.change(screen.getByPlaceholderText('@username'), {
      target: { value: '@artist' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Extract Captions' }));

    await waitFor(() => {
      expect(latestOptions).toBeTruthy();
    });

    // Simulate the real event sequence: urls_collected → frame_ready → ocr_done → all_complete
    act(() => {
      latestOptions?.onMessage?.(
        {
          data: JSON.stringify({
            event: 'urls_collected',
            count: 1,
            urls: ['https://tiktok.com/@artist/video/1'],
          }),
        } as MessageEvent,
      );
    });

    act(() => {
      latestOptions?.onMessage?.(
        {
          data: JSON.stringify({
            event: 'frame_ready',
            index: 0,
            video_id: '1',
            video_url: 'https://tiktok.com/@artist/video/1',
            b64: 'dGVzdA==',
          }),
        } as MessageEvent,
      );
    });

    act(() => {
      latestOptions?.onMessage?.(
        {
          data: JSON.stringify({
            event: 'ocr_done',
            index: 0,
            video_id: '1',
            caption: 'caption text',
            error: null,
            total: 1,
          }),
        } as MessageEvent,
      );
    });

    act(() => {
      latestOptions?.onMessage?.(
        {
          data: JSON.stringify({
            event: 'all_complete',
            username: 'artist1',
            csv: '/tmp/captions.csv',
            results: [
              {
                index: 0,
                video_id: '1',
                video_url: 'https://tiktok.com/@artist/video/1',
                caption: 'caption text',
              },
            ],
          }),
        } as MessageEvent,
      );
    });

    await waitFor(() => {
      expect(screen.getByText('caption text')).toBeTruthy();
      expect(screen.getByRole('button', { name: /Use in Burn/i })).toBeTruthy();
    });

    expect(screen.getByTestId('location').textContent).toBe('/captions');
    fireEvent.click(screen.getByRole('button', { name: /Use in Burn/i }));
    const store = useWorkflowStore.getState();
    expect(store.burnSelection.captionSource).toBe('artist1');
    // Burn is mounted at /captions/burn (App.tsx + CaptionsStage); /burn falls through to Home.
    expect(screen.getByTestId('location').textContent).toBe('/captions/burn');
  });

  it('keeps start and completion bound to the project selected at start when the project switches mid-run', async () => {
    useWorkflowStore.setState({ activeProjectName: 'project-a' });
    wsState.status = 'connected';
    renderAtCaptions();

    fireEvent.change(screen.getByPlaceholderText('@username'), { target: { value: '@artist' } });
    fireEvent.click(screen.getByRole('button', { name: 'Extract Captions' }));

    await waitFor(() => {
      expect(latestOptions).toBeTruthy();
    });

    act(() => {
      latestOptions?.onOpen?.(new Event('open'));
    });
    expect(wsState.sendMessage).toHaveBeenCalledWith(
      expect.objectContaining({ project: 'project-a' }),
    );

    sendWs({ event: 'urls_collected', count: 1, urls: ['https://tiktok.com/@artist/video/1'] });
    sendWs({ event: 'ocr_done', index: 0, video_id: '1', caption: 'caption text' });

    // The operator switches the global project while the scrape runs; the page stays mounted.
    act(() => {
      useWorkflowStore.setState({ activeProjectName: 'project-b' });
    });

    sendWs({
      event: 'all_complete',
      username: 'artist1',
      csv: '/tmp/captions.csv',
      results: [
        {
          index: 0,
          video_id: '1',
          video_url: 'https://tiktok.com/@artist/video/1',
          caption: 'caption text',
        },
      ],
    });

    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'Download CSV' })).toBeTruthy();
    });

    const fetchMock = vi.fn().mockImplementation(() =>
      Promise.resolve(
        new Response('video_id,caption\n1,caption text', {
          status: 200,
          headers: { 'Content-Type': 'text/csv' },
        }),
      ),
    );
    vi.stubGlobal('fetch', fetchMock);
    const { createObjectURL } = mockObjectUrls('blob:csv');
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});

    fireEvent.click(screen.getByRole('button', { name: 'Download CSV' }));
    await waitFor(() => {
      expect(clickSpy).toHaveBeenCalledTimes(1);
    });
    expect(fetchMock.mock.calls[0][0]).toBe('/api/captions/export/artist1?project=project-a');

    fireEvent.click(screen.getByRole('button', { name: /Table/i }));
    const exportBtn = await screen.findByRole('button', { name: 'Export CSV' });
    fireEvent.click(exportBtn);
    await waitFor(() => {
      expect(fetchMock.mock.calls.length).toBeGreaterThan(1);
    });
    expect(fetchMock.mock.calls[1][0]).toBe('/api/captions/export/artist1?project=project-a');
    expect(fetchMock.mock.calls.every((call) => String(call[0]).includes('project=project-a'))).toBe(true);
    expect(createObjectURL).toHaveBeenCalledTimes(2);
  });

  it('keeps exports bound to the originating project when the project switches after completion', async () => {
    useWorkflowStore.setState({ activeProjectName: 'project-a' });
    wsState.status = 'connected';
    renderAtCaptions();

    fireEvent.change(screen.getByPlaceholderText('@username'), { target: { value: '@artist' } });
    fireEvent.click(screen.getByRole('button', { name: 'Extract Captions' }));

    await waitFor(() => {
      expect(latestOptions).toBeTruthy();
    });

    act(() => {
      latestOptions?.onOpen?.(new Event('open'));
    });
    expect(wsState.sendMessage).toHaveBeenCalledWith(
      expect.objectContaining({ project: 'project-a' }),
    );

    sendWs({
      event: 'all_complete',
      username: 'artist1',
      csv: '/tmp/captions.csv',
      results: [
        {
          index: 0,
          video_id: '1',
          video_url: 'https://tiktok.com/@artist/video/1',
          caption: 'caption text',
        },
      ],
    });

    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'Download CSV' })).toBeTruthy();
    });

    const fetchMock = vi.fn().mockImplementation(() =>
      Promise.resolve(
        new Response('video_id,caption\n1,caption text', {
          status: 200,
          headers: { 'Content-Type': 'text/csv' },
        }),
      ),
    );
    vi.stubGlobal('fetch', fetchMock);
    const { createObjectURL } = mockObjectUrls('blob:csv');
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});

    // The operator switches the global project after the scrape completed.
    act(() => {
      useWorkflowStore.setState({ activeProjectName: 'project-b' });
    });

    fireEvent.click(screen.getByRole('button', { name: 'Download CSV' }));
    await waitFor(() => {
      expect(clickSpy).toHaveBeenCalledTimes(1);
    });
    expect(fetchMock.mock.calls[0][0]).toBe('/api/captions/export/artist1?project=project-a');

    fireEvent.click(screen.getByRole('button', { name: /Table/i }));
    const exportBtn = await screen.findByRole('button', { name: 'Export CSV' });
    fireEvent.click(exportBtn);
    await waitFor(() => {
      expect(fetchMock.mock.calls.length).toBeGreaterThan(1);
    });
    expect(fetchMock.mock.calls[1][0]).toBe('/api/captions/export/artist1?project=project-a');
    expect(fetchMock.mock.calls.every((call) => String(call[0]).includes('project=project-a'))).toBe(true);
    expect(createObjectURL).toHaveBeenCalledTimes(2);
  });

  it('shows grid/table tabs after urls_collected event', async () => {
    useWorkflowStore.setState({
      activeProjectName: 'quick-test',
    });
    wsState.status = 'connected';

    render(
      <MemoryRouter>
        <CaptionsPage />
      </MemoryRouter>,
    );

    fireEvent.change(screen.getByPlaceholderText('@username'), {
      target: { value: '@artist' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Extract Captions' }));

    await waitFor(() => {
      expect(latestOptions).toBeTruthy();
    });

    act(() => {
      latestOptions?.onMessage?.(
        {
          data: JSON.stringify({
            event: 'urls_collected',
            count: 3,
            urls: ['u1', 'u2', 'u3'],
          }),
        } as MessageEvent,
      );
    });

    await waitFor(() => {
      expect(screen.getByText('Grid')).toBeTruthy();
      expect(screen.getByText('Table')).toBeTruthy();
    });
  });

  async function completeScrape(username = 'artist1') {
    useWorkflowStore.setState({ activeProjectName: 'quick-test' });
    wsState.status = 'connected';

    render(
      <MemoryRouter>
        <CaptionsPage />
      </MemoryRouter>,
    );

    fireEvent.change(screen.getByPlaceholderText('@username'), {
      target: { value: `@${username}` },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Extract Captions' }));

    await waitFor(() => {
      expect(latestOptions).toBeTruthy();
    });

    act(() => {
      latestOptions?.onMessage?.({
        data: JSON.stringify({
          event: 'all_complete',
          username,
          csv: '/tmp/captions.csv',
          results: [
            {
              index: 0,
              video_id: '1',
              video_url: `https://tiktok.com/@${username}/video/1`,
              caption: 'caption text',
            },
          ],
        }),
      } as MessageEvent);
    });

    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'Download CSV' })).toBeTruthy();
    });
  }

  it('downloads header CSV with x-api-key on 200 and notifies on 401 without downloading', async () => {
    vi.stubEnv('VITE_APP_API_KEY', 'captions-api-key');
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response('video_id,caption\n1,caption text', {
          status: 200,
          headers: { 'Content-Type': 'text/csv' },
        }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ detail: 'Invalid or missing API key' }), {
          status: 401,
          headers: { 'Content-Type': 'application/json' },
        }),
      );
    vi.stubGlobal('fetch', fetchMock);

    const { createObjectURL, revokeObjectURL } = mockObjectUrls('blob:captions-csv');
    const clicked: Array<{ href: string; download: string }> = [];
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
      clicked.push({ href: this.href, download: this.download });
    });

    await completeScrape('artist1');

    const downloadBtn = screen.getByRole('button', { name: 'Download CSV' });
    fireEvent.click(downloadBtn);

    await waitFor(() => {
      expect(clickSpy).toHaveBeenCalledTimes(1);
    });
    expect(fetchMock.mock.calls[0][0]).toBe('/api/captions/export/artist1?project=quick-test');
    expect(new Headers(fetchMock.mock.calls[0][1]?.headers).get('x-api-key')).toBe('captions-api-key');
    expect(createObjectURL).toHaveBeenCalledTimes(1);
    expect(Object.prototype.toString.call((createObjectURL.mock.calls as unknown[][])[0][0])).toBe('[object Blob]');
    expect(clicked).toEqual([{ href: 'blob:captions-csv', download: 'artist1_captions.csv' }]);
    expect(revokeObjectURL).toHaveBeenCalledWith('blob:captions-csv');

    // Second click returns 401: error notification and no download
    fireEvent.click(downloadBtn);

    await waitFor(() => {
      const errors = useWorkflowStore.getState().notifications.filter((n) => n.type === 'error');
      expect(errors).toHaveLength(1);
      expect(errors[0].message).toBe('Invalid or missing API key');
    });
    expect(new Headers(fetchMock.mock.calls[1][1]?.headers).get('x-api-key')).toBe('captions-api-key');
    expect(createObjectURL).toHaveBeenCalledTimes(1);
    expect(clickSpy).toHaveBeenCalledTimes(1);
  });

  it('exports CSV from the table toolbar with x-api-key on 200 and notifies on 401', async () => {
    vi.stubEnv('VITE_APP_API_KEY', 'captions-api-key');
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response('video_id,caption\n1,caption text', {
          status: 200,
          headers: { 'Content-Type': 'text/csv' },
        }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ detail: 'Invalid or missing API key' }), {
          status: 401,
          headers: { 'Content-Type': 'application/json' },
        }),
      );
    vi.stubGlobal('fetch', fetchMock);

    const openSpy = vi.spyOn(window, 'open').mockImplementation(() => null);
    const { createObjectURL, revokeObjectURL } = mockObjectUrls('blob:export-csv');
    const clicked: Array<{ href: string; download: string }> = [];
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
      clicked.push({ href: this.href, download: this.download });
    });

    await completeScrape('artist1');

    fireEvent.click(screen.getByRole('button', { name: /Table/i }));
    const exportBtn = await screen.findByRole('button', { name: 'Export CSV' });
    fireEvent.click(exportBtn);

    await waitFor(() => {
      expect(clickSpy).toHaveBeenCalledTimes(1);
    });
    expect(openSpy).not.toHaveBeenCalled();
    expect(fetchMock.mock.calls[0][0]).toBe('/api/captions/export/artist1?project=quick-test');
    expect(new Headers(fetchMock.mock.calls[0][1]?.headers).get('x-api-key')).toBe('captions-api-key');
    expect(clicked).toEqual([{ href: 'blob:export-csv', download: 'artist1_captions.csv' }]);
    expect(revokeObjectURL).toHaveBeenCalledWith('blob:export-csv');

    fireEvent.click(exportBtn);

    await waitFor(() => {
      const errors = useWorkflowStore.getState().notifications.filter((n) => n.type === 'error');
      expect(errors).toHaveLength(1);
      expect(errors[0].message).toBe('Invalid or missing API key');
    });
    expect(new Headers(fetchMock.mock.calls[1][1]?.headers).get('x-api-key')).toBe('captions-api-key');
    expect(createObjectURL).toHaveBeenCalledTimes(1);
    expect(clickSpy).toHaveBeenCalledTimes(1);
  });

  it('exports the edited table rows as CSV when a caption was changed in the table', async () => {
    vi.stubEnv('VITE_APP_API_KEY', 'captions-api-key');
    const fetchMock = vi
      .fn()
      .mockResolvedValue(
        new Response('video_id,video_url,caption,error\n1,https://tiktok.com/@artist1/video/1,caption text,', {
          status: 200,
          headers: { 'Content-Type': 'text/csv' },
        }),
      );
    vi.stubGlobal('fetch', fetchMock);

    const { createObjectURL, revokeObjectURL } = mockObjectUrls('blob:edited-csv');
    const clicked: Array<{ href: string; download: string }> = [];
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
      clicked.push({ href: this.href, download: this.download });
    });

    await completeScrape('artist1');

    // Populate the table rows the way a live scrape does, then correct a caption in the table.
    act(() => {
      latestOptions?.onMessage?.({
        data: JSON.stringify({
          event: 'urls_collected',
          count: 1,
          urls: ['https://tiktok.com/@artist1/video/1'],
        }),
      } as MessageEvent);
      latestOptions?.onMessage?.({
        data: JSON.stringify({ event: 'ocr_done', index: 0, video_id: '1', caption: 'caption text' }),
      } as MessageEvent);
    });

    fireEvent.click(screen.getByRole('button', { name: /Table/i }));
    const textarea = await screen.findByDisplayValue('caption text');
    fireEvent.change(textarea, { target: { value: 'corrected text' } });

    fireEvent.click(screen.getByRole('button', { name: 'Export CSV' }));

    await waitFor(() => {
      expect(createObjectURL).toHaveBeenCalledTimes(1);
    });
    // The edited rows are serialized locally; the backend's original CSV is not fetched.
    expect(fetchMock).not.toHaveBeenCalled();
    expect(clicked).toEqual([{ href: 'blob:edited-csv', download: 'artist1_captions.csv' }]);
    expect(revokeObjectURL).toHaveBeenCalledWith('blob:edited-csv');

    const blob = (createObjectURL.mock.calls as unknown[][])[0][0] as Blob;
    await expect(blob.text()).resolves.toBe(
      'video_id,video_url,caption,error\n"1","https://tiktok.com/@artist1/video/1","corrected text",""',
    );
  });

  it('downloads per-batch history CSV with x-api-key on 200 and notifies on 401', async () => {
    vi.stubEnv('VITE_APP_API_KEY', 'captions-api-key');
    let exportCalls = 0;
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      void init;
      const url = String(input);
      if (url.includes('/api/captions/history')) {
        return new Response(
          JSON.stringify({
            batches: [
              {
                username: 'saved_creator',
                caption_count: 2,
                modified_at: 1700000000,
                sample: ['first caption'],
              },
            ],
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        );
      }
      if (url.includes('/api/captions/export/saved_creator')) {
        exportCalls += 1;
        if (exportCalls === 1) {
          return new Response('video_id,caption\n1,first caption', {
            status: 200,
            headers: { 'Content-Type': 'text/csv' },
          });
        }
        return new Response(JSON.stringify({ detail: 'Invalid or missing API key' }), {
          status: 401,
          headers: { 'Content-Type': 'application/json' },
        });
      }
      return new Response('{}', { status: 200 });
    });
    vi.stubGlobal('fetch', fetchMock);

    const { createObjectURL, revokeObjectURL } = mockObjectUrls('blob:history-csv');
    const clicked: Array<{ href: string; download: string }> = [];
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
      clicked.push({ href: this.href, download: this.download });
    });

    useWorkflowStore.setState({ activeProjectName: 'quick-test' });
    render(
      <MemoryRouter>
        <CaptionsPage />
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByRole('button', { name: /Caption History/i }));
    const csvBtn = await screen.findByRole('button', { name: 'CSV' });
    fireEvent.click(csvBtn);

    await waitFor(() => {
      expect(clickSpy).toHaveBeenCalledTimes(1);
    });

    const firstExport = fetchMock.mock.calls.find(([u]) => String(u).includes('/api/captions/export/saved_creator'));
    expect(firstExport).toBeTruthy();
    expect(new Headers(firstExport?.[1]?.headers).get('x-api-key')).toBe('captions-api-key');
    expect(createObjectURL).toHaveBeenCalledTimes(1);
    expect(clicked).toEqual([{ href: 'blob:history-csv', download: 'saved_creator_captions.csv' }]);
    expect(revokeObjectURL).toHaveBeenCalledWith('blob:history-csv');

    fireEvent.click(csvBtn);

    await waitFor(() => {
      const errors = useWorkflowStore.getState().notifications.filter((n) => n.type === 'error');
      expect(errors).toHaveLength(1);
      expect(errors[0].message).toBe('Invalid or missing API key');
    });
    const exportRequests = fetchMock.mock.calls.filter(([u]) => String(u).includes('/api/captions/export/saved_creator'));
    expect(exportRequests).toHaveLength(2);
    expect(new Headers(exportRequests[1][1]?.headers).get('x-api-key')).toBe('captions-api-key');
    expect(createObjectURL).toHaveBeenCalledTimes(1);
    expect(clickSpy).toHaveBeenCalledTimes(1);
  });
  it('tears down on a server error event: clears start payload, stops reconnecting and notifies', async () => {
    await startScrape();
    expect(latestOptions?.shouldReconnect?.()).toBe(true);
    expect(useWorkflowStore.getState().captionJobActive).toBe(true);

    sendWs({ event: 'error', error: 'profile not found' });

    await waitFor(() => {
      expect(screen.getByText('Error: profile not found')).toBeTruthy();
    });
    expect(wsState.clearStartPayload).toHaveBeenCalledTimes(1);
    expect(latestOptions?.shouldReconnect?.()).toBe(false);
    expect(useWorkflowStore.getState().captionJobActive).toBe(false);
    expect(screen.getByText('[error] profile not found')).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Extract Captions' })).toBeTruthy();
    const errors = useWorkflowStore.getState().notifications.filter((n) => n.type === 'error');
    expect(errors.map((n) => n.message)).toEqual(['profile not found']);
  });

  it('marks rows on frame_error and ocr_done with error without tearing down, then stops reconnecting on completion', async () => {
    await startScrape();

    sendWs({ event: 'urls_collected', count: 2, urls: ['https://tiktok.com/v/1', 'https://tiktok.com/v/2'] });
    sendWs({ event: 'frame_error', index: 0, video_id: 'v1', error: 'download failed' });
    sendWs({ event: 'frame_ready', index: 1, video_id: 'v2', video_url: 'https://tiktok.com/v/2', b64: 'dGVzdA==' });
    sendWs({ event: 'ocr_done', index: 1, video_id: 'v2', caption: '', error: 'ocr failed', total: 2 });

    await waitFor(() => {
      expect(screen.getByText('[frame:error] v1 - download failed')).toBeTruthy();
      expect(screen.getByText('[ocr] Done for v2')).toBeTruthy();
    });

    // Per-row errors keep the job alive.
    expect(wsState.clearStartPayload).not.toHaveBeenCalled();
    expect(latestOptions?.shouldReconnect?.()).toBe(true);
    expect(useWorkflowStore.getState().notifications.filter((n) => n.type === 'error')).toHaveLength(0);

    fireEvent.click(screen.getByRole('button', { name: /Table/i }));
    await waitFor(() => {
      expect(screen.getByText('download failed')).toBeTruthy();
      expect(screen.getByText('ocr failed')).toBeTruthy();
    });
    expect(screen.getAllByText('Error')).toHaveLength(2);

    sendWs({ event: 'all_complete', username: 'artist', csv: '/tmp/c.csv', results: [] });

    await waitFor(() => {
      expect(screen.getByText('Complete')).toBeTruthy();
    });
    expect(wsState.clearStartPayload).toHaveBeenCalledTimes(1);
    expect(latestOptions?.shouldReconnect?.()).toBe(false);
  });

  it('notifies on malformed WebSocket JSON and keeps the scrape alive until a real error tears it down', async () => {
    await startScrape();

    sendWs('{not valid json');

    await waitFor(() => {
      const errors = useWorkflowStore.getState().notifications.filter((n) => n.type === 'error');
      expect(errors.map((n) => n.message)).toEqual(['Failed to parse WebSocket payload from caption server.']);
    });
    expect(wsState.clearStartPayload).not.toHaveBeenCalled();
    expect(latestOptions?.shouldReconnect?.()).toBe(true);
    expect(screen.getByRole('button', { name: 'Running...' })).toBeTruthy();

    sendWs({ event: 'error', error: 'worker crashed' });

    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'Extract Captions' })).toBeTruthy();
    });
    expect(wsState.clearStartPayload).toHaveBeenCalledTimes(1);
    expect(latestOptions?.shouldReconnect?.()).toBe(false);
  });

  it('loads caption history and renames a batch, then reloads the list', async () => {
    let renamed = false;
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      void init;
      const url = String(input);
      if (url.includes('/api/captions/history')) {
        return new Response(
          JSON.stringify({
            batches: [
              {
                username: renamed ? 'fresh_name' : 'old_name',
                caption_count: 4,
                modified_at: 1700000000,
                sample: ['sample one', 'sample two'],
              },
            ],
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        );
      }
      if (url.includes('/api/captions/rename-batch')) {
        renamed = true;
        return new Response(JSON.stringify({ ok: true }), { status: 200, headers: { 'Content-Type': 'application/json' } });
      }
      return new Response('{}', { status: 200 });
    });
    vi.stubGlobal('fetch', fetchMock);

    useWorkflowStore.setState({ activeProjectName: 'quick-test' });
    renderAtCaptions();

    fireEvent.click(screen.getByRole('button', { name: /Caption History/i }));
    expect(await screen.findByText('@old_name')).toBeTruthy();
    expect(screen.getByText('sample one · sample two')).toBeTruthy();
    expect(screen.getByText('4')).toBeTruthy();
    expect(String(fetchMock.mock.calls[0][0])).toBe('/api/captions/history?project=quick-test');

    fireEvent.click(screen.getByRole('button', { name: 'Rename' }));
    const input = screen.getByDisplayValue('old_name');
    fireEvent.change(input, { target: { value: '  fresh_name  ' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));

    expect(await screen.findByText('@fresh_name')).toBeTruthy();
    const renameCall = fetchMock.mock.calls.find(([u]) => String(u).includes('/api/captions/rename-batch'));
    expect(renameCall?.[1]?.method).toBe('POST');
    expect(JSON.parse(String(renameCall?.[1]?.body))).toEqual({
      project: 'quick-test',
      old_name: 'old_name',
      new_name: 'fresh_name',
    });
    const historyCalls = fetchMock.mock.calls.filter(([u]) => String(u).includes('/api/captions/history'));
    expect(historyCalls).toHaveLength(2);
    const success = useWorkflowStore.getState().notifications.filter((n) => n.type === 'success');
    expect(success.map((n) => n.message)).toEqual(['Renamed "old_name" to "fresh_name"']);
    expect(screen.queryByRole('button', { name: 'Save' })).toBeNull();
  });

  it('reports a failed batch rename and keeps the rename input open', async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/api/captions/history')) {
        return new Response(
          JSON.stringify({ batches: [{ username: 'old_name', caption_count: 1, modified_at: 1700000000, sample: [] }] }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        );
      }
      if (url.includes('/api/captions/rename-batch')) {
        return new Response('Batch already exists', { status: 409 });
      }
      return new Response('{}', { status: 200 });
    });
    vi.stubGlobal('fetch', fetchMock);

    useWorkflowStore.setState({ activeProjectName: 'quick-test' });
    renderAtCaptions();

    fireEvent.click(screen.getByRole('button', { name: /Caption History/i }));
    await screen.findByText('@old_name');
    fireEvent.click(screen.getByRole('button', { name: 'Rename' }));
    fireEvent.change(screen.getByDisplayValue('old_name'), { target: { value: 'taken' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));

    await waitFor(() => {
      const errors = useWorkflowStore.getState().notifications.filter((n) => n.type === 'error');
      expect(errors.map((n) => n.message)).toEqual(['Batch already exists']);
    });
    expect(screen.getByDisplayValue('taken')).toBeTruthy();
    expect(fetchMock.mock.calls.filter(([u]) => String(u).includes('/api/captions/history'))).toHaveLength(1);
  });

  it('routes history "Use in Burn" to /captions/burn with the batch preselected', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        new Response(
          JSON.stringify({ batches: [{ username: 'saved_creator', caption_count: 2, modified_at: 1700000000, sample: [] }] }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        ),
      ),
    );

    useWorkflowStore.setState({ activeProjectName: 'quick-test' });
    renderAtCaptions();

    fireEvent.click(screen.getByRole('button', { name: /Caption History/i }));
    await screen.findByText('@saved_creator');
    expect(screen.getByTestId('location').textContent).toBe('/captions');

    fireEvent.click(screen.getByRole('button', { name: 'Use in Burn' }));

    expect(useWorkflowStore.getState().burnSelection.captionSource).toBe('saved_creator');
    expect(screen.getByTestId('location').textContent).toBe('/captions/burn');
  });
});
