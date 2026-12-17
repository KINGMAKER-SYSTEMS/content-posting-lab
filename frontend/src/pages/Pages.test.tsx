import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { PagesPage } from './Pages';
import { useWorkflowStore } from '../stores/workflowStore';

// Page ids are free-form strings, so both URLs Pages.tsx builds must escape them.
const PAGE_ID = 'page/one & two';
const ENCODED_PAGE_ID = encodeURIComponent(PAGE_ID);

const pagesList = [
  {
    pageId: PAGE_ID,
    handle: 'river.tides',
    project: 'river-library',
    group: null,
    groupLabel: null,
    contentNiche: null,
    posterName: null,
    status: null,
    counts: { clips: 1, captions: 0, burned: 0 },
  },
];

const projectsList = [
  { name: 'river-library', video_count: 1 },
  { name: 'ocean-library', video_count: 0 },
];

// `page` is overridden when a test needs a second page in the rail.
function pageContent(
  project: string | null,
  clips: typeof pageContentClips = pageContentClips,
  page: typeof pagesList[number] = pagesList[0],
) {
  return {
    page: { ...page, project },
    clips,
    captions: [],
    counts: { clips: clips.length, captions: 0, burned: 0 },
    ...(project ? {} : { note: 'no_project_assigned' }),
  };
}

const pageContentClips = [
  {
    path: '/projects/river-library/videos/clip-a.mp4',
    name: 'clip-a.mp4',
    folder: 'videos',
    created: null,
    url: '/projects/river-library/videos/clip-a.mp4',
  },
];

function jsonResponse(data: unknown, status = 200): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => data,
    text: async () => (typeof data === 'string' ? data : JSON.stringify(data)),
  } as Response;
}

function errorResponse(status: number, body: string): Response {
  return { ok: false, status, json: async () => ({}), text: async () => body } as Response;
}

type RouteHandler = (init?: RequestInit) => Response;

// Default stub: every route answers OK. Tests override individual routes.
const routes: Record<string, RouteHandler> = {};

const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
  const url = String(input);
  const method = init?.method || 'GET';
  const key = `${method} ${url}`;

  if (key in routes) return routes[key](init);

  if (url === '/api/pages/' && method === 'GET') return jsonResponse({ pages: pagesList });
  if (url === '/api/projects' && method === 'GET') return jsonResponse({ projects: projectsList });
  if (url === `/api/pages/${ENCODED_PAGE_ID}/content` && method === 'GET') {
    return jsonResponse(pageContent('river-library'));
  }
  return jsonResponse({});
});

function postCalls(urlPart: string) {
  return fetchMock.mock.calls.filter(
    ([input, init]) => String(input).includes(urlPart) && (init?.method || 'GET') === 'POST',
  );
}

function notifications() {
  return useWorkflowStore.getState().notifications.map((n) => ({ type: n.type, message: n.message }));
}

function errorNotification() {
  return notifications().find((n) => n.type === 'error');
}

async function renderAndSelectPage() {
  render(<PagesPage />);
  fireEvent.click(await screen.findByText('river.tides'));
  await screen.findByText('Library');
}

