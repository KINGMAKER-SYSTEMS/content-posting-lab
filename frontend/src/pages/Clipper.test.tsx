import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act } from 'react';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { ClipperPage } from './Clipper';
import { useWorkflowStore } from '../stores/workflowStore';

function makeDownloadResponse(batchId: string, name: string, duration: number) {
  return {
    batch_id: batchId,
    files: [
      {
        index: 0,
        original_name: name,
        path: `/projects/demo/clips/_staging_${batchId}/src_000.mp4`,
        url: `/projects/demo/clips/_staging_${batchId}/src_000.mp4`,
        thumb_url: `/projects/demo/clips/_staging_${batchId}/thumb_000.jpg`,
        duration,
        width: 1080,
        height: 1920,
      },
    ],
  };
}

function getStagedCard(title: string): HTMLElement {
  const titleBtn = screen.getByTitle(title);
  const card = titleBtn.closest('div')?.parentElement;
  if (!card) throw new Error(`Could not locate card container for ${title}`);
  return card;
}

function LocationDisplay() {
  const location = useLocation();
  return <div data-testid="location-pathname">{location.pathname}</div>;
}

function mockFetchWithDownloads(responses: ReturnType<typeof makeDownloadResponse>[]) {
  let downloadCall = 0;
  return vi.spyOn(globalThis, 'fetch').mockImplementation((input) => {
    const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
    if (url.includes('/api/clipper/jobs')) {
      return Promise.resolve(new Response(JSON.stringify({ jobs: [] }), { status: 200 }));
    }
    if (url.includes('/api/clipper/cookies/status')) {
      return Promise.resolve(new Response(JSON.stringify({ configured: false, source: null }), { status: 200 }));
    }
    if (url.includes('/api/clipper/download-url')) {
      const body = responses[downloadCall++];
      return Promise.resolve(new Response(JSON.stringify(body), { status: 200 }));
    }
    return Promise.resolve(new Response(JSON.stringify({}), { status: 200 }));
  });
}

