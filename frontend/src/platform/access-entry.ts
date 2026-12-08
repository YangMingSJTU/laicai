export function accessEntryEnabled(
  document: Document,
  explicit = import.meta.env.VITE_LAICAI_AUTH,
): boolean {
  return (
    explicit === '1' ||
    document.querySelector('meta[name="laicai-access"]')?.getAttribute('content') === 'password'
  );
}
