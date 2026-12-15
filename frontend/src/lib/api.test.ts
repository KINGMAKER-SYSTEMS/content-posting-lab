import { afterEach, describe, expect, it, vi } from 'vitest';

async function loadApi(key: string | undefined) {
  vi.resetModules();
  vi.stubEnv('VITE_APP_API_KEY', key ?? '');
  return import('./api');
}

afterEach(() => {
  vi.unstubAllEnvs();
});

describe('withApiKey', () => {
  it('adds x-api-key and keeps the rest of the request', async () => {
    const { withApiKey } = await loadApi('k-test');
    const init = withApiKey({
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: '{"a":1}',
    });
    const headers = new Headers(init.headers);
    expect(headers.get('x-api-key')).toBe('k-test');
    expect(headers.get('content-type')).toBe('application/json');
    expect(init.method).toBe('POST');
    expect(init.body).toBe('{"a":1}');
  });

  it('works with no init', async () => {
    const { withApiKey } = await loadApi('k-test');
    expect(new Headers(withApiKey().headers).get('x-api-key')).toBe('k-test');
  });

  it('does not override an explicit x-api-key', async () => {
    const { withApiKey } = await loadApi('k-test');
    const init = withApiKey({ headers: { 'x-api-key': 'explicit' } });
    expect(new Headers(init.headers).get('x-api-key')).toBe('explicit');
  });

  it('sends no header when no key is configured', async () => {
    const { withApiKey } = await loadApi(undefined);
    expect(new Headers(withApiKey({ method: 'GET' }).headers).has('x-api-key')).toBe(false);
  });
});

describe('fetchApiResponse', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('authenticates split-origin requests without consuming responses or changing init', async () => {
    vi.stubEnv('VITE_API_URL', 'https://lab.example/');
    const { fetchApiResponse } = await loadApi('k-test');
    const response = new Response('stream data', { status: 202 });
    const fetch = vi.fn().mockResolvedValue(response);
    vi.stubGlobal('fetch', fetch);
    const body = new FormData();
    body.append('file', 'contents');
    const controller = new AbortController();
    const init = { method: 'POST', body, signal: controller.signal, headers: new Headers({ Accept: 'text/plain' }) };
    expect(await fetchApiResponse('/api/clipper/upload', init)).toBe(response);
    const [url, sent] = fetch.mock.calls[0];
    expect(url).toBe('https://lab.example/api/clipper/upload');
    expect(sent.body).toBe(body);
    expect(sent.signal).toBe(controller.signal);
    expect(sent.method).toBe('POST');
    expect(sent.headers.get('x-api-key')).toBe('k-test');
    expect(sent.headers.get('accept')).toBe('text/plain');
    expect(sent.headers.has('content-type')).toBe(false);
    expect(init.headers.has('x-api-key')).toBe(false);
    expect(response.bodyUsed).toBe(false);
  });

  it('keeps non-JSON errors available and supports unkeyed local installs', async () => {
    vi.stubEnv('VITE_API_URL', '');
    const { fetchApiResponse } = await loadApi(undefined);
    const response = new Response('unavailable', { status: 503 });
    const fetch = vi.fn().mockResolvedValue(response);
    vi.stubGlobal('fetch', fetch);
    const result = await fetchApiResponse('/api/projects');
    expect(fetch.mock.calls[0][0]).toBe('/api/projects');
    expect(fetch.mock.calls[0][1].headers.has('x-api-key')).toBe(false);
    expect(result.status).toBe(503);
    expect(await result.text()).toBe('unavailable');
  });
});

describe('wsUrl', () => {
  it.each(['https://lab.example/', 'http://lab.example', ''])('authenticates sockets with base %s', async (base) => {
    vi.stubEnv('VITE_API_URL', base);
    const key = 'secret+&=?/秘密';
    const { wsUrl } = await loadApi(key);
    const url = new URL(wsUrl('/api/captions/ws/job?existing=1'));
    expect(url.searchParams.get('api_key')).toBe(key);
    expect(url.searchParams.get('existing')).toBe('1');
    expect(url.pathname).toBe('/api/captions/ws/job');
    expect(url.protocol).toBe(base.startsWith('https:') ? 'wss:' : window.location.protocol === 'https:' && !base ? 'wss:' : 'ws:');
    expect(url.host).toBe(base ? 'lab.example' : window.location.host);
  });

  it('keeps unkeyed URLs unchanged', async () => {
    vi.stubEnv('VITE_API_URL', 'https://lab.example');
    const { wsUrl } = await loadApi(undefined);
    expect(wsUrl('/api/recreate/ws/job')).toBe('wss://lab.example/api/recreate/ws/job');
  });
});
