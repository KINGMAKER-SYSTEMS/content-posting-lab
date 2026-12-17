import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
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

const PAUSED =
  'Intake is paused: the server has no intake password configured (DEFAULT_INTAKE_PASSWORD). Ask the operator to set it, then retry.';
const PICK_PIPELINE =
  'Pick Flow Stage or King Maker first — that decides who gets the verification emails';
const INTAKE_KEY = 'pipeline.intake.inflight';
const MINTED_EMAIL = 'acct-minted@risingtidesviral.com';
const TIKTOK_SIGNUP = 'https://www.tiktok.com/signup/phone-or-email/email';

const seededInflight = {
  step: 2 as const,
  emailAlias: 'acct-saved@risingtidesviral.com',
  fwdDestination: 'henry@risingtidesent.com',
  notionPageId: '0123456789abcdef0123456789abcdef',
  emailLocal: 'acct-saved',
  form: {
    account_username: 'gavin.wilder1',
    label_artist: 'Sam Barber',
    pipeline_choice: 'King Maker Tech',
    page_type: 'Lyric page',
    sounds_reference: '',
    notes: 'nightcore POV',
    poster: 'Jake Balik',
    go_live_date: '2026-04-01',
    group: 'ATLANTIC',
    group_label: 'Sam Barber (Atlantic)',
    account_type: 'TRUCK',
  },
};

const intakePayload = {
  email_alias: seededInflight.emailAlias,
  fwd_destination: seededInflight.fwdDestination,
  notion_page_id: seededInflight.notionPageId,
  account_username: 'gavin.wilder1',
  label_artist: 'Sam Barber',
  pipeline_choice: 'King Maker Tech',
  page_type: 'Lyric page',
  sounds_reference: null,
  notes: 'nightcore POV',
  poster: 'Jake Balik',
  go_live_date: '2026-04-01',
  group: 'ATLANTIC',
  group_label: 'Sam Barber (Atlantic)',
  account_type: 'TRUCK',
};

let setupReply: () => Response;
let mintReply: () => Response;
let intakeReply: () => Response;

const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
  const url = String(input);
  const method = init?.method ?? 'GET';
  if (url.includes('/api/pipeline/mint-alias') && method === 'POST') return mintReply();
  if (url.includes('/api/pipeline/intake') && method === 'POST') return intakeReply();
  if (url.includes('/setup') && method === 'POST') return setupReply();
  if (url.includes('/api/pipeline/stages')) return response(JSON.stringify(stages), 200);
  return response('{}', 200);
});

