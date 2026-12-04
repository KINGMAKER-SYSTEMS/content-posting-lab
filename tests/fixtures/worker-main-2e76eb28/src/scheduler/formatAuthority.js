const SHA256_VERSION_RE = /^sha256:[a-f0-9]{64}$/;

export class FormatAuthorityError extends Error {
  constructor(code, message, status = 503) {
    super(message);
    this.name = 'FormatAuthorityError';
    this.code = code;
    this.status = status;
  }
}

export async function loadFormatAuthority(contentLabClient) {
  if (!contentLabClient || typeof contentLabClient.getFormatContracts !== 'function') {
    throw new FormatAuthorityError(
      'CONTENT_LAB_FORMAT_CONTRACTS_UNAVAILABLE',
      'Content Lab format-contract authority is unavailable',
    );
  }
  let response;
  try {
    response = await contentLabClient.getFormatContracts();
  } catch (error) {
    if (typeof error?.code === 'string' && error.code.startsWith('CONTENT_LAB_')) {
      throw new FormatAuthorityError(
        error.code,
        typeof error.message === 'string' && error.message ? error.message
          : 'Content Lab format-contract authority failed',
        Number.isInteger(error.status) ? error.status : 503,
      );
    }
    throw new FormatAuthorityError(
      'CONTENT_LAB_FORMAT_CONTRACTS_UNAVAILABLE',
      'Content Lab format-contract authority could not be loaded',
    );
  }
  if (!response || !Array.isArray(response.formats)
      || !SHA256_VERSION_RE.test(response.contractsRegistryVersion)
      || !SHA256_VERSION_RE.test(response.engineRegistryVersion)) {
    throw new FormatAuthorityError(
      'CONTENT_LAB_FORMAT_CONTRACTS_INVALID',
      'Content Lab format-contract authority failed its closed schema',
    );
  }
  const formats = new Map();
  for (const entry of response.formats) {
    if (!entry || typeof entry.formatSlug !== 'string' || formats.has(entry.formatSlug)) {
      throw new FormatAuthorityError(
        'CONTENT_LAB_FORMAT_CONTRACTS_INVALID',
        'Content Lab format-contract authority contains an invalid or duplicate format',
      );
    }
    formats.set(entry.formatSlug, entry);
  }
  const { engines, contentEnginesVersion } = await verifiedContentEngines(response);
  if (engines !== null) {
    // Every format must name an engine the same authority lists: a format on
    // an engine the list lacks is a split registry, not a new engine.
    for (const [slug, contract] of formats) {
      if (!engines.has(contract.contentEngine)) {
        throw new FormatAuthorityError(
          'CONTENT_LAB_FORMAT_CONTRACTS_INVALID',
          `Content Lab format ${slug} names an engine its engine list does not`,
        );
      }
    }
  }
  return Object.freeze({
    contractsRegistryVersion: response.contractsRegistryVersion,
    engineRegistryVersion: response.engineRegistryVersion,
    // THE ONE ENGINE LIST (B9): Map engine -> { label, materialSource,
    // executorKind } from the Lab's recipes/content-engines.v1.json, or null
    // for a Lab that does not serve it yet (readers then fall back to
    // domain/contentEngineLabels.js CONTENT_ENGINE_LABELS).
    engines,
    contentEnginesVersion,
    formats,
  });
}

const ENGINE_ID_RE = /^[a-z][a-z0-9_]{0,39}$/;
const ENGINE_ENTRY_KEYS = ['engine', 'executorKind', 'label', 'materialSource'];
const MAX_ENGINES = 64;

// The engine list is checked the way the Lab hashes it: sha256 over canonical
// JSON (sorted keys, no spaces) of {engine: {executorKind, label,
// materialSource}}. A list whose hash is not the one the Lab stamped — a
// truncated body, an edited entry, a proxy that re-serialized it — is refused
// whole, so the Worker never plans or labels on a list the Lab did not sign.
async function verifiedContentEngines(response) {
  const present = response.engines !== undefined || response.contentEnginesVersion !== undefined;
  if (!present) return { engines: null, contentEnginesVersion: null };
  // From here on the Lab SAID it serves a list, so an empty, unsigned or
  // malformed one is a Lab fault and the whole authority is refused: planning
  // on a half list is exactly what the hash exists to prevent. Only a Lab that
  // sends neither field falls back to the committed names.
  const invalid = (message) => new FormatAuthorityError('CONTENT_LAB_FORMAT_CONTRACTS_INVALID', message);
  if (!Array.isArray(response.engines) || response.engines.length === 0
      || response.engines.length > MAX_ENGINES
      || !SHA256_VERSION_RE.test(response.contentEnginesVersion)) {
    throw invalid('Content Lab engine list is missing its entries or its version');
  }
  const engines = new Map();
  for (const entry of response.engines) {
    if (!entry || typeof entry !== 'object' || Array.isArray(entry)
        || Object.keys(entry).sort().join(',') !== ENGINE_ENTRY_KEYS.join(',')
        || typeof entry.engine !== 'string' || !ENGINE_ID_RE.test(entry.engine) || engines.has(entry.engine)
        || !nonEmptyString(entry.label, 80) || !nonEmptyString(entry.materialSource, 60)
        || !nonEmptyString(entry.executorKind, 60)) {
      throw invalid('Content Lab engine list contains an invalid or duplicate engine');
    }
    engines.set(entry.engine, Object.freeze({
      label: entry.label, materialSource: entry.materialSource, executorKind: entry.executorKind,
    }));
  }
  const digest = await sha256Hex(canonicalEnginesJson(engines));
  if (`sha256:${digest}` !== response.contentEnginesVersion) {
    throw invalid('Content Lab engine list does not match its contentEnginesVersion');
  }
  return { engines: Object.freeze(engines), contentEnginesVersion: response.contentEnginesVersion };
}

function nonEmptyString(value, max) {
  return typeof value === 'string' && value.trim() === value && value.length > 0 && value.length <= max;
}

/** The exact bytes the Lab hashes: engines sorted by id, keys sorted, compact. */
export function canonicalEnginesJson(engines) {
  const ordered = {};
  for (const engine of [...engines.keys()].sort()) {
    const entry = engines.get(engine);
    ordered[engine] = { executorKind: entry.executorKind, label: entry.label, materialSource: entry.materialSource };
  }
  return JSON.stringify(ordered);
}

async function sha256Hex(text) {
  const bytes = new TextEncoder().encode(text);
  const digest = await globalThis.crypto.subtle.digest('SHA-256', bytes);
  return [...new Uint8Array(digest)].map((byte) => byte.toString(16).padStart(2, '0')).join('');
}

export function formatAuthorityBlocker(authority, { format, contentEngine } = {}) {
  if (!authority || !(authority.formats instanceof Map)) {
    return 'CONTENT_LAB_FORMAT_CONTRACTS_UNAVAILABLE';
  }
  const contract = authority.formats.get(format);
  if (!contract) return 'FORMAT_CONTRACT_MISSING';
  if (typeof contentEngine === 'string' && contract.contentEngine !== contentEngine) {
    return 'FORMAT_CONTRACT_ENGINE_MISMATCH';
  }
  if (contract.definitionStatus !== 'complete') return 'FORMAT_CONTRACT_INCOMPLETE';
  if (contract.executionStatus !== 'commissioned' || contract.executor === null) {
    return 'FORMAT_EXECUTOR_UNCOMMISSIONED';
  }
  return null;
}
