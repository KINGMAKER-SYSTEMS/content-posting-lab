import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { CaretDownIcon, CaretUpIcon, CaretUpDownIcon } from '@phosphor-icons/react';
import type { ReactElement } from 'react';
import type { RosterPage } from '@/types/api';
import { ROSTER_HIDDEN_LABEL } from '@/lib/rosterRedaction';
import { RosterTab, type RosterTabProps } from './RosterTab';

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

function page(integration_id: string, name: string, extra: Partial<RosterPage> = {}): RosterPage {
  return {
    integration_id,
    name,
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
    ...extra,
  };
}

const alpha = page('page-alpha', 'Alpha', { project: 'Zeta' });
const beta = page('page-beta', 'beta', { provider: 'youtube', project: 'Mid' });
const gamma = page('page-gamma', 'Gamma', { project: 'Alpha' });
const delta = page('page-delta', 'Delta');
const rosterPages = [gamma, delta, alpha, beta];
const dest = { id: 'd1', email: 'ops@lab.test', verified: '2026-12-16T00:00:00', created: '2026-12-16T00:00:00' };

function renderTab(overrides: Partial<RosterTabProps> = {}) {
  const props: RosterTabProps = {
    rosterPages,
    rosterLoading: false,
    syncing: false,
    postizConfigured: true,
    sortKey: 'name',
    sortDir: 'asc',
    onToggleSort: vi.fn(),
    filterProject: 'all',
    onFilterProjectChange: vi.fn(),
    projectNames: ['Alpha', 'Mid', 'Zeta'],
    activeProjectName: null,
    emailStatus: { configured: true, domain: 'lab.test' },
    destinations: [],
    verifiedDestinations: [],
    showDestModal: false,
    onShowDestModal: vi.fn(),
    creatingEmailFor: null,
    onCreateEmailAlias: vi.fn(),
    onDeleteEmailAlias: vi.fn(),
    newDestEmail: '',
    onNewDestEmailChange: vi.fn(),
    addingDest: false,
    onAddDestination: vi.fn(),
    onRefreshEmailStatus: vi.fn(),
    cookieStatuses: {},
    loggingIn: null,
    onTriggerLogin: vi.fn(),
    uploadStats: null,
    queuedPerAccount: {},
    onOpenUploadForm: vi.fn(),
    onAssignProject: vi.fn(),
    onRefreshRoster: vi.fn(),
    ...overrides,
  };
  return render(<RosterTab {...props} />);
}

function bodyRows(): HTMLElement[] {
  return screen.getAllByRole('row').filter((row) => row.querySelector('td'));
}

function rowNames(): (string | null)[] {
  return bodyRows().map((row) => row.querySelector('span.font-bold')?.textContent ?? null);
}

// Columns: picture, name, provider, project, storage, email, cookie, queue.
function cells(name: string): HTMLTableCellElement[] {
  const row = bodyRows().find((r) => r.querySelector('span.font-bold')?.textContent === name);
  if (!row) throw new Error(`no row for ${name}`);
  return Array.from(row.querySelectorAll('td'));
}

function cell(name: string, index: number): HTMLElement {
  return cells(name)[index];
}

function header(label: string): HTMLElement {
  const th = screen.getAllByRole('columnheader').find((el) => el.textContent?.trim().startsWith(label));
  if (!th) throw new Error(`no header for ${label}`);
  return th;
}

// Phosphor renders inline SVG; the icon identity lives in its path data.
function iconPath(icon: ReactElement): string | null | undefined {
  const { container, unmount } = render(icon);
  const d = container.querySelector('path')?.getAttribute('d');
  unmount();
  return d;
}
const UP_PATH = iconPath(<CaretUpIcon size={12} weight="bold" />);
const DOWN_PATH = iconPath(<CaretDownIcon size={12} weight="bold" />);
const IDLE_PATH = iconPath(<CaretUpDownIcon size={12} weight="bold" />);

