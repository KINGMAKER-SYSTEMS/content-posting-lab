import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import App from './App';
import { ThemeProvider } from './components/ThemeProvider';
import { useWorkflowStore } from './stores/workflowStore';
import type { HealthResponse, Project } from './types/api';

vi.mock('./pages/Home', () => ({
  HomePage: () => <div data-testid="stage-home">Home Stage</div>,
}));
vi.mock('./pages/Pages', () => ({
  PagesPage: () => <div data-testid="stage-pages">Pages Stage</div>,
}));
vi.mock('./pages/Create', () => ({
  CreatePage: () => <div data-testid="stage-create">Create Stage</div>,
}));
vi.mock('./pages/CaptionsStage', () => ({
  CaptionsStagePage: () => <div data-testid="stage-captions">Captions Stage</div>,
}));
vi.mock('./pages/Distribution', () => ({
  DistributionPage: () => <div data-testid="stage-distribute">Distribute Stage</div>,
}));
vi.mock('./pages/Pipeline', () => ({
  PipelinePage: () => <div data-testid="stage-pipeline">Pipeline Stage</div>,
}));
vi.mock('./pages/PipelineWorkspace', () => ({
  PipelineWorkspacePage: () => <div data-testid="stage-pipeline-workspace">Pipeline Workspace Stage</div>,
}));
vi.mock('./pages/MiniApp', () => ({
  MiniApp: () => <div data-testid="stage-miniapp">MiniApp Standalone</div>,
}));

function renderApp() {
  return render(
    <ThemeProvider>
      <App />
    </ThemeProvider>,
  );
}

function makeProject(name: string): Project {
  return {
    name,
    path: `/tmp/projects/${name}`,
    video_count: 0,
    caption_count: 0,
    burned_count: 0,
  };
}

let projectsPayload: Project[] = [makeProject('quick-test')];

// When set, the next /api/projects fetch returns this HTTP status.
let projectsErrorStatus: number | null = null;

type HealthBehavior =
  | { kind: 'ok'; payload: HealthResponse }
  | { kind: 'http-error'; status: number }
  | { kind: 'reject'; error: Error };

let healthBehavior: HealthBehavior = {
  kind: 'ok',
  payload: {
    status: 'ok',
    ffmpeg: true,
    ytdlp: true,
    providers: { fal: true },
    capabilities: { profile_listing: true },
  },
};

const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
  const url = String(input);

  if (url.includes('/api/projects')) {
    if (projectsErrorStatus !== null) {
      return {
        ok: false,
        status: projectsErrorStatus,
        json: async () => ({}),
        text: async () => 'Service Unavailable',
      } as Response;
    }
    return {
      ok: true,
      status: 200,
      json: async () => ({
        projects: projectsPayload,
      }),
      text: async () => '',
    } as Response;
  }

  if (url.includes('/api/health')) {
    const behavior = healthBehavior;
    if (behavior.kind === 'reject') {
      throw behavior.error;
    }
    if (behavior.kind === 'http-error') {
      return {
        ok: false,
        status: behavior.status,
        json: async () => ({}),
        text: async () => 'Service Unavailable',
      } as Response;
    }
    return {
      ok: true,
      status: 200,
      json: async () => behavior.payload,
      text: async () => '',
    } as Response;
  }

  if (url.includes('/api/pipeline/stages')) {
    return {
      ok: true,
      status: 200,
      json: async () => ({ stages: [] }),
      text: async () => '',
    } as Response;
  }

  return {
    ok: true,
    status: 200,
    json: async () => ({}),
    text: async () => '',
  } as Response;
});

function stageDisplay(testId: string): string {
  const wrapper = screen.getByTestId(testId).parentElement;
  expect(wrapper).toBeTruthy();
  return (wrapper as HTMLElement).style.display;
}

