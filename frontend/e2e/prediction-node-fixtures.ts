import { JSDOM } from 'jsdom';

// Wire fixtures share a runtime module with the app's one-time DOM marker read.
// Supply a real Node-local document only while importing those fixture modules.
// This does not alter the native page's document or the product marker protocol.
export async function predictionNodeFixtures<T>(load: () => Promise<T>): Promise<T> {
  const localDom = new JSDOM('<!doctype html><html><head></head><body></body></html>', {
    url: 'https://prediction-fixture.invalid',
  });
  const previous = Object.getOwnPropertyDescriptor(globalThis, 'document');
  Object.defineProperty(globalThis, 'document', {
    configurable: true,
    value: localDom.window.document,
  });
  try {
    return await load();
  } finally {
    if (previous) Object.defineProperty(globalThis, 'document', previous);
    else Reflect.deleteProperty(globalThis, 'document');
    localDom.window.close();
  }
}
