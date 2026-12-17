import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import type { EmailStatusResponse, TelegramSound, TelegramStatus, UploadQueueStats } from '@/types/api';
import { StatusBar, type StatusBarProps } from './StatusBar';

function telegram(overrides: Partial<TelegramStatus> = {}): TelegramStatus {
  return {
    bot_configured: false,
    bot_running: false,
    bot_username: null,
    poster_count: 0,
    notion_configured: false,
    campaign_hub_configured: false,
    ...overrides,
  };
}

function sound(active: boolean, id: string): TelegramSound {
  return { id, url: `https://example.com/${id}`, label: id, added_at: '2026-12-16T00:00:00', active };
}

function queue(overrides: Partial<UploadQueueStats> = {}): UploadQueueStats {
  return {
    queued: 0, uploading: 0, held: 0, completed: 0, failed: 0, cancelled: 0,
    active_job_id: null, queue_running: false, ...overrides,
  };
}

function renderBar(props: StatusBarProps) {
  return render(<StatusBar {...props} />);
}

function bar(fields: {
  status: TelegramStatus | null;
  emailStatus: EmailStatusResponse | null;
  pageCount: number;
  sounds: TelegramSound[];
  uploadStats: UploadQueueStats | null;
}): StatusBarProps {
  return {
    ...fields,
    tokenInput: '',
    onTokenInputChange: vi.fn(),
    onSaveToken: vi.fn(),
    onClearToken: vi.fn(),
  };
}

function stat(label: string | RegExp): string {
  const node = screen.getByText(label);
  return node.previousElementSibling?.textContent ?? '';
}

afterEach(cleanup);

describe('bot badge', () => {
  it('shows Connected and Clear only when the bot is configured and running', () => {
    renderBar(bar({
      status: telegram({ bot_configured: true, bot_running: true, bot_username: 'labbot' }),
      emailStatus: null,
      pageCount: 1,
      sounds: [],
      uploadStats: null,
    }));
    expect(screen.getByText('Connected').getAttribute('data-variant')).toBe('success');
    expect(screen.queryByText('Error')).toBeNull();
    expect(screen.queryByText('Not Configured')).toBeNull();
    expect(screen.getByText('@labbot')).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Clear' })).toBeTruthy();
  });

  it('shows Error and Clear when the bot is configured but not running', () => {
    renderBar(bar({
      status: telegram({ bot_configured: true, bot_running: false }),
      emailStatus: null,
      pageCount: 1,
      sounds: [],
      uploadStats: null,
    }));
    expect(screen.getByText('Error').getAttribute('data-variant')).toBe('error');
    expect(screen.queryByText('Connected')).toBeNull();
    expect(screen.queryByText('Not Configured')).toBeNull();
    expect(screen.getByRole('button', { name: 'Clear' })).toBeTruthy();
  });

  it('shows Not Configured and hides Clear when configured is false even if the bot is running', () => {
    renderBar(bar({
      status: telegram({ bot_configured: false, bot_running: true }),
      emailStatus: null,
      pageCount: 1,
      sounds: [],
      uploadStats: null,
    }));
    expect(screen.getByText('Not Configured').getAttribute('data-variant')).toBe('secondary');
    expect(screen.queryByText('Connected')).toBeNull();
    expect(screen.queryByText('Error')).toBeNull();
    expect(screen.queryByRole('button', { name: 'Clear' })).toBeNull();
  });

  it('shows Not Configured and hides Clear when status is null', () => {
    renderBar(bar({
      status: null,
      emailStatus: null,
      pageCount: 1,
      sounds: [],
      uploadStats: null,
    }));
    expect(screen.getByText('Not Configured').getAttribute('data-variant')).toBe('secondary');
    expect(screen.queryByRole('button', { name: 'Clear' })).toBeNull();
    expect(screen.getByText('Notion Off').getAttribute('data-variant')).toBe('destructive');
  });
});

describe('service badges', () => {
  it('shows the Notion badge as success when notion is configured', () => {
    renderBar(bar({
      status: telegram({ notion_configured: true }),
      emailStatus: { configured: false, domain: 'hidden.example.com' },
      pageCount: 2,
      sounds: [],
      uploadStats: null,
    }));
    expect(screen.getByText('Notion').getAttribute('data-variant')).toBe('success');
    expect(screen.queryByText('Notion Off')).toBeNull();
    expect(screen.queryByText('hidden.example.com')).toBeNull();
  });

  it('shows Notion Off when notion is not configured', () => {
    renderBar(bar({
      status: telegram({ notion_configured: false }),
      emailStatus: null,
      pageCount: 2,
      sounds: [],
      uploadStats: null,
    }));
    expect(screen.getByText('Notion Off').getAttribute('data-variant')).toBe('destructive');
    expect(screen.queryByText('Notion')).toBeNull();
  });

  it('shows the email domain badge only when email is configured', () => {
    renderBar(bar({
      status: telegram(),
      emailStatus: { configured: true, domain: 'pages.example.com' },
      pageCount: 2,
      sounds: [],
      uploadStats: null,
    }));
    expect(screen.getByText('pages.example.com').getAttribute('data-variant')).toBe('info');
  });
});

describe('quick stats', () => {
  it('uses Sound for one active sound and shows 0 queue when uploadStats is null', () => {
    renderBar(bar({
      status: telegram(),
      emailStatus: null,
      pageCount: 7,
      sounds: [sound(true, 'only')],
      uploadStats: null,
    }));
    expect(stat('Pages')).toBe('7');
    expect(stat(/^Sound$/)).toBe('1');
    expect(screen.queryByText(/ \/ /)).toBeNull();
    expect(stat('Queue')).toBe('0');
  });

  it('keeps Sound singular and appends the total when one of several sounds is active', () => {
    renderBar(bar({
      status: telegram(),
      emailStatus: null,
      pageCount: 4,
      sounds: [sound(true, 'live'), sound(false, 'done-a'), sound(false, 'done-b')],
      uploadStats: queue({ queued: 2, uploading: 3, held: 9, completed: 8, failed: 7, cancelled: 6 }),
    }));
    expect(stat(/^Sound \/ 3$/)).toBe('1');
    expect(stat('Queue')).toBe('5');
  });

  it('pluralizes zero active sounds and still suffixes the total', () => {
    renderBar(bar({
      status: telegram(),
      emailStatus: null,
      pageCount: 0,
      sounds: [sound(false, 'done-a'), sound(false, 'done-b')],
      uploadStats: queue({ queued: 4, uploading: 1, held: 20, completed: 20 }),
    }));
    expect(stat(/^Sounds \/ 2$/)).toBe('0');
    expect(stat('Queue')).toBe('5');
  });

  it('uses Sounds with no total suffix when every sound is active', () => {
    renderBar(bar({
      status: telegram(),
      emailStatus: null,
      pageCount: 3,
      sounds: [sound(true, 'a'), sound(true, 'b')],
      uploadStats: queue({ queued: 0, uploading: 0, held: 4, completed: 4 }),
    }));
    expect(stat(/^Sounds$/)).toBe('2');
    expect(screen.queryByText(/ \/ /)).toBeNull();
    expect(stat('Queue')).toBe('0');
  });
});
