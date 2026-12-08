import { describe, expect, it } from 'vitest';
import { publicReference } from './public-evidence';

describe('public evidence reference rendering', () => {
  it.each(['https://example.org/data?year=2026#units', 'http://example.org/calendar'])(
    '%s is an explicit public web link',
    (reference) => {
      expect(publicReference(reference)).toEqual({ label: reference, href: reference });
    },
  );
  it.each([
    'TEST:audit-v1',
    'javascript:alert(1)',
    'data:text/html,<script>alert(1)</script>',
    '//example.org/path',
    'file:///C:/audit.txt',
    '<img src=x onerror=alert(1)>',
    'https://bad host/path',
  ])('%s remains text, never active content', (reference) => {
    expect(publicReference(reference)).toEqual({ label: reference });
  });
  it.each([
    'https://user:password@example.org',
    'https://example.org?access_token=hidden',
    'https://example.org?api%5Fkey=hidden',
    'https://example.org#token=hidden',
    'Authorization: Bearer hidden',
    'password=hidden',
  ])('hides credential-bearing reference %s', (reference) => {
    expect(publicReference(reference)).toEqual({ label: '含认证信息的引用已隐藏' });
  });
});
