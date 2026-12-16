import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import type { EmailDestination, RosterPage } from '@/types/api';
import { ROSTER_HIDDEN_LABEL } from '@/lib/rosterRedaction';
import { EmailTab, type EmailTabProps } from './EmailTab';

// /api/roster, /api/pipeline and /api/email drop the credential keys entirely
// (services/roster_public.py): an absent key means "hidden", a present null
// means "none". This fixture mirrors the scrubbed wire shape with a cast.
const hiddenPage = {
  integration_id: 'page-hidden',
  name: 'Hidden Credentials',
  provider: 'tiktok',
  project: null,
  drive_folder_url: null,
  drive_folder_id: null,
  email_rule_id: null,
  fwd_destination: null,
  added_at: '2026-12-16T00:00:00',
  updated_at: '2026-12-16T00:00:00',
} as unknown as RosterPage;

const explicitNullPage: RosterPage = {
  integration_id: 'page-null',
  name: 'Explicit Nulls',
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

const notionPage: RosterPage = {
  ...explicitNullPage,
  integration_id: 'page-notion',
  name: 'Notion Source',
  source: 'notion',
  signup_email: 'notion@example.com',
  email_alias: 'notion@lab.test',
};

const destination: EmailDestination = {
  id: 'dest-1',
  email: 'ops@gmail.com',
  verified: '2026-12-16T00:00:00',
  created: '2026-12-16T00:00:00',
};

function renderTab(overrides: Partial<EmailTabProps> = {}) {
  const props: EmailTabProps = {
    rosterPages: [hiddenPage, explicitNullPage],
    posters: [],
    emailStatus: { configured: true, domain: 'lab.test' },
    destinations: [destination],
    verifiedDestinations: [destination],
    newDestEmail: '',
    onNewDestEmailChange: vi.fn(),
    addingDest: false,
    onAddDestination: vi.fn(),
    creatingEmailFor: null,
    onCreateEmailAlias: vi.fn(),
    onDeleteEmailAlias: vi.fn(),
    assignChainLoading: null,
    onAssignPoster: vi.fn(),
    notionSyncing: false,
    onSyncFromNotion: vi.fn(),
    notionSyncSummary: null,
    ...overrides,
  };
  return render(<EmailTab {...props} />);
}

function accountRow(name: string): HTMLElement {
  const heading = screen.getByText(name);
  const cell = heading.closest('td');
  if (!cell) throw new Error(`no account cell for ${name}`);
  const row = cell.closest('tr');
  if (!row) throw new Error(`no row for ${name}`);
  return row;
}

function setFilter(mode: 'all' | 'notion' | 'with_alias' | 'no_email') {
  // The filter select has no accessible name and every row's poster picker is
  // also a combobox, so identify it by the options only it carries.
  const filter = screen
    .getAllByRole('combobox')
    .find((el) => within(el).queryByRole('option', { name: 'From Notion only' }));
  if (!filter) throw new Error('no filter select');
  fireEvent.change(filter, { target: { value: mode } });
}

afterEach(cleanup);

describe('EmailTab hidden-credential rendering', () => {
  it('labels both credential cells hidden and offers no Mint when the roster omits the keys', () => {
    renderTab();
    const row = accountRow('Hidden Credentials');
    const labels = within(row).getAllByText(ROSTER_HIDDEN_LABEL);
    expect(labels).toHaveLength(2);
    expect(within(row).queryByText('—')).toBeNull();
    expect(within(row).queryByRole('button', { name: /Mint/ })).toBeNull();
  });

  it('shows the none placeholder and still offers Mint when the keys are present and null', () => {
    renderTab();
    const row = accountRow('Explicit Nulls');
    expect(within(row).queryByText(ROSTER_HIDDEN_LABEL)).toBeNull();
    expect(within(row).getByText('—')).toBeTruthy();
    expect(within(row).getByRole('button', { name: /Mint/ })).toBeTruthy();
  });

  it('offers no Mint for a null row when no destination is verified', () => {
    renderTab({ verifiedDestinations: [] });
    const row = accountRow('Explicit Nulls');
    expect(within(row).queryByText(ROSTER_HIDDEN_LABEL)).toBeNull();
    expect(within(row).getAllByText('—')).toHaveLength(2);
    expect(within(row).queryByRole('button', { name: /Mint/ })).toBeNull();
  });

  it('renders real values, not the hidden label, when credentials are served', () => {
    renderTab({ rosterPages: [notionPage] });
    const row = accountRow('Notion Source');
    expect(within(row).getByText('notion@example.com')).toBeTruthy();
    expect(within(row).getByText('notion@lab.test')).toBeTruthy();
    expect(within(row).queryByText(ROSTER_HIDDEN_LABEL)).toBeNull();
    expect(within(row).queryByRole('button', { name: /Mint/ })).toBeNull();
    expect(within(row).getByRole('button', { name: 'Remove CF alias' })).toBeTruthy();
  });
});

describe('EmailTab table empty states and filters', () => {
  it('asks for a Notion sync when there are no roster pages', () => {
    renderTab({ rosterPages: [] });
    expect(screen.getByText(/No roster pages yet/)).toBeTruthy();
    expect(screen.queryByText('No matches.')).toBeNull();
  });

  it('reports no matches when only the filter excludes every page', () => {
    renderTab();
    setFilter('with_alias');
    expect(screen.getByText('No matches.')).toBeTruthy();
    expect(screen.queryByText(/No roster pages yet/)).toBeNull();
  });

  it('reports no matches when only the search excludes every page', () => {
    renderTab();
    fireEvent.change(screen.getByPlaceholderText('Search by username, email, poster...'), {
      target: { value: 'nobody-matches-this' },
    });
    expect(screen.getByText('No matches.')).toBeTruthy();
    expect(screen.queryByText(/No roster pages yet/)).toBeNull();
  });

  it('shows every page under the all filter', () => {
    renderTab({ rosterPages: [hiddenPage, explicitNullPage, notionPage] });
    expect(accountRow('Hidden Credentials')).toBeTruthy();
    expect(accountRow('Explicit Nulls')).toBeTruthy();
    expect(accountRow('Notion Source')).toBeTruthy();
    expect(screen.getByText('3 of 3 accounts')).toBeTruthy();
  });

  it('keeps only Notion-sourced pages under the notion filter', () => {
    renderTab({ rosterPages: [hiddenPage, explicitNullPage, notionPage] });
    setFilter('notion');
    expect(screen.queryByText('Hidden Credentials')).toBeNull();
    expect(screen.queryByText('Explicit Nulls')).toBeNull();
    expect(accountRow('Notion Source')).toBeTruthy();
    expect(screen.getByText('1 of 3 accounts')).toBeTruthy();
  });

  it('keeps only pages with a CF alias under with_alias', () => {
    renderTab({ rosterPages: [hiddenPage, explicitNullPage, notionPage] });
    setFilter('with_alias');
    expect(screen.queryByText('Hidden Credentials')).toBeNull();
    expect(screen.queryByText('Explicit Nulls')).toBeNull();
    expect(accountRow('Notion Source')).toBeTruthy();
    expect(screen.getByText('1 of 3 accounts')).toBeTruthy();
  });

  it('keeps only pages without a signup email or CF alias under no_email', () => {
    renderTab({ rosterPages: [hiddenPage, explicitNullPage, notionPage] });
    setFilter('no_email');
    expect(screen.queryByText('Notion Source')).toBeNull();
    expect(accountRow('Hidden Credentials')).toBeTruthy();
    expect(accountRow('Explicit Nulls')).toBeTruthy();
    expect(screen.getByText('2 of 3 accounts')).toBeTruthy();
  });
});
