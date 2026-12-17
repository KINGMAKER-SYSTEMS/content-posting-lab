import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import type { SoundSyncResult, TelegramSound } from '@/types/api';
import { SoundsTab, type SoundsTabProps } from './SoundsTab';

function sound(partial: Pick<TelegramSound, 'id' | 'label' | 'active'> & Partial<TelegramSound>): TelegramSound {
  return {
    url: `https://tiktok.com/music/${partial.id}`,
    added_at: '2026-12-01T00:00:00Z',
    ...partial,
  };
}

function sync(partial: Partial<SoundSyncResult> = {}): SoundSyncResult {
  return {
    active_campaigns: 0,
    completed_campaigns: 0,
    sounds_added: 0,
    sounds_deactivated: 0,
    sounds_reactivated: 0,
    matched_deterministic: 0,
    matched_fuzzy: 0,
    matched_ai: 0,
    unmatched: [],
    errors: [],
    ...partial,
  };
}

function renderTab(overrides: Partial<SoundsTabProps> = {}) {
  const props: SoundsTabProps = {
    sounds: [],
    notionConfigured: true,
    notionSyncing: false,
    notionResult: null,
    newSoundUrl: '',
    onNewSoundUrlChange: vi.fn(),
    newSoundLabel: '',
    onNewSoundLabelChange: vi.fn(),
    onAddSound: vi.fn(),
    onToggleSound: vi.fn(),
    onDeleteSound: vi.fn(),
    onNotionSync: vi.fn(),
    ...overrides,
  };
  return render(<SoundsTab {...props} />);
}

afterEach(cleanup);

describe('SoundsTab sync summary', () => {
  it('shows +N / -M when sounds were added', () => {
    renderTab({ notionResult: sync({ sounds_added: 2, sounds_deactivated: 1, active_campaigns: 9 }) });
    expect(screen.getByText('+2 / -1')).toBeTruthy();
    expect(screen.queryByText('9 active')).toBeNull();
  });

  it('shows +N / -M when only sounds were deactivated', () => {
    renderTab({ notionResult: sync({ sounds_added: 0, sounds_deactivated: 4, active_campaigns: 3 }) });
    expect(screen.getByText('+0 / -4')).toBeTruthy();
    expect(screen.queryByText('3 active')).toBeNull();
  });

  it('shows the active campaign count when neither count is positive', () => {
    renderTab({ notionResult: sync({ active_campaigns: 7 }) });
    expect(screen.getByText('7 active')).toBeTruthy();
  });

  it('shows 0 active when the sync changed nothing and no campaigns are active', () => {
    renderTab({ notionResult: sync() });
    expect(screen.getByText('0 active')).toBeTruthy();
  });

  it('omits the summary when there is no sync result', () => {
    renderTab();
    expect(screen.queryByText(/\+\d+ \/ -/)).toBeNull();
    expect(screen.queryByText(/\d+ active/)).toBeNull();
    expect(screen.getByRole('button', { name: 'Sync Campaigns' })).toBeTruthy();
  });
});

describe('SoundsTab sound list', () => {
  const sounds = [
    sound({ id: 'done', label: 'Finished Track', active: false }),
    sound({ id: 'live', label: 'Live Track', active: true }),
  ];

  it('lists active sounds before completed ones and strikes through completed labels', () => {
    renderTab({ sounds });
    const live = screen.getByText('Live Track');
    const finished = screen.getByText('Finished Track');
    expect(live.compareDocumentPosition(finished) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(live.className).not.toContain('line-through');
    expect(finished.className).toContain('line-through');
  });

  it('toggles with role=switch and aria-checked, emitting the flipped active flag', () => {
    const onToggleSound = vi.fn();
    renderTab({ sounds, onToggleSound });
    const switches = screen.getAllByRole('switch');
    expect(switches).toHaveLength(2);
    expect(switches[0].getAttribute('aria-checked')).toBe('true');
    expect(switches[1].getAttribute('aria-checked')).toBe('false');

    fireEvent.click(switches[0]);
    fireEvent.click(switches[1]);
    expect(onToggleSound).toHaveBeenNthCalledWith(1, 'live', false);
    expect(onToggleSound).toHaveBeenNthCalledWith(2, 'done', true);
  });
});

describe('SoundsTab add sound', () => {
  it('keeps Add disabled until both URL and label are non-blank', () => {
    const onAddSound = vi.fn();
    const props: SoundsTabProps = {
      sounds: [],
      notionConfigured: true,
      notionSyncing: false,
      notionResult: null,
      newSoundUrl: '',
      onNewSoundUrlChange: vi.fn(),
      newSoundLabel: '',
      onNewSoundLabelChange: vi.fn(),
      onAddSound,
      onToggleSound: vi.fn(),
      onDeleteSound: vi.fn(),
      onNotionSync: vi.fn(),
    };
    const view = render(<SoundsTab {...props} />);
    const add = () => screen.getByRole('button', { name: 'Add' }) as HTMLButtonElement;

    expect(add().disabled).toBe(true);
    fireEvent.click(add());
    expect(onAddSound).not.toHaveBeenCalled();

    view.rerender(<SoundsTab {...props} newSoundUrl="  " newSoundLabel="Live Track" />);
    expect(add().disabled).toBe(true);

    view.rerender(<SoundsTab {...props} newSoundUrl="https://tiktok.com/music/live" newSoundLabel="   " />);
    expect(add().disabled).toBe(true);

    view.rerender(<SoundsTab {...props} newSoundUrl=" https://tiktok.com/music/live " newSoundLabel=" Live Track " />);
    expect(add().disabled).toBe(false);
    fireEvent.click(add());
    expect(onAddSound).toHaveBeenCalledTimes(1);
  });
});