beforeEach(() => {
  for (const key of Object.keys(routes)) delete routes[key];
  vi.stubGlobal('fetch', fetchMock);
  fetchMock.mockClear();
  useWorkflowStore.setState({ notifications: [] });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe('PagesPage', () => {
  it('escapes the page id in the content URL', async () => {
    await renderAndSelectPage();

    expect(fetchMock.mock.calls.some(([input]) => String(input) === `/api/pages/${ENCODED_PAGE_ID}/content`)).toBe(true);
    expect(fetchMock.mock.calls.some(([input]) => String(input) === `/api/pages/${PAGE_ID}/content`)).toBe(false);
  });

  it('sends { project: null } when "none (page goes dark)" is chosen', async () => {
    let sentBody: unknown;
    routes[`POST /api/pages/${ENCODED_PAGE_ID}/project`] = (init) => {
      sentBody = JSON.parse(String(init?.body));
      return jsonResponse({ ok: true });
    };
    await renderAndSelectPage();

    fireEvent.change(screen.getByRole('combobox', { name: /Library/ }), { target: { value: '' } });

    await waitFor(() => expect(sentBody).toEqual({ project: null }));
    expect(postCalls('/project')[0]?.[0]).toBe(`/api/pages/${ENCODED_PAGE_ID}/project`);
  });

  it('notifies an error and does not report a switch when assigning the library fails', async () => {
    routes[`POST /api/pages/${ENCODED_PAGE_ID}/project`] = () => errorResponse(500, 'library is pinned');
    await renderAndSelectPage();
    const contentCallsBefore = fetchMock.mock.calls.filter(([input]) => String(input).endsWith('/content')).length;

    fireEvent.change(screen.getByRole('combobox', { name: /Library/ }), { target: { value: 'ocean-library' } });

    await waitFor(() => expect(errorNotification()?.message).toBe('library is pinned'));
    expect(notifications().some((n) => n.type === 'success' && /Library switched/.test(n.message))).toBe(false);
    // The reloads run only on success, so a refused assignment must not refetch.
    expect(fetchMock.mock.calls.filter(([input]) => String(input).endsWith('/content')).length).toBe(contentCallsBefore);
  });

  it('notifies an error and re-enables the move select when moving a clip fails', async () => {
    routes[`POST /api/pages/${ENCODED_PAGE_ID}/clips/move`] = () => errorResponse(500, 'destination full');
    await renderAndSelectPage();

    const moveSelect = screen.getByRole('option', { name: 'Move to…' }).closest('select') as HTMLSelectElement;
    expect(moveSelect.disabled).toBe(false);
    fireEvent.change(moveSelect, { target: { value: 'ocean-library' } });

    await waitFor(() => expect(errorNotification()?.message).toBe('destination full'));
    expect(notifications().some((n) => n.type === 'success' && /Moved/.test(n.message))).toBe(false);
    expect(postCalls('/clips/move')[0]?.[0]).toBe(`/api/pages/${ENCODED_PAGE_ID}/clips/move`);

    // `finally` clears movingClip, so the select is usable again (and reads "Move to…", not "Moving…").
    await waitFor(() => expect(moveSelect.disabled).toBe(false));
    expect(screen.queryByRole('option', { name: 'Moving…' })).toBeNull();
    expect(screen.getByRole('option', { name: 'Move to…' })).toBeTruthy();
  });

  it('sets the error banner and clears the previous content when loadContent fails', async () => {
    await renderAndSelectPage();
    expect(screen.getByText('clip-a.mp4')).toBeTruthy();
    expect(screen.queryByText('content store offline')).toBeNull();
    routes[`GET /api/pages/${ENCODED_PAGE_ID}/content`] = () => errorResponse(500, 'content store offline');

    // The library select reloads the page content after a successful assignment.
    routes[`POST /api/pages/${ENCODED_PAGE_ID}/project`] = () => jsonResponse({ ok: true });
    fireEvent.change(screen.getByRole('combobox', { name: /Library/ }), { target: { value: 'ocean-library' } });

    // The banner shows the server's own error text...
    await waitFor(() => expect(screen.getByText('content store offline')).toBeTruthy());
    // ...and the failed reload clears the previous page's content rather than leaving it stale.
    expect(screen.queryByText('clip-a.mp4')).toBeNull();
    expect(screen.queryByRole('combobox', { name: /Library/ })).toBeNull();
  });

  it('clears the error banner when a later load succeeds', async () => {
    // After a failed load the content panel is gone, so the next load is another page's.
    const OTHER_ID = 'harbor.lights';
    const otherPage = { ...pagesList[0], pageId: OTHER_ID, handle: OTHER_ID, project: 'ocean-library' };
    routes['GET /api/pages/'] = () => jsonResponse({ pages: [...pagesList, otherPage] });
    routes[`GET /api/pages/${ENCODED_PAGE_ID}/content`] = () => errorResponse(500, 'content store offline');
    routes[`GET /api/pages/${OTHER_ID}/content`] = () => jsonResponse(pageContent('ocean-library', [], otherPage));

    render(<PagesPage />);
    const rail = () => within(screen.getByRole('complementary'));
    fireEvent.click(await screen.findByText('river.tides'));
    await waitFor(() => expect(screen.getByText('content store offline')).toBeTruthy());

    // Every load starts by clearing the banner, so a healthy page shows no stale error.
    fireEvent.click(rail().getByText(OTHER_ID));
    await waitFor(() => expect(screen.getByText('This library is empty.')).toBeTruthy());
    expect(screen.queryByText('content store offline')).toBeNull();

    // Once the route is healthy again, the first page reloads clean.
    routes[`GET /api/pages/${ENCODED_PAGE_ID}/content`] = () => jsonResponse(pageContent('river-library'));
    fireEvent.click(rail().getByText('river.tides'));
    await waitFor(() => expect(screen.getByText('clip-a.mp4')).toBeTruthy());
    expect(screen.queryByText('content store offline')).toBeNull();
  });
});
