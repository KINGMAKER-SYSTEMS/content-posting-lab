import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { GeneratePage, getPollStatus } from './Generate';
import { useWorkflowStore } from '../stores/workflowStore';
import type { Job, Provider, ProviderSchemas } from '../types/api';

function jsonResponse(data: unknown, status = 200): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => data,
    text: async () => (typeof data === 'string' ? data : JSON.stringify(data)),
    blob: async () => new Blob([typeof data === 'string' ? data : JSON.stringify(data)]),
  } as Response;
}

function LocationDisplay() {
  const location = useLocation();
  return <div data-testid="location-pathname">{location.pathname}</div>;
}

function renderGeneratePage(initialEntries = ['/create']) {
  return render(
    <MemoryRouter initialEntries={initialEntries}>
      <GeneratePage />
      <LocationDisplay />
    </MemoryRouter>,
  );
}

const DEFAULT_PROVIDERS: Provider[] = [
  {
    id: 'wan-t2v',
    name: 'Text-to-Video (2.2 14B)',
    group: 'Wan',
    key_id: 'replicate',
    pricing: '~$0.06/sec',
    models: ['wan-video/wan-2.2-t2v-fast'],
  },
];

const DEFAULT_SCHEMAS: ProviderSchemas = {
  'wan-t2v': {
    aspect_ratio: { type: 'select', options: ['16:9', '9:16'], default: '16:9', label: 'Aspect Ratio' },
    resolution: { type: 'select', options: ['480p', '720p'], default: '480p', label: 'Resolution' },
    num_frames: { type: 'range', min: 81, max: 121, default: 81, step: 4, label: 'Frames' },
  },
};

type FetchHandler = (url: string, init?: RequestInit) => Response | Promise<Response> | undefined;

let customFetchHandler: FetchHandler | null = null;
let mockProviders: Provider[] = DEFAULT_PROVIDERS;
let mockSchemas: ProviderSchemas = DEFAULT_SCHEMAS;
let mockRecoveredJobs: Job[] = [];

const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
  const url = String(input);
  const method = init?.method || 'GET';

  if (customFetchHandler) {
    const custom = await customFetchHandler(url, init);
    if (custom) return custom;
  }

  if (url.includes('/api/video/provider-schemas')) {
    return jsonResponse(mockSchemas);
  }

  if (url.includes('/api/video/providers')) {
    return jsonResponse(mockProviders);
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

  if (url.includes('/api/video/jobs?')) {
    return jsonResponse(mockRecoveredJobs);
  }

  return jsonResponse({});
});

const defaultFetchImpl = fetchMock.getMockImplementation()!;

class MockIntersectionObserver {
  observe = vi.fn();
  disconnect = vi.fn();
  unobserve = vi.fn();
}

