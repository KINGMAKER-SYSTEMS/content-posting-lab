import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { PipelineWorkspacePage } from './PipelineWorkspace';
import { useWorkflowStore } from '../stores/workflowStore';

function response(body: string, status: number): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => JSON.parse(body),
    text: async () => body,
  } as Response;
}

const workspaceBody = {
  page: {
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
    page_type: 'Lyric',
    notion_page_id: null,
  },
  r2: {
    configured: true,
    prefix: 'tiktok/test-page/',
    bucket: 'content-bucket',
    objects: [],
    object_count: 0,
    target: 10,
  },
  cookie_status: 'valid',
};

let workspaceReplies: Response[];
let presignReply: () => Response;
const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
  const url = String(input);
  if (url.endsWith('/upload-presign') && init?.method === 'POST') return presignReply();
  if (url.endsWith('/workspace')) {
    const next = workspaceReplies.shift();
    return (next ?? response(JSON.stringify(workspaceBody), 200));
  }
  return response('{}', 200);
});

// Minimal XMLHttpRequest stub: each instance records its method/url/body and
// lets the test drive progress, load (with a status) or a network error.
interface SentXhr {
  method: string;
  url: string;
  body: Document | XMLHttpRequestBodyInit | null;
  aborted: boolean;
  progress: (loaded: number, total: number) => void;
  succeed: (status?: number) => void;
  fail: (status: number) => void;
  networkError: () => void;
}

const sent: SentXhr[] = [];

type ProgressEventLike = { lengthComputable: boolean; loaded: number; total: number };
type ProgressFn = (e: ProgressEventLike) => void;

class StubXhr {
  status = 0;
  aborted = false;
  onload: (() => void) | null = null;
  onerror: (() => void) | null = null;
  private progressFn: ProgressFn | null = null;
  private entry: SentXhr;

  abort() {
    this.aborted = true;
    this.entry.aborted = true;
  }

  constructor() {
    const entry = {
      method: '',
      url: '',
      body: null as Document | XMLHttpRequestBodyInit | null,
      aborted: false,
      progress: (loaded: number, total: number) => {
        this.progressFn?.({ lengthComputable: true, loaded, total });
      },
    } as SentXhr;
    entry.succeed = (status = 200) => {
      this.status = status;
      this.onload?.();
    };
    entry.fail = (status) => {
      this.status = status;
      this.onload?.();
    };
    entry.networkError = () => this.onerror?.();
    this.entry = entry;
    sent.push(entry);
  }

  upload = {
    addEventListener: (_type: string, fn: ProgressFn) => {
      this.progressFn = fn;
    },
  };

  open(method: string, url: string) {
    this.entry.method = method;
    this.entry.url = url;
  }
  setRequestHeader() {}
  send(body: Document | XMLHttpRequestBodyInit | null) {
    this.entry.body = body;
  }
}

function pickFiles(...files: File[]) {
  const input = document.querySelector('input[type="file"]') as HTMLInputElement;
  fireEvent.change(input, { target: { files } });
}

function videoFile(name: string): File {
  return new File(['x'.repeat(1024)], name, { type: 'video/mp4' });
}

function errorMessages(): string[] {
  return useWorkflowStore
    .getState()
    .notifications.filter((n) => n.type === 'error')
    .map((n) => n.message);
}

function successMessages(): string[] {
  return useWorkflowStore
    .getState()
    .notifications.filter((n) => n.type === 'success')
    .map((n) => n.message);
}

function uploadButton(): HTMLButtonElement {
  return screen.getByRole('button', { name: /upload video|uploading\.\.\./i });
}

// The per-upload line is `<span>{name}</span> — {pct}%`; match on its container.
function progressLine(name: string, pct: number): HTMLElement | null {
  return screen.queryByText(
    (_, element) =>
      element?.textContent === `${name} — ${pct}%` && element.querySelector?.('span.font-mono') != null,
  );
}

function workspaceFetchCount(): number {
  return fetchMock.mock.calls.filter(([input]) => String(input).endsWith('/workspace')).length;
}

async function renderLoaded(): Promise<{ unmount: () => void }> {
  const utils = render(
    <MemoryRouter initialEntries={['/pipeline/acct%3Aabc']}>
      <PipelineWorkspacePage />
    </MemoryRouter>,
  );
  await screen.findByText('Content progress: 0 / 10');
  return utils;
}

