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

describe('PipelinePage inflight intake draft', () => {
  it('ignores a malformed stored draft and still renders the intake form', async () => {
    window.localStorage.setItem(
      'pipeline.intake.inflight',
      JSON.stringify({ step: 2, form: {} }),
    );
    render(
      <BrowserRouter>
        <PipelinePage />
      </BrowserRouter>,
    );
    fireEvent.click(await screen.findByText('New Sale Intake', { selector: 'button' }));
    await waitFor(() => {
      expect(screen.getByText(/Step 1: Mint Email/)).toBeTruthy();
    });
    expect(screen.getByText('🔑 Mint Email + Open TikTok', { selector: 'button' })).toBeTruthy();
    expect(errorMessages()).toEqual([]);
  });

  it('ignores a draft whose form fields are not strings', async () => {
    window.localStorage.setItem(
      'pipeline.intake.inflight',
      JSON.stringify({
        step: 2,
        form: { account_username: null, label_artist: 5, notes: {} },
      }),
    );
    render(
      <BrowserRouter>
        <PipelinePage />
      </BrowserRouter>,
    );
    fireEvent.click(await screen.findByText('New Sale Intake', { selector: 'button' }));
    await waitFor(() => {
      expect(screen.getByText(/Step 1: Mint Email/)).toBeTruthy();
    });
    expect(screen.getByText('🔑 Mint Email + Open TikTok', { selector: 'button' })).toBeTruthy();
    expect(errorMessages()).toEqual([]);
  });

  it('restores a well-formed step 2 draft', async () => {
    window.localStorage.setItem(
      'pipeline.intake.inflight',
      JSON.stringify({
        step: 2,
        emailAlias: null,
        fwdDestination: null,
        notionPageId: null,
        emailLocal: '',
        form: {
          account_username: 'saved.handle',
          label_artist: '',
          pipeline_choice: 'Flow Stage',
          page_type: '',
          sounds_reference: '',
          notes: '',
          poster: '',
          go_live_date: '',
          group: '',
          group_label: '',
          account_type: '',
        },
      }),
    );
    render(
      <BrowserRouter>
        <PipelinePage />
      </BrowserRouter>,
    );
    fireEvent.click(await screen.findByText('New Sale Intake', { selector: 'button' }));
    const input = screen.getByPlaceholderText('e.g. gavin.wilder1') as HTMLInputElement;
    await waitFor(() => expect(input.value).toBe('saved.handle'));
    const submit = screen.getByText('Submit Intake', { selector: 'button' }) as HTMLButtonElement;
    expect(submit.disabled).toBe(false);
  });
});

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
