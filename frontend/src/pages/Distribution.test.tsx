import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

// Node 26 exposes a global localStorage getter that returns undefined unless
// --localstorage-file is set, and that getter wins over jsdom. The workflow
// store reads localStorage while this module loads.
vi.hoisted(() => {
  const memory = new Map<string, string>();
  const storage = {
    getItem: (key: string) => (memory.has(key) ? memory.get(key)! : null),
    setItem: (key: string, value: string) => { memory.set(key, String(value)); },
    removeItem: (key: string) => { memory.delete(key); },
    clear: () => { memory.clear(); },
    key: (index: number) => Array.from(memory.keys())[index] ?? null,
    get length() { return memory.size; },
  };
  const install = (target: object) => {
    try {
      const current = (target as { localStorage?: { getItem?: unknown } }).localStorage;
      if (typeof current?.getItem === 'function') return;
    } catch {
      // The Node getter warns and yields undefined; replace it.
    }
    Object.defineProperty(target, 'localStorage', { configurable: true, writable: true, value: storage });
  };
  install(globalThis);
  if (typeof window !== 'undefined') install(window);
});

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import type { RosterPage } from '@/types/api';
import { useWorkflowStore } from '@/stores/workflowStore';
import { DistributionPage, buildUploadSubmitRequest } from './Distribution';

// The Uploads form hands these strings straight to POST /api/upload/submit.
// The backend `SubmitRequest` (routers/upload.py) and the stored record-shape
// check (services/upload.py) both depend on this normalisation: Pydantic's
// `schedule_day: int | None` rejects a non-numeric string, and the stored row
// requires `type(schedule_day) is int` or null; an empty sound or schedule
// must be null rather than ''.

const uploadTarget = { name: 'linked' } as RosterPage;

type Args = Parameters<typeof buildUploadSubmitRequest>[0];

function build(overrides: Partial<Args> = {}) {
  return buildUploadSubmitRequest({
    videoPath: '/tmp/clip.mp4',
    uploadTarget,
    uploadDesc: 'a caption',
    uploadHashtags: '',
    uploadSound: '',
    uploadSchedule: '',
    uploadScheduleDay: '',
    uploadStealth: true,
    ...overrides,
  });
}

describe('buildUploadSubmitRequest', () => {
  it('splits hashtags on commas, trims each one and drops blank entries', () => {
    expect(build({ uploadHashtags: '#a, ,#b' }).hashtags).toEqual(['#a', '#b']);
    expect(build({ uploadHashtags: ' #a ,, #b ,,' }).hashtags).toEqual(['#a', '#b']);
    expect(build({ uploadHashtags: '   ' }).hashtags).toEqual([]);
  });

  it('turns a blank sound and schedule into null, never an empty string', () => {
    const request = build({ uploadSound: '', uploadSchedule: '' });

    expect(request.sound_name).toBeNull();
    expect(request.schedule_time).toBeNull();

    const blank = build({ uploadSound: '   ', uploadSchedule: '   ' });

    expect(blank.sound_name).toBeNull();
    expect(blank.schedule_time).toBeNull();
  });

  it('trims a present sound name and schedule time', () => {
    const request = build({ uploadSound: '  original sound  ', uploadSchedule: ' 18:30 ' });

    expect(request.sound_name).toBe('original sound');
    expect(request.schedule_time).toBe('18:30');
  });

  it('sends schedule_day as a number or null, never the raw string', () => {
    expect(build({ uploadScheduleDay: '12' }).schedule_day).toBe(12);
    expect(build({ uploadScheduleDay: ' 12 ' }).schedule_day).toBe(12);
    expect(build({ uploadScheduleDay: '' }).schedule_day).toBeNull();
    expect(build({ uploadScheduleDay: '   ' }).schedule_day).toBeNull();

    const stored = build({ uploadScheduleDay: '12' }).schedule_day;
    expect(typeof stored === 'number').toBe(true);
  });

  it('carries the remaining fields through unchanged', () => {
    expect(build({ uploadStealth: false })).toEqual({
      video_path: '/tmp/clip.mp4',
      account_name: 'linked',
      description: 'a caption',
      hashtags: [],
      sound_name: null,
      schedule_time: null,
      schedule_day: null,
      stealth: false,
      headless: true,
    });
  });
});