function setFilter(value: string) {
  // The filter select has no accessible name and every row's project picker
  // is also a combobox, so identify it by the option only it carries.
  const filter = screen
    .getAllByRole('combobox')
    .find((el) => within(el).queryByRole('option', { name: 'All Pages' }));
  if (!filter) throw new Error('no filter select');
  fireEvent.change(filter, { target: { value } });
}

function filterSelect(): HTMLElement {
  const filter = screen
    .getAllByRole('combobox')
    .find((el) => within(el).queryByRole('option', { name: 'All Pages' }));
  if (!filter) throw new Error('no filter select');
  return filter;
}

afterEach(cleanup);

describe('RosterTab filtering', () => {
  it('shows every page, including unassigned ones, under the all filter', () => {
    renderTab();
    expect(rowNames()).toEqual(['Alpha', 'beta', 'Delta', 'Gamma']);
    // The count is split across a bold child, so read the outer span's text.
    const counts = screen.getByText('3 assigned').parentElement!;
    expect(counts.textContent).toBe('4 pages3 assigned');
  });

  it('keeps only pages without a project under the unassigned filter', () => {
    renderTab({ filterProject: 'unassigned' });
    expect(rowNames()).toEqual(['Delta']);
  });

  it('keeps only the chosen project under a project filter', () => {
    renderTab({ filterProject: 'Mid' });
    expect(rowNames()).toEqual(['beta']);
  });

  it('hides the table when the filter excludes every page', () => {
    renderTab({ rosterPages: [alpha], filterProject: 'Mid' });
    expect(screen.queryByRole('table')).toBeNull();
    // The filter and project pickers still name the project; no row may.
    expect(screen.queryByText('Alpha', { selector: 'span' })).toBeNull();
    expect(screen.queryByText('1 pages')).toBeNull();
  });

  it('lists the two fixed modes and every project name as filter options', () => {
    renderTab();
    expect(
      within(filterSelect())
        .getAllByRole('option')
        .map((o) => o.textContent),
    ).toEqual(['All Pages', 'Unassigned', 'Alpha', 'Mid', 'Zeta']);
  });

  it('reports a changed filter through onFilterProjectChange', () => {
    const onFilterProjectChange = vi.fn();
    renderTab({ onFilterProjectChange });
    setFilter('Mid');
    expect(onFilterProjectChange).toHaveBeenCalledWith('Mid');
  });

  it('does not mutate the roster array it is given', () => {
    const pages = [alpha, beta, gamma, delta];
    renderTab({ rosterPages: pages });
    expect(pages.map((p) => p.integration_id)).toEqual([
      'page-alpha',
      'page-beta',
      'page-gamma',
      'page-delta',
    ]);
  });
});

