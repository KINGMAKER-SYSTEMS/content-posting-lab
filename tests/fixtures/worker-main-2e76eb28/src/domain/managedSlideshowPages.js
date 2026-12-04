// Commissioned page mappings; registered Poster and current page state stay authoritative.
const PAGES = Object.freeze([
  ['acct:culture-core-1', 'culture.core.1', '3a41465b-b829-8018-81f6-f2e081537783', 'slideshow', 'sourced_slideshow', 'ugc-slideshow'],
  ['acct:pen-pal3', 'pen.pal3', '3ed1465b-b829-809f-afb4-da66093e7f9d', 'slideshow', 'sourced_slideshow', 'image-video'],
  ['acct:twin47996', 'twin47996', '3ed1465b-b829-8056-aa9b-f8579c3210b8', 'POV', 'sourced_image', 'single-image-video'],
  ['acct:burnt-mill-rd', 'burnt.mill.rd', '3451465b-b829-80a8-b9d1-fb7e34b98ff5', 'slideshow', 'sourced_slideshow', 'ugc-slideshow'],
].map(([pageId, handle, notionPageId, niche, engine, format]) =>
  Object.freeze({pageId, handle, notionPageId, niche, engine, format})));

export function isManagedSlideshowPage(pageId) {
  return PAGES.some(row => row.pageId === pageId);
}

export function managedSlideshowProjection(page) {
  return PAGES.find(row => page?.pageId === row.pageId && page.handle === row.handle
    && page.notionPageId === row.notionPageId && page.contentNiche === row.niche
    && page.contentEngine === row.engine) ?? null;
}

// Only the new single-image format extends the existing slideshow receipt engine set.
// Recipe/publication/job and current Master Pages binding are verified at intake.
export function isTwinSingleImageSource(source) {
  const twin = PAGES[2];
  return source?.contentEngine === twin.engine && source.pageId === twin.pageId
    && source.contentNiche === twin.niche && source.recipeId === `${twin.format}:master`
    && Array.isArray(source.media) && source.media.length === 1;
}

const PHOTO_RECIPES = new Map([
  ['image-video:master', {
    pageId: 'acct:pen-pal3', niche: 'slideshow', engine: 'sourced_slideshow',
    handle: 'pen.pal3', notionPageId: '3ed1465b-b829-809f-afb4-da66093e7f9d',
    lane: 'animals', subject: 'pen-pal3', count: 3,
  }],
  ['single-image-video:master', {
    pageId: 'acct:twin47996', niche: 'POV', engine: 'sourced_image',
    handle: 'twin47996', notionPageId: '3ed1465b-b829-8056-aa9b-f8579c3210b8',
    lane: 'interiors', subject: 'twin47996', count: 1,
  }],
]);

export const MANAGED_PHOTO_ROUTE_COUNT = PHOTO_RECIPES.size;
export const PINNED_PHOTOS_MISSING = 'pinned_photos_missing';

const PLAN_KEYS = ['planSlug', 'pageId', 'libraryId', 'lane', 'subject', 'totalDurationSeconds',
  'brightnessGainFromOriginals', 'media', 'signature'];
const MEDIA_KEYS = ['key', 'sourceKey', 'sha256', 'bytes', 'duration', 'focalX', 'focalY', 'cropMode', 'kenBurns'];
const RESERVATION_KEYS = ['schema', 'reservationId', 'pageId', 'recipeId', 'recipeVersion', 'recipeSpecHash',
  'masterPagesHash', 'sourceLibraryId', 'librarySnapshotHash', 'photoPlan'];
export const MANAGED_PHOTO_RESERVATION_SCHEMA = 'content-lab.photo-plan-reservation.v1';
const SHA = /^[a-f0-9]{64}$/;
const VERSION_SHA = /^sha256:[a-f0-9]{64}$/;
const PHOTO_KEY = /^[a-z0-9][a-z0-9-]{0,63}\/[a-z0-9][a-z0-9-]{0,99}\/photos\/[a-z0-9][a-z0-9_-]{0,199}\.[a-z0-9]{1,10}$/;
const exactKeys = (value, keys) => value !== null && typeof value === 'object' && !Array.isArray(value)
  && Object.keys(value).length === keys.length && keys.every(key => Object.hasOwn(value, key));
const bounded = (value, min, max) => typeof value === 'number' && Number.isFinite(value) && value >= min && value <= max;
const photoKey = value => typeof value === 'string' && PHOTO_KEY.test(value);