beforeEach(() => {
  setupReply = () => response('{}', 500);
  mintReply = () => response('{}', 500);
  intakeReply = () => response('{}', 500);
  vi.stubGlobal('fetch', fetchMock);
  vi.stubGlobal('confirm', vi.fn(() => true));
  vi.spyOn(window, 'open').mockImplementation(() => null);
  fetchMock.mockClear();
  window.localStorage.clear();
  useWorkflowStore.setState({ notifications: [] });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

async function clickRunSetup() {
  render(
    <BrowserRouter>
      <PipelinePage />
    </BrowserRouter>,
  );
  fireEvent.click(await screen.findByText('Run Setup', { selector: 'button' }));
}

function messages(type: 'error' | 'info' | 'success'): string[] {
  return useWorkflowStore.getState().notifications.filter((n) => n.type === type).map((n) => n.message);
}

function errorMessages(): string[] {
  return messages('error');
}

function postedBodies(fragment: string): unknown[] {
  return fetchMock.mock.calls
    .filter(([input, init]) => String(input).includes(fragment) && init?.method === 'POST')
    .map(([, init]) => JSON.parse(String(init?.body)));
}

function renderPage() {
  render(
    <BrowserRouter>
      <PipelinePage />
    </BrowserRouter>,
  );
}

async function openIntake() {
  renderPage();
  fireEvent.click(await screen.findByRole('button', { name: 'New Sale Intake' }));
  return screen.findByRole('heading', { name: /New Sale Intake/ });
}

function fieldValue(placeholder: string): string {
  return (screen.getByPlaceholderText(placeholder) as HTMLInputElement | HTMLTextAreaElement).value;
}

// React ignores clicks on a disabled button, so the empty-choice guard never
// runs from a DOM click. Call the onClick the button is holding.
function invokeOnClick(element: HTMLElement) {
  const key = Object.keys(element).find((name) => name.startsWith('__reactProps$'));
  const props = key
    ? (element as unknown as Record<string, { onClick?: () => void }>)[key]
    : undefined;
  if (!props?.onClick) throw new Error('button has no onClick');
  props.onClick();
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

describe('PipelinePage intake', () => {
  it('notifies and posts nothing when minting with no pipeline choice', async () => {
    await openIntake();
    const mint = screen.getByRole('button', { name: /Mint Email \+ Open TikTok/ });
    expect((mint as HTMLButtonElement).disabled).toBe(true);
    act(() => {
      invokeOnClick(mint);
    });
    expect(errorMessages()).toContain(PICK_PIPELINE);
    expect(postedBodies('/api/pipeline/mint-alias')).toEqual([]);
    expect(vi.mocked(window.open)).not.toHaveBeenCalled();
    expect(screen.getByRole('heading', { name: /Step 1: Mint Email/ })).toBeTruthy();
  });

  it('maps a mint-alias password refusal to the paused message and posts the mint body', async () => {
    mintReply = () => response(JSON.stringify({ detail: 'intake_password_not_configured' }), 503);
    await openIntake();
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'Flow Stage' } });
    fireEvent.change(screen.getByPlaceholderText('e.g. samb-truck-04 or warner-april-3'), {
      target: { value: 'samb-truck-04' },
    });
    fireEvent.click(screen.getByRole('button', { name: /Mint Email \+ Open TikTok/ }));
    await waitFor(() => expect(errorMessages()).toContain(PAUSED));
    expect(postedBodies('/api/pipeline/mint-alias')).toEqual([
      { pipeline: 'Flow Stage', desired_local: 'samb-truck-04' },
    ]);
    expect(vi.mocked(window.open)).not.toHaveBeenCalled();
    expect(screen.getByRole('heading', { name: /Step 1: Mint Email/ })).toBeTruthy();
    expect(screen.queryByText(/clipboard blocked/)).toBeNull();
  });

  it('shows the raw mint-alias body when the failure is not JSON', async () => {
    mintReply = () => response('upstream unavailable', 502);
    await openIntake();
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'King Maker Tech' } });
    fireEvent.click(screen.getByRole('button', { name: /Mint Email \+ Open TikTok/ }));
    await waitFor(() => expect(errorMessages()).toContain('upstream unavailable'));
    expect(errorMessages().some((m) => m.includes('Intake is paused'))).toBe(false);
    expect(postedBodies('/api/pipeline/mint-alias')).toEqual([
      { pipeline: 'King Maker Tech', desired_local: null },
    ]);
    expect(screen.getByRole('heading', { name: /Step 1: Mint Email/ })).toBeTruthy();
  });

  it('keeps a minted alias when the clipboard is blocked and saves step 2', async () => {
    mintReply = () =>
      response(
        JSON.stringify({
          alias: MINTED_EMAIL,
          destination: 'henry@risingtidesent.com',
          notion_page_id: 'abcdef0123456789abcdef0123456789',
        }),
        200,
      );
    const writeText = vi.fn().mockRejectedValue(new DOMException('denied', 'NotAllowedError'));
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } });
    await openIntake();
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'Flow Stage' } });
    fireEvent.click(screen.getByRole('button', { name: /Mint Email \+ Open TikTok/ }));
    await waitFor(() =>
      expect(messages('info')).toContain(`Email: ${MINTED_EMAIL} (copy manually — clipboard blocked)`),
    );
    expect(errorMessages()).toEqual([]);
    expect(writeText).toHaveBeenCalledWith(MINTED_EMAIL);
    expect(vi.mocked(window.open)).toHaveBeenCalledWith(TIKTOK_SIGNUP, '_blank', 'noopener,noreferrer');
    expect(screen.getByRole('heading', { name: /Step 2: Page Details/ })).toBeTruthy();
    expect(screen.getAllByText(MINTED_EMAIL).length).toBeGreaterThan(0);
    expect(postedBodies('/api/pipeline/mint-alias')).toEqual([
      { pipeline: 'Flow Stage', desired_local: null },
    ]);

    await waitFor(() => {
      const saved = JSON.parse(window.localStorage.getItem(INTAKE_KEY) || 'null') as {
        step: number;
        emailAlias: string;
        fwdDestination: string;
        notionPageId: string;
        form: { pipeline_choice: string };
      };
      expect(saved.step).toBe(2);
      expect(saved.emailAlias).toBe(MINTED_EMAIL);
      expect(saved.fwdDestination).toBe('henry@risingtidesent.com');
      expect(saved.notionPageId).toBe('abcdef0123456789abcdef0123456789');
      expect(saved.form.pipeline_choice).toBe('Flow Stage');
    });

    cleanup();
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'New Sale Intake' }));
    expect(await screen.findByRole('heading', { name: /Step 2: Page Details/ })).toBeTruthy();
    expect(screen.getByText(/Resuming in-progress intake/)).toBeTruthy();
    expect(screen.getAllByText(MINTED_EMAIL).length).toBeGreaterThan(0);
    expect(screen.getByText(/Notion row created/)).toBeTruthy();
  });

  it('reopens a seeded step-2 intake and posts its fields when intake is paused', async () => {
    intakeReply = () => response(JSON.stringify({ detail: 'intake_password_not_configured' }), 503);
    window.localStorage.setItem(INTAKE_KEY, JSON.stringify(seededInflight));
    await openIntake();
    expect(screen.getByRole('heading', { name: /Step 2: Page Details/ })).toBeTruthy();
    expect(screen.getByText(/Resuming in-progress intake/)).toBeTruthy();
    expect(screen.getAllByText(seededInflight.emailAlias).length).toBeGreaterThan(0);
    expect(screen.getByText(/Notion row created/)).toBeTruthy();
    expect(fieldValue('e.g. gavin.wilder1')).toBe('gavin.wilder1');
    expect(fieldValue('e.g. Sam Barber')).toBe('Sam Barber');
    expect(fieldValue('https://...')).toBe('');
    expect(fieldValue('e.g. "nightcore POV page, truck variant, see https://example.com"')).toBe('nightcore POV');
    expect(fieldValue('e.g. Jake Balik')).toBe('Jake Balik');
    expect((screen.getByDisplayValue('2026-04-01') as HTMLInputElement).value).toBe('2026-04-01');
    const selected = (screen.getAllByRole('combobox') as HTMLSelectElement[]).map((node) => node.value);
    expect(selected).toEqual(['King Maker Tech', 'Lyric page', 'ATLANTIC', 'TRUCK', 'Sam Barber (Atlantic)']);

    fireEvent.click(screen.getByRole('button', { name: 'Submit Intake' }));
    await waitFor(() => expect(errorMessages()).toContain(PAUSED));
    expect(postedBodies('/api/pipeline/intake')).toEqual([intakePayload]);
    expect(screen.getByRole('heading', { name: /Step 2: Page Details/ })).toBeTruthy();
    expect(window.localStorage.getItem(INTAKE_KEY)).toBeTruthy();
  });

  it('shows the raw intake body when the failure is not JSON', async () => {
    intakeReply = () => response('intake upstream unavailable', 502);
    window.localStorage.setItem(INTAKE_KEY, JSON.stringify(seededInflight));
    await openIntake();
    fireEvent.click(screen.getByRole('button', { name: 'Submit Intake' }));
    await waitFor(() => expect(errorMessages()).toContain('intake upstream unavailable'));
    expect(errorMessages().some((m) => m.includes('Intake is paused'))).toBe(false);
    expect(postedBodies('/api/pipeline/intake')).toEqual([intakePayload]);
    expect(screen.getByRole('heading', { name: /Step 2: Page Details/ })).toBeTruthy();
  });
});