describe('RosterTab sorting', () => {
  it('sorts by name ascending and descending', () => {
    const { unmount } = renderTab({ sortKey: 'name', sortDir: 'asc' });
    expect(rowNames()).toEqual(['Alpha', 'beta', 'Delta', 'Gamma']);
    unmount();
    renderTab({ sortKey: 'name', sortDir: 'desc' });
    expect(rowNames()).toEqual(['Gamma', 'Delta', 'beta', 'Alpha']);
  });

  it('sorts by provider ascending and descending', () => {
    const { unmount } = renderTab({ sortKey: 'provider', sortDir: 'asc' });
    expect(rowNames()).toEqual(['Gamma', 'Delta', 'Alpha', 'beta']);
    unmount();
    renderTab({ sortKey: 'provider', sortDir: 'desc' });
    expect(rowNames()).toEqual(['beta', 'Gamma', 'Delta', 'Alpha']);
  });

  it('sorts by project ascending and descending with a null project sorted as the empty string', () => {
    const { unmount } = renderTab({ sortKey: 'project', sortDir: 'asc' });
    expect(rowNames()).toEqual(['Delta', 'Gamma', 'beta', 'Alpha']);
    unmount();
    renderTab({ sortKey: 'project', sortDir: 'desc' });
    expect(rowNames()).toEqual(['Alpha', 'beta', 'Gamma', 'Delta']);
  });

  it('compares the lowercased key, so case does not decide the order', () => {
    const lower = page('page-lower', 'zulu');
    const upper = page('page-upper', 'Yankee');
    const { unmount } = renderTab({ rosterPages: [lower, upper], sortKey: 'name', sortDir: 'asc' });
    expect(rowNames()).toEqual(['Yankee', 'zulu']);
    unmount();
    renderTab({ rosterPages: [lower, upper], sortKey: 'name', sortDir: 'desc' });
    expect(rowNames()).toEqual(['zulu', 'Yankee']);
  });

  it('applies the sort to the filtered rows', () => {
    renderTab({ rosterPages: [alpha, gamma], filterProject: 'Zeta', sortKey: 'project', sortDir: 'desc' });
    expect(rowNames()).toEqual(['Alpha']);
  });

  it('marks only the active column with a direction arrow', () => {
    renderTab({ sortKey: 'provider', sortDir: 'desc' });
    expect(header('Provider').querySelector('path')?.getAttribute('d')).toBe(DOWN_PATH);
    expect(header('Name').querySelector('path')?.getAttribute('d')).toBe(IDLE_PATH);
    expect(header('Project').querySelector('path')?.getAttribute('d')).toBe(IDLE_PATH);
    expect(header('Provider').querySelectorAll('svg')).toHaveLength(1);
  });

  it('shows the up arrow when the active column is ascending', () => {
    renderTab({ sortKey: 'name', sortDir: 'asc' });
    expect(header('Name').querySelector('path')?.getAttribute('d')).toBe(UP_PATH);
    expect(header('Provider').querySelector('path')?.getAttribute('d')).toBe(IDLE_PATH);
    expect(header('Project').querySelector('path')?.getAttribute('d')).toBe(IDLE_PATH);
  });

  it('reports a clicked header through onToggleSort with that column', () => {
    const onToggleSort = vi.fn();
    renderTab({ onToggleSort });
    fireEvent.click(header('Project'));
    fireEvent.click(header('Name'));
    expect(onToggleSort.mock.calls).toEqual([['project'], ['name']]);
  });
});

describe('RosterTab cookie badge', () => {
  it('falls back to the missing badge when a page has no cookie status', () => {
    renderTab({ rosterPages: [alpha], cookieStatuses: {} });
    const badge = within(cell('Alpha', 6)).getByText('Missing');
    expect(badge.getAttribute('data-variant')).toBe('secondary');
  });

  it('falls back to the missing badge for an unknown cookie status', () => {
    renderTab({ rosterPages: [alpha], cookieStatuses: { Alpha: 'repaired-someday' } });
    const badge = within(cell('Alpha', 6)).getByText('Missing');
    expect(badge.getAttribute('data-variant')).toBe('secondary');
  });

  it.each([
    ['valid', 'Valid', 'success'],
    ['expired', 'Expired', 'warning'],
    ['missing', 'Missing', 'secondary'],
    ['corrupt', 'Corrupt', 'error'],
  ] as const)('renders the %s status as the %s badge', (status, label, variant) => {
    renderTab({ rosterPages: [alpha], cookieStatuses: { Alpha: status } });
    const badge = within(cell('Alpha', 6)).getByText(label);
    expect(badge.getAttribute('data-variant')).toBe(variant);
  });

  it('reads the status by page name, not by integration id', () => {
    renderTab({ rosterPages: [alpha, beta], cookieStatuses: { 'page-alpha': 'valid', beta: 'valid' } });
    expect(within(cell('Alpha', 6)).getByText('Missing')).toBeTruthy();
    expect(within(cell('beta', 6)).getByText('Valid')).toBeTruthy();
  });
});

