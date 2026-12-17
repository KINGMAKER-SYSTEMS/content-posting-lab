import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

type Store = typeof import('./workflowStore').useWorkflowStore;

// Mirrors the constants in workflowStore.ts so the tests read as the rules
// they pin. The store does not export them.
const DEDUP_WINDOW_MS = 5000;
const NOTIFICATION_TTL_MS = 5000;
const MAX_VISIBLE_NOTIFICATIONS = 5;

// The store reads localStorage once, while the module is evaluated, so seed
// storage first and re-evaluate the module for every test.
async function loadStore(): Promise<Store> {
  vi.resetModules();
  const mod = await import('./workflowStore');
  return mod.useWorkflowStore;
}

function list(store: Store) {
  return store.getState().notifications;
}

function messages(store: Store): string[] {
  return list(store).map((n) => n.message);
}

beforeEach(() => {
  localStorage.clear();
  vi.useFakeTimers();
  vi.setSystemTime(new Date('2026-06-01T12:00:00Z'));
});

afterEach(() => {
  vi.useRealTimers();
});

describe('workflowStore.addNotification dedup', () => {
  it('collapses a repeat inside the dedup window into one entry marked (×N)', async () => {
    const store = await loadStore();
    const { addNotification } = store.getState();

    addNotification('success', 'Saved');
    addNotification('success', 'Saved');
    // The third repeat still matches: dedup is on baseMessage, not on the
    // already rewritten "Saved (×2)" message.
    addNotification('success', 'Saved');

    expect(list(store)).toHaveLength(1);
    expect(list(store)[0]).toMatchObject({
      message: 'Saved (×3)',
      baseMessage: 'Saved',
      count: 3,
    });
  });

  it('dedups on type and baseMessage together', async () => {
    const store = await loadStore();
    const { addNotification } = store.getState();

    addNotification('success', 'Done');
    addNotification('error', 'Done');
    addNotification('success', 'Other');

    expect(list(store).map((n) => [n.type, n.message])).toEqual([
      ['success', 'Done'],
      ['error', 'Done'],
      ['success', 'Other'],
    ]);
  });

  it('starts a new entry when the repeat lands outside the dedup window', async () => {
    const store = await loadStore();
    const { addNotification } = store.getState();

    addNotification('info', 'Ping');
    // Move the clock without running timers, so the first entry is still listed.
    vi.setSystemTime(Date.now() + DEDUP_WINDOW_MS);
    addNotification('info', 'Ping');

    expect(messages(store)).toEqual(['Ping', 'Ping']);
    expect(list(store).map((n) => n.count)).toEqual([1, 1]);
  });

  it('resets the collapsed entry\'s createdAt and timeout so the old timer cannot drop it', async () => {
    const store = await loadStore();
    const t0 = Date.now();
    store.getState().addNotification('success', 'Saved');

    vi.advanceTimersByTime(4000);
    store.getState().addNotification('success', 'Saved');

    // createdAt moved to the latest repeat, and only the new timeout is pending.
    expect(list(store)[0].createdAt).toBe(t0 + 4000);
    expect(vi.getTimerCount()).toBe(1);

    // The first timeout would have fired at t0+5000; the collapsed entry
    // survives it and expires one TTL after the latest repeat (t0+9000).
    vi.advanceTimersByTime(999);
    expect(messages(store)).toEqual(['Saved (×2)']);
    vi.advanceTimersByTime(1);
    expect(messages(store)).toEqual(['Saved (×2)']);
    vi.advanceTimersByTime(NOTIFICATION_TTL_MS - 1 - 1000);
    expect(messages(store)).toEqual(['Saved (×2)']);
    vi.advanceTimersByTime(1);
    expect(list(store)).toHaveLength(0);
    expect(vi.getTimerCount()).toBe(0);
  });
});

describe('workflowStore notifications TTL and cap', () => {
  it('dismisses a notification after its TTL', async () => {
    const store = await loadStore();
    store.getState().addNotification('info', 'Ping');

    vi.advanceTimersByTime(NOTIFICATION_TTL_MS - 1);
    expect(messages(store)).toEqual(['Ping']);

    vi.advanceTimersByTime(1);
    expect(list(store)).toHaveLength(0);
  });

  it('caps the visible list and clears the evicted entry\'s timeout', async () => {
    const store = await loadStore();
    const { addNotification } = store.getState();

    for (let i = 1; i <= MAX_VISIBLE_NOTIFICATIONS + 1; i += 1) {
      addNotification('info', `n${i}`);
    }

    // The oldest entry is the one dropped; the rest keep their order.
    expect(messages(store)).toEqual(['n2', 'n3', 'n4', 'n5', 'n6']);
    // Six timeouts were set; the evicted entry's was cleared.
    expect(vi.getTimerCount()).toBe(MAX_VISIBLE_NOTIFICATIONS);

    vi.advanceTimersByTime(NOTIFICATION_TTL_MS);
    expect(list(store)).toHaveLength(0);
  });

  it('clears the timer when a notification is removed by hand', async () => {
    const store = await loadStore();
    store.getState().addNotification('success', 'A');
    store.getState().addNotification('error', 'B');

    const [a] = list(store);
    store.getState().removeNotification(a.id);
    // Removing an id that is no longer listed is a no-op.
    store.getState().removeNotification(a.id);

    expect(messages(store)).toEqual(['B']);
    expect(vi.getTimerCount()).toBe(1);

    // The surviving entry still expires on its own schedule.
    vi.advanceTimersByTime(NOTIFICATION_TTL_MS);
    expect(list(store)).toHaveLength(0);
    expect(vi.getTimerCount()).toBe(0);
  });
});

describe('workflowStore legacy activeProject migration', () => {
  it('converts a stored activeProject {name} into activeProjectName and removes the legacy key', async () => {
    localStorage.setItem('activeProject', JSON.stringify({ name: 'x' }));

    const store = await loadStore();

    expect(store.getState().activeProjectName).toBe('x');
    expect(localStorage.getItem('activeProjectName')).toBe('x');
    expect(localStorage.getItem('activeProject')).toBeNull();
  });

  it('prefers the current activeProjectName key over a leftover legacy value', async () => {
    localStorage.setItem('activeProjectName', 'current');
    localStorage.setItem('activeProject', JSON.stringify({ name: 'legacy' }));

    const store = await loadStore();

    expect(store.getState().activeProjectName).toBe('current');
    expect(localStorage.getItem('activeProjectName')).toBe('current');
  });

  it('removes a malformed legacy value without throwing', async () => {
    localStorage.setItem('activeProject', '{not json');

    const store = await loadStore();

    expect(store.getState().activeProjectName).toBeNull();
    expect(localStorage.getItem('activeProjectName')).toBeNull();
    expect(localStorage.getItem('activeProject')).toBeNull();
  });

  it('removes a legacy value that has no usable name', async () => {
    localStorage.setItem('activeProject', JSON.stringify({ other: 1 }));

    const store = await loadStore();

    expect(store.getState().activeProjectName).toBeNull();
    expect(localStorage.getItem('activeProjectName')).toBeNull();
    expect(localStorage.getItem('activeProject')).toBeNull();
  });

  it('starts with no project when nothing is stored', async () => {
    const store = await loadStore();

    expect(store.getState().activeProjectName).toBeNull();
  });
});
