import { lazy, type ComponentType, type LazyExoticComponent } from 'react';

export class PageModuleUnavailable extends Error {
  constructor() {
    super('PAGE_MODULE_UNAVAILABLE');
    this.name = 'PageModuleUnavailable';
  }
}

// Declare the resulting lazy component once at module scope, not during render.
export function deferredModule<Props extends object>(
  loader: () => Promise<{ default: ComponentType<Props> }>,
): LazyExoticComponent<ComponentType<Props>> {
  return lazy(async () => {
    try {
      return await loader();
    } catch {
      // Never retain a rejected asset URL, arbitrary message or original cause.
      // A fresh lazy type is not a reliable same-URL browser module retry.
      throw new PageModuleUnavailable();
    }
  });
}