describe('RosterTab cookie actions', () => {
  it.each(['missing', 'expired'])('offers Login and no Upload for a %s cookie', (status) => {
    renderTab({ rosterPages: [alpha], cookieStatuses: { Alpha: status } });
    expect(within(cell('Alpha', 6)).getByRole('button', { name: 'Login' })).toBeTruthy();
    expect(within(cell('Alpha', 7)).queryByRole('button')).toBeNull();
  });

  it('offers Upload and no Login for a valid cookie', () => {
    renderTab({ rosterPages: [alpha], cookieStatuses: { Alpha: 'valid' } });
    expect(within(cell('Alpha', 7)).getByRole('button', { name: 'Upload' })).toBeTruthy();
    expect(within(cell('Alpha', 6)).queryByRole('button')).toBeNull();
  });

  it('offers neither Login nor Upload for a corrupt cookie', () => {
    renderTab({ rosterPages: [alpha], cookieStatuses: { Alpha: 'corrupt' } });
    expect(within(cell('Alpha', 6)).queryByRole('button')).toBeNull();
    expect(within(cell('Alpha', 7)).queryByRole('button')).toBeNull();
  });

  it('treats an absent cookie status as missing: Login, no Upload', () => {
    renderTab({ rosterPages: [alpha] });
    expect(within(cell('Alpha', 6)).getByRole('button', { name: 'Login' })).toBeTruthy();
    expect(within(cell('Alpha', 7)).queryByRole('button')).toBeNull();
  });

  it('reports Login and Upload for the page in whose row they sit', () => {
    const onTriggerLogin = vi.fn();
    const onOpenUploadForm = vi.fn();
    renderTab({
      rosterPages: [alpha, beta],
      cookieStatuses: { beta: 'valid' },
      onTriggerLogin,
      onOpenUploadForm,
    });
    fireEvent.click(within(cell('Alpha', 6)).getByRole('button', { name: 'Login' }));
    expect(onTriggerLogin).toHaveBeenCalledWith('Alpha');
    fireEvent.click(within(cell('beta', 7)).getByRole('button', { name: 'Upload' }));
    expect(onOpenUploadForm).toHaveBeenCalledWith(beta);
  });

  it('disables only the Login button of the page whose login is in flight', () => {
    renderTab({ rosterPages: [alpha, beta], loggingIn: 'Alpha' });
    const inFlight = within(cell('Alpha', 6)).getByRole('button', { name: '...' });
    expect(inFlight.hasAttribute('disabled')).toBe(true);
    expect(within(cell('beta', 6)).getByRole('button', { name: 'Login' })).toBeTruthy();
  });
});

describe('RosterTab email column redaction', () => {
  it('labels a hidden-credential page rather than offering Create', () => {
    renderTab({ rosterPages: [hiddenPage] });
    const email = cell('Hidden Credentials', 5);
    expect(within(email).getByText(ROSTER_HIDDEN_LABEL)).toBeTruthy();
    expect(within(email).queryByRole('button', { name: 'Create' })).toBeNull();
    expect(within(email).queryByText('—')).toBeNull();
  });

  it('keeps the hidden label even when email is configured and other rows get Create', () => {
    renderTab({ rosterPages: [hiddenPage, alpha] });
    expect(within(cell('Hidden Credentials', 5)).getByText(ROSTER_HIDDEN_LABEL)).toBeTruthy();
    expect(within(cell('Hidden Credentials', 5)).queryByRole('button')).toBeNull();
    expect(within(cell('Alpha', 5)).getByRole('button', { name: 'Create' })).toBeTruthy();
  });

  it('offers Create when the keys are present and null and email is configured', () => {
    renderTab({ rosterPages: [alpha] });
    const email = cell('Alpha', 5);
    expect(within(email).queryByText(ROSTER_HIDDEN_LABEL)).toBeNull();
    expect(within(email).getByRole('button', { name: 'Create' })).toBeTruthy();
  });

  it('shows the none placeholder, not the hidden label, when email is not configured', () => {
    renderTab({ rosterPages: [alpha], emailStatus: { configured: false, domain: null } });
    const email = cell('Alpha', 5);
    expect(within(email).queryByText(ROSTER_HIDDEN_LABEL)).toBeNull();
    expect(within(email).queryByRole('button', { name: 'Create' })).toBeNull();
    expect(within(email).getByText('—')).toBeTruthy();
  });

  it('shows a served alias instead of the hidden label', () => {
    renderTab({ rosterPages: [page('page-alias', 'Aliased', { email_alias: 'aliased@lab.test' })] });
    const email = cell('Aliased', 5);
    expect(within(email).getByText('aliased@lab.test')).toBeTruthy();
    expect(within(email).queryByText(ROSTER_HIDDEN_LABEL)).toBeNull();
    expect(within(email).queryByRole('button', { name: 'Create' })).toBeNull();
  });

  it('reports Create for the page in whose row it sits', () => {
    const onCreateEmailAlias = vi.fn();
    renderTab({ rosterPages: [alpha], onCreateEmailAlias });
    fireEvent.click(within(cell('Alpha', 5)).getByRole('button', { name: 'Create' }));
    expect(onCreateEmailAlias).toHaveBeenCalledWith(alpha);
  });
});