export function isManagedPhotoRecipe(recipeId) {
  return PHOTO_RECIPES.has(recipeId);
}

export function managedPhotoRouteMatches({ pageId, recipeId, engine }) {
  const scope = PHOTO_RECIPES.get(recipeId);
  return Boolean(scope && scope.pageId === pageId && scope.engine === engine);
}

// These two photo contracts have exact page-owned plans. Other commissioned
// formats remain governed by Content Lab's registry and their own executors.
export function managedPhotoFormatAvailableToPage(formatSlug, { pageId, handle, notionPageId, engine }) {
  const scope = PHOTO_RECIPES.get(`${formatSlug}:master`);
  return !scope || (scope.pageId === pageId && scope.handle === handle
    && scope.notionPageId === notionPageId && scope.engine === engine);
}

export function managedPhotoPublicationMatches(source, recipeSpec, recipeId, recipeVersion) {
  const scope = PHOTO_RECIPES.get(recipeId);
  const intent = recipeSpec?.masterPages;
  return Boolean(scope && intent?.pageId === scope.pageId
    && intent.handle === scope.handle && intent.notionPageId === scope.notionPageId
    && source.recipeId === recipeId && source.recipeVersion === recipeVersion
    && source.masterPagesHash === recipeSpec.masterPagesHash
    && source.sourceLibraryId === recipeSpec.production?.sourceLibraryId);
}

function photoPlanValid(plan, scope) {
  const { lane, subject, count } = scope;
  const variant = plan?.variantIndex;
  const keys = variant === undefined ? PLAN_KEYS : [...PLAN_KEYS, 'variantIndex'];
  if (!exactKeys(plan, keys)
    || (variant !== undefined && (!Number.isInteger(variant) || variant < 1 || variant >= 200))
    || plan.planSlug !== 'page-photo-hold'
    || plan.pageId !== scope.pageId || plan.libraryId !== `syzygy:${lane}:${subject}`
    || plan.lane !== lane || plan.subject !== subject
    || plan.totalDurationSeconds !== 12 || plan.brightnessGainFromOriginals !== 0.85
    || typeof plan.signature !== 'string' || !SHA.test(plan.signature)
    || !Array.isArray(plan.media) || plan.media.length !== count) return false;

  const keysSeen = new Set();
  const originalsSeen = new Set();
  return plan.media.every(item => {
    if (!exactKeys(item, MEDIA_KEYS) || !photoKey(item.key) || !photoKey(item.sourceKey)
      || !item.key.startsWith(`${lane}/${subject}/photos/`)
      || item.key.split('/').at(-1) !== item.sourceKey.split('/').at(-1)
      || keysSeen.has(item.key) || originalsSeen.has(item.sourceKey)
      || typeof item.sha256 !== 'string' || !SHA.test(item.sha256)
      || !Number.isSafeInteger(item.bytes) || item.bytes <= 0
      || item.duration !== 12 / count || item.cropMode !== 'cover'
      || !bounded(item.focalX, 0, 1) || !bounded(item.focalY, 0, 1)) return false;
    keysSeen.add(item.key);
    originalsSeen.add(item.sourceKey);
    const motion = item.kenBurns;
    if (motion !== null && (!exactKeys(motion, ['dir', 'zoom'])
      || !['in', 'out', 'none'].includes(motion.dir) || !bounded(motion.zoom, 0, 0.5)
      || (motion.dir === 'none' ? motion.zoom !== 0 : motion.zoom <= 0)
      || (count === 1 && motion.dir !== 'none'))) return false;
    return true;
  });
}
const finite = value => typeof value === 'number' && Number.isFinite(value);
const objectKey = /^[a-z0-9][a-z0-9-]{0,63}\/[a-z0-9][a-z0-9-]{0,99}\/photos\/[a-z0-9][a-z0-9_-]{0,199}\.[a-z0-9]{1,10}$/;

