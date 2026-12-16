import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { BrowserRouter } from 'react-router-dom';
import { HomePage } from './Home';
import { useWorkflowStore } from '../stores/workflowStore';
import type { Project } from '../types/api';

function jsonResponse(data: unknown, status = 200): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => data,
    text: async () => JSON.stringify(data),
  } as Response;
}

function errorResponse(message: string, status = 500): Response {
  return {
    ok: false,
    status,
    json: async () => ({ error: message }),
    text: async () => message,
  } as Response;
}

const defaultProjects: Project[] = [
  {
    name: 'quick-test',
    path: '/tmp/projects/quick-test',
    video_count: 2,
    caption_count: 1,
    burned_count: 1,
  },
];

const defaultFetchImpl = async (input: RequestInfo | URL, init?: RequestInit) => {
  const url = String(input);
  const method = init?.method || 'GET';

  if (url.includes('/api/projects') && method === 'GET') {
    return jsonResponse({ projects: defaultProjects });
  }

  if (url.includes('/api/projects') && method === 'POST') {
    return jsonResponse(
      {
        project: {
          name: 'new-campaign',
          path: '/tmp/projects/new-campaign',
          video_count: 0,
          caption_count: 0,
          burned_count: 0,
        },
      },
      201,
    );
  }

  if (url.includes('/api/projects') && method === 'DELETE') {
    return jsonResponse({ deleted: true, name: 'quick-test' });
  }

  return jsonResponse({});
};

const fetchMock = vi.fn(defaultFetchImpl);

function callsFor(method: string): Array<[RequestInfo | URL, RequestInit | undefined]> {
  return fetchMock.mock.calls.filter(
    ([input, init]) => String(input).includes('/api/projects') && (init?.method || 'GET') === method,
  ) as Array<[RequestInfo | URL, RequestInit | undefined]>;
}

const storeUnsubscribers: Array<() => void> = [];

/** Records every `activeProjectName` value the store takes after subscribe(). */
function watchActiveProjectName(): Array<string | null> {
  const seen: Array<string | null> = [];
  storeUnsubscribers.push(
    useWorkflowStore.subscribe((state) => {
      seen.push(state.activeProjectName);
    }),
  );
  return seen;
}

/** Inline create: opens the "+ New" input and types a name into it. */
function typeNewProjectName(value: string): HTMLInputElement {
  fireEvent.click(screen.getByRole('button', { name: '+ New' }));
  const input = screen.getByPlaceholderText('Project name...') as HTMLInputElement;
  fireEvent.change(input, { target: { value } });
  return input;
}

/** The delete button of one row in the expanded "All Projects" list. */
function deleteButtonFor(name: string): HTMLElement {
  for (const label of screen.getAllByText(name)) {
    const row = label.closest('div[class*="justify-between"]');
    if (!row) continue;
    const button = Array.from(row.querySelectorAll('button')).find(
      (b) => b.querySelector('svg') && !(b.textContent ?? '').trim(),
    );
    if (button) return button as HTMLElement;
  }
  throw new Error(`delete button for ${name} not found`);
}

/** A stateful project server: GET returns the tracked list, DELETE removes a row. */
function statefulProjectsMock(
  initial: Project[],
  options: { failCreate?: string; failDelete?: string; createdName?: string } = {},
) {
  const projects = [...initial];
  return async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = init?.method || 'GET';

    if (url.includes('/api/projects') && method === 'GET') {
      return jsonResponse({ projects });
    }

    if (url.includes('/api/projects') && method === 'POST') {
      if (options.failCreate) return errorResponse(options.failCreate);
      const name = options.createdName ?? 'new-campaign';
      const created: Project = {
        name,
        path: `/tmp/projects/${name}`,
        video_count: 0,
        caption_count: 0,
        burned_count: 0,
      };
      projects.unshift(created);
      return jsonResponse({ project: created }, 201);
    }

    if (url.includes('/api/projects') && method === 'DELETE') {
      if (options.failDelete) return errorResponse(options.failDelete);
      const name = decodeURIComponent(url.slice(url.indexOf('/api/projects/') + '/api/projects/'.length));
      const index = projects.findIndex((p) => p.name === name);
      if (index >= 0) projects.splice(index, 1);
      return jsonResponse({ deleted: true, name });
    }

    return jsonResponse({});
  };
}

beforeEach(() => {
  vi.stubGlobal('fetch', fetchMock);
  fetchMock.mockClear();
  fetchMock.mockImplementation(defaultFetchImpl);
  window.localStorage.clear();
  useWorkflowStore.setState({
    activeProjectName: null,
    jobs: {},
    notifications: [],
    recentlyGeneratedVideos: [],
    recentlyScrapedCaptions: [],
    videoRunningCount: 0,
    captionJobActive: false,
    recreateJobActive: false,
    burnReadyCount: 0,
    burnSelection: { videoPaths: [], captionSource: null },
    generateJobs: [],
    uploadJobs: [],
  });
});