describe('ClipperPage staged file identity', () => {
  beforeEach(() => {
    localStorage.clear();
    useWorkflowStore.setState({
      activeProjectName: 'demo',
      notifications: [],
    });

    Object.defineProperty(HTMLElement.prototype, 'setPointerCapture', {
      configurable: true,
      value: vi.fn(),
    });
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    localStorage.clear();
  });

  async function stageViaUrl(url: string) {
    const input = screen.getByPlaceholderText('https://www.tiktok.com/...');
    fireEvent.change(input, { target: { value: url } });
    fireEvent.click(screen.getByRole('button', { name: 'Add' }));
    await waitFor(() => {
      expect((input as HTMLInputElement).value).toBe('');
    });
  }

  it('keeps two videos with duplicate server index 0 independent when expanding, trimming, and removing', async () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    mockFetchWithDownloads([
      makeDownloadResponse('batch_a', 'video-a.mp4', 20),
      makeDownloadResponse('batch_b', 'video-b.mp4', 60),
    ]);

    render(
      <MemoryRouter>
        <ClipperPage />
        <LocationDisplay />
      </MemoryRouter>,
    );

    await stageViaUrl('https://example.com/video-a');
    await screen.findByTitle('video-a.mp4');

    await stageViaUrl('https://example.com/video-b');
    await screen.findByTitle('video-b.mp4');

    // No React duplicate-key warning when both responses return index: 0
    const duplicateKeyErrors = errorSpy.mock.calls.filter((args) =>
      args.some((arg) => typeof arg === 'string' && arg.includes('same key')),
    );
    expect(duplicateKeyErrors).toHaveLength(0);

    // Expanding: only Video B should be expanded right after adding it
    const cardA = getStagedCard('video-a.mp4');
    const cardB = getStagedCard('video-b.mp4');
    expect(within(cardA).getByAltText('video-a.mp4')).toBeTruthy();
    expect(within(cardA).queryByText(/total$/)).toBeNull();
    expect(within(cardB).getByText(/1:00\.0 total/)).toBeTruthy();

    // Clicking Video A expands only Video A and collapses Video B
    fireEvent.click(within(cardA).getByTitle('video-a.mp4'));
    expect(within(cardA).getByText(/20\.0s total/)).toBeTruthy();
    expect(within(cardB).getByAltText('video-b.mp4')).toBeTruthy();
    expect(within(cardB).queryByText(/total$/)).toBeNull();

    // Expanding Video B again leaves Video A collapsed
    fireEvent.click(within(cardB).getByTitle('video-b.mp4'));
    expect(within(cardB).getByText(/1:00\.0 total/)).toBeTruthy();
    expect(within(cardA).getByAltText('video-a.mp4')).toBeTruthy();

    // Updating trim bounds on Video B via drag handles (15s..45s, beyond Video A's 20s duration)
    const handles = cardB.querySelectorAll('.cursor-ew-resize');
    expect(handles).toHaveLength(2);
    const track = handles[0].parentElement as HTMLElement;
    vi.spyOn(track, 'getBoundingClientRect').mockReturnValue({
      left: 0,
      top: 0,
      right: 100,
      bottom: 40,
      width: 100,
      height: 40,
      x: 0,
      y: 0,
      toJSON: () => ({}),
    });

    fireEvent.pointerDown(handles[0], { pointerId: 1, clientX: 0 });
    fireEvent.pointerMove(track, { pointerId: 1, clientX: 25 });
    fireEvent.pointerUp(track, { pointerId: 1 });

    fireEvent.pointerDown(handles[1], { pointerId: 2, clientX: 100 });
    fireEvent.pointerMove(track, { pointerId: 2, clientX: 75 });
    fireEvent.pointerUp(track, { pointerId: 2 });

    expect(within(cardB).getByText('IN 15.0s')).toBeTruthy();
    expect(within(cardB).getByText('OUT 45.0s')).toBeTruthy();
    expect(within(cardB).getByText('30.0s selected')).toBeTruthy();
    expect(within(cardB).getByText('trimmed')).toBeTruthy();

    // Video A must remain completely untouched
    expect(within(cardA).queryByText('trimmed')).toBeNull();
    expect(within(cardA).getByText('20.0s')).toBeTruthy();
    fireEvent.click(within(cardA).getByTitle('video-a.mp4'));
    expect(within(cardA).getByText('IN 0.0s')).toBeTruthy();
    expect(within(cardA).getByText('OUT 20.0s')).toBeTruthy();
    expect(within(cardA).getByText('20.0s selected')).toBeTruthy();

    // Removing Video B leaves Video A intact
    fireEvent.click(within(cardB).getByRole('button', { name: 'x' }));
    expect(screen.queryByTitle('video-b.mp4')).toBeNull();
    expect(screen.getByTitle('video-a.mp4')).toBeTruthy();
    expect(screen.getByText('1 clip staged')).toBeTruthy();
    expect(within(getStagedCard('video-a.mp4')).getByText('20.0s selected')).toBeTruthy();
  });

  it('assigns unique keys to legacy localStorage entries missing id with colliding index 0', () => {
    localStorage.setItem(
      'clipper:staging:demo',
      JSON.stringify({
        batchId: 'batch_b',
        stage: 'trim',
        clipLength: 7,
        stagedFiles: [
          {
            index: 0,
            original_name: 'legacy-a.mp4',
            path: '/projects/demo/clips/_staging_batch_a/src_000.mp4',
            url: '/projects/demo/clips/_staging_batch_a/src_000.mp4',
            thumbUrl: '/projects/demo/clips/_staging_batch_a/thumb_000.jpg',
            duration: 20,
            width: 1080,
            height: 1920,
            trimStart: 0,
            trimEnd: 20,
          },
          {
            index: 0,
            original_name: 'legacy-b.mp4',
            path: '/projects/demo/clips/_staging_batch_b/src_000.mp4',
            url: '/projects/demo/clips/_staging_batch_b/src_000.mp4',
            thumbUrl: '/projects/demo/clips/_staging_batch_b/thumb_000.jpg',
            duration: 60,
            width: 1080,
            height: 1920,
            trimStart: 0,
            trimEnd: 60,
          },
        ],
      }),
    );

    mockFetchWithDownloads([]);
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});

    render(
      <MemoryRouter>
        <ClipperPage />
      </MemoryRouter>,
    );

    const duplicateKeyErrors = errorSpy.mock.calls.filter((args) =>
      args.some((arg) => typeof arg === 'string' && arg.includes('same key')),
    );
    expect(duplicateKeyErrors).toHaveLength(0);

    const cardA = getStagedCard('legacy-a.mp4');
    const cardB = getStagedCard('legacy-b.mp4');

    fireEvent.click(within(cardB).getByTitle('legacy-b.mp4'));
    expect(within(cardB).getByText(/1:00\.0 total/)).toBeTruthy();
    expect(within(cardA).getByAltText('legacy-a.mp4')).toBeTruthy();

    fireEvent.click(within(cardB).getByRole('button', { name: 'x' }));
    expect(screen.queryByTitle('legacy-b.mp4')).toBeNull();
    expect(screen.getByTitle('legacy-a.mp4')).toBeTruthy();
  });

  it('resets staging state when the active project changes and does not write the old draft under the new project key', async () => {
    const fetchSpy = mockFetchWithDownloads([makeDownloadResponse('batch_a', 'video-a.mp4', 20)]);

    render(
      <MemoryRouter>
        <ClipperPage />
      </MemoryRouter>,
    );

    await stageViaUrl('https://example.com/video-a');
    await screen.findByTitle('video-a.mp4');
    expect(screen.getByText('1 clip staged')).toBeTruthy();

    // Project A's draft is persisted under its own key.
    const storedA = JSON.parse(localStorage.getItem('clipper:staging:demo') || 'null') as
      { stagedFiles: { original_name: string }[] } | null;
    expect(storedA?.stagedFiles.map((f) => f.original_name)).toEqual(['video-a.mp4']);

    // Switch to project B: staging state resets to the new project's (empty) draft.
    act(() => {
      useWorkflowStore.setState({ activeProjectName: 'other' });
    });

    await waitFor(() => {
      expect(screen.queryByTitle('video-a.mp4')).toBeNull();
    });
    expect(screen.queryByText('1 clip staged')).toBeNull();
    expect(screen.getByText('No previous jobs.')).toBeTruthy();

    // Project B's key was never touched by project A's draft.
    expect(localStorage.getItem('clipper:staging:other')).toBeNull();

    // Past jobs are refetched for project B.
    await waitFor(() => {
      const jobsUrls = fetchSpy.mock.calls
        .map((c) => (typeof c[0] === 'string' ? c[0] : String(c[0])))
        .filter((u) => u.includes('/api/clipper/jobs?project='));
      expect(jobsUrls.some((u) => u.includes('project=other'))).toBe(true);
    });

    // Project A's draft survives under its own key.
    expect(localStorage.getItem('clipper:staging:demo')).toBeTruthy();
  });

  it('ignores a stale past-jobs response for a project that is no longer active', async () => {
    let resolveJobs: ((value: Response) => void) | null = null;
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockImplementation((input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
      if (url.includes('/api/clipper/jobs')) {
        return new Promise<Response>((resolve) => {
          resolveJobs = resolve;
        });
      }
      return Promise.resolve(new Response(JSON.stringify({}), { status: 200 }));
    });

    render(
      <MemoryRouter>
        <ClipperPage />
      </MemoryRouter>,
    );

    // Initial fetch for project A is pending.
    await waitFor(() => { expect(resolveJobs).not.toBeNull(); });
    expect(fetchSpy.mock.calls.some((c) => String(c[0]).includes('project=demo'))).toBe(true);

    // Switch to project B before A's response arrives: B's fetch fires, and A's
    // slow reply must not overwrite the state.
    act(() => {
      useWorkflowStore.setState({ activeProjectName: 'other' });
    });
    await waitFor(() => {
      expect(fetchSpy.mock.calls.some((c) => String(c[0]).includes('project=other'))).toBe(true);
    });

    // Late response for project A — ignored because a newer request exists.
    act(() => {
      resolveJobs!(new Response(JSON.stringify({ jobs: [{ job_id: 'stale-a-job', clip_count: 3, clips: [] }] }), { status: 200 }));
    });

    await act(async () => { await Promise.resolve(); });
    await act(async () => { await Promise.resolve(); });
    expect(screen.queryByText(/stale-a-job/)).toBeNull();
  });
});

