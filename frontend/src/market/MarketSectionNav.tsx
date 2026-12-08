import { useLayoutEffect, useRef, useState } from 'react';
import './MarketSectionNav.css';

type SectionLink = { id: string; label: string };

export function MarketSectionNav({
  label,
  sections,
}: {
  label: string;
  sections: readonly SectionLink[];
}) {
  const navigation = useRef<HTMLElement>(null);
  const [present, setPresent] = useState<string[]>([]);
  const [current, setCurrent] = useState<string | null>(null);

  useLayoutEffect(() => {
    const nav = navigation.current;
    if (!nav) return;
    const root = nav.closest('.stock-market, .published-market') ?? nav.parentElement;
    if (!root) return;
    let stopped = false;
    let frame = 0;
    let observed: HTMLElement[] = [];
    const targets = () =>
      sections.flatMap(({ id }) => {
        const element = document.getElementById(id);
        return element instanceof HTMLElement && root.contains(element) ? [element] : [];
      });
    const measure = () => {
      if (stopped) return;
      const visible = targets().filter((element) => {
        if (element.closest('[hidden]')) return false;
        for (
          let ancestor: HTMLElement | null = element;
          ancestor;
          ancestor = ancestor.parentElement
        ) {
          if (getComputedStyle(ancestor).display === 'none') return false;
          if (ancestor === root) break;
        }
        return true;
      });
      const ids = visible.map((element) => element.id);
      setPresent((previous) =>
        previous.length === ids.length && previous.every((id, index) => id === ids[index])
          ? previous
          : ids,
      );
      // A mounted anchor may be zero-height, but only drawn sections can be current.
      const measured = visible
        .map((element) => ({ element, rect: element.getBoundingClientRect() }))
        .filter(({ rect }) => rect.height > 0);
      let active: string | null = measured[0]?.element.id ?? null;
      let nearestTop = -Infinity;
      for (const { element, rect } of measured) {
        const offset = Number.parseFloat(getComputedStyle(element).scrollMarginTop) || 0;
        if (rect.top <= offset + 1 && rect.top > nearestTop) {
          active = element.id;
          nearestTop = rect.top;
        }
      }
      const page = document.documentElement;
      if (
        page.clientHeight > 0 &&
        page.scrollHeight > page.clientHeight &&
        window.scrollY + page.clientHeight >= page.scrollHeight - 1
      )
        active = measured.at(-1)?.element.id ?? null;
      setCurrent((previous) => (previous === active ? previous : active));
    };
    const schedule = () => {
      if (stopped || frame) return;
      frame = requestAnimationFrame(() => {
        frame = 0;
        measure();
      });
    };
    const resize = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(schedule);
    const observeTargets = () => {
      const elements = targets();
      if (
        observed.length === elements.length &&
        observed.every((element, index) => element === elements[index])
      )
        return;
      observed = elements;
      resize?.disconnect();
      resize?.observe(root);
      elements.forEach((element) => resize?.observe(element));
    };
    const mutations = new MutationObserver(() => {
      observeTargets();
      schedule();
    });
    mutations.observe(root, {
      childList: true,
      subtree: true,
      attributes: true,
      attributeFilter: ['hidden', 'style'],
    });
    observeTargets();
    measure();
    window.addEventListener('scroll', schedule, { passive: true });
    window.addEventListener('resize', schedule);
    window.addEventListener('hashchange', schedule);
    return () => {
      stopped = true;
      cancelAnimationFrame(frame);
      window.removeEventListener('scroll', schedule);
      window.removeEventListener('resize', schedule);
      window.removeEventListener('hashchange', schedule);
      mutations.disconnect();
      resize?.disconnect();
    };
  }, [sections]);

  return (
    <nav ref={navigation} className="real-section-nav market-section-nav" aria-label={label}>
      {sections
        .filter(({ id }) => present.includes(id))
        .map(({ id, label: text }) => (
          <a
            href={`#${id}`}
            key={id}
            className={current === id ? 'active' : undefined}
            aria-current={current === id ? 'location' : undefined}
          >
            {text}
          </a>
        ))}
    </nav>
  );
}
