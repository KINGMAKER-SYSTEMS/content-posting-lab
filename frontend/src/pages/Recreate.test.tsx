import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { RecreatePage } from './Recreate';
import { useWorkflowStore } from '../stores/workflowStore';
import type { WebSocketStatus } from '../hooks/useWebSocket';

const wsState: {
  status: WebSocketStatus;
  error: string | null;
  sendMessage: ReturnType<typeof vi.fn>;
  reconnect: ReturnType<typeof vi.fn>;
  reconnectAttempts: number;
} = {
  status: 'disconnected',
  error: null,
  sendMessage: vi.fn(),
  reconnect: vi.fn(),
  reconnectAttempts: 0,
};

let latestOptions:
  | {
      onOpen?: (event: Event) => void;
      onMessage?: (event: MessageEvent) => void;
      onError?: (event: Event) => void;
    }
  | null = null;

vi.mock('../hooks/useWebSocket', () => ({
  useWebSocket: vi.fn((_url: string | null, options: unknown) => {
    latestOptions = options as {
      onOpen?: (event: Event) => void;
      onMessage?: (event: MessageEvent) => void;
      onError?: (event: Event) => void;
    };

    return {
      ws: null,
      error: wsState.error,
      status: wsState.status,
      isConnected: wsState.status === 'connected',
      reconnectAttempts: wsState.reconnectAttempts,
      sendMessage: wsState.sendMessage,
      reconnect: wsState.reconnect,
      clearStartPayload: vi.fn(),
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
  latestOptions = null;

  useWorkflowStore.setState({
    activeProjectName: null,
    recreateJobActive: false,
  });

  global.fetch = vi.fn().mockResolvedValue({
    ok: true,
    json: () => Promise.resolve({ jobs: [] }),
  });

  // Mock crypto.randomUUID used by handleStart
  vi.stubGlobal('crypto', {
    ...globalThis.crypto,
    randomUUID: () => '00000000-0000-0000-0000-000000000000',
  });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe('RecreatePage', () => {
  it('shows empty state when no project is active', () => {
    render(
      <MemoryRouter>
        <RecreatePage />
      </MemoryRouter>,
    );

    expect(screen.getByText('No Project Selected')).toBeTruthy();
  });

  it('renders input and button when project is active', () => {
    useWorkflowStore.setState({ activeProjectName: 'quick-test' });
    render(
      <MemoryRouter>
        <RecreatePage />
      </MemoryRouter>,
    );

    expect(screen.getByPlaceholderText('https://www.tiktok.com/@user/video/...')).toBeTruthy();
    expect(screen.getByRole('button', { name: /Extract & Clean/i })).toBeTruthy();
  });

  it('disables button when URL is empty', () => {
    useWorkflowStore.setState({ activeProjectName: 'quick-test' });
    render(
      <MemoryRouter>
        <RecreatePage />
      </MemoryRouter>,
    );

    const btn = screen.getByRole('button', { name: /Extract & Clean/i });
    expect(btn).toHaveProperty('disabled', true);
  });

  it('shows frame previews after frames_ready event', async () => {
    useWorkflowStore.setState({ activeProjectName: 'quick-test' });
    wsState.status = 'connected';

    render(
      <MemoryRouter>
        <RecreatePage />
      </MemoryRouter>,
    );

    fireEvent.change(screen.getByPlaceholderText('https://www.tiktok.com/@user/video/...'), {
      target: { value: 'https://www.tiktok.com/@artist/video/123' },
    });
    fireEvent.click(screen.getByRole('button', { name: /Extract & Clean/i }));

    await waitFor(() => {
      expect(latestOptions).toBeTruthy();
    });

    // Send downloaded event first to set duration
    act(() => {
      latestOptions?.onMessage?.({
        data: JSON.stringify({
          event: 'downloaded',
          text: 'Video downloaded',
          duration: 15.2,
        }),
      } as MessageEvent);
    });

    // Send frames_ready event
    act(() => {
      latestOptions?.onMessage?.({
        data: JSON.stringify({
          event: 'frames_ready',
          text: 'Frames extracted',
          first_frame: 'data:image/png;base64,dGVzdA==',
          last_frame: 'data:image/png;base64,dGVzdA==',
        }),
      } as MessageEvent);
    });

    await waitFor(() => {
      // Duration displayed as "15.2s"
      expect(screen.getByText('15.2s')).toBeTruthy();
      // Frame images rendered with proper alt text
      expect(screen.getByAltText('First frame original')).toBeTruthy();
      expect(screen.getByAltText('Last frame original')).toBeTruthy();
    });
  });
});

describe('RecreatePage saved job integrity', () => {
  it('keeps a one-frame saved job incomplete and retains it after a 409 delete', async () => {
    useWorkflowStore.setState({ activeProjectName: 'quick-test' });
    global.fetch = vi.fn().mockImplementation((_url: string, options?: RequestInit) => {
      if (options?.method === 'DELETE') {
        return Promise.resolve({ ok: false, status: 409 });
      }
      return Promise.resolve({
        ok: true,
        json: () => Promise.resolve({ jobs: [{
          job_id: 'partial-job', status: 'incomplete',
          first_original: 'data:image/png;base64,dGVzdA==',
          last_original: 'data:image/png;base64,dGVzdA==',
          first_clean: 'data:image/png;base64,dGVzdA==', last_clean: null,
        }] }),
      });
    });
    render(<MemoryRouter><RecreatePage /></MemoryRouter>);
    const saved = await screen.findByRole('button', { name: /partial-/i });
    fireEvent.click(saved);
    expect(screen.queryByText('Complete')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'x' }));
    await waitFor(() => expect(global.fetch).toHaveBeenCalledWith(
      expect.stringContaining('/api/recreate/jobs/partial-job'),
      expect.objectContaining({ method: 'DELETE' }),
    ));
    expect(screen.getByRole('button', { name: /partial-/i })).toBeTruthy();
  });

  it.each(['my job', '100%'])('encodes a past job id %r on the delete path', async (jobId) => {
    useWorkflowStore.setState({ activeProjectName: 'quick-test' });
    global.fetch = vi.fn().mockImplementation((_url: string, options?: RequestInit) => {
      if (options?.method === 'DELETE') {
        return Promise.resolve({ ok: true });
      }
      return Promise.resolve({
        ok: true,
        json: () => Promise.resolve({ jobs: [{
          job_id: jobId, status: 'complete',
          first_original: 'data:image/png;base64,dGVzdA==',
          last_original: 'data:image/png;base64,dGVzdA==',
          first_clean: 'data:image/png;base64,dGVzdA==', last_clean: 'data:image/png;base64,dGVzdA==',
        }] }),
      });
    });
    render(<MemoryRouter><RecreatePage /></MemoryRouter>);
    await screen.findByRole('button', { name: `${jobId.slice(0, 8)}...` });
    fireEvent.click(screen.getByRole('button', { name: 'x' }));
    await waitFor(() => expect(global.fetch).toHaveBeenCalledWith(
      `/api/recreate/jobs/${encodeURIComponent(jobId)}?project=quick-test`,
      expect.objectContaining({ method: 'DELETE' }),
    ));
    expect(screen.queryByRole('button', { name: `${jobId.slice(0, 8)}...` })).toBeNull();
  });

  it('Send to Generate primes the prefill and navigates to /create', async () => {
    useWorkflowStore.setState({ activeProjectName: 'quick-test', generatePrefill: null });
    wsState.status = 'connected';
    global.fetch = vi.fn().mockImplementation((url: string) => {
      if (String(url).includes('/api/recreate/generate-prompt')) {
        return Promise.resolve({ ok: true, json: () => Promise.resolve({ prompt: 'A recreated prompt' }) });
      }
      return Promise.resolve({ ok: true, json: () => Promise.resolve({ jobs: [] }) });
    });

    render(
      <MemoryRouter initialEntries={['/create/recreate']}>
        <Routes>
          <Route path="/create" element={<div>create landing</div>} />
          <Route path="/generate" element={<div>generate landing</div>} />
          <Route path="/create/recreate" element={<RecreatePage />} />
        </Routes>
      </MemoryRouter>,
    );

    fireEvent.change(screen.getByPlaceholderText('https://www.tiktok.com/@user/video/...'), {
      target: { value: 'https://www.tiktok.com/@artist/video/123' },
    });
    fireEvent.click(screen.getByRole('button', { name: /Extract & Clean/i }));
    await waitFor(() => expect(latestOptions).toBeTruthy());

    const frame = 'data:image/png;base64,dGVzdA==';
    act(() => {
      latestOptions?.onMessage?.({
        data: JSON.stringify({ event: 'frames_ready', text: 'ok', first_frame: frame, last_frame: frame }),
      } as MessageEvent);
    });
    act(() => {
      latestOptions?.onMessage?.({
        data: JSON.stringify({ event: 'complete', text: 'done', first_clean: frame, last_clean: frame }),
      } as MessageEvent);
    });

    fireEvent.click(await screen.findByRole('button', { name: /Generate Prompt/i }));
    fireEvent.click(await screen.findByRole('button', { name: /Send to Generate/i }));

    expect(await screen.findByText('create landing')).toBeTruthy();
    expect(screen.queryByText('generate landing')).toBeNull();
    expect(useWorkflowStore.getState().generatePrefill?.provider).toBe('wan-i2v-fast');
  });

  it('keeps the edited prompt when Regenerate returns a 500', async () => {
    useWorkflowStore.setState({ activeProjectName: 'quick-test' });
    wsState.status = 'connected';
    let promptCalls = 0;
    global.fetch = vi.fn().mockImplementation((url: string) => {
      if (String(url).includes('/api/recreate/generate-prompt')) {
        promptCalls += 1;
        if (promptCalls === 1) {
          return Promise.resolve({ ok: true, json: () => Promise.resolve({ prompt: 'first prompt' }) });
        }
        return Promise.resolve({
          ok: false,
          status: 500,
          text: () => Promise.resolve('{"detail":"boom"}'),
        });
      }
      return Promise.resolve({ ok: true, json: () => Promise.resolve({ jobs: [] }) });
    });

    render(<MemoryRouter><RecreatePage /></MemoryRouter>);

    fireEvent.change(screen.getByPlaceholderText('https://www.tiktok.com/@user/video/...'), {
      target: { value: 'https://www.tiktok.com/@artist/video/123' },
    });
    fireEvent.click(screen.getByRole('button', { name: /Extract & Clean/i }));
    await waitFor(() => expect(latestOptions).toBeTruthy());

    const frame = 'data:image/png;base64,dGVzdA==';
    act(() => {
      latestOptions?.onMessage?.({
        data: JSON.stringify({ event: 'frames_ready', text: 'ok', first_frame: frame, last_frame: frame }),
      } as MessageEvent);
    });
    act(() => {
      latestOptions?.onMessage?.({
        data: JSON.stringify({ event: 'complete', text: 'done', first_clean: frame, last_clean: frame }),
      } as MessageEvent);
    });

    fireEvent.click(await screen.findByRole('button', { name: /Generate Prompt/i }));
    const textarea = (await screen.findByPlaceholderText('Video generation prompt...')) as HTMLTextAreaElement;
    await waitFor(() => expect(textarea.value).toBe('first prompt'));

    fireEvent.change(textarea, { target: { value: 'edited prompt' } });
    fireEvent.click(screen.getByRole('button', { name: /Regenerate/i }));

    await waitFor(() => expect(promptCalls).toBe(2));
    await waitFor(() => expect(screen.getByRole('button', { name: /Regenerate/i })).toHaveProperty('disabled', false));
    expect((screen.getByPlaceholderText('Video generation prompt...') as HTMLTextAreaElement).value).toBe('edited prompt');
    expect(screen.queryByRole('button', { name: /Generate Prompt from Frames/i })).toBeNull();
  });
});