beforeEach(() => {
  window.history.pushState({}, '', '/');
  window.localStorage.clear();
  useWorkflowStore.setState({
    activeProjectName: null,
    projectStats: {},
    notifications: [],
    profileListingAvailable: true,
    videoRunningCount: 0,
    burnReadyCount: 0,
    captionJobActive: false,
    recreateJobActive: false,
  });
  projectsErrorStatus = null;
  projectsPayload = [makeProject('quick-test')];
  healthBehavior = {
    kind: 'ok',
    payload: {
      status: 'ok',
      ffmpeg: true,
      ytdlp: true,
      providers: { fal: true },
      capabilities: { profile_listing: true },
    },
  };
  vi.stubGlobal('fetch', fetchMock);
  fetchMock.mockClear();
  Element.prototype.scrollIntoView = vi.fn();
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe('App stage routing', () => {
  it('renders shell with all 6 top-level nav links and lazy-mounts only Home initially', async () => {
    renderApp();

    expect(screen.getByText('Content Posting Lab')).toBeTruthy();

    await waitFor(() => {
      expect(screen.getByRole('link', { name: /^Home$/i }).getAttribute('href')).toBe('/');
      expect(screen.getByRole('link', { name: /^Pages$/i }).getAttribute('href')).toBe('/pages');
      expect(screen.getByRole('link', { name: /^Create$/i }).getAttribute('href')).toBe('/create');
      expect(screen.getByRole('link', { name: /^Captions$/i }).getAttribute('href')).toBe('/captions');
      expect(screen.getByRole('link', { name: /^Distribute$/i }).getAttribute('href')).toBe('/distribute');
      expect(screen.getByRole('link', { name: /^Pipeline$/i }).getAttribute('href')).toBe('/pipeline');
    });

    expect(stageDisplay('stage-home')).toBe('block');
    expect(screen.queryByTestId('stage-pages')).toBeNull();
    expect(screen.queryByTestId('stage-create')).toBeNull();
    expect(screen.queryByTestId('stage-captions')).toBeNull();
    expect(screen.queryByTestId('stage-distribute')).toBeNull();
    expect(screen.queryByTestId('stage-pipeline')).toBeNull();
  });

  it('navigates to every top-level stage and mounts PagesPage at /pages and PipelinePage at /pipeline', async () => {
    const user = userEvent.setup();
    renderApp();

    const stages = [
      { label: /^Pages$/i, path: '/pages', testId: 'stage-pages' },
      { label: /^Create$/i, path: '/create', testId: 'stage-create' },
      { label: /^Captions$/i, path: '/captions', testId: 'stage-captions' },
      { label: /^Distribute$/i, path: '/distribute', testId: 'stage-distribute' },
      { label: /^Pipeline$/i, path: '/pipeline', testId: 'stage-pipeline' },
    ] as const;

    const visited: string[] = ['stage-home'];

    for (const stage of stages) {
      await user.click(screen.getByRole('link', { name: stage.label }));

      await waitFor(() => {
        expect(window.location.pathname).toBe(stage.path);
        expect(screen.getByTestId(stage.testId)).toBeTruthy();
        expect(stageDisplay(stage.testId)).toBe('block');
      });

      for (const prior of visited) {
        expect(stageDisplay(prior)).toBe('none');
      }
      visited.push(stage.testId);
    }

    // Returning to Home restores Home visibility while keeping visited stages mounted
    await user.click(screen.getByRole('link', { name: /^Home$/i }));
    await waitFor(() => {
      expect(window.location.pathname).toBe('/');
      expect(stageDisplay('stage-home')).toBe('block');
    });
    for (const stage of stages) {
      expect(stageDisplay(stage.testId)).toBe('none');
    }
  });

  it('mounts PagesPage immediately when landing directly on /pages', async () => {
    window.history.pushState({}, '', '/pages');
    renderApp();

    await waitFor(() => {
      expect(screen.getByTestId('stage-pages')).toBeTruthy();
      expect(stageDisplay('stage-pages')).toBe('block');
    });
    expect(stageDisplay('stage-home')).toBe('none');
  });

  it('renders PipelineWorkspacePage for /pipeline/:id instead of PipelinePage', async () => {
    window.history.pushState({}, '', '/pipeline/acct%3A42');
    renderApp();

    await waitFor(() => {
      expect(screen.getByTestId('stage-pipeline-workspace')).toBeTruthy();
    });
    expect(screen.queryByTestId('stage-pipeline')).toBeNull();
    expect(stageDisplay('stage-home')).toBe('none');
  });

  it('renders MiniApp standalone at /m without AppShell chrome', () => {
    window.history.pushState({}, '', '/m');
    renderApp();

    expect(screen.getByTestId('stage-miniapp')).toBeTruthy();
    expect(screen.queryByText('Content Posting Lab')).toBeNull();
    expect(screen.queryByRole('link', { name: /^Home$/i })).toBeNull();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('renders MiniApp standalone for nested /m/* paths', () => {
    window.history.pushState({}, '', '/m/requests');
    renderApp();

    expect(screen.getByTestId('stage-miniapp')).toBeTruthy();
    expect(screen.queryByText('Content Posting Lab')).toBeNull();
  });
});

describe('App startup and active project recovery', () => {
  it('loads health and projects on startup', async () => {
    renderApp();

    await waitFor(() => {
      const requested = fetchMock.mock.calls.map((call) => String(call[0]));
      expect(requested.some((url) => url.includes('/api/projects'))).toBeTruthy();
      expect(requested.some((url) => url.includes('/api/health'))).toBeTruthy();
    });
  });

  it('preserves stored activeProjectName when it exists in /api/projects', async () => {
    projectsPayload = [
      makeProject('first-project'),
      {
        name: 'persisted-project',
        path: '/tmp/projects/persisted-project',
        video_count: 3,
        caption_count: 2,
        burned_count: 1,
      },
    ];
    useWorkflowStore.getState().setActiveProjectName('persisted-project');

    renderApp();

    await waitFor(() => {
      const requested = fetchMock.mock.calls.map((call) => String(call[0]));
      expect(requested.some((url) => url.includes('/api/projects'))).toBeTruthy();
      expect(screen.getAllByText('persisted-project').length).toBeGreaterThan(0);
    });
    expect(useWorkflowStore.getState().activeProjectName).toBe('persisted-project');
    expect(window.localStorage.getItem('activeProjectName')).toBe('persisted-project');
  });

  it('falls back to the first project when stored activeProjectName is absent from /api/projects', async () => {
    projectsPayload = [makeProject('fallback-first'), makeProject('second-project')];
    useWorkflowStore.getState().setActiveProjectName('deleted-project');

    renderApp();

    await waitFor(() => {
      expect(useWorkflowStore.getState().activeProjectName).toBe('fallback-first');
    });
    expect(window.localStorage.getItem('activeProjectName')).toBe('fallback-first');
    expect(screen.getAllByText('fallback-first').length).toBeGreaterThan(0);
    expect(screen.queryByText('deleted-project')).toBeNull();
  });

  it('keeps the active project when a projects:changed refresh fails', async () => {
    projectsPayload = [makeProject('project-a')];
    useWorkflowStore.getState().setActiveProjectName('project-a');

    renderApp();

    await waitFor(() => {
      expect(useWorkflowStore.getState().activeProjectName).toBe('project-a');
    });

    projectsErrorStatus = 503;
    window.dispatchEvent(new Event('projects:changed'));

    await waitFor(() => {
      const requested = fetchMock.mock.calls.map((call) => String(call[0]));
      expect(requested.filter((url) => url.includes('/api/projects')).length).toBeGreaterThanOrEqual(2);
    });

    expect(useWorkflowStore.getState().activeProjectName).toBe('project-a');
    expect(window.localStorage.getItem('activeProjectName')).toBe('project-a');
    expect(screen.getAllByText('project-a').length).toBeGreaterThan(0);
  });

  it('clears activeProjectName when a successful projects:changed refresh returns an empty list', async () => {
    projectsPayload = [makeProject('removed-project')];
    useWorkflowStore.getState().setActiveProjectName('removed-project');

    renderApp();

    await waitFor(() => {
      expect(useWorkflowStore.getState().activeProjectName).toBe('removed-project');
    });

    projectsPayload = [];
    window.dispatchEvent(new Event('projects:changed'));

    await waitFor(() => {
      expect(useWorkflowStore.getState().activeProjectName).toBeNull();
    });
    expect(window.localStorage.getItem('activeProjectName')).toBeNull();
    expect(screen.getByText('Select project')).toBeTruthy();
  });

  it('clears activeProjectName when /api/projects returns an empty list', async () => {
    projectsPayload = [];
    useWorkflowStore.getState().setActiveProjectName('orphan-project');

    renderApp();

    await waitFor(() => {
      expect(useWorkflowStore.getState().activeProjectName).toBeNull();
    });
    expect(window.localStorage.getItem('activeProjectName')).toBeNull();
    expect(screen.getByText('Select project')).toBeTruthy();
  });
});

describe('App health banners', () => {
  it('shows no health banners when all checks pass', async () => {
    renderApp();

    await waitFor(() => {
      const requested = fetchMock.mock.calls.map((call) => String(call[0]));
      expect(requested.some((url) => url.includes('/api/health'))).toBeTruthy();
    });
    expect(screen.queryByRole('button', { name: 'Dismiss' })).toBeNull();
    expect(useWorkflowStore.getState().profileListingAvailable).toBe(true);
  });

  it('displays warning banners for missing ffmpeg, ytdlp, disabled profile_listing, and zero providers, and allows dismissing them individually', async () => {
    const user = userEvent.setup();
    healthBehavior = {
      kind: 'ok',
      payload: {
        status: 'degraded',
        ffmpeg: false,
        ytdlp: false,
        providers: { fal: false, replicate: false },
        capabilities: { profile_listing: false },
      },
    };

    renderApp();

    const ffmpegMsg = 'ffmpeg not found - generation and burn jobs will fail.';
    const ytdlpMsg = 'yt-dlp not found - caption scraping will fail.';
    const profileListingMsg =
      'Profile listing is unavailable on this deployment - TikTok profile scraping is disabled (Playwright fallback not installed).';
    const providersMsg = 'No video providers configured. Add API keys to .env to enable generation.';

    await waitFor(() => {
      expect(screen.getByText(ffmpegMsg)).toBeTruthy();
      expect(screen.getByText(ytdlpMsg)).toBeTruthy();
      expect(screen.getByText(profileListingMsg)).toBeTruthy();
      expect(screen.getByText(providersMsg)).toBeTruthy();
    });
    expect(useWorkflowStore.getState().profileListingAvailable).toBe(false);

    // Dismiss profile_listing banner specifically; others stay visible
    const profileBanner = screen.getByText(profileListingMsg).closest('div')!;
    await user.click(within(profileBanner).getByRole('button', { name: 'Dismiss' }));

    expect(screen.queryByText(profileListingMsg)).toBeNull();
    expect(screen.getByText(ffmpegMsg)).toBeTruthy();
    expect(screen.getByText(ytdlpMsg)).toBeTruthy();
    expect(screen.getByText(providersMsg)).toBeTruthy();

    // Dismiss the remaining banners
    for (const msg of [ffmpegMsg, ytdlpMsg, providersMsg]) {
      const banner = screen.getByText(msg).closest('div')!;
      await user.click(within(banner).getByRole('button', { name: 'Dismiss' }));
    }
    expect(screen.queryByRole('button', { name: 'Dismiss' })).toBeNull();
  });

  it('keeps profileListingAvailable true when /api/health omits capabilities', async () => {
    useWorkflowStore.setState({ profileListingAvailable: false });
    healthBehavior = {
      kind: 'ok',
      payload: {
        status: 'ok',
        ffmpeg: true,
        ytdlp: true,
        providers: { fal: true },
      },
    };

    renderApp();

    await waitFor(() => {
      expect(useWorkflowStore.getState().profileListingAvailable).toBe(true);
    });
    expect(screen.queryByText(/Profile listing is unavailable/i)).toBeNull();
  });

  it('displays and dismisses unreachable banner when /api/health returns a non-OK HTTP status', async () => {
    const user = userEvent.setup();
    healthBehavior = { kind: 'http-error', status: 503 };

    renderApp();

    const unreachableMsg = 'Cannot connect to server on port 8000. Start API with `python app.py`.';
    await waitFor(() => {
      expect(screen.getByText(unreachableMsg)).toBeTruthy();
    });

    await user.click(screen.getByRole('button', { name: 'Dismiss' }));
    expect(screen.queryByText(unreachableMsg)).toBeNull();
  });

  it('displays unreachable banner when /api/health rejects with a network error', async () => {
    healthBehavior = { kind: 'reject', error: new Error('Network down') };

    renderApp();

    await waitFor(() => {
      expect(
        screen.getByText('Cannot connect to server on port 8000. Start API with `python app.py`.'),
      ).toBeTruthy();
    });
  });
});
