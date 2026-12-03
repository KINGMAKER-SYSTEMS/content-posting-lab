import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { TelegramTab } from './TelegramTab';
import { StatusBar } from './StatusBar';

afterEach(cleanup);

describe('Telegram distribution controls', () => {
  it('keeps poster management without staging or forwarding controls', () => {
    render(<TelegramTab
      posters={[{ poster_id: 'p1', name: 'Poster', chat_id: 1, page_ids: [], sounds_topic_id: null, added_at: '', updated_at: '' }]}
      rosterPages={[]}
      newPosterName="" onNewPosterNameChange={vi.fn()} newPosterChatId="" onNewPosterChatIdChange={vi.fn()}
      onAddPoster={vi.fn()} onRemovePoster={vi.fn()} onUnassignPage={vi.fn()}
      posterSelectedPages={{}} posterAssignOpen={{}} assignLoading={null}
      onTogglePageSelection={vi.fn()} onSelectAllPages={vi.fn()} onClearPageSelection={vi.fn()}
      onAssignPages={vi.fn()} onOpenAssign={vi.fn()} onCloseAssign={vi.fn()}
    />);
    expect(screen.getByText('Poster')).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Add Poster' })).toBeTruthy();
    expect(screen.queryByText('Content Storage')).toBeNull();
    expect(screen.queryByText('Send Content')).toBeNull();
    expect(screen.queryByText('Set Up Folders')).toBeNull();
  });

  it('renders a status response without the retired schedule and staging fields', () => {
    render(<StatusBar
      status={{ bot_configured: true, bot_running: true, bot_username: 'mainbot', poster_count: 1, notion_configured: false, campaign_hub_configured: false }}
      tokenInput="" onTokenInputChange={vi.fn()} onSaveToken={vi.fn()} onClearToken={vi.fn()}
      emailStatus={null} pageCount={1} sounds={[]} uploadStats={null}
    />);
    expect(screen.getByText('@mainbot')).toBeTruthy();
    expect(screen.queryByText('Schedule')).toBeNull();
    expect(screen.queryByText('Run Batch')).toBeNull();
  });
});