// submitUpload lives inside DistributionPage. A non-OK /api/upload/submit must
// leave the filled form open and notify body.detail (or 'Upload unavailable'
// when the body has none). The success path clears every field and closes it.

const linkedPage: RosterPage = {
  integration_id: 'page-linked',
  name: 'linked',
  provider: 'tiktok',
  project: null,
  drive_folder_url: null,
  drive_folder_id: null,
  email_alias: null,
  email_rule_id: null,
  fwd_destination: null,
  signup_email: null,
  added_at: '2026-12-16T00:00:00',
  updated_at: '2026-12-16T00:00:00',
};

const filled = {
  videoPath: 'projects/demo/burned/batch_001/video.mp4',
  uploadDesc: 'a caption',
  uploadHashtags: '#a, ,#b',
  uploadSound: '  original sound  ',
  uploadSchedule: ' 18:30 ',
  uploadScheduleDay: '12',
  uploadStealth: false,
};

function jsonResponse(data: unknown, status = 200): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => data,
    text: async () => JSON.stringify(data),
  } as Response;
}

let submitResponse: Response = jsonResponse({ detail: 'queue writer unavailable' }, 503);

function installFetch() {
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    if (url.includes('/api/upload/submit')) return submitResponse;
    if (url.includes('/api/upload/jobs')) {
      return jsonResponse({
        jobs: [],
        stats: {
          queued: 0, uploading: 0, held: 0, completed: 0, failed: 0, cancelled: 0,
          active_job_id: null, queue_running: false,
        },
      });
    }
    if (url.includes('/api/upload/cookies')) {
      return jsonResponse({
        cookies: [{ account: 'linked', path: '/tmp/linked.json', status: 'valid', cookie_count: 1, modified: null }],
      });
    }
    if (url.includes('/api/telegram/status')) {
      return jsonResponse({
        bot_configured: false,
        bot_running: false,
        bot_username: null,
        poster_count: 0,
        notion_configured: false,
        campaign_hub_configured: false,
      });
    }
    if (url.includes('/api/telegram/posters')) return jsonResponse([]);
    if (url.includes('/api/telegram/sounds/sync')) return jsonResponse({});
    if (url.includes('/api/telegram/sounds')) return jsonResponse([]);
    if (url.includes('/api/roster/sync')) return jsonResponse({ pages: [linkedPage], added: 0, removed: 0 });
    if (url.includes('/api/roster/')) return jsonResponse({ pages: [linkedPage] });
    if (url.includes('/api/email/status')) return jsonResponse({ configured: false, domain: null });
    return jsonResponse({});
  }));
}

function clearNotifications() {
  for (const note of useWorkflowStore.getState().notifications) {
    if (note.timerId) clearTimeout(note.timerId);
  }
  useWorkflowStore.setState({ notifications: [], uploadJobs: [], uploadStats: null, rosterPages: [] });
}

beforeEach(() => {
  submitResponse = jsonResponse({ detail: 'queue writer unavailable' }, 503);
  clearNotifications();
  installFetch();
});

afterEach(() => {
  cleanup();
  clearNotifications();
  vi.unstubAllGlobals();
});

function expectedSubmitBody() {
  return buildUploadSubmitRequest({
    videoPath: filled.videoPath,
    uploadTarget: linkedPage,
    uploadDesc: filled.uploadDesc,
    uploadHashtags: filled.uploadHashtags,
    uploadSound: filled.uploadSound,
    uploadSchedule: filled.uploadSchedule,
    uploadScheduleDay: filled.uploadScheduleDay,
    uploadStealth: filled.uploadStealth,
  });
}