afterEach(() => {
  cleanup();
  while (storeUnsubscribers.length > 0) storeUnsubscribers.pop()?.();
  vi.unstubAllGlobals();
});

describe('HomePage', () => {
  it('renders project summary and quick launch cards', async () => {
    render(
      <BrowserRouter>
        <HomePage />
      </BrowserRouter>,
    );

    await waitFor(() => {
      expect(screen.getByText('quick-test')).toBeTruthy();
    });
    expect(screen.getByText('Generate Video')).toBeTruthy();
    expect(screen.getByText('Clip Video')).toBeTruthy();
    expect(screen.getByText('Scrape Captions')).toBeTruthy();
    expect(screen.getByText('Burn Captions')).toBeTruthy();
  });

  it('shows empty state when no projects exist', async () => {
    fetchMock.mockImplementationOnce(async () => jsonResponse({ projects: [] }));

    render(
      <BrowserRouter>
        <HomePage />
      </BrowserRouter>,
    );

    await waitFor(() => {
      expect(screen.getByText('No projects yet')).toBeTruthy();
    });
  });

  it('shows pipeline status when jobs are active', async () => {
    useWorkflowStore.setState({ videoRunningCount: 3 });

    render(
      <BrowserRouter>
        <HomePage />
      </BrowserRouter>,
    );

    await waitFor(() => {
      expect(screen.getByText(/3 videos generating/)).toBeTruthy();
    });
  });

  it('reloads projects when projects:changed is dispatched elsewhere', async () => {
    render(<BrowserRouter><HomePage /></BrowserRouter>);
    await waitFor(() => expect(screen.getByText('quick-test')).toBeTruthy());

    const getsBefore = callsFor('GET').length;
    act(() => {
      window.dispatchEvent(new Event('projects:changed'));
    });

    await waitFor(() => expect(callsFor('GET').length).toBeGreaterThan(getsBefore));
  });
});