describe('ClipperPage Send to Burn routing', () => {
  beforeEach(() => {
    localStorage.clear();
    useWorkflowStore.setState({
      activeProjectName: 'demo',
      notifications: [],
    });
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    localStorage.clear();
  });

  it('clicking Use in Burn primes the selection and navigates to /captions/burn', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation((input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
      if (url.includes('/api/clipper/jobs')) {
        return Promise.resolve(new Response(JSON.stringify({ jobs: [{
          job_id: 'job_abc123',
          label: 'demo batch',
          clip_count: 1,
          clips: [{
            name: 'video-a_000.mp4',
            url: '/projects/demo/clips/_staging_batch_a/video-a_000.mp4',
            thumb_url: null,
          }],
        }] }), { status: 200 }));
      }
      return Promise.resolve(new Response(JSON.stringify({}), { status: 200 }));
    });

    render(
      <MemoryRouter initialEntries={['/create/clipper']}>
        <ClipperPage />
        <LocationDisplay />
      </MemoryRouter>,
    );

    // Open the past job so the results stage renders its "Use in Burn" action.
    fireEvent.click(await screen.findByRole('button', { name: /demo batch/ }));
    const useInBurn = await screen.findByRole('button', { name: 'Use in Burn' });
    expect(screen.getByTestId('location-pathname').textContent).toBe('/create/clipper');

    fireEvent.click(useInBurn);

    await waitFor(() => {
      expect(screen.getByTestId('location-pathname').textContent).toBe('/captions/burn');
    });
    expect(useWorkflowStore.getState().burnSelection.videoPaths).toEqual([
      'clips/_staging_batch_a/video-a_000.mp4',
    ]);
  });
});

