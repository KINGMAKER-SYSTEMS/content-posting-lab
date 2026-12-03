import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { useWebSocket } from './useWebSocket';

class MockSocket {
  static OPEN = 1;
  static instances: MockSocket[] = [];
  readyState = 0;
  onopen?: (event: Event) => void;
  onclose?: (event: CloseEvent) => void;
  onmessage?: (event: MessageEvent) => void;
  send = vi.fn();
  constructor(_url: string) { MockSocket.instances.push(this); }
  open() { this.readyState = 1; this.onopen?.(new Event('open')); }
  close() { this.readyState = 3; this.onclose?.(new CloseEvent('close')); }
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
  act(() => first.close());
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
  act(() => MockSocket.instances[0].close());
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
  act(() => MockSocket.instances[0].close());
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
