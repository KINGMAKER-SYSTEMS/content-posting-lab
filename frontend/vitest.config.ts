import path from 'path';
import { configDefaults, defineConfig } from 'vitest/config';

// Node >= 23 (including the 26.x local runner) exposes an experimental
// webstorage global: a globalThis.localStorage getter that wins over jsdom's
// own storage and breaks suites that read window.localStorage while modules
// load. Run the forked test workers with the flag that removes it. Node < 23
// has no such flag (it would be a bad option), so CI on Node 20 passes none.
// src/test-setup.ts keeps a defensive in-memory Storage shim on top.
const nodeMajor = Number(process.versions.node.split('.')[0]);
const forkExecArgv = nodeMajor >= 23 ? ['--no-experimental-webstorage'] : [];

export default defineConfig({
  resolve: {
    alias: {
      '@': path.resolve(__dirname, './src'),
    },
  },
  test: {
    environment: 'jsdom',
    globals: true,
    setupFiles: ['src/test-setup.ts'],
    exclude: [...configDefaults.exclude, 'src/__tests__/e2e/**'],
    poolOptions: {
      forks: { execArgv: forkExecArgv },
    },
  },
});