describe('HomePage project creation', () => {
  it('trims the name, POSTs it, activates the new project and dispatches projects:changed', async () => {
    const onProjectsChanged = vi.fn();
    window.addEventListener('projects:changed', onProjectsChanged);
    render(<BrowserRouter><HomePage /></BrowserRouter>);
    await waitFor(() => expect(screen.getByText('quick-test')).toBeTruthy());

    const input = typeNewProjectName('  new-campaign  ');
    expect(input.value).toBe('  new-campaign  ');
    fireEvent.click(screen.getByRole('button', { name: 'Create' }));

    await waitFor(() => expect(callsFor('POST')).toHaveLength(1));
    const [url, init] = callsFor('POST')[0];
    expect(String(url)).toContain('/api/projects');
    expect(JSON.parse(String(init?.body))).toEqual({ name: 'new-campaign' });

    await waitFor(() =>
      expect(useWorkflowStore.getState().activeProjectName).toBe('new-campaign'),
    );
    await waitFor(() => expect(onProjectsChanged).toHaveBeenCalledTimes(1));
    expect(
      useWorkflowStore.getState().notifications.map((n) => `${n.type}:${n.baseMessage}`),
    ).toContain('success:Project "new-campaign" created');
    // The inline create row closes and clears once the POST succeeds.
    await waitFor(() => expect(screen.queryByPlaceholderText('Project name...')).toBeNull());

    window.removeEventListener('projects:changed', onProjectsChanged);
  });

  it('ignores a whitespace-only name and sends no POST', async () => {
    render(<BrowserRouter><HomePage /></BrowserRouter>);
    await waitFor(() => expect(screen.getByText('quick-test')).toBeTruthy());

    const input = typeNewProjectName('   ');
    // The Create button stays disabled for a blank name, so Enter is the
    // other entry point into handleCreate.
    expect((screen.getByRole('button', { name: 'Create' }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.keyDown(input, { key: 'Enter' });

    await act(async () => {
      await Promise.resolve();
    });
    expect(callsFor('POST')).toHaveLength(0);
    expect(useWorkflowStore.getState().activeProjectName).toBe('quick-test');
    expect(useWorkflowStore.getState().notifications).toHaveLength(0);
  });

  it('notifies an error and leaves the project list untouched when create fails', async () => {
    fetchMock.mockImplementation(
      statefulProjectsMock(defaultProjects, { failCreate: 'name already exists' }),
    );
    render(<BrowserRouter><HomePage /></BrowserRouter>);
    await waitFor(() => expect(screen.getByText('quick-test')).toBeTruthy());

    typeNewProjectName('quick-test');
    fireEvent.click(screen.getByRole('button', { name: 'Create' }));

    await waitFor(() => expect(callsFor('POST')).toHaveLength(1));
    await waitFor(() =>
      expect(
        useWorkflowStore.getState().notifications.map((n) => `${n.type}:${n.baseMessage}`),
      ).toContain('error:name already exists'),
    );

    expect(Object.keys(useWorkflowStore.getState().projectStats)).toEqual(['quick-test']);
    expect(useWorkflowStore.getState().activeProjectName).toBe('quick-test');
    expect(screen.queryByText('new-campaign')).toBeNull();
    expect(screen.getByText('quick-test')).toBeTruthy();
  });
});

describe('HomePage project deletion', () => {
  const secondProject: Project = {
    name: 'second one',
    path: '/tmp/projects/second one',
    video_count: 0,
    caption_count: 0,
    burned_count: 0,
  };

  async function openDeleteConfirmFor(name: string) {
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'All Projects (2)' })).toBeTruthy(),
    );
    fireEvent.click(screen.getByRole('button', { name: 'All Projects (2)' }));
    fireEvent.click(deleteButtonFor(name));
    fireEvent.click(await screen.findByRole('button', { name: 'Delete' }));
  }

  it('deletes the active project and clears activeProjectName', async () => {
    fetchMock.mockImplementation(statefulProjectsMock([...defaultProjects, secondProject]));
    useWorkflowStore.setState({ activeProjectName: 'second one' });
    const activeTimeline = watchActiveProjectName();
    render(<BrowserRouter><HomePage /></BrowserRouter>);

    await openDeleteConfirmFor('second one');

    await waitFor(() => expect(callsFor('DELETE')).toHaveLength(1));
    expect(String(callsFor('DELETE')[0][0])).toContain('/api/projects/second%20one');

    await waitFor(() => expect(activeTimeline).toContain(null));
    await waitFor(() => expect(screen.queryByText('second one')).toBeNull());
    expect(
      useWorkflowStore.getState().notifications.map((n) => `${n.type}:${n.baseMessage}`),
    ).toContain('success:Project "second one" deleted');
  });

  it('keeps activeProjectName when a different project is deleted', async () => {
    fetchMock.mockImplementation(statefulProjectsMock([...defaultProjects, secondProject]));
    useWorkflowStore.setState({ activeProjectName: 'quick-test' });
    const activeTimeline = watchActiveProjectName();
    render(<BrowserRouter><HomePage /></BrowserRouter>);

    await openDeleteConfirmFor('second one');

    await waitFor(() => expect(callsFor('DELETE')).toHaveLength(1));
    await waitFor(() => expect(screen.queryByText('second one')).toBeNull());
    expect(useWorkflowStore.getState().activeProjectName).toBe('quick-test');
    expect(activeTimeline).not.toContain(null);
  });

  it('notifies an error, keeps the list, and still closes the confirm modal when delete fails', async () => {
    fetchMock.mockImplementation(
      statefulProjectsMock([...defaultProjects, secondProject], { failDelete: 'project is busy' }),
    );
    useWorkflowStore.setState({ activeProjectName: 'quick-test' });
    const activeTimeline = watchActiveProjectName();
    render(<BrowserRouter><HomePage /></BrowserRouter>);

    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'All Projects (2)' })).toBeTruthy(),
    );
    fireEvent.click(screen.getByRole('button', { name: 'All Projects (2)' }));
    fireEvent.click(deleteButtonFor('second one'));
    expect(screen.getByText('Delete Project')).toBeTruthy();
    fireEvent.click(await screen.findByRole('button', { name: 'Delete' }));

    await waitFor(() => expect(callsFor('DELETE')).toHaveLength(1));
    await waitFor(() =>
      expect(
        useWorkflowStore.getState().notifications.map((n) => `${n.type}:${n.baseMessage}`),
      ).toContain('error:project is busy'),
    );

    // handleDelete's finally closes the confirm modal even though DELETE failed.
    await waitFor(() => expect(screen.queryByText('Delete Project')).toBeNull());

    expect(screen.getAllByText('second one')).toHaveLength(1);
    // The list stayed expanded with both rows.
    expect(screen.getByRole('button', { name: 'Hide' })).toBeTruthy();
    expect(Object.keys(useWorkflowStore.getState().projectStats).sort()).toEqual([
      'quick-test',
      'second one',
    ]);
    expect(useWorkflowStore.getState().activeProjectName).toBe('quick-test');
    expect(activeTimeline).not.toContain(null);
  });
});
