import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { EmailTab, type EmailTabProps } from './EmailTab';
import type { EmailDestination, RosterPage } from '@/types/api';
import { ROSTER_HIDDEN_LABEL } from '@/lib/rosterRedaction';

const EM = '\u2014';
const NO_ROSTER = `No roster pages yet ${EM} click "Sync from Notion" above.`;
const NO_MATCHES = 'No matches.';

const verifiedDestination: EmailDestination = {
  id: 'dest-1',
  email: 'inbox@example.com',
  verified: '2026-01-02T00:00:00Z',
  created: '2026-01-01T00:00:00Z',
};

function rosterPage(partial: Pick<RosterPage, 'integration_id' | 'name'> & Partial<RosterPage>): RosterPage {
  return {
    provider: 'tiktok',
    project: null,
    drive_folder_url: null,
    drive_folder_id: null,
    email_alias: null,
    email_rule_id: null,
    fwd_destination: null,
    signup_email: null,
    source: null,
    added_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    ...partial,
  };
}

/** Absent keys mean hidden. A cast drops them; null (a present key) means none. */
function withoutCredentialKeys(row: RosterPage): RosterPage {
  const copy = { ...row };
  delete (copy as { signup_email?: string | null }).signup_email;
  delete (copy as { email_alias?: string | null }).email_alias;
  return copy;
}

function renderTab(rosterPages: RosterPage[]) {
  const props: EmailTabProps = {
    rosterPages,
    posters: [],
    emailStatus: { configured: true, domain: 'pages.example' },
    destinations: [verifiedDestination],
    verifiedDestinations: [verifiedDestination],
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
  };
  return render(<EmailTab {...props} />);
}

function rowFor(name: string) {
  const tr = screen.getByText(name).closest('tr');
  expect(tr).toBeTruthy();
  return within(tr as HTMLElement);
}

function setFilter(value: 'all' | 'notion' | 'with_alias' | 'no_email') {
  const select = screen.getAllByRole('combobox').find((el) => el.querySelector('option[value="with_alias"]'));
  expect(select).toBeTruthy();
  fireEvent.change(select as HTMLElement, { target: { value } });
}

afterEach(cleanup);

describe('EmailTab credential redaction and empty states', () => {
  const hidden = withoutCredentialKeys(rosterPage({
    integration_id: 'page-hidden',
    name: 'Hidden Acct',
    source: 'notion',
    signup_email: 'scrubbed-signup@example.com',
    email_alias: 'scrubbed-alias@example.com',
  }));
  const explicitNulls = rosterPage({
    integration_id: 'page-null',
    name: 'Open Acct',
    source: null,
    signup_email: null,
    email_alias: null,
  });

  it('shows the hidden label without Mint when credential keys are absent, and the placeholder plus Mint when they are null', () => {
    expect('signup_email' in hidden).toBe(false);
    expect('email_alias' in hidden).toBe(false);
    expect('signup_email' in explicitNulls).toBe(true);
    expect(explicitNulls.signup_email).toBeNull();
    expect(explicitNulls.email_alias).toBeNull();

    renderTab([hidden, explicitNulls]);

    const hiddenRow = rowFor('Hidden Acct');
    expect(hiddenRow.getAllByText(ROSTER_HIDDEN_LABEL)).toHaveLength(2);
    expect(hiddenRow.queryByRole('button', { name: 'Mint' })).toBeNull();
    expect(hiddenRow.queryByText(EM)).toBeNull();
    expect(screen.queryByText('scrubbed-signup@example.com')).toBeNull();
    expect(screen.queryByText('scrubbed-alias@example.com')).toBeNull();

    const openRow = rowFor('Open Acct');
    expect(openRow.queryByText(ROSTER_HIDDEN_LABEL)).toBeNull();
    expect(openRow.getByText(EM)).toBeTruthy();
    expect(openRow.getByRole('button', { name: 'Mint' })).toBeTruthy();
    expect(screen.getAllByRole('button', { name: 'Mint' })).toHaveLength(1);

    setFilter('with_alias');
    expect(screen.getByText(NO_MATCHES)).toBeTruthy();
    expect(screen.queryByText(NO_ROSTER)).toBeNull();
    expect(screen.queryByText('Hidden Acct')).toBeNull();
    expect(screen.queryByText('Open Acct')).toBeNull();
    expect(screen.getByText('0 of 2 accounts')).toBeTruthy();

    setFilter('no_email');
    expect(screen.queryByText(NO_MATCHES)).toBeNull();
    expect(screen.getByText('Hidden Acct')).toBeTruthy();
    expect(screen.getByText('Open Acct')).toBeTruthy();
    expect(screen.getByText('2 of 2 accounts')).toBeTruthy();
    expect(screen.getAllByRole('button', { name: 'Mint' })).toHaveLength(1);

    setFilter('notion');
    expect(screen.queryByText(NO_MATCHES)).toBeNull();
    expect(screen.getByText('Hidden Acct')).toBeTruthy();
    expect(screen.queryByText('Open Acct')).toBeNull();
    expect(screen.getByText('1 of 2 accounts')).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'Mint' })).toBeNull();
    expect(screen.getAllByText(ROSTER_HIDDEN_LABEL)).toHaveLength(2);
  });

  it('says there are no roster pages yet when the roster is empty', () => {
    renderTab([]);
    expect(screen.getByText(NO_ROSTER)).toBeTruthy();
    expect(screen.queryByText(NO_MATCHES)).toBeNull();
    expect(screen.queryByRole('button', { name: 'Mint' })).toBeNull();
  });
});
