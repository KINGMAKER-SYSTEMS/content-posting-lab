import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { GeneratePage, getPollStatus } from './Generate';
import { useWorkflowStore } from '../stores/workflowStore';

function jsonResponse(data: unknown, status = 200): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => data,
    text: async () => JSON.stringify(data),
  } as Response;
}

const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
  const url = String(input);
  const method = init?.method || 'GET';

  if (url.includes('/api/video/provider-schemas')) {
    return jsonResponse({
      'wan-t2v': {
        aspect_ratio: { type: 'select', options: ['16:9', '9:16'], default: '16:9', label: 'Aspect Ratio' },
        resolution: { type: 'select', options: ['480p', '720p'], default: '480p', label: 'Resolution' },
        num_frames: { type: 'range', min: 81, max: 121, default: 81, step: 4, label: 'Frames' },
      },
    });
  }

  if (url.includes('/api/video/providers')) {
    return jsonResponse([
      {
        id: 'wan-t2v',
        name: 'Text-to-Video (2.2 14B)',
        group: 'Wan',
        key_id: 'replicate',
        pricing: '~$0.06/sec',
        models: ['wan-video/wan-2.2-t2v-fast'],
      },
    ]);
  }

  if (url.includes('/api/video/prompts')) {
    return jsonResponse([]);
  }

  if (url.includes('/api/video/generate') && method === 'POST') {
    return jsonResponse({ job_id: 'job-1', count: 1 });
  }

  if (url.includes('/api/video/jobs/job-1')) {
    return jsonResponse({
      id: 'job-1',
      prompt: 'A test clip',
      provider: 'wan-t2v',
      count: 1,
      videos: [{ index: 0, status: 'done', file: 'provider/prompt/job_0.mp4' }],
    });
  }

  return jsonResponse({});
});

const defaultFetchImpl = fetchMock.getMockImplementation()!;

