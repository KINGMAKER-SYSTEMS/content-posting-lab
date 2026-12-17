/**
 * Preview helpers for the intake email alias (Pipeline IntakeModal, step 1).
 *
 * These mirror the server's slug rules exactly, so the preview shows the same
 * alias the backend mints:
 * - `routers/pipeline.py` `_slug_alias`: lowercase, map every character that is
 *   not alphanumeric or one of `-.` `_` to `-`, strip leading/trailing `-` and
 *   `.` only (not `_`), and fall back to `unknown` when nothing remains.
 * - `routers/pipeline.py` `_mint_random_alias` sends `{slug}@{CF_EMAIL_DOMAIN}`,
 *   where `CF_EMAIL_DOMAIN` is the operator-configured Cloudflare zone.
 */

export const DEFAULT_EMAIL_DOMAIN = 'risingtidesviral.com';

export function slugAlias(username: string): string {
  const s = username.trim().toLowerCase();
  const cleaned = Array.from(s)
    .map((c) => (c === '-' || c === '_' || c === '.' || /\p{L}|\p{N}/u.test(c) ? c : '-'))
    .join('')
    .replace(/^[.-]+|[.-]+$/g, '');
  return cleaned || 'unknown';
}

/** Full alias preview: slug + configured domain (falling back to the default). */
export function previewIntakeEmail(localPart: string, domain?: string | null): string {
  const slug = slugAlias(localPart);
  const configured = (domain ?? '').trim().toLowerCase();
  return `${slug}@${configured || DEFAULT_EMAIL_DOMAIN}`;
}