describe('RosterTab toolbar and assignment', () => {
  it('reports a project assignment with the page id and null for Unassigned', () => {
    const onAssignProject = vi.fn();
    renderTab({ rosterPages: [alpha], onAssignProject });
    fireEvent.change(within(cell('Alpha', 3)).getByRole('combobox'), { target: { value: '' } });
    expect(onAssignProject).toHaveBeenCalledWith('page-alpha', null);
    fireEvent.change(within(cell('Alpha', 3)).getByRole('combobox'), { target: { value: 'Mid' } });
    expect(onAssignProject).toHaveBeenCalledWith('page-alpha', 'Mid');
  });

  it('reports Refresh through onRefreshRoster', () => {
    const onRefreshRoster = vi.fn();
    renderTab({ onRefreshRoster });
    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
    expect(onRefreshRoster).toHaveBeenCalledTimes(1);
  });

  it('keeps the Destinations button behind email being configured', () => {
    const { unmount } = renderTab({
      emailStatus: { configured: false, domain: null },
      destinations: [dest],
      verifiedDestinations: [dest],
    });
    expect(screen.queryByRole('button', { name: /Destinations/ })).toBeNull();
    unmount();
    renderTab({ destinations: [dest], verifiedDestinations: [dest] });
    expect(screen.getByRole('button', { name: 'Destinations (1)' })).toBeTruthy();
  });

  it('shows the queue total only while something is queued or uploading', () => {
    const stats = (queued: number, uploading: number): RosterTabProps['uploadStats'] => ({
      queued, uploading, held: 0, completed: 0, failed: 0, cancelled: 0,
      active_job_id: null, queue_running: false,
    });
    const { unmount } = renderTab({ uploadStats: stats(0, 0) });
    expect(screen.queryByText(/in queue/)).toBeNull();
    unmount();
    renderTab({ uploadStats: stats(2, 1) });
    expect(screen.getByText(/in queue/).textContent).toBe('3 in queue');
  });

  it('shows the per-account queue count in its own row only', () => {
    renderTab({ rosterPages: [alpha, beta], queuedPerAccount: { beta: 2 } });
    expect(within(cell('beta', 7)).getByText('2')).toBeTruthy();
    expect(within(cell('Alpha', 7)).queryByText('2')).toBeNull();
  });

  it('marks the active project row with the active class', () => {
    renderTab({ rosterPages: [alpha, beta], activeProjectName: 'Mid' });
    expect(cell('beta', 1).closest('tr')?.className).toContain('bg-primary/5');
    expect(cell('Alpha', 1).closest('tr')?.className).not.toContain('bg-primary/5');
  });
});
