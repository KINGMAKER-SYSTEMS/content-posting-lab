// Node 26 exposes a global localStorage getter that returns undefined unless
// --localstorage-file is set, and that getter wins over jsdom. Page tests read
// window.localStorage while their modules load, so install an in-memory
// Storage on every test file before it imports anything.
const memory = new Map<string, string>();
const storage = {
  getItem: (key: string) => (memory.has(key) ? memory.get(key)! : null),
  setItem: (key: string, value: string) => { memory.set(key, String(value)); },
  removeItem: (key: string) => { memory.delete(key); },
  clear: () => { memory.clear(); },
  key: (index: number) => Array.from(memory.keys())[index] ?? null,
  get length() { return memory.size; },
};
const install = (target: object) => {
  try {
    const current = (target as { localStorage?: { getItem?: unknown } }).localStorage;
    if (typeof current?.getItem === 'function') return;
  } catch {
    // The Node getter warns and yields undefined; replace it.
  }
  Object.defineProperty(target, 'localStorage', { configurable: true, writable: true, value: storage });
};
install(globalThis);
if (typeof window !== 'undefined') install(window);
