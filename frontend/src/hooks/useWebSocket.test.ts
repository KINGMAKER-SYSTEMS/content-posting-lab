import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { useWebSocket } from './useWebSocket';

class MockSocket {
  static OPEN = 1;
  static CLOSING = 2;
  static CLOSED = 3;
  static instances: MockSocket[] = [];
  readonly url: string;
  readyState = 0;
  onopen?: (event: Event) => void;
  onclose?: (event: CloseEvent) => void;
  onmessage?: (event: MessageEvent) => void;
  onerror?: (event: Event) => void;
  send = vi.fn();
  constructor(url: string) { this.url = url; MockSocket.instances.push(this); }
  open() { this.readyState = 1; this.onopen?.(new Event('open')); }
  close = vi.fn<(code?: number, reason?: string) => void>(() => {
    this.readyState = MockSocket.CLOSING;
  });
  deliverClose(event = new CloseEvent('close')) {
    this.readyState = MockSocket.CLOSED;
    this.onclose?.(event);
  }
}

beforeEach(() => {
  vi.useFakeTimers();
  MockSocket.instances = [];
  vi.stubGlobal('WebSocket', MockSocket);
});
afterEach(() => { cleanup(); vi.useRealTimers(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

it('replays start OR calls onOpen, never both on reconnect', () => {
  const onOpen = vi.fn(() => result.current.sendMessage({ action: 'start' }));
  const { result } = renderHook(() => useWebSocket('ws://localhost/job', { onOpen }));
  const first = MockSocket.instances[0];
  act(() => first.open());
  expect(first.send).toHaveBeenCalledTimes(1);
  act(() => first.deliverClose());
  act(() => vi.advanceTimersByTime(3000));
  const second = MockSocket.instances[1];
  act(() => second.open());
  expect(second.send).toHaveBeenCalledTimes(1);
  expect(second.send).toHaveBeenCalledWith(JSON.stringify({ action: 'start' }));
  expect(onOpen).toHaveBeenCalledTimes(1);
});

it('flushes a queued start without replaying it or invoking onOpen', () => {
  const onOpen = vi.fn();
  const { result } = renderHook(() => useWebSocket('ws://localhost/job', { onOpen }));
  act(() => MockSocket.instances[0].open());
  act(() => MockSocket.instances[0].deliverClose());
  act(() => result.current.sendMessage({ action: 'start', value: 'new' }));
  act(() => vi.advanceTimersByTime(3000));
  const second = MockSocket.instances[1];
  act(() => second.open());
  expect(second.send).toHaveBeenCalledTimes(1);
  expect(second.send).toHaveBeenCalledWith(JSON.stringify({ action: 'start', value: 'new' }));
  expect(onOpen).toHaveBeenCalledTimes(1);
});

it('calls onOpen on reconnect when no start payload is saved', () => {
  const onOpen = vi.fn();
  renderHook(() => useWebSocket('ws://localhost/job', { onOpen }));
  act(() => MockSocket.instances[0].open());
  act(() => MockSocket.instances[0].deliverClose());
  act(() => vi.advanceTimersByTime(3000));
  act(() => MockSocket.instances[1].open());
  expect(onOpen).toHaveBeenCalledTimes(2);
});

it('keeps a quiet connection alive while pong messages arrive', () => {
  renderHook(() => useWebSocket('ws://localhost/job'));
  const socket = MockSocket.instances[0];
  act(() => socket.open());
  for (let i = 0; i < 4; i++) {
    act(() => vi.advanceTimersByTime(30_000));
    expect(socket.readyState).toBe(MockSocket.OPEN);
    act(() => socket.onmessage?.(new MessageEvent('message', { data: '{"event":"pong"}' })));
  }
  expect(socket.send).toHaveBeenCalledTimes(4);
});


it.each(['manual reconnect', 'URL replacement'])('ignores retired socket events after %s', (replacement) => {
  const onMessage = vi.fn();
  const onOpen = vi.fn();
  const onClose = vi.fn();
  const onError = vi.fn();
  const shouldReconnect = vi.fn(() => true);
  const { result, rerender } = renderHook(
    ({ url }) => useWebSocket(url, { onMessage, onOpen, onClose, onError, shouldReconnect }),
    { initialProps: { url: 'ws://localhost/first' } },
  );
  const first = MockSocket.instances[0];
  act(() => first.open());

  if (replacement === 'manual reconnect') {
    act(() => result.current.reconnect());
  } else {
    rerender({ url: 'ws://localhost/second' });
  }
  expect(first.readyState).toBe(MockSocket.CLOSING);
  expect(MockSocket.instances).toHaveLength(2);
  const second = MockSocket.instances[1];
  act(() => second.open());

  act(() => {
    first.onmessage?.(new MessageEvent('message', { data: 'stale' }));
    first.onerror?.(new Event('error'));
    first.onopen?.(new Event('open'));
    first.deliverClose();
  });
  expect(onMessage).not.toHaveBeenCalled();
  expect(onError).not.toHaveBeenCalled();
  expect(onClose).not.toHaveBeenCalled();
  expect(shouldReconnect).not.toHaveBeenCalled();
  expect(onOpen).toHaveBeenCalledTimes(2);
  expect(result.current.isConnected).toBe(true);
  expect(result.current.error).toBeNull();
  act(() => result.current.sendMessage({ action: 'current' }));
  expect(second.send).toHaveBeenCalledWith(JSON.stringify({ action: 'current' }));
  expect(first.send).not.toHaveBeenCalled();

  // Keep the replacement alive across heartbeat ticks and any stale retry timer.
  for (let i = 0; i < 3; i++) {
    act(() => vi.advanceTimersByTime(30_000));
    act(() => second.onmessage?.(new MessageEvent('message', { data: 'pong' })));
  }
  expect(onMessage).toHaveBeenCalledTimes(3);
  expect(second.send).toHaveBeenCalledTimes(4);
  expect(second.readyState).toBe(MockSocket.OPEN);
  expect(result.current.isConnected).toBe(true);
  expect(MockSocket.instances).toHaveLength(2);
});

it('closes the socket with 4000 and clears the heartbeat after 45s without messages', () => {
  renderHook(() => useWebSocket('ws://localhost/job'));
  const socket = MockSocket.instances[0];
  act(() => socket.open());

  act(() => vi.advanceTimersByTime(30_000));
  expect(socket.send).toHaveBeenCalledTimes(1);
  expect(socket.send).toHaveBeenCalledWith(JSON.stringify({ action: 'ping' }));
  expect(socket.close).not.toHaveBeenCalled();
  expect(socket.readyState).toBe(MockSocket.OPEN);

  act(() => vi.advanceTimersByTime(30_000));
  expect(socket.close).toHaveBeenCalledTimes(1);
  expect(socket.close).toHaveBeenCalledWith(4000, 'heartbeat timeout');
  expect(socket.readyState).toBe(MockSocket.CLOSING);
  expect(socket.send).toHaveBeenCalledTimes(1);
  expect(vi.getTimerCount()).toBe(0);

  act(() => vi.advanceTimersByTime(60_000));
  expect(socket.close).toHaveBeenCalledTimes(1);
  expect(socket.send).toHaveBeenCalledTimes(1);
});

it('stops reconnecting and sets disconnected when shouldReconnect returns false', () => {
  const onClose = vi.fn();
  const shouldReconnect = vi.fn(() => false);
  const { result } = renderHook(() =>
    useWebSocket('ws://localhost/job', { onClose, shouldReconnect }),
  );
  const socket = MockSocket.instances[0];
  act(() => socket.open());

  const closeEvent = new CloseEvent('close', { code: 1000, reason: 'done' });
  act(() => socket.deliverClose(closeEvent));

  expect(onClose).toHaveBeenCalledWith(closeEvent);
  expect(shouldReconnect).toHaveBeenCalledWith(closeEvent);
  expect(result.current.status).toBe('disconnected');
  expect(result.current.isConnected).toBe(false);
  expect(result.current.error).toBeNull();
  expect(vi.getTimerCount()).toBe(0);

  act(() => vi.advanceTimersByTime(60_000));
  expect(MockSocket.instances).toHaveLength(1);
  expect(result.current.status).toBe('disconnected');
});

it('backs off exponentially up to maxReconnectDelayMs and enters error state when exhausted', () => {
  vi.spyOn(document, 'hidden', 'get').mockReturnValue(false);
  const { result } = renderHook(() =>
    useWebSocket('ws://localhost/job', {
      maxReconnectAttempts: 4,
      maxReconnectDelayMs: 5000,
    }),
  );

  const expectedDelays = [1000, 2000, 4000, 5000];
  for (let i = 0; i < expectedDelays.length; i++) {
    const delay = expectedDelays[i];
    act(() => MockSocket.instances[i].deliverClose());
    expect(result.current.status).toBe('reconnecting');

    act(() => vi.advanceTimersByTime(delay - 1));
    expect(MockSocket.instances).toHaveLength(i + 1);

    act(() => vi.advanceTimersByTime(1));
    expect(MockSocket.instances).toHaveLength(i + 2);
  }

  act(() => MockSocket.instances[4].deliverClose());
  expect(result.current.status).toBe('error');
  expect(result.current.error).toBe('Connection lost. Reconnect attempts exhausted.');
  expect(result.current.reconnectAttempts).toBe(4);
  expect(result.current.isConnected).toBe(false);
  expect(vi.getTimerCount()).toBe(0);

  act(() => vi.advanceTimersByTime(60_000));
  expect(MockSocket.instances).toHaveLength(5);
  expect(result.current.status).toBe('error');
});

it('enforces a 3s minimum reconnect delay while the tab is hidden', () => {
  vi.spyOn(document, 'hidden', 'get').mockReturnValue(true);
  renderHook(() =>
    useWebSocket('ws://localhost/job', {
      maxReconnectAttempts: 3,
      maxReconnectDelayMs: 10_000,
    }),
  );

  const expectedDelays = [3000, 3000, 4000];
  for (let i = 0; i < expectedDelays.length; i++) {
    const delay = expectedDelays[i];
    act(() => MockSocket.instances[i].deliverClose());

    act(() => vi.advanceTimersByTime(delay - 1));
    expect(MockSocket.instances).toHaveLength(i + 1);

    act(() => vi.advanceTimersByTime(1));
    expect(MockSocket.instances).toHaveLength(i + 2);
  }
});

it('does not replay the start payload on reconnect after clearStartPayload', () => {
  const onOpen = vi.fn();
  const { result } = renderHook(() => useWebSocket('ws://localhost/job', { onOpen }));
  const first = MockSocket.instances[0];
  act(() => first.open());
  act(() => result.current.sendMessage({ action: 'start', jobId: 'job-1' }));
  expect(first.send).toHaveBeenCalledTimes(1);
  expect(first.send).toHaveBeenCalledWith(JSON.stringify({ action: 'start', jobId: 'job-1' }));

  act(() => result.current.clearStartPayload());
  act(() => first.deliverClose());
  act(() => vi.advanceTimersByTime(3000));

  const second = MockSocket.instances[1];
  act(() => second.open());
  expect(second.send).not.toHaveBeenCalled();
  expect(onOpen).toHaveBeenCalledTimes(2);
});

it('sets error state when the WebSocket constructor throws', () => {
  class ThrowingWebSocket {
    static OPEN = 1;
    constructor() {
      throw new Error('Failed to construct WebSocket');
    }
  }
  vi.stubGlobal('WebSocket', ThrowingWebSocket);

  const { result } = renderHook(() => useWebSocket('ws://localhost/invalid'));
  expect(result.current.status).toBe('error');
  expect(result.current.error).toBe('Failed to initialize WebSocket');
  expect(result.current.isConnected).toBe(false);
});

it('closes with 1000 cleanup and cancels heartbeat and reconnect timers on unmount', () => {
  const onClose = vi.fn();
  const active = renderHook(() => useWebSocket('ws://localhost/job', { onClose }));
  const first = MockSocket.instances[0];
  act(() => first.open());
  expect(vi.getTimerCount()).toBe(1);

  active.unmount();
  expect(first.close).toHaveBeenCalledTimes(1);
  expect(first.close).toHaveBeenCalledWith(1000, 'cleanup');
  expect(vi.getTimerCount()).toBe(0);

  act(() => vi.advanceTimersByTime(120_000));
  expect(first.send).not.toHaveBeenCalled();
  expect(first.close).toHaveBeenCalledTimes(1);
  expect(MockSocket.instances).toHaveLength(1);

  act(() => first.deliverClose());
  expect(onClose).not.toHaveBeenCalled();
  expect(MockSocket.instances).toHaveLength(1);

  const reconnecting = renderHook(() => useWebSocket('ws://localhost/job-2'));
  const second = MockSocket.instances[1];
  act(() => second.open());
  act(() => second.deliverClose());
  expect(vi.getTimerCount()).toBe(1);

  reconnecting.unmount();
  expect(vi.getTimerCount()).toBe(0);

  act(() => vi.advanceTimersByTime(60_000));
  expect(MockSocket.instances).toHaveLength(2);
});

it('closes with 1000 cleanup, sets disconnected, and cancels timers when url changes to null', () => {
  const { result, rerender } = renderHook(
    ({ url }: { url: string | null }) => useWebSocket(url),
    { initialProps: { url: null as string | null } },
  );
  expect(result.current.status).toBe('disconnected');
  expect(MockSocket.instances).toHaveLength(0);

  rerender({ url: 'ws://localhost/job' });
  const first = MockSocket.instances[0];
  act(() => first.open());
  expect(result.current.status).toBe('connected');
  expect(vi.getTimerCount()).toBe(1);

  rerender({ url: null });
  expect(first.close).toHaveBeenCalledTimes(1);
  expect(first.close).toHaveBeenCalledWith(1000, 'cleanup');
  expect(result.current.status).toBe('disconnected');
  expect(result.current.isConnected).toBe(false);
  expect(vi.getTimerCount()).toBe(0);

  act(() => vi.advanceTimersByTime(120_000));
  expect(first.send).not.toHaveBeenCalled();
  expect(MockSocket.instances).toHaveLength(1);

  rerender({ url: 'ws://localhost/job-2' });
  const second = MockSocket.instances[1];
  act(() => second.open());
  act(() => second.deliverClose());
  expect(result.current.status).toBe('reconnecting');
  expect(vi.getTimerCount()).toBe(1);

  rerender({ url: null });
  expect(result.current.status).toBe('disconnected');
  expect(vi.getTimerCount()).toBe(0);

  act(() => vi.advanceTimersByTime(60_000));
  expect(MockSocket.instances).toHaveLength(2);
});