beforeEach(() => {
  fetchMock.mockImplementation(defaultFetchImpl);
  vi.stubGlobal('fetch', fetchMock);
  fetchMock.mockClear();
  // Radix Select calls scrollIntoView which jsdom doesn't implement
  Object.defineProperty(HTMLElement.prototype, 'scrollIntoView', {
    configurable: true,
    value: vi.fn(),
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
    burnSelection: { videoPaths: [], captionSource: null },
    generateJobs: [],
  });
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('GeneratePage', () => {
  it('shows empty-state when no project is selected', () => {
    render(
      <MemoryRouter>
        <GeneratePage />
      </MemoryRouter>,
    );

    expect(screen.getByText('No Project Selected')).toBeTruthy();
  });

  it('loads provider list when project is active', async () => {
    useWorkflowStore.setState({
      activeProjectName: 'quick-test',
    });

    render(
      <MemoryRouter>
        <GeneratePage />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByText('Generate Video')).toBeTruthy();
      expect(screen.getByText(/Text-to-Video/)).toBeTruthy();
    });
  });

  it('submits generation form and primes burn selection from completed job', async () => {
    useWorkflowStore.setState({
      activeProjectName: 'quick-test',
    });

    render(
      <MemoryRouter>
        <GeneratePage />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByText('Generate Video')).toBeTruthy();
    });

    fireEvent.change(screen.getByPlaceholderText('Describe the video you want to generate...'), {
      target: { value: 'A test clip' },
    });

    // Radix Select can't be changed via fireEvent in jsdom, so click the trigger
    // to open and then select the first provider option.
    const providerTrigger = screen.getByRole('combobox', { name: /provider/i });
    fireEvent.click(providerTrigger);
    await waitFor(() => {
      const option = screen.getByRole('option', { name: /Text-to-Video/i });
      fireEvent.click(option);
    });

    const generateBtn = screen.getByRole('button', { name: /^Generate\b/ });
    expect(generateBtn).toBeTruthy();
    expect((generateBtn as HTMLButtonElement).disabled).toBe(false);

    fireEvent.submit(generateBtn.closest('form')!);

    await waitFor(() => {
      const generateCall = fetchMock.mock.calls.find(
        ([url, init]) => String(url).includes('/api/video/generate') && (init?.method || 'GET') === 'POST',
      );
      expect(generateCall).toBeTruthy();
    });

    // Fully-done jobs collapse to a one-liner by default after the declutter
    // pass. Wait for the collapsed row (the prompt text is inside it), click
    // it to expand, then check for the Use-in-Burn action.
    await waitFor(() => {
      expect(screen.getByText(/A test clip/)).toBeTruthy();
    });

    fireEvent.click(screen.getByText(/A test clip/));

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /Use in Burn/i })).toBeTruthy();
    });

    fireEvent.click(screen.getByRole('button', { name: /Use in Burn/i }));
    const store = useWorkflowStore.getState();
    expect(store.burnSelection.videoPaths.length).toBe(1);
  });

  it('applies a cold-mount Recreate prefill after providers load without losing frames', async () => {
    let resolveProviders: (r: Response) => void = () => {};
    const providersPromise = new Promise<Response>((resolve) => { resolveProviders = resolve; });
    fetchMock.mockImplementation(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/api/video/provider-schemas')) {
        return jsonResponse({
          'wan-i2v-fast': {
            image_required: true,
            last_image_supported: true,
            resolution: { type: 'select', options: ['480p', '720p'], default: '480p', label: 'Resolution' },
          },
        });
      }
      if (url.includes('/api/video/providers')) return providersPromise;
      return jsonResponse([]);
    });

    // jsdom has no DataTransfer; a real (empty) FileList keeps `input.files = ...` valid.
    vi.stubGlobal('DataTransfer', class {
      items = { add: vi.fn() };
      files = document.createElement('input').files;
    });

    useWorkflowStore.setState({
      activeProjectName: 'quick-test',
      generatePrefill: {
        prompt: 'Recreated prompt',
        firstFrameDataUri: 'data:image/png;base64,dGVzdA==',
        lastFrameDataUri: 'data:image/png;base64,dGVzdA==',
        provider: 'wan-i2v-fast',
        aspectRatio: '9:16',
      },
    });

    render(
      <MemoryRouter>
        <GeneratePage />
      </MemoryRouter>,
    );

    // Prefill is deferred while providers are in flight.
    expect(useWorkflowStore.getState().generatePrefill).not.toBeNull();

    resolveProviders(jsonResponse([
      { id: 'wan-t2v', name: 'Text-to-Video (2.2 14B)', group: 'Wan', key_id: 'replicate', pricing: '', models: [] },
      { id: 'wan-i2v-fast', name: 'Image-to-Video Fast', group: 'Wan', key_id: 'replicate', pricing: '', models: [] },
    ]));

    await waitFor(() => {
      expect(useWorkflowStore.getState().generatePrefill).toBeNull();
      expect(screen.getByText('first_frame.png')).toBeTruthy();
      expect(screen.getByText('last_frame.png')).toBeTruthy();
      expect(screen.getByRole('combobox', { name: /provider/i }).textContent).toContain('Image-to-Video Fast');
    });

    // Let the post-prefill animation frame and late schema effects settle.
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(screen.getByText('first_frame.png')).toBeTruthy();
    expect(screen.getByText('last_frame.png')).toBeTruthy();
    expect(screen.getByRole('combobox', { name: /provider/i }).textContent).toContain('Image-to-Video Fast');
  });

  it('cancels active polling timers when switching projects so old jobs are not polled or re-added', async () => {
    vi.useFakeTimers();

    const runningJobA = {
      id: 'job-project-a',
      prompt: 'Project A clip',
      provider: 'wan-t2v',
      count: 1,
      project: 'project-a',
      videos: [{ index: 0, status: 'polling' as const }],
    };
    let jobAPollCount = 0;

    fetchMock.mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.includes('/api/video/jobs?project=project-a')) {
        return jsonResponse([runningJobA]);
      }
      if (url.includes('/api/video/jobs?project=project-b')) {
        return jsonResponse([]);
      }
      if (url.includes('/api/video/jobs/job-project-a')) {
        jobAPollCount++;
        return jsonResponse(runningJobA);
      }
      return defaultFetchImpl(input, init);
    });

    useWorkflowStore.setState({ activeProjectName: 'project-a' });
    render(
      <MemoryRouter>
        <GeneratePage />
      </MemoryRouter>,
    );

    // Flush initial recovery + immediate first poll tick (schedules 2s setTimeout)
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });

    expect(jobAPollCount).toBe(1);
    expect(getPollStatus('job-project-a')).toBeDefined();
    expect(useWorkflowStore.getState().generateJobs.map((j) => j.id)).toEqual(['job-project-a']);

    // Switch to Project B before the 2s poll tick fires
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1000);
      useWorkflowStore.setState({ activeProjectName: 'project-b' });
    });

    expect(getPollStatus('job-project-a')).toBeUndefined();

    // Advance well past multiple 2s/3s poll intervals
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10_000);
    });

    expect(jobAPollCount).toBe(1);
    expect(useWorkflowStore.getState().generateJobs).toEqual([]);
    expect(getPollStatus('job-project-a')).toBeUndefined();
  });

  it('ignores in-flight poll responses that resolve after switching projects', async () => {
    vi.useFakeTimers();

    const runningJobA = {
      id: 'job-inflight-a',
      prompt: 'In-flight Project A clip',
      provider: 'wan-t2v',
      count: 1,
      project: 'project-a',
      videos: [{ index: 0, status: 'polling' as const }],
    };
    let jobAPollCount = 0;
    let capturedSignal: AbortSignal | null | undefined;
    let resolveInFlight!: (res: Response) => void;

    fetchMock.mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.includes('/api/video/jobs?project=project-a')) {
        return jsonResponse([runningJobA]);
      }
      if (url.includes('/api/video/jobs?project=project-b')) {
        return jsonResponse([]);
      }
      if (url.includes('/api/video/jobs/job-inflight-a')) {
        jobAPollCount++;
        capturedSignal = init?.signal;
        return new Promise<Response>((resolve) => {
          resolveInFlight = resolve;
        });
      }
      return defaultFetchImpl(input, init);
    });

    useWorkflowStore.setState({ activeProjectName: 'project-a' });
    render(
      <MemoryRouter>
        <GeneratePage />
      </MemoryRouter>,
    );

    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });

    expect(jobAPollCount).toBe(1);
    expect(capturedSignal?.aborted).toBe(false);

    // Switch project while the poll fetch is still in flight
    await act(async () => {
      useWorkflowStore.setState({ activeProjectName: 'project-b' });
    });

    expect(capturedSignal?.aborted).toBe(true);
    expect(getPollStatus('job-inflight-a')).toBeUndefined();

    // Even if a stale response resolves anyway, it must not update store or reschedule
    await act(async () => {
      resolveInFlight(
        jsonResponse({
          ...runningJobA,
          videos: [{ index: 0, status: 'done', file: 'provider/prompt/job_0.mp4' }],
        }),
      );
      await vi.advanceTimersByTimeAsync(10_000);
    });

    expect(jobAPollCount).toBe(1);
    expect(useWorkflowStore.getState().generateJobs).toEqual([]);
    expect(getPollStatus('job-inflight-a')).toBeUndefined();
  });

  it('cancels active polling timers and clears pollStatus on unmount', async () => {
    vi.useFakeTimers();

    const runningJobA = {
      id: 'job-unmount-a',
      prompt: 'Unmount clip',
      provider: 'wan-t2v',
      count: 1,
      project: 'project-a',
      videos: [{ index: 0, status: 'polling' as const }],
    };
    let jobAPollCount = 0;

    fetchMock.mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.includes('/api/video/jobs?project=project-a')) {
        return jsonResponse([runningJobA]);
      }
      if (url.includes('/api/video/jobs/job-unmount-a')) {
        jobAPollCount++;
        return jsonResponse(runningJobA);
      }
      return defaultFetchImpl(input, init);
    });

    useWorkflowStore.setState({ activeProjectName: 'project-a' });
    const { unmount } = render(
      <MemoryRouter>
        <GeneratePage />
      </MemoryRouter>,
    );

    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });

    expect(jobAPollCount).toBe(1);
    expect(getPollStatus('job-unmount-a')).toBeDefined();

    unmount();

    expect(getPollStatus('job-unmount-a')).toBeUndefined();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(10_000);
    });

    expect(jobAPollCount).toBe(1);
    expect(getPollStatus('job-unmount-a')).toBeUndefined();
  });
});
