import { describe, expect, it } from 'vitest';
import { DEFAULT_EMAIL_DOMAIN, previewIntakeEmail, slugAlias } from './aliasPreview';

describe('slugAlias (mirrors routers/pipeline.py _slug_alias)', () => {
  it('lowercases and keeps alphanumerics, dots, hyphens and underscores', () => {
    expect(slugAlias('Samb-Truck_04')).toBe('samb-truck_04');
  });

  it('maps other characters to hyphens', () => {
    expect(slugAlias('sam b!x')).toBe('sam-b-x');
  });

  it('strips leading and trailing dots and hyphens only', () => {
    expect(slugAlias('..foo..')).toBe('foo');
    expect(slugAlias('--foo--')).toBe('foo');
    expect(slugAlias('.-foo-.')).toBe('foo');
    expect(slugAlias('_foo_')).toBe('_foo_');
  });

  it('falls back to unknown when nothing remains', () => {
    expect(slugAlias('!!!')).toBe('unknown');
    expect(slugAlias('')).toBe('unknown');
    expect(slugAlias('   ')).toBe('unknown');
    expect(slugAlias('...')).toBe('unknown');
  });

  it('keeps unicode letters and numbers like the server', () => {
    expect(slugAlias('Émile2')).toBe('émile2');
  });
});

describe('previewIntakeEmail', () => {
  it('uses the configured domain', () => {
    expect(previewIntakeEmail('Samb-Truck-04', 'mail.example.org')).toBe(
      'samb-truck-04@mail.example.org',
    );
  });

  it('falls back to the default domain when none is configured', () => {
    expect(previewIntakeEmail('samb-truck-04')).toBe(`samb-truck-04@${DEFAULT_EMAIL_DOMAIN}`);
    expect(previewIntakeEmail('samb-truck-04', null)).toBe(`samb-truck-04@${DEFAULT_EMAIL_DOMAIN}`);
    expect(previewIntakeEmail('samb-truck-04', '  ')).toBe(`samb-truck-04@${DEFAULT_EMAIL_DOMAIN}`);
  });

  it('previews the unknown fallback with the configured domain', () => {
    expect(previewIntakeEmail('!!!', 'mail.example.org')).toBe('unknown@mail.example.org');
  });

  it('previews ..foo.. as foo with the configured domain', () => {
    expect(previewIntakeEmail('..foo..', 'mail.example.org')).toBe('foo@mail.example.org');
  });
});