// Production (serving line) plan parser: accepts the producer's varied plans
// (variantIndex, 11-13 s) for pen.pal3 and twin47996; the reservation check below
// keeps main's fixed-plan validator for Syzygy photo reservations.
// Preserve the normal producer's closed photoPlan, including ordered original
// keys and crop intent. Its signature is compared with the receipt identity;
// this parser does not claim to recompute the producer's canonical plan hash.
export function managedPhotoPlanValid(source) {
  const twin = source?.pageId === 'acct:twin47996';
  const penpal = source?.pageId === 'acct:pen-pal3';
  if (!twin && !penpal) return false;
  const row = PAGES[twin ? 2 : 1], count = twin ? 1 : 3;
  const lane = twin ? 'interiors' : 'animals', subject = twin ? 'twin47996' : 'pen-pal3';
  if (source.recipeId !== `${row.format}:master` || source.contentEngine !== row.engine
    || source.contentNiche !== row.niche) return false;
  const plan = source.photoPlan;
  const variant = plan?.variantIndex;
  const varied = Number.isInteger(variant) && variant >= 1 && variant <= 61 * 61 * 2 * 21;
  const planKeys = ['planSlug','pageId','libraryId','lane','subject','totalDurationSeconds','brightnessGainFromOriginals','media','signature'];
  if (varied) planKeys.push('variantIndex');
  if (!exactKeys(plan,planKeys)
    || plan.planSlug !== 'page-photo-hold' || source.templateSlug !== plan.planSlug
    || plan.pageId !== row.pageId || plan.libraryId !== `syzygy:${lane}:${subject}`
    || source.sourceLibraryId !== plan.libraryId || plan.lane !== lane || plan.subject !== subject
    || (varied ? (!finite(plan.totalDurationSeconds) || plan.totalDurationSeconds < 11 || plan.totalDurationSeconds > 13) : plan.totalDurationSeconds !== 12) || plan.brightnessGainFromOriginals !== 0.85
    || !/^[a-f0-9]{64}$/.test(plan.signature) || source.planSignature !== plan.signature
    || !Array.isArray(plan.media) || plan.media.length !== count
    || !Array.isArray(source.media) || source.media.length !== count) return false;
  const seen = new Set(), originals = new Set();
  return plan.media.every((item,index) => {
    if (!exactKeys(item,['key','sourceKey','sha256','bytes','duration','focalX','focalY','cropMode','kenBurns'])
      || !objectKey.test(item.key) || !objectKey.test(item.sourceKey)
      || !item.key.startsWith(`${lane}/${subject}/photos/`)
      || item.key.split('/').at(-1) !== item.sourceKey.split('/').at(-1)
      || seen.has(item.key) || originals.has(item.sourceKey)
      || item.duration !== plan.totalDurationSeconds / count || item.cropMode !== 'cover'
      || !finite(item.focalX) || item.focalX < 0 || item.focalX > 1
      || !finite(item.focalY) || item.focalY < 0 || item.focalY > 1) return false;
    seen.add(item.key); originals.add(item.sourceKey);
    const kb = item.kenBurns;
    if (kb !== null && (!exactKeys(kb,['dir','zoom']) || !['in','out','none'].includes(kb.dir)
      || !finite(kb.zoom) || kb.zoom < 0 || kb.zoom > 0.5
      || (kb.dir === 'none' ? kb.zoom !== 0 : kb.zoom <= 0))) return false;
    if (!varied && twin && kb !== null && (kb.dir !== 'none' || kb.zoom !== 0)) return false;
    const media = source.media[index];
    return media?.objectKey === item.key && media.sha256 === item.sha256 && media.bytes === item.bytes;
  });
}

export function managedPhotoReservationValid(receipt, binding = {}) {
  if (!exactKeys(receipt, RESERVATION_KEYS) || receipt.schema !== MANAGED_PHOTO_RESERVATION_SCHEMA
    || typeof receipt.reservationId !== 'string' || !/^photo-[a-f0-9]{32}$/.test(receipt.reservationId)
    || typeof receipt.recipeVersion !== 'string' || !receipt.recipeVersion.trim() || receipt.recipeVersion.length > 240
    || !['recipeSpecHash', 'masterPagesHash'].every(key => typeof receipt[key] === 'string' && VERSION_SHA.test(receipt[key]))
    || typeof receipt.librarySnapshotHash !== 'string' || !SHA.test(receipt.librarySnapshotHash)) return false;
  const scope = PHOTO_RECIPES.get(receipt.recipeId);
  return Boolean(scope && receipt.pageId === scope.pageId && photoPlanValid(receipt.photoPlan, scope)
    && receipt.sourceLibraryId === receipt.photoPlan.libraryId
    && Object.entries(binding).every(([key, value]) => receipt[key] === value));
}
