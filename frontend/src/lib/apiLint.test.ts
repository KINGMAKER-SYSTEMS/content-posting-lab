// @vitest-environment node
import { ESLint } from 'eslint';
import { expect, it } from 'vitest';

it('forbids fetch(apiUrl(...)) in SPA callers but permits the authenticated helper', async () => {
  const eslint = new ESLint();
  const source = "fetch(apiUrl('/api/projects'));";
  const [caller] = await eslint.lintText(source, { filePath: 'src/pages/Example.tsx' });
  expect(caller.messages.some((m) => m.ruleId === 'no-restricted-syntax')).toBe(true);
  const [helper] = await eslint.lintText(source, { filePath: 'src/lib/api.ts' });
  expect(helper.messages.some((m) => m.ruleId === 'no-restricted-syntax')).toBe(false);
});