describe('ClipperPage past job deletion', () => {
  const pastJob = {
    job_id: 'cl_500/special id',
    label: 'Keep Me',
    clip_count: 2,
    clips: [],
  };

  beforeEach(() => {
    localStorage.clear();
    useWorkflowStore.setState({
      activeProjectName: 'demo',
      notifications: [],
    });
    Object.defineProperty(HTMLElement.prototype, 'setPointerCapture', {
      configurable: true,
      value: vi.fn(),
    });
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    localStorage.clear();
  });

  function mockPastJobsFetch(deleteStatus: number) {
    return vi.spyOn(globalThis, 'fetch').mockImplementation((input, init) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
      if (url.includes('/api/clipper/jobs/') && init?.method === 'DELETE') {
        return Promise.resolve(new Response(JSON.stringify({ detail: 'boom' }), { status: deleteStatus }));
      }
      if (url.includes('/api/clipper/jobs?')) {
        return Promise.resolve(new Response(JSON.stringify({ jobs: [pastJob] }), { status: 200 }));
      }
      if (url.includes('/api/clipper/cookies/status')) {
        return Promise.resolve(new Response(JSON.stringify({ configured: false, source: null }), { status: 200 }));
      }
      return Promise.resolve(new Response(JSON.stringify({}), { status: 200 }));
    });
  }

  async function renderWithJob(): Promise<HTMLElement> {
    render(
      <MemoryRouter>
        <ClipperPage />
      </MemoryRouter>,
    );
    await waitFor(() => {
      expect(screen.getByText('Keep Me (2 clips)', { exact: false })).toBeTruthy();
    });
    return screen.getByText('Keep Me (2 clips)', { exact: false }).closest('div.group') as HTMLElement;
  }

  it('keeps the job listed and notifies error when the server returns 500 on delete', async () => {
    mockPastJobsFetch(500);

    const jobCard = await renderWithJob();

    fireEvent.click(within(jobCard).getByRole('button', { name: 'x' }));

    await waitFor(() => {
      expect(
        useWorkflowStore.getState().notifications.some((n) => n.type === 'error' && n.message === 'Failed to delete job'),
      ).toBe(true);
    });
    expect(screen.getByText('Keep Me (2 clips)', { exact: false })).toBeTruthy();
  });

  it('removes the job and encodes the job id in the DELETE URL on success', async () => {
    const deleteUrls: string[] = [];
    const fetchSpy = mockPastJobsFetch(200);
    fetchSpy.mockImplementation((input, init) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
      if (url.includes('/api/clipper/jobs/') && init?.method === 'DELETE') {
        deleteUrls.push(url);
        return Promise.resolve(new Response(JSON.stringify({ deleted: true }), { status: 200 }));
      }
      if (url.includes('/api/clipper/jobs?')) {
        return Promise.resolve(new Response(JSON.stringify({ jobs: [pastJob] }), { status: 200 }));
      }
      if (url.includes('/api/clipper/cookies/status')) {
        return Promise.resolve(new Response(JSON.stringify({ configured: false, source: null }), { status: 200 }));
      }
      return Promise.resolve(new Response(JSON.stringify({}), { status: 200 }));
    });

    const jobCard = await renderWithJob();

    fireEvent.click(within(jobCard).getByRole('button', { name: 'x' }));

    await waitFor(() => {
      expect(screen.queryByText('Keep Me (2 clips)', { exact: false })).toBeNull();
    });
    expect(deleteUrls).toEqual(['/api/clipper/jobs/cl_500%2Fspecial%20id?project=demo']);
  });
});

