import { describe, expect, it } from 'vitest';
import {
  cachedAssetRepresentationMatches,
  cachedAssetWithoutWire,
  type CachedAssetWitness,
} from '../../e2e/market-tcp-cache-witness';

// Public vectors from pilot2's actual c1/w1 pair, not a live artifact import.
const ASSETS = {
  'assets/index--rsz8vOi.js': 'e95ba30056f7b4f5083971339abb5b8e17d86caad86003bf9e2a9dec6ece5d6f',
  'assets/jsx-runtime-D3jfb0Ew.js':
    'a2c68294426b0ded53fa2d6c97bb39c4a51f99e5e4b23e7953a2c69298e361f8',
  'assets/index-DJoQPFws.css': '4bb96335dea71d08c5d7b26d82f822ea2ea5e8fc8117a4cfc98a16aa2fa8fa81',
  'assets/PriceChart-CqN9qDnt.js':
    'c91a87fb2b3f5b931430ba12e88ee49c4238e3229175e821f4ef5d68d505632c',
  'assets/circle-alert-Bqoio5KU.js':
    '9d07f7184931f484bdcb9a6d188cc0fdbcbebcc7a8e03afdc2ed48718e0ecba2',
  'assets/plus-BMSfCFHo.js': '436f182e81b4fa428a200caa6d4a860352edee64fd901d95c476de26587f15d5',
  'assets/installCanvasRenderer-Cv-hzD_u.js':
    '6c443e40a1748fcfc53e0ab1ddada258a92f5a78e9e81430b76f799d91bb8545',
};
const NAME = 'assets/index--rsz8vOi.js';
const SHA = ASSETS[NAME];
function witness(name = NAME): CachedAssetWitness {
  return {
    cohort: 'primed_reload',
    url: 'http://127.0.0.1:8046/' + name,
    method: 'GET',
    browser_status: 200,
    response_status: 200,
    wire_status: null,
    has_extra_info: true,
    served_from_cache: true,
    from_disk_cache: false,
    from_service_worker: false,
    from_prefetch_cache: false,
    encoded_data_length: 0,
    failed: false,
    manifest_assets: ASSETS,
    prior_cold_sha256: ASSETS[name as keyof typeof ASSETS],
  };
}

describe('normal TCP cached asset wire-unavailable witness', () => {
  it.each(Object.keys(ASSETS))('admits pilot2 w1 %s without fabricating a wire status', (name) => {
    const input = witness(name);
    const before = structuredClone(input);
    expect(cachedAssetWithoutWire(input)).toBe(true);
    expect(cachedAssetRepresentationMatches(input, ASSETS[name as keyof typeof ASSETS])).toBe(true);
    expect(input).toEqual(before);
    expect(input.wire_status).toBeNull();
    expect(input.has_extra_info).toBe(true);
  });

  it.each<[string, Partial<CachedAssetWitness>]>([
    ['cold cohort', { cohort: 'cold' }],
    ['unknown cohort', { cohort: 'cached' }],
    ['API despite a manifest digest', { url: 'http://127.0.0.1:8046/api/v1/instruments' }],
    ['document', { url: 'http://127.0.0.1:8046/' }],
    ['foreign origin', { url: 'http://127.0.0.1:8000/' + NAME }],
    ['credentials', { url: 'http://user@127.0.0.1:8046/' + NAME }],
    ['asset query', { url: 'http://127.0.0.1:8046/' + NAME + '?v=1' }],
    ['asset fragment', { url: 'http://127.0.0.1:8046/' + NAME + '#x' }],
    ['malformed URL', { url: ':' }],
    ['unknown static asset', { url: 'http://127.0.0.1:8046/assets/unknown.js' }],
    ['non GET', { method: 'HEAD' }],
    ['PW non200', { browser_status: 304 }],
    ['CDP non200', { response_status: 304 }],
    ['wire304 is not this exception', { wire_status: 304 }],
    ['wire200 is not unavailable', { wire_status: 200 }],
    ['not explicitly served from cache', { served_from_cache: false }],
    ['service worker', { from_service_worker: true }],
    ['prefetch', { from_prefetch_cache: true }],
    ['unfinished', { encoded_data_length: null }],
    ['nonzero transferred bytes', { encoded_data_length: 1 }],
    ['nonfinite transferred bytes', { encoded_data_length: Number.NaN }],
    ['failed load', { failed: true }],
    ['not in manifest', { manifest_assets: {} }],
    ['malformed manifest digest', { manifest_assets: { [NAME]: 'x'.repeat(64) } }],
    ['uppercase manifest digest', { manifest_assets: { [NAME]: SHA.toUpperCase() } }],
    ['missing cold representation', { prior_cold_sha256: undefined }],
    ['foreign cold representation', { prior_cold_sha256: 'f'.repeat(64) }],
  ])('rejects %s rather than bypassing the original ExtraInfo guard', (_name, change) => {
    const input = { ...witness(), ...change };
    expect(cachedAssetWithoutWire(input)).toBe(false);
    expect(cachedAssetRepresentationMatches(input, SHA)).toBe(false);
  });

  it('does not treat a disk flag or encoded length alone as the cache event', () => {
    expect(
      cachedAssetWithoutWire({ ...witness(), served_from_cache: false, from_disk_cache: true }),
    ).toBe(false);
  });

  it('does not require or rewrite the observed erroneous hasExtraInfo flag', () => {
    const input = { ...witness(), has_extra_info: false };
    expect(cachedAssetWithoutWire(input)).toBe(true);
    expect(input.has_extra_info).toBe(false);
  });

  it('a false ExtraInfo flag cannot bypass the cold binding of a cache event', () => {
    const input = { ...witness(), has_extra_info: false, prior_cold_sha256: undefined };
    expect(cachedAssetWithoutWire(input)).toBe(false);
    expect(cachedAssetRepresentationMatches(input, SHA)).toBe(false);
  });

  it.each([undefined, null, '', 'f'.repeat(64), SHA.toUpperCase()])(
    'requires the actual current representation SHA, not only a prior body (%s)',
    (bodyHash) => {
      expect(cachedAssetRepresentationMatches(witness(), bodyHash)).toBe(false);
    },
  );

  it('accepts only the three-way manifest/cold/current representation equality', () => {
    expect(cachedAssetRepresentationMatches(witness(), SHA)).toBe(true);
    expect(
      cachedAssetRepresentationMatches({ ...witness(), prior_cold_sha256: 'f'.repeat(64) }, SHA),
    ).toBe(false);
  });
});