beforeEach(() => {
  vi.stubGlobal('fetch', fetchMock);
  vi.stubGlobal('XMLHttpRequest', StubXhr);
  fetchMock.mockClear();
  sent.length = 0;
  workspaceReplies = [];
  presignReply = () => response(JSON.stringify({ url: 'https://r2.example.com/put', key: 'k' }), 200);

  useWorkflowStore.setState({ notifications: [] });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe('PipelineWorkspacePage upload flow', () => {
  it('renders the workspace and the upload control', async () => {
    await renderLoaded();
    expect(screen.getByRole('heading', { name: 'Test Page' })).toBeTruthy();
    expect(uploadButton().disabled).toBe(false);
    expect(workspaceFetchCount()).toBe(1);
  });

  it('surfaces a non-OK /upload-presign body as an error notification and sends nothing to R2', async () => {
    presignReply = () => response('R2 not configured for this page', 400);
    await renderLoaded();

    await act(async () => {
      pickFiles(videoFile('a.mp4'));
    });

    await waitFor(() => expect(errorMessages()).toContain('R2 not configured for this page'));
    expect(sent).toHaveLength(0);
    expect(workspaceFetchCount()).toBe(1); // no refresh
    expect(uploadButton().disabled).toBe(false);
    expect(successMessages()).toEqual([]);
  });

  it('falls back to a generic message when the presign body is empty', async () => {
    presignReply = () => response('', 503);
    await renderLoaded();

    await act(async () => {
      pickFiles(videoFile('a.mp4'));
    });

    await waitFor(() => expect(errorMessages()).toContain('Failed to get upload URL'));
    expect(sent).toHaveLength(0);
  });

  it('rejects with "R2 PUT failed: <status>" when the XHR PUT answers 4xx and does not refresh', async () => {
    await renderLoaded();

    await act(async () => {
      pickFiles(videoFile('a.mp4'));
      await waitFor(() => expect(sent).toHaveLength(1));
    });

    expect(sent[0].method).toBe('PUT');
    expect(sent[0].url).toBe('https://r2.example.com/put');
    await act(async () => {
      sent[0].fail(403);
    });

    await waitFor(() => expect(errorMessages()).toContain('R2 PUT failed: 403'));
    expect(workspaceFetchCount()).toBe(1); // no refresh after failure
    expect(uploadButton().disabled).toBe(false);
    expect(document.body.textContent ?? '').not.toMatch(/— \d+%/); // progress line cleared
  });

  it('rejects with a network error when xhr.onerror fires', async () => {
    await renderLoaded();

    await act(async () => {
      pickFiles(videoFile('a.mp4'));
      await waitFor(() => expect(sent).toHaveLength(1));
    });

    await act(async () => {
      sent[0].networkError();
    });

    await waitFor(() => expect(errorMessages()).toContain('R2 PUT network error'));
    expect(workspaceFetchCount()).toBe(1);
  });

  it('shows upload progress and refreshes the workspace after a successful upload', async () => {
    workspaceReplies.push(response(JSON.stringify(workspaceBody), 200));
    await renderLoaded();
    const refreshed = {
      ...workspaceBody,
      r2: {
        ...workspaceBody.r2,
        object_count: 1,
        objects: [{ key: 'tiktok/test-page/a.mp4', filename: 'a.mp4', size: 1024, last_modified: null }],
      },
    };
    workspaceReplies.push(response(JSON.stringify(refreshed), 200));

    expect(uploadButton().disabled).toBe(false);
    await act(async () => {
      pickFiles(videoFile('a.mp4'));
    });

    // While the PUT is in flight the button is disabled and the line shows progress.
    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0].body).toBeInstanceOf(File);
    expect(uploadButton().disabled).toBe(true);
    expect(screen.getByText(/Uploading\.\.\./i)).toBeTruthy();
    await act(async () => {
      sent[0].progress(512, 1024);
    });
    expect(progressLine('a.mp4', 50)).not.toBeNull();

    await act(async () => {
      sent[0].succeed(200);
    });

    await waitFor(() => expect(successMessages()).toContain('Uploaded a.mp4'));
    await screen.findByText('Content progress: 1 / 10');
    expect(workspaceFetchCount()).toBe(2);
    expect(uploadButton().disabled).toBe(false);
    expect(progressLine('a.mp4', 50)).toBeNull();
  });

  it('pins target=0 to a 0% bar instead of NaN', async () => {
    workspaceReplies.push(
      response(JSON.stringify({ ...workspaceBody, r2: { ...workspaceBody.r2, target: 0 } }), 200),
    );
    render(
      <MemoryRouter initialEntries={['/pipeline/acct%3Aabc']}>
        <PipelineWorkspacePage />
      </MemoryRouter>,
    );
    await screen.findByText('Content progress: 0 / 0');
    const bar = document.querySelector('.bg-\\[var\\(--brand-gradient\\)\\]') as HTMLElement;
    expect(bar.style.width).toBe('0%');
  });

  it('keeps the uploading state and progress of a still-running file when another finishes first', async () => {
    await renderLoaded();

    await act(async () => {
      pickFiles(videoFile('a.mp4'), videoFile('b.mp4'));
      await waitFor(() => expect(sent).toHaveLength(2));
    });
    expect(sent.map((s) => (s.body as File).name)).toEqual(['a.mp4', 'b.mp4']);

    // Both report partial progress.
    await act(async () => {
      sent[0].progress(512, 1024);
      sent[1].progress(256, 1024);
    });
    expect(uploadButton().disabled).toBe(true);

    // The first file completes: its success notification and refresh happen,
    // but b.mp4 is still in flight.
    workspaceReplies.push(response(JSON.stringify(workspaceBody), 200));
    await act(async () => {
      sent[0].succeed(200);
    });
    await waitFor(() => expect(successMessages()).toContain('Uploaded a.mp4'));
    await waitFor(() => expect(workspaceFetchCount()).toBe(2));
    expect(uploadButton().disabled).toBe(true);
    expect(screen.getByText(/Uploading\.\.\./i)).toBeTruthy();
    expect(progressLine('b.mp4', 25)).not.toBeNull();
    expect(progressLine('a.mp4', 50)).toBeNull();

    // The second file fails: its own error is reported, and only then is the
    // upload state cleared.
    await act(async () => {
      sent[1].fail(403);
    });
    await waitFor(() => expect(errorMessages()).toContain('R2 PUT failed: 403'));
    expect(uploadButton().disabled).toBe(false);
    expect(progressLine('b.mp4', 25)).toBeNull();
    expect(workspaceFetchCount()).toBe(2); // failure does not refresh again
  });

  it('keeps Upload disabled until every picked file has finished PUTting', async () => {
    await renderLoaded();
    expect(uploadButton().disabled).toBe(false);

    await act(async () => {
      pickFiles(videoFile('one.mp4'), videoFile('two.mp4'));
      await waitFor(() => expect(sent).toHaveLength(2));
    });
    for (const s of sent) {
      expect(s.method).toBe('PUT');
      expect(s.url).toBe('https://r2.example.com/put');
    }

    // Resolve only the first PUT: the second is still in flight.
    workspaceReplies.push(response(JSON.stringify(workspaceBody), 200));
    await act(async () => {
      sent[0].succeed(200);
    });
    await waitFor(() => expect(successMessages()).toContain('Uploaded one.mp4'));
    await waitFor(() => expect(workspaceFetchCount()).toBe(2));

    // The button stays disabled on "Uploading..." while two.mp4 is running.
    expect(uploadButton().disabled).toBe(true);
    expect(screen.getByText(/Uploading\.\.\./i)).toBeTruthy();
    expect(progressLine('two.mp4', 0)).not.toBeNull();

    // Resolving the last PUT clears the upload state.
    await act(async () => {
      sent[1].succeed(200);
    });
    await waitFor(() => expect(successMessages()).toContain('Uploaded two.mp4'));
    await waitFor(() => expect(uploadButton().disabled).toBe(false));
    expect(progressLine('two.mp4', 0)).toBeNull();
  });

  it('aborts an in-flight PUT on unmount', async () => {
    const { unmount } = await renderLoaded();
    expect(uploadButton().disabled).toBe(false);

    await act(async () => {
      pickFiles(videoFile('one.mp4'));
      await waitFor(() => expect(sent).toHaveLength(1));
    });
    expect(progressLine('one.mp4', 0)).not.toBeNull();

    const entry = sent[0];
    unmount();
    expect(entry.aborted).toBe(true);
  });
});
