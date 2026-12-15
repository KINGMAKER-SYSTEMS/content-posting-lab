import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { BrowserRouter } from 'react-router-dom';
import { PipelinePage } from './Pipeline';
import { useWorkflowStore } from '../stores/workflowStore';

function response(body: string, status: number): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => JSON.parse(body),
    text: async () => body,
  } as Response;
}

const page = {
  integration_id: 'acct:abc',
  name: 'Test Page',
  provider: 'tiktok',
  project: null,
  drive_folder_url: null,
  drive_folder_id: null,
  email_alias: null,
  email_rule_id: null,
  fwd_destination: null,
  pipeline: 'King Maker',
};

const stages = {
  stages: [
    { status: 'New — Pending Setup', count: 1, pages: [page] },
    { status: 'In Production', count: 0, pages: [] },
    { status: 'Delivered to Poster', count: 0, pages: [] },
    { status: 'Live', count: 0, pages: [] },
    { status: 'Complete', count: 0, pages: [] },
  ],
  unassigned: [],
  total_pages: 1,
};

let setupReply: () => Response;
const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
  const url = String(input);
  if (url.includes('/setup') && init?.method === 'POST') return setupReply();
  if (url.includes('/api/pipeline/stages')) return response(JSON.stringify(stages), 200);
  return response('{}', 200);
});

beforeEach(() => {
  vi.stubGlobal('fetch', fetchMock);
  vi.stubGlobal('confirm', vi.fn(() => true));
  fetchMock.mockClear();
  window.localStorage.clear();
  useWorkflowStore.setState({ notifications: [] });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

async function clickRunSetup() {
  render(
    <BrowserRouter>
      <PipelinePage />
    </BrowserRouter>,
  );
  fireEvent.click(await screen.findByText('Run Setup', { selector: 'button' }));
}

function errorMessages(): string[] {
  return useWorkflowStore.getState().notifications.filter((n) => n.type === 'error').map((n) => n.message);
}

describe('PipelinePage runSetup', () => {
  it('survives a JSON 404 without a steps key and notifies', async () => {
    setupReply = () => response(JSON.stringify({ detail: 'Page not found' }), 404);
    await clickRunSetup();
    await waitFor(() => expect(errorMessages().some((m) => m.includes('404') && m.includes('Page not found'))).toBe(true));
    expect(screen.getByText('Page Sale Pipeline')).toBeTruthy();
    expect(screen.queryByText(/Last setup run/)).toBeNull();
  });

  it('survives a non-JSON 502 body and reports the status', async () => {
    setupReply = () => response('Bad Gateway', 502);
    await clickRunSetup();
    await waitFor(() => expect(errorMessages().some((m) => m.includes('502') && m.includes('Bad Gateway'))).toBe(true));
    expect(screen.getByText('Page Sale Pipeline')).toBeTruthy();
  });

  it('still shows the step drawer for a valid setup result', async () => {
    setupReply = () =>
      response(JSON.stringify({ integration_id: 'acct:abc', completed: true, steps: { alias: { ok: true } } }), 200);
    await clickRunSetup();
    await waitFor(() => expect(screen.getByText(/Last setup run/)).toBeTruthy());
    expect(useWorkflowStore.getState().notifications.some((n) => n.type === 'success')).toBe(true);
  });
});
