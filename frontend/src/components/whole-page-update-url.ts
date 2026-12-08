/** A different query triggers a new document while preserving this site's path/query/hash. */
export function wholePageUpdateUrl(current: string, stamp = Date.now()): string {
  const url = new URL(current);
  const version = `page-${stamp}`;
  url.searchParams.set('v', url.searchParams.get('v') === version ? `${version}-new` : version);
  return url.href;
}
