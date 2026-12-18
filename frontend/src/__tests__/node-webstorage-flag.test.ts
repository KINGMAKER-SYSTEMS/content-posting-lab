import { describe, expect, it } from 'vitest';

// vitest.config.ts passes --no-experimental-webstorage to the forked test
// workers on Node >= 23, where the experimental webstorage global otherwise
// wins over jsdom and breaks suites at load time. On CI's Node 20 the flag
// does not exist, so this is a no-op there.
const nodeMajor = Number(process.versions.node.split('.')[0]);

describe('vitest worker node flags', () => {
  it('disables the experimental webstorage global on Node >= 23', () => {
    if (nodeMajor < 23) {
      expect(process.execArgv).not.toContain('--no-experimental-webstorage');
      return;
    }
    expect(process.execArgv).toContain('--no-experimental-webstorage');
    expect(globalThis.localStorage?.getItem('missing-key')).toBeNull();
  });
});