beforeEach(() => {
  fetchMock.mockImplementation(defaultFetchImpl);
  customFetchHandler = null;
  mockProviders = DEFAULT_PROVIDERS;
  mockSchemas = DEFAULT_SCHEMAS;
  mockRecoveredJobs = [];
  vi.stubGlobal('fetch', fetchMock);
  vi.stubGlobal('IntersectionObserver', MockIntersectionObserver);
  fetchMock.mockClear();
  localStorage.clear();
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
    archivedJobIds: [],
  });
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe('GeneratePage', () => {
  it('shows empty-state when no project is selected', () => {
    renderGeneratePage();

    expect(screen.getByText('No Project Selected')).toBeTruthy();
  });

  it('loads provider list when project is active', async () => {
    useWorkflowStore.setState({
      activeProjectName: 'quick-test',
    });

    renderGeneratePage();

    await waitFor(() => {
      expect(screen.getByText('Generate Video')).toBeTruthy();
      expect(screen.getByText(/Text-to-Video/)).toBeTruthy();
    });
  });

  it('submits generation form, primes burn selection, and navigates to /captions/burn', async () => {
    useWorkflowStore.setState({
      activeProjectName: 'quick-test',
    });

    renderGeneratePage();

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
    expect(store.burnSelection.videoPaths).toEqual(['provider/prompt/job_0.mp4']);
    expect(screen.getByTestId('location-pathname').textContent).toBe('/captions/burn');
  });

  it('expands all video.crops when sending a multi-crop job via Use in Burn', async () => {
    mockRecoveredJobs = [
      {
        id: 'job-multicrop',
        prompt: 'Triptych ocean waves',
        provider: 'hailuo',
        count: 1,
        crop_mode: 'triptych',
        project: 'brand-alpha',
        videos: [
          {
            index: 0,
            status: 'done',
            file: 'hailuo/ocean/clip0_crop0.mp4',
            url: '/projects/brand-alpha/videos/hailuo/ocean/clip0_crop0.mp4',
            crops: [
              { file: 'hailuo/ocean/clip0_crop0.mp4', url: '/projects/brand-alpha/videos/hailuo/ocean/clip0_crop0.mp4' },
              { file: 'hailuo/ocean/clip0_crop1.mp4', url: '/projects/brand-alpha/videos/hailuo/ocean/clip0_crop1.mp4' },
              { file: 'hailuo/ocean/clip0_crop2.mp4', url: '/projects/brand-alpha/videos/hailuo/ocean/clip0_crop2.mp4' },
            ],
          },
        ],
      },
    ];
    useWorkflowStore.setState({ activeProjectName: 'brand-alpha' });

    renderGeneratePage();

    await waitFor(() => {
      expect(screen.getByText(/Triptych ocean waves/)).toBeTruthy();
    });

    fireEvent.click(screen.getByText(/Triptych ocean waves/));

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /Use in Burn/i })).toBeTruthy();
    });

    fireEvent.click(screen.getByRole('button', { name: /Use in Burn/i }));

    expect(useWorkflowStore.getState().burnSelection.videoPaths).toEqual([
      'hailuo/ocean/clip0_crop0.mp4',
      'hailuo/ocean/clip0_crop1.mp4',
      'hailuo/ocean/clip0_crop2.mp4',
    ]);
    expect(screen.getByTestId('location-pathname').textContent).toBe('/captions/burn');
  });

  it('expands video.crops in Select Job and Select All and routes Send to Burn to /captions/burn', async () => {
    mockRecoveredJobs = [
      {
        id: 'job-crops',
        prompt: 'Dual crop sunrise',
        provider: 'hailuo',
        count: 1,
        crop_mode: 'dual',
        project: 'brand-alpha',
        videos: [
          {
            index: 0,
            status: 'done',
            file: 'hailuo/sunrise/v0_left.mp4',
            url: '/projects/brand-alpha/videos/hailuo/sunrise/v0_left.mp4',
            crops: [
              { file: 'hailuo/sunrise/v0_left.mp4', url: '/projects/brand-alpha/videos/hailuo/sunrise/v0_left.mp4' },
              { file: 'hailuo/sunrise/v0_right.mp4', url: '/projects/brand-alpha/videos/hailuo/sunrise/v0_right.mp4' },
            ],
          },
        ],
      },
      {
        id: 'job-single',
        prompt: 'Single neon street',
        provider: 'wan-t2v',
        count: 1,
        project: 'brand-alpha',
        videos: [
          {
            index: 0,
            status: 'done',
            file: 'wan/neon/v0.mp4',
            url: '/projects/brand-alpha/videos/wan/neon/v0.mp4',
          },
        ],
      },
    ];
    useWorkflowStore.setState({ activeProjectName: 'brand-alpha' });

    renderGeneratePage();

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /Select Videos/i })).toBeTruthy();
    });

    fireEvent.click(screen.getByRole('button', { name: /Select Videos/i }));

    // Select Job on the multi-crop job selects both crops and toggles to Deselect Job
    const cropsCard = screen.getByText(/Dual crop sunrise/).closest<HTMLElement>('[data-slot="card"]')!;
    fireEvent.click(within(cropsCard).getByRole('button', { name: /^Select Job$/i }));

    expect(screen.getByText('2 selected')).toBeTruthy();
    expect(within(cropsCard).getByRole('button', { name: /^Deselect Job$/i })).toBeTruthy();

    // Deselect Job clears both crops
    fireEvent.click(within(cropsCard).getByRole('button', { name: /^Deselect Job$/i }));
    expect(screen.getByText('0 selected')).toBeTruthy();

    // Select All selects both crops from job 1 plus the single video from job 2 (3 total)
    fireEvent.click(screen.getByRole('button', { name: /^Select All$/i }));
    expect(screen.getByText('3 selected')).toBeTruthy();
    expect(screen.getByRole('button', { name: /^Deselect All$/i })).toBeTruthy();

    // Deselect All clears all 3, then re-select all and send to Burn
    fireEvent.click(screen.getByRole('button', { name: /^Deselect All$/i }));
    expect(screen.getByText('0 selected')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: /^Select All$/i }));

    fireEvent.click(screen.getByRole('button', { name: /Send 3 to Burn/i }));

    expect(new Set(useWorkflowStore.getState().burnSelection.videoPaths)).toEqual(
      new Set(['hailuo/sunrise/v0_left.mp4', 'hailuo/sunrise/v0_right.mp4', 'wan/neon/v0.mp4']),
    );
    expect(useWorkflowStore.getState().burnSelection.videoPaths).toHaveLength(3);
    expect(screen.getByTestId('location-pathname').textContent).toBe('/captions/burn');
  });

  it('preserves prompt and displays error without adding a job on non-OK submit response', async () => {
    customFetchHandler = (url, init) => {
      if (url.includes('/api/video/generate') && init?.method === 'POST') {
        return jsonResponse('Daily generation budget reached', 429);
      }
      return undefined;
    };
    useWorkflowStore.setState({ activeProjectName: 'brand-alpha' });

    renderGeneratePage();

    await waitFor(() => {
      expect(screen.getByText(/Text-to-Video/)).toBeTruthy();
    });

    const promptInput = screen.getByPlaceholderText('Describe the video you want to generate...') as HTMLTextAreaElement;
    fireEvent.change(promptInput, { target: { value: 'Keep this prompt on error' } });

    const generateBtn = screen.getByRole('button', { name: /^Generate\b/ });
    fireEvent.submit(generateBtn.closest('form')!);

    await waitFor(() => {
      expect(screen.getByText('Daily generation budget reached')).toBeTruthy();
    });

    expect(promptInput.value).toBe('Keep this prompt on error');
    expect(useWorkflowStore.getState().generateJobs).toEqual([]);
  });

  it('submits schema extraParams overrides and omits crop_mode when set to none', async () => {
    mockProviders = [
      {
        id: 'hailuo',
        name: 'Hailuo 2.3',
        group: 'MiniMax',
        key_id: 'replicate',
        pricing: '~$0.05/sec',
        models: ['minimax/hailuo-2.3'],
      },
    ];
    mockSchemas = {
      hailuo: {
        duration: { type: 'select', options: [6, 10], default: 6, label: 'Duration' },
        resolution: { type: 'select', options: ['768p', '1080p'], default: '768p', label: 'Resolution' },
        aspect_ratio: { type: 'select', options: ['16:9', '9:16'], default: '16:9', label: 'Aspect Ratio' },
        crop_mode: { type: 'select', options: ['none', 'dual', 'triptych'], default: 'none', label: 'Crop Mode' },
        num_frames: { type: 'range', min: 81, max: 121, default: 81, step: 4, label: 'Frames' },
      },
    };

    const capturedForms: FormData[] = [];
    let submitCount = 0;
    customFetchHandler = (url, init) => {
      if (url.includes('/api/video/generate') && init?.method === 'POST') {
        capturedForms.push(init.body as FormData);
        submitCount += 1;
        return jsonResponse({ job_id: `job-schema-${submitCount}`, count: 1 });
      }
      if (url.includes('/api/video/jobs/job-schema-')) {
        const id = url.split('/').pop()!;
        return jsonResponse({
          id,
          prompt: 'Schema test',
          provider: 'hailuo',
          count: 1,
          videos: [{ index: 0, status: 'done', file: `hailuo/${id}.mp4` }],
        });
      }
      return undefined;
    };

    useWorkflowStore.setState({ activeProjectName: 'brand-alpha' });
    renderGeneratePage();

    await waitFor(() => {
      expect(screen.getByText(/Hailuo 2.3/)).toBeTruthy();
    });

    fireEvent.click(screen.getByRole('combobox', { name: /provider/i }));
    await waitFor(() => {
      fireEvent.click(screen.getByRole('option', { name: /Hailuo 2.3/i }));
    });

    await waitFor(() => {
      expect(screen.getByText('Frames: 81')).toBeTruthy();
    });

    const promptInput = screen.getByPlaceholderText('Describe the video you want to generate...');
    fireEvent.change(promptInput, { target: { value: 'Default schema submission' } });
    fireEvent.submit(screen.getByRole('button', { name: /^Generate\b/ }).closest('form')!);

    await waitFor(() => {
      expect(capturedForms.length).toBe(1);
    });

    // Schema defaults override generic top-level defaults (10 / 720p / 9:16) without duplicating keys
    expect(capturedForms[0].getAll('duration')).toEqual(['6']);
    expect(capturedForms[0].getAll('resolution')).toEqual(['768p']);
    expect(capturedForms[0].getAll('aspect_ratio')).toEqual(['16:9']);
    expect(capturedForms[0].get('num_frames')).toBe('81');
    expect(capturedForms[0].get('crop_mode')).toBeNull();
    expect(capturedForms[0].get('project')).toBe('brand-alpha');

    // Now override range param and set crop_mode to 'dual' (non-'none' must be submitted)
    const framesSlider = screen.getByText('Frames: 81').parentElement!.querySelector('input[type="range"]')!;
    fireEvent.change(framesSlider, { target: { value: '101' } });
    expect(screen.getByText('Frames: 101')).toBeTruthy();

    const cropModeTrigger = screen.getByText('Crop Mode').parentElement!.querySelector('button[role="combobox"]')!;
    fireEvent.click(cropModeTrigger);
    await waitFor(() => {
      fireEvent.click(screen.getByRole('option', { name: 'dual' }));
    });

    fireEvent.change(promptInput, { target: { value: 'Overridden schema submission' } });
    fireEvent.submit(screen.getByRole('button', { name: /^Generate\b/ }).closest('form')!);

    await waitFor(() => {
      expect(capturedForms.length).toBe(2);
    });

    expect(capturedForms[1].get('num_frames')).toBe('101');
    expect(capturedForms[1].get('crop_mode')).toBe('dual');

    await waitFor(() => {
      const jobs = useWorkflowStore.getState().generateJobs;
      const job2 = jobs.find((j) => j.id === 'job-schema-2');
      expect(job2?.videos[0]?.status).toBe('done');
    });
  });

  it('chunks batch color-correct downloads at 50 items and auto-archives only fully-done non-error jobs', async () => {
    // 11 videos * 5 crops = 55 files in a fully-done job
    const doneVideos = Array.from({ length: 11 }, (_, idx) => ({
      index: idx,
      status: 'done' as const,
      file: `hailuo/big/v${idx}_c0.mp4`,
      crops: Array.from({ length: 5 }, (_, ci) => ({
        file: `hailuo/big/v${idx}_c${ci}.mp4`,
        url: `/projects/brand-alpha/videos/hailuo/big/v${idx}_c${ci}.mp4`,
      })),
    }));

    mockRecoveredJobs = [
      {
        id: 'job-big-done',
        prompt: 'Big multi-crop batch',
        provider: 'hailuo',
        count: 11,
        crop_mode: 'both',
        project: 'brand-alpha',
        videos: doneVideos,
      },
      {
        id: 'job-partial-error',
        prompt: 'Mixed done and error job',
        provider: 'wan-t2v',
        count: 2,
        project: 'brand-alpha',
        videos: [
          { index: 0, status: 'done', file: 'wan/mixed/v0.mp4' },
          { index: 1, status: 'error', error: 'Provider timeout' },
        ],
      },
    ];

    const bulkBodies: Array<{ project: string; items: Array<{ path: string; color_correction: Record<string, number> | null }> }> = [];
    customFetchHandler = (url, init) => {
      if (url.includes('/api/video/color-correct/bulk') && init?.method === 'POST') {
        bulkBodies.push(JSON.parse(String(init.body)));
        return jsonResponse('zip-bytes', 200);
      }
      return undefined;
    };

    const originalCreateObjectURL = URL.createObjectURL;
    const originalRevokeObjectURL = URL.revokeObjectURL;
    const createObjectURLMock = vi.fn().mockReturnValue('blob:mock-zip');
    const revokeObjectURLMock = vi.fn();
    Object.defineProperty(URL, 'createObjectURL', { configurable: true, writable: true, value: createObjectURLMock });
    Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, writable: true, value: revokeObjectURLMock });
    const downloadedFilenames: string[] = [];
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
      downloadedFilenames.push(this.download);
    });
    vi.useFakeTimers({ shouldAdvanceTime: true });

    try {
      useWorkflowStore.setState({ activeProjectName: 'brand-alpha' });
      renderGeneratePage();

      await waitFor(() => {
        expect(screen.getByRole('button', { name: /Download all \(56\)/i })).toBeTruthy();
      });

      // Adjust Brightness slider so color_correction is non-null
      const brightnessSlider = screen.getByText('Brightness').parentElement!.querySelector('input[type="range"]')!;
      fireEvent.change(brightnessSlider, { target: { value: '15' } });

      const downloadBtn = screen.getByRole('button', { name: /Download all \(56\) with CC/i });
      fireEvent.click(downloadBtn);

      await waitFor(() => {
        expect(bulkBodies.length).toBe(2);
      });

      expect(bulkBodies[0].project).toBe('brand-alpha');
      expect(bulkBodies[0].items.length).toBe(50);
      expect(bulkBodies[0].items[0].color_correction?.brightness).toBe(15);
      expect(bulkBodies[1].project).toBe('brand-alpha');
      expect(bulkBodies[1].items.length).toBe(6);

      await waitFor(() => {
        expect(useWorkflowStore.getState().archivedJobIds).toEqual(['job-big-done']);
      });

      expect(createObjectURLMock).toHaveBeenCalledTimes(2);
      expect(downloadedFilenames).toHaveLength(2);
      expect(downloadedFilenames[0]).toMatch(/_50_part1of2\.zip$/);
      expect(downloadedFilenames[1]).toMatch(/_6_part2of2\.zip$/);

      const notifications = useWorkflowStore.getState().notifications;
      expect(notifications.some((n) => n.type === 'success' && n.message.includes('Downloaded 56 color-corrected videos in 2 zips · archived 1 jobs'))).toBe(true);

      // Flush triggerBlobDownload's 1000ms URL.revokeObjectURL timers before restoring URL
      cleanup();
      vi.advanceTimersByTime(1000);
      expect(revokeObjectURLMock).toHaveBeenCalledTimes(2);
      expect(revokeObjectURLMock).toHaveBeenCalledWith('blob:mock-zip');
    } finally {
      vi.useRealTimers();
      Object.defineProperty(URL, 'createObjectURL', { configurable: true, writable: true, value: originalCreateObjectURL });
      Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, writable: true, value: originalRevokeObjectURL });
    }
  });

  it('reports partial failure and does not auto-archive when a later batch color-correct chunk fails', async () => {
    const doneVideos = Array.from({ length: 11 }, (_, idx) => ({
      index: idx,
      status: 'done' as const,
      file: `hailuo/fail/v${idx}_c0.mp4`,
      crops: Array.from({ length: 5 }, (_, ci) => ({
        file: `hailuo/fail/v${idx}_c${ci}.mp4`,
        url: `/projects/brand-alpha/videos/hailuo/fail/v${idx}_c${ci}.mp4`,
      })),
    }));

    mockRecoveredJobs = [
      {
        id: 'job-partial-fail',
        prompt: 'Chunk failure batch',
        provider: 'hailuo',
        count: 11,
        crop_mode: 'both',
        project: 'brand-alpha',
        videos: doneVideos,
      },
    ];

    let bulkCall = 0;
    customFetchHandler = (url, init) => {
      if (url.includes('/api/video/color-correct/bulk') && init?.method === 'POST') {
        bulkCall += 1;
        if (bulkCall === 1) return jsonResponse('zip-part-1', 200);
        return jsonResponse('ffmpeg crashed', 500);
      }
      return undefined;
    };

    const originalCreateObjectURL = URL.createObjectURL;
    const originalRevokeObjectURL = URL.revokeObjectURL;
    const revokeObjectURLMock = vi.fn();
    Object.defineProperty(URL, 'createObjectURL', { configurable: true, writable: true, value: vi.fn().mockReturnValue('blob:mock-zip') });
    Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, writable: true, value: revokeObjectURLMock });
    const downloadedFilenames: string[] = [];
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
      downloadedFilenames.push(this.download);
    });
    vi.useFakeTimers({ shouldAdvanceTime: true });

    try {
      useWorkflowStore.setState({ activeProjectName: 'brand-alpha' });
      renderGeneratePage();

      await waitFor(() => {
        expect(screen.getByRole('button', { name: /Download all \(55\)/i })).toBeTruthy();
      });

      fireEvent.click(screen.getByRole('button', { name: /Download all \(55\)/i }));

      await waitFor(() => {
        const notifications = useWorkflowStore.getState().notifications;
        expect(
          notifications.some(
            (n) => n.type === 'error' && n.message.includes('Only 50/55 downloaded before failing: ffmpeg crashed'),
          ),
        ).toBe(true);
      });

      expect(downloadedFilenames).toHaveLength(1);
      expect(downloadedFilenames[0]).toMatch(/_50_part1of2\.zip$/);
      expect(useWorkflowStore.getState().archivedJobIds).toEqual([]);

      // Flush triggerBlobDownload's 1000ms URL.revokeObjectURL timer before restoring URL
      cleanup();
      vi.advanceTimersByTime(1000);
      expect(revokeObjectURLMock).toHaveBeenCalledTimes(1);
      expect(revokeObjectURLMock).toHaveBeenCalledWith('blob:mock-zip');
    } finally {
      vi.useRealTimers();
      Object.defineProperty(URL, 'createObjectURL', { configurable: true, writable: true, value: originalCreateObjectURL });
      Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, writable: true, value: originalRevokeObjectURL });
    }
  });

  it('deletes a single video using activeProjectName fallback when job.project is omitted', async () => {
    mockRecoveredJobs = [
      {
        id: 'job-no-project-single',
        prompt: 'Single clip without project',
        provider: 'wan-t2v',
        count: 1,
        videos: [
          {
            index: 0,
            status: 'done',
            file: 'wan/p/clip0.mp4',
            url: '/projects/brand-alpha/videos/wan/p/clip0.mp4',
          },
        ],
      },
      {
        id: 'job-no-project-crops',
        prompt: 'Crop clip without project',
        provider: 'hailuo',
        count: 1,
        crop_mode: 'dual',
        videos: [
          {
            index: 0,
            status: 'done',
            file: 'hailuo/p/crop0.mp4',
            url: '/projects/brand-alpha/videos/hailuo/p/crop0.mp4',
            crops: [
              { file: 'hailuo/p/crop0.mp4', url: '/projects/brand-alpha/videos/hailuo/p/crop0.mp4' },
              { file: 'hailuo/p/crop1.mp4', url: '/projects/brand-alpha/videos/hailuo/p/crop1.mp4' },
            ],
          },
        ],
      },
    ];

    const deleteUrls: string[] = [];
    customFetchHandler = (url, init) => {
      if (url.includes('/api/video/file') && init?.method === 'DELETE') {
        deleteUrls.push(url);
        return jsonResponse({ deleted: true }, 200);
      }
      return undefined;
    };

    useWorkflowStore.setState({ activeProjectName: 'brand-alpha' });
    renderGeneratePage();

    // Expand and delete the single-file job
    await waitFor(() => {
      expect(screen.getByText(/Single clip without project/)).toBeTruthy();
    });
    fireEvent.click(screen.getByText(/Single clip without project/));

    const deleteSingleBtn = await screen.findByTitle('Delete this video');
    fireEvent.click(deleteSingleBtn);

    await waitFor(() => {
      expect(deleteUrls.length).toBe(1);
    });
    expect(deleteUrls[0]).toBe('/api/video/file?project=brand-alpha&path=wan%2Fp%2Fclip0.mp4');

    const singleJobAfter = useWorkflowStore.getState().generateJobs.find((j) => j.id === 'job-no-project-single');
    expect(singleJobAfter?.videos[0]).toMatchObject({
      status: 'failed',
      error: 'Deleted',
      file: undefined,
      url: undefined,
      crops: undefined,
    });
    expect(
      useWorkflowStore.getState().notifications.some((n) => n.type === 'success' && n.message === 'Video deleted'),
    ).toBe(true);

    // Expand and delete the first crop of the dual-crop job; remaining crop stays done
    fireEvent.click(screen.getByText(/Crop clip without project/));
    const cropCardTitle = await screen.findByText(/Crop clip without project/);
    const cropCard: HTMLElement =
      cropCardTitle.closest<HTMLElement>('[data-slot="card"]') ?? cropCardTitle.parentElement!.parentElement!.parentElement!;
    const cropDeleteBtns = within(cropCard).getAllByTitle('Delete this video');
    expect(cropDeleteBtns.length).toBe(2);
    fireEvent.click(cropDeleteBtns[0]);

    await waitFor(() => {
      expect(deleteUrls.length).toBe(2);
    });
    expect(deleteUrls[1]).toBe('/api/video/file?project=brand-alpha&path=hailuo%2Fp%2Fcrop0.mp4');

    const cropJobAfter = useWorkflowStore.getState().generateJobs.find((j) => j.id === 'job-no-project-crops');
    expect(cropJobAfter?.videos[0].status).toBe('done');
    expect(cropJobAfter?.videos[0].crops).toEqual([
      { file: 'hailuo/p/crop1.mp4', url: '/projects/brand-alpha/videos/hailuo/p/crop1.mp4' },
    ]);
    expect(cropJobAfter?.videos[0].file).toBe('hailuo/p/crop1.mp4');
  });

  it('preserves video state and notifies error when single-video delete fails', async () => {
    mockRecoveredJobs = [
      {
        id: 'job-del-fail',
        prompt: 'Protected clip',
        provider: 'wan-t2v',
        count: 1,
        project: 'explicit-project',
        videos: [
          {
            index: 0,
            status: 'done',
            file: 'wan/p/keep.mp4',
            url: '/projects/explicit-project/videos/wan/p/keep.mp4',
          },
        ],
      },
    ];

    const deleteUrls: string[] = [];
    customFetchHandler = (url, init) => {
      if (url.includes('/api/video/file') && init?.method === 'DELETE') {
        deleteUrls.push(url);
        return jsonResponse({ detail: 'disk busy' }, 503);
      }
      return undefined;
    };

    useWorkflowStore.setState({ activeProjectName: 'brand-alpha' });
    renderGeneratePage();

    await waitFor(() => {
      expect(screen.getByText(/Protected clip/)).toBeTruthy();
    });
    fireEvent.click(screen.getByText(/Protected clip/));

    const deleteBtn = await screen.findByTitle('Delete this video');
    fireEvent.click(deleteBtn);

    await waitFor(() => {
      expect(
        useWorkflowStore
          .getState()
          .notifications.some((n) => n.type === 'error' && n.message === 'Failed to delete video'),
      ).toBe(true);
    });

    expect(deleteUrls).toEqual(['/api/video/file?project=explicit-project&path=wan%2Fp%2Fkeep.mp4']);
    const jobAfter = useWorkflowStore.getState().generateJobs.find((j) => j.id === 'job-del-fail');
    expect(jobAfter?.videos[0]).toMatchObject({
      status: 'done',
      file: 'wan/p/keep.mp4',
    });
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

describe('GeneratePage prompt history clear', () => {
  const historyEntry = {
    prompt: 'Persist this prompt',
    provider: 'wan-t2v',
    count: 1,
    duration: 10,
    aspect_ratio: '16:9',
    resolution: '720p',
    has_media: false,
    job_id: 'job-hist-1',
    timestamp: new Date().toISOString(),
  };

  beforeEach(() => {
    useWorkflowStore.setState({
      activeProjectName: 'demo',
      notifications: [],
      generateJobs: [],
    });
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it('keeps prompt history and notifies error when clearing history fails', async () => {
    customFetchHandler = (url, init) => {
      if (url.includes('/api/video/prompts') && init?.method === 'DELETE') {
        return jsonResponse({ detail: 'boom' }, 500);
      }
      if (url.includes('/api/video/prompts')) {
        return jsonResponse([historyEntry]);
      }
      return undefined;
    };

    renderGeneratePage();

    await waitFor(() => {
      expect(screen.getByText('Persist this prompt')).toBeTruthy();
    });

    fireEvent.click(screen.getByRole('button', { name: 'Clear history' }));

    await waitFor(() => {
      expect(
        useWorkflowStore
          .getState()
          .notifications.some((n) => n.type === 'error' && n.message === 'Failed to clear prompt history'),
      ).toBe(true);
    });
    expect(screen.getByText('Persist this prompt')).toBeTruthy();
  });

  it('clears prompt history when the delete succeeds', async () => {
    const deleteUrls: string[] = [];
    customFetchHandler = (url, init) => {
      if (url.includes('/api/video/prompts') && init?.method === 'DELETE') {
        deleteUrls.push(url);
        return jsonResponse({ deleted: true }, 200);
      }
      if (url.includes('/api/video/prompts')) {
        return jsonResponse([historyEntry]);
      }
      return undefined;
    };

    renderGeneratePage();

    await waitFor(() => {
      expect(screen.getByText('Persist this prompt')).toBeTruthy();
    });

    fireEvent.click(screen.getByRole('button', { name: 'Clear history' }));

    await waitFor(() => {
      expect(screen.queryByText('Persist this prompt')).toBeNull();
    });
    expect(deleteUrls).toEqual(['/api/video/prompts?project=demo']);
  });
});

});