describe('ClipperPage process poller project switch', () => {
  beforeEach(() => {
    localStorage.clear();
    useWorkflowStore.setState({
      activeProjectName: 'demo',
      notifications: [],
    });
    localStorage.setItem('clipper:staging:demo', JSON.stringify({
      stagedFiles: [{
        id: 'src-1',
        index: 0,
        original_name: 'video-a.mp4',
        path: '/projects/demo/clips/_staging_batch_a/src_000.mp4',
        url: '/projects/demo/clips/_staging_batch_a/src_000.mp4',
        thumbUrl: '/projects/demo/clips/_staging_batch_a/thumb_000.jpg',
        duration: 20,
        width: 1080,
        height: 1920,
        trimStart: 0,
        trimEnd: 20,
      }],
      batchId: 'batch_a',
      stage: 'configure',
      clipLength: 7,
    }));
  });

  afterEach(() => {
    cleanup();
    vi.useRealTimers();
    vi.restoreAllMocks();
    localStorage.clear();
  });

  it('does not land a completed process-batch poll on the project that is now active', async () => {
    vi.useFakeTimers();

    let resolvePoll: ((value: Response) => void) | null = null;
    vi.spyOn(globalThis, 'fetch').mockImplementation((input, init) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
      if (url.includes('/api/clipper/process-batch') && init?.method === 'POST') {
        return Promise.resolve(new Response(JSON.stringify({ job_id: 'job-old', total_clips: 2 }), { status: 200 }));
      }
      if (url.includes('/api/clipper/process-batch/')) {
        return new Promise<Response>((resolve) => {
          resolvePoll = resolve;
        });
      }
      if (url.includes('/api/clipper/jobs')) {
        return Promise.resolve(new Response(JSON.stringify({ jobs: [] }), { status: 200 }));
      }
      if (url.includes('/api/clipper/cookies/status')) {
        return Promise.resolve(new Response(JSON.stringify({ configured: false, source: null }), { status: 200 }));
      }
      return Promise.resolve(new Response(JSON.stringify({}), { status: 200 }));
    });

    render(
      <MemoryRouter>
        <ClipperPage />
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByRole('button', { name: 'Process 2 Clips' }));

    // POST resolves, then the poll loop sleeps 1500ms before the status fetch.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1500);
    });
    expect(resolvePoll).not.toBeNull();

    act(() => {
      useWorkflowStore.setState({ activeProjectName: 'other' });
    });

    await act(async () => {
      resolvePoll!(new Response(JSON.stringify({
        status: 'complete',
        clip: 2,
        total: 2,
        ok_count: 2,
        source: 'video-a.mp4',
        clips: [{
          index: 0,
          name: 'old-project-clip.mp4',
          ok: true,
          url: '/projects/demo/clips/old-project-clip.mp4',
          thumb_url: '/projects/demo/clips/thumb.jpg',
          start: 0,
          duration: 7,
        }],
      }), { status: 200 }));
      await vi.advanceTimersByTimeAsync(0);
    });

    expect(screen.queryByText('Processed Clips')).toBeNull();
    expect(screen.queryByAltText('old-project-clip.mp4')).toBeNull();
    expect(screen.queryByRole('button', { name: 'Use in Burn' })).toBeNull();
    expect(screen.getByText('No Clips Yet')).toBeTruthy();
    expect(
      useWorkflowStore.getState().notifications.some((n) => n.message.includes('Processed')),
    ).toBe(false);
  });
});