async function fillAndQueueUpload() {
  render(
    <MemoryRouter initialEntries={['/distribute']}>
      <DistributionPage />
    </MemoryRouter>,
  );
  fireEvent.click(await screen.findByRole('button', { name: 'Upload' }));
  const heading = await screen.findByRole('heading', { name: 'Upload to linked' });
  const card = heading.parentElement?.parentElement;
  if (!card) throw new Error('upload form did not mount');
  const form = within(card);
  fireEvent.change(form.getByPlaceholderText('projects/myproject/burned/batch_001/video.mp4'), {
    target: { value: filled.videoPath },
  });
  fireEvent.change(form.getByPlaceholderText('Caption text...'), { target: { value: filled.uploadDesc } });
  fireEvent.change(form.getByPlaceholderText('#fyp, #viral'), { target: { value: filled.uploadHashtags } });
  fireEvent.change(form.getByPlaceholderText('trending_sound'), { target: { value: filled.uploadSound } });
  fireEvent.change(form.getByPlaceholderText('15:00'), { target: { value: filled.uploadSchedule } });
  fireEvent.change(form.getByPlaceholderText('12'), { target: { value: filled.uploadScheduleDay } });
  fireEvent.click(form.getByRole('checkbox'));
  fireEvent.click(form.getByRole('button', { name: 'Queue Upload' }));
  return form;
}

function expectFormKept(form: ReturnType<typeof within>) {
  expect(screen.getByRole('heading', { name: 'Upload to linked' })).toBeTruthy();
  expect((form.getByPlaceholderText('projects/myproject/burned/batch_001/video.mp4') as HTMLInputElement).value).toBe(filled.videoPath);
  expect((form.getByPlaceholderText('Caption text...') as HTMLTextAreaElement).value).toBe(filled.uploadDesc);
  expect((form.getByPlaceholderText('#fyp, #viral') as HTMLInputElement).value).toBe(filled.uploadHashtags);
  expect((form.getByPlaceholderText('trending_sound') as HTMLInputElement).value).toBe(filled.uploadSound);
  expect((form.getByPlaceholderText('15:00') as HTMLInputElement).value).toBe(filled.uploadSchedule);
  expect((form.getByPlaceholderText('12') as HTMLInputElement).value).toBe(filled.uploadScheduleDay);
  expect((form.getByRole('checkbox') as HTMLInputElement).checked).toBe(false);
  expect(form.getByRole('button', { name: 'Queue Upload' })).toBeTruthy();
  expect(useWorkflowStore.getState().uploadJobs).toEqual([]);
}

describe('submitUpload failure', () => {
  it('posts buildUploadSubmitRequest output and keeps the form when the server returns detail', async () => {
    const form = await fillAndQueueUpload();

    await waitFor(() => {
      expect(useWorkflowStore.getState().notifications.some(
        (note) => note.type === 'error' && note.message === 'queue writer unavailable',
      )).toBe(true);
    });

    const submits = vi.mocked(fetch).mock.calls.filter(([url]) => String(url).includes('/api/upload/submit'));
    expect(submits).toHaveLength(1);
    expect(submits[0][1]?.method).toBe('POST');
    expect(JSON.parse(String(submits[0][1]?.body))).toEqual(expectedSubmitBody());
    expectFormKept(form);
  });

  it('keeps the form and notifies Upload unavailable when a non-OK body has no detail', async () => {
    submitResponse = {
      ok: false,
      status: 503,
      json: async () => { throw new SyntaxError('not json'); },
      text: async () => '<html>unavailable</html>',
    } as unknown as Response;
    const form = await fillAndQueueUpload();

    await waitFor(() => {
      expect(useWorkflowStore.getState().notifications.some(
        (note) => note.type === 'error' && note.message === 'Upload unavailable',
      )).toBe(true);
    });

    expect(vi.mocked(fetch).mock.calls.filter(([url]) => String(url).includes('/api/upload/submit'))).toHaveLength(1);
    expectFormKept(form);
  });
});
