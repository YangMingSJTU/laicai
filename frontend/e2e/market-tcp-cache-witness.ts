/** Test-only observation guard. It never invents network status or reads a body. */
export type CachedAssetWitness = {
  cohort: string;
  url: string;
  method: string;
  browser_status: number | null;
  response_status: number | null;
  wire_status: number | null;
  has_extra_info: boolean;
  served_from_cache: boolean;
  from_disk_cache: boolean;
  from_service_worker: boolean;
  from_prefetch_cache: boolean;
  encoded_data_length: number | null;
  failed: boolean;
  manifest_assets: Readonly<Record<string, string>>;
  prior_cold_sha256: string | undefined;
};

const SHA256 = /^[0-9a-f]{64}$/;

export function cachedAssetWithoutWire(value: CachedAssetWitness): boolean {
  let url: URL;
  try {
    url = new URL(value.url);
  } catch {
    return false;
  }
  const name = url.pathname.slice(1);
  const manifestSha256 = Object.hasOwn(value.manifest_assets, name)
    ? value.manifest_assets[name]
    : undefined;
  return (
    value.cohort === 'primed_reload' &&
    url.origin === 'http://127.0.0.1:8046' &&
    !url.username &&
    !url.password &&
    !url.search &&
    !url.hash &&
    url.pathname.startsWith('/assets/') &&
    value.method === 'GET' &&
    value.browser_status === 200 &&
    value.response_status === 200 &&
    value.wire_status === null &&
    value.served_from_cache === true &&
    value.from_service_worker === false &&
    value.from_prefetch_cache === false &&
    value.encoded_data_length === 0 &&
    value.failed === false &&
    typeof manifestSha256 === 'string' &&
    SHA256.test(manifestSha256) &&
    value.prior_cold_sha256 === manifestSha256
  );
}

export function cachedAssetRepresentationMatches(
  value: CachedAssetWitness,
  actualBodySha256: unknown,
): boolean {
  return (
    cachedAssetWithoutWire(value) &&
    actualBodySha256 === value.manifest_assets[new URL(value.url).pathname.slice(1)]
  );
}