describe('ClipperPage process-batch source-path confinement contract', () => {
  beforeEach(() => {
    localStorage.clear();
    useWorkflowStore.setState({
      activeProjectName: 'demo',
      notifications: [],
    });
  });

  afterEach(() => {
    cleanup();
    vi.useRealTimers();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    localStorage.clear();
  });

  function completedPollResponse(jobId: string, sourceName: string) {
    return new Response(JSON.stringify({
      job_id: jobId,
      status: 'complete',
      clip: 2,
      total: 2,
      ok_count: 2,
      source: sourceName,
      clips: [{
        index: 0,
        name: 'clip_001.mp4',
        ok: true,
        url: `/projects/demo/clips/${jobId}/clip_001.mp4`,
        thumb_url: `/projects/demo/clips/${jobId}/thumb_001.jpg`,
        start: 0,
        duration: 7,
      }],
    }), { status: 200 });
  }

  function installFakeXhr(onSend: (xhr: {
    method: string;
    url: string;
    status: number;
    responseText: string;
    onload: (() => void) | null;
  }) => void) {
    class FakeXHR {
      method = '';
      url = '';
      status = 200;
      responseText = '';
      timeout = 0;
      upload: { onprogress: ((e: ProgressEvent) => void) | null } = { onprogress: null };
      onload: (() => void) | null = null;
      onerror: (() => void) | null = null;
      ontimeout: (() => void) | null = null;

      open(method: string, url: string) {
        this.method = method;
        this.url = url;
      }

      setRequestHeader() {}

      send() {
        onSend(this);
        this.onload?.();
      }
    }
    vi.stubGlobal('XMLHttpRequest', FakeXHR);
  }

  it('sends only staged clips/ paths from download-url to process-batch', async () => {
    const processPayloads: Array<{ project: string; batch_id: string; sources: Array<{ path: string }> }> = [];
    vi.spyOn(globalThis, 'fetch').mockImplementation((input, init) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
      if (url.includes('/api/clipper/download-url')) {
        return Promise.resolve(new Response(JSON.stringify(makeDownloadResponse('batch_url', 'remote.mp4', 15)), { status: 200 }));
      }
      if (url.includes('/api/clipper/process-batch') && init?.method === 'POST') {
        processPayloads.push(JSON.parse(String(init.body)));
        return Promise.resolve(new Response(JSON.stringify({ job_id: 'job-url', total_clips: 2 }), { status: 200 }));
      }
      if (url.includes('/api/clipper/process-batch/')) {
        return Promise.resolve(completedPollResponse('job-url', 'remote.mp4'));
      }
      if (url.includes('/api/clipper/jobs')) {
        return Promise.resolve(new Response(JSON.stringify({ jobs: [] }), { status: 200 }));
      }
      if (url.includes('/api/clipper/cookies/status')) {
        return Promise.resolve(new Response(JSON.stringify({ configured: false, source: null }), { status: 200 }));
      }
      return Promise.resolve(new Response(JSON.stringify({}), { status: 200 }));
    });

    render(
      <MemoryRouter>
        <ClipperPage />
      </MemoryRouter>,
    );

    const input = screen.getByPlaceholderText('https://www.tiktok.com/...');
    fireEvent.change(input, { target: { value: 'https://example.com/remote.mp4' } });
    fireEvent.click(screen.getByRole('button', { name: 'Add' }));
    await screen.findByTitle('remote.mp4');

    fireEvent.click(screen.getByRole('button', { name: /Continue to Configure/ }));
    vi.useFakeTimers();
    fireEvent.click(screen.getByRole('button', { name: 'Process 2 Clips' }));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1500);
    });

    expect(processPayloads).toHaveLength(1);
    expect(processPayloads[0].project).toBe('demo');
    expect(processPayloads[0].batch_id).toBe('batch_url');
    expect(processPayloads[0].sources.map((s) => s.path)).toEqual([
      '/projects/demo/clips/_staging_batch_url/src_000.mp4',
    ]);
    expect(screen.getByText('Processed Clips')).toBeTruthy();
  });

  it('sends only staged clips/ paths from R2 upload-complete to process-batch', async () => {
    const processPayloads: Array<{ project: string; batch_id: string; sources: Array<{ path: string }> }> = [];
    installFakeXhr((xhr) => {
      expect(xhr.method).toBe('PUT');
      expect(xhr.url).toBe('https://r2.example/put-0');
      xhr.status = 200;
    });
    vi.spyOn(globalThis, 'fetch').mockImplementation((input, init) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
      if (url.includes('/api/clipper/r2/upload-init')) {
        return Promise.resolve(new Response(JSON.stringify({
          batch_id: 'batch_r2',
          items: [{ index: 0, filename: 'local.mp4', key: 'r2/batch_r2/local.mp4', put_url: 'https://r2.example/put-0' }],
        }), { status: 200 }));
      }
      if (url.includes('/api/clipper/r2/upload-complete')) {
        return Promise.resolve(new Response(JSON.stringify(makeDownloadResponse('batch_r2', 'local.mp4', 15)), { status: 200 }));
      }
      if (url.includes('/api/clipper/process-batch') && init?.method === 'POST') {
        processPayloads.push(JSON.parse(String(init.body)));
        return Promise.resolve(new Response(JSON.stringify({ job_id: 'job-r2', total_clips: 2 }), { status: 200 }));
      }
      if (url.includes('/api/clipper/process-batch/')) {
        return Promise.resolve(completedPollResponse('job-r2', 'local.mp4'));
      }
      if (url.includes('/api/clipper/jobs')) {
        return Promise.resolve(new Response(JSON.stringify({ jobs: [] }), { status: 200 }));
      }
      if (url.includes('/api/clipper/cookies/status')) {
        return Promise.resolve(new Response(JSON.stringify({ configured: false, source: null }), { status: 200 }));
      }
      return Promise.resolve(new Response(JSON.stringify({}), { status: 200 }));
    });

    const { container } = render(
      <MemoryRouter>
        <ClipperPage />
      </MemoryRouter>,
    );

    const fileInput = container.querySelector('input[type="file"]') as HTMLInputElement;
    const file = new File(['video-bytes'], 'local.mp4', { type: 'video/mp4' });
    fireEvent.change(fileInput, { target: { files: [file] } });
    await screen.findByTitle('local.mp4');

    fireEvent.click(screen.getByRole('button', { name: /Continue to Configure/ }));
    vi.useFakeTimers();
    fireEvent.click(screen.getByRole('button', { name: 'Process 2 Clips' }));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1500);
    });

    expect(processPayloads).toHaveLength(1);
    expect(processPayloads[0].sources.map((s) => s.path)).toEqual([
      '/projects/demo/clips/_staging_batch_r2/src_000.mp4',
    ]);
    expect(screen.getByText('Processed Clips')).toBeTruthy();
  });

  it('sends only staged clips/ paths from legacy stage-streamed fallback to process-batch', async () => {
    const processPayloads: Array<{ project: string; batch_id: string; sources: Array<{ path: string }> }> = [];
    installFakeXhr((xhr) => {
      expect(xhr.method).toBe('POST');
      expect(xhr.url).toContain('/api/clipper/stage-streamed');
      xhr.status = 200;
      xhr.responseText = JSON.stringify({
        batch_id: 'batch_legacy',
        file: {
          index: 0,
          original_name: 'streamed.mp4',
          path: '/projects/demo/clips/_staging_batch_legacy/src_000.mp4',
          url: '/projects/demo/clips/_staging_batch_legacy/src_000.mp4',
          thumb_url: '/projects/demo/clips/_staging_batch_legacy/thumb_000.jpg',
          duration: 15,
          width: 1080,
          height: 1920,
        },
      });
    });
    vi.spyOn(globalThis, 'fetch').mockImplementation((input, init) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
      if (url.includes('/api/clipper/r2/upload-init')) {
        return Promise.resolve(new Response('R2 not configured', { status: 503 }));
      }
      if (url.includes('/api/clipper/process-batch') && init?.method === 'POST') {
        processPayloads.push(JSON.parse(String(init.body)));
        return Promise.resolve(new Response(JSON.stringify({ job_id: 'job-legacy', total_clips: 2 }), { status: 200 }));
      }
      if (url.includes('/api/clipper/process-batch/')) {
        return Promise.resolve(completedPollResponse('job-legacy', 'streamed.mp4'));
      }
      if (url.includes('/api/clipper/jobs')) {
        return Promise.resolve(new Response(JSON.stringify({ jobs: [] }), { status: 200 }));
      }
      if (url.includes('/api/clipper/cookies/status')) {
        return Promise.resolve(new Response(JSON.stringify({ configured: false, source: null }), { status: 200 }));
      }
      return Promise.resolve(new Response(JSON.stringify({}), { status: 200 }));
    });

    const { container } = render(
      <MemoryRouter>
        <ClipperPage />
      </MemoryRouter>,
    );

    const fileInput = container.querySelector('input[type="file"]') as HTMLInputElement;
    const file = new File(['video-bytes'], 'streamed.mp4', { type: 'video/mp4' });
    fireEvent.change(fileInput, { target: { files: [file] } });
    await screen.findByTitle('streamed.mp4');

    fireEvent.click(screen.getByRole('button', { name: /Continue to Configure/ }));
    vi.useFakeTimers();
    fireEvent.click(screen.getByRole('button', { name: 'Process 2 Clips' }));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1500);
    });

    expect(processPayloads).toHaveLength(1);
    expect(processPayloads[0].sources.map((s) => s.path)).toEqual([
      '/projects/demo/clips/_staging_batch_legacy/src_000.mp4',
    ]);
    expect(screen.getByText('Processed Clips')).toBeTruthy();
  });

  it('surfaces a 400 confinement error from process-batch and returns to configure without polling', async () => {
    localStorage.setItem('clipper:staging:demo', JSON.stringify({
      stagedFiles: [{
        id: 'src-outside',
        index: 0,
        original_name: 'escaped.mp4',
        path: '../private/source.mp4',
        url: '/projects/demo/clips/_staging_batch_bad/src_000.mp4',
        thumbUrl: '',
        duration: 20,
        width: 1080,
        height: 1920,
        trimStart: 0,
        trimEnd: 20,
      }],
      batchId: '0123456789ab',
      stage: 'configure',
      clipLength: 7,
    }));

    const pollUrls: string[] = [];
    vi.spyOn(globalThis, 'fetch').mockImplementation((input, init) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
      if (url.includes('/api/clipper/process-batch') && init?.method === 'POST') {
        return Promise.resolve(
          new Response(JSON.stringify({ detail: 'Source path must be inside the clipper directory' }), {
            status: 400,
            headers: { 'Content-Type': 'application/json' },
          }),
        );
      }
      if (url.includes('/api/clipper/process-batch/')) {
        pollUrls.push(url);
        return Promise.resolve(new Response(JSON.stringify({}), { status: 200 }));
      }
      if (url.includes('/api/clipper/jobs')) {
        return Promise.resolve(new Response(JSON.stringify({ jobs: [] }), { status: 200 }));
      }
      if (url.includes('/api/clipper/cookies/status')) {
        return Promise.resolve(new Response(JSON.stringify({ configured: false, source: null }), { status: 200 }));
      }
      return Promise.resolve(new Response(JSON.stringify({}), { status: 200 }));
    });

    render(
      <MemoryRouter>
        <ClipperPage />
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByRole('button', { name: 'Process 2 Clips' }));

    await waitFor(() => {
      expect(
        useWorkflowStore.getState().notifications.some(
          (n) => n.type === 'error' && n.message.includes('Source path must be inside the clipper directory'),
        ),
      ).toBe(true);
    });
    expect(screen.getByRole('button', { name: 'Process 2 Clips' })).toBeTruthy();
    expect(screen.queryByText('Processed Clips')).toBeNull();
    expect(pollUrls).toEqual([]);
  });
});
