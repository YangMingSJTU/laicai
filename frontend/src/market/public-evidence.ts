// Evidence refs are public identifiers, not arbitrary provider objects or credentials.
const credentialKey =
  /(?:password|passwd|secret|token|api[-_]?key|authorization|credential|signature|session[-_]?id)/i;
const credentialAssignment =
  /(?:password|passwd|secret|token|api[-_]?key|authorization|credential|signature|session[-_]?id)\s*[:=]/i;

export function publicReference(reference: string): { label: string; href?: string } {
  const value = reference.trim();
  if (credentialAssignment.test(value)) return { label: '含认证信息的引用已隐藏' };
  if (!/^https?:\/\//i.test(value) || /[\s\\]/.test(value)) return { label: value };
  try {
    const url = new URL(value);
    if (
      url.username ||
      url.password ||
      [...url.searchParams.keys()].some((key) => credentialKey.test(key))
    )
      return { label: '含认证信息的引用已隐藏' };
    return { label: value, href: url.href };
  } catch {
    return { label: value };
  }
}
