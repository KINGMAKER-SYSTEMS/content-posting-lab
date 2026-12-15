import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { useWebSocket } from './useWebSocket';

class MockSocket {
  static OPEN = 1;
  static CLOSING = 2;
  static CLOSED = 3;
  static instances: MockSocket[] = [];
  readyState = 0;
  onopen?: (event: Event) => void;
  onclose?: (event: CloseEvent) => void;
  onmessage?: (event: MessageEvent) => void;
  onerror?: (event: Event) => void;
  send = vi.fn();
  constructor(_url: string) { MockSocket.instances.push(this); }
  open() { this.readyState = 1; this.onopen?.(new Event('open')); }
  close() { this.readyState = MockSocket.CLOSING; }
  deliverClose() { this.readyState = MockSocket.CLOSED; this.onclose?.(new CloseEvent('close')); }
}

beforeEach(() => {
  vi.useFakeTimers();
  MockSocket.instances = [];
  vi.stubGlobal('WebSocket', MockSocket);
});
afterEach(() => { cleanup(); vi.useRealTimers(); vi.unstubAllGlobals(); });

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
