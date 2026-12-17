import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MiniApp } from './MiniApp';

const TELEGRAM_LINK_HINT = /Open this from your Telegram client/;
const DETAIL = 'Request queue is unavailable. Try again.';

function jsonResponse(data: unknown, status = 200): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => data,
    text: async () => JSON.stringify(data),
  } as Response;
}

const me = {
  poster_id: 'poster-1',
  name: 'Jordan',
  page_count: 2,
  pages: [
    { integration_id: 'acct:aaa', name: 'Alpha Page', project: 'alpha', provider: null, status: 'active' },
    { integration_id: 'acct:bbb', name: 'Beta Page', project: 'beta', provider: null, status: 'active' },
  ],
};

interface FetchCall {
  url: string;
  method: string;
  headers: Headers;
  body: unknown;
}

let calls: FetchCall[];
let meStatus: number;
let postStatus: number;
let postBody: unknown;

const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
  const url = String(input);
  const method = init?.method || 'GET';
  calls.push({
    url,
    method,
    headers: new Headers(init?.headers),
    body: init?.body ? JSON.parse(String(init.body)) : null,
  });
  if (url.endsWith('/api/miniapp/me')) {
    return jsonResponse(meStatus === 200 ? me : { detail: 'Telegram account not linked' }, meStatus);
  }
  if (url.endsWith('/api/miniapp/videos')) return jsonResponse({ videos: [] });
  if (url.endsWith('/api/miniapp/requests') && method === 'GET') return jsonResponse({ requests: [] });
  if (url.endsWith('/api/miniapp/requests') && method === 'POST') return jsonResponse(postBody, postStatus);
  throw new Error(`unexpected fetch ${method} ${url}`);
});

function setUrl(search: string) {
  window.history.replaceState(null, '', search);
}

function setTelegram(initData?: string) {
  const w = window as { Telegram?: unknown };
  if (!initData) {
    delete w.Telegram;
    return;
  }
  w.Telegram = { WebApp: { initData, ready: vi.fn(), expand: vi.fn() } };
}

async function openRequestForm(): Promise<HTMLTextAreaElement> {
  render(<MiniApp />);
  // The header shows the poster name once the initial load has finished.
  await screen.findByText('Jordan');
  fireEvent.click(screen.getByRole('button', { name: 'Requests' }));
  return screen.getByPlaceholderText(/Need 5 more lyric videos/) as HTMLTextAreaElement;
}

function sendButton(): HTMLButtonElement {
  return screen.getByRole('button', { name: 'Send request' }) as HTMLButtonElement;
}

beforeEach(() => {
  calls = [];
  meStatus = 200;
  postStatus = 500;
  postBody = { detail: DETAIL };
  vi.stubGlobal('fetch', fetchMock);
  setTelegram(undefined);
  setUrl('/?dev=poster-1');
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  setTelegram(undefined);
});

describe('MiniApp request form', () => {
  it('keeps the typed request and the form when the POST fails, showing the server detail inline', async () => {
    const textarea = await openRequestForm();
    fireEvent.change(textarea, { target: { value: 'Need 5 more lyric videos' } });
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'acct:bbb' } });
    fireEvent.click(sendButton());

    const alert = await screen.findByRole('alert');
    expect(alert.textContent).toBe(DETAIL);

    // The typed text, the page choice, the form and both tabs survive.
    expect(textarea.value).toBe('Need 5 more lyric videos');
    expect((screen.getByRole('combobox') as HTMLSelectElement).value).toBe('acct:bbb');
    expect(screen.getByText('Request more content')).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Content' })).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Requests' })).toBeTruthy();
    expect(sendButton().disabled).toBe(false);

    // A transient submit failure is never presented as a broken Telegram link.
    expect(screen.queryByText(TELEGRAM_LINK_HINT)).toBeNull();

    const posts = calls.filter((c) => c.method === 'POST');
    expect(posts).toHaveLength(1);
    expect(posts[0].url.endsWith('/api/miniapp/requests')).toBe(true);
    expect(posts[0].body).toEqual({ text: 'Need 5 more lyric videos', page_id: 'acct:bbb' });
    expect(posts[0].headers.get('X-Dev-Poster-Id')).toBe('poster-1');
  });

  it('clears the inline error on the next attempt', async () => {
    const textarea = await openRequestForm();
    fireEvent.change(textarea, { target: { value: 'first try' } });
    fireEvent.click(sendButton());
    await screen.findByRole('alert');

    postStatus = 201;
    postBody = {
      id: 'req-1',
      text: 'first try',
      page_name: null,
      status: 'queued',
      created_at: '2026-12-16T00:00:00Z',
      agent_note: null,
    };
    fireEvent.click(sendButton());
    await waitFor(() => expect(screen.queryByRole('alert')).toBeNull());
    expect(textarea.value).toBe('');
    expect(calls.filter((c) => c.method === 'POST')).toHaveLength(2);
  });

  it('still shows the fatal Telegram-link screen when the initial load fails', async () => {
    meStatus = 401;
    render(<MiniApp />);

    expect((await screen.findByText('Telegram account not linked')).textContent).toBe('Telegram account not linked');
    expect(screen.getByText(TELEGRAM_LINK_HINT)).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'Requests' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Send request' })).toBeNull();
  });
});

describe('MiniApp auth headers', () => {
  it('come from window.Telegram.WebApp.initData when present, even with ?dev= in the URL', async () => {
    setTelegram('tg-init-data-signed');
    setUrl('/?dev=poster-1');
    render(<MiniApp />);
    await screen.findByText('Jordan');

    const get = calls.find((c) => c.url.endsWith('/api/miniapp/me'));
    expect(get?.headers.get('X-Telegram-Init-Data')).toBe('tg-init-data-signed');
    expect(get?.headers.get('X-Dev-Poster-Id')).toBeNull();
    expect(calls.length).toBeGreaterThan(0);
    for (const c of calls) {
      expect(c.headers.get('X-Dev-Poster-Id')).toBeNull();
    }
  });

  it('come from the ?dev= query param when Telegram initData is absent', async () => {
    setTelegram(undefined);
    setUrl('/?dev=poster-7');
    render(<MiniApp />);
    await screen.findByText('Jordan');

    const get = calls.find((c) => c.url.endsWith('/api/miniapp/me'));
    expect(get?.headers.get('X-Dev-Poster-Id')).toBe('poster-7');
    expect(get?.headers.get('X-Telegram-Init-Data')).toBeNull();
  });
});
