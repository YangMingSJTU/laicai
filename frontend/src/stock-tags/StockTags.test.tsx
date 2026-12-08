import { fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { getStockClassification } from './catalog';
import { StockTags } from './StockTags';

vi.mock('./catalog', () => ({ getStockClassification: vi.fn() }));

type Classification = NonNullable<ReturnType<typeof getStockClassification>>;
function classification(): Classification {
  return {
    instrumentId: 'STOCK:SH.600001',
    name: 'TEST分类标的',
    industry: {
      name: 'TEST行业原名',
      standard: 'TEST分类标准',
      updatedOn: null,
      receivedAt: '2026-12-08T05:00:00.123456Z',
      sourceLabel: 'TEST行业来源',
      sourceUrl: 'https://example.test/industry',
    },
    concepts: {
      status: 'unavailable',
      items: [],
      updatedOn: null,
      receivedAt: null,
      sourceLabel: 'TEST概念来源',
      sourceUrl: 'https://example.test/concepts',
    },
  };
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(getStockClassification).mockReturnValue(classification());
  vi.stubGlobal('fetch', vi.fn());
});
afterEach(() => vi.unstubAllGlobals());

it('does not classify ETFs and reports an unknown stock without inventing an industry', () => {
  const view = render(<StockTags instrumentId="ETF:SH.510300" name="TEST基金" />);
  expect(view.container).toBeEmptyDOMElement();
  expect(getStockClassification).not.toHaveBeenCalled();
  vi.mocked(getStockClassification).mockReturnValue(null);
  view.rerender(<StockTags instrumentId="STOCK:SH.600002" name="TEST未知股票" />);
  expect(screen.getByText('分类待补充')).toBeInTheDocument();
  expect(view.container.querySelector('details')).toBeNull();
  expect(fetch).not.toHaveBeenCalled();
});

it('keeps unavailable concepts unknown and discloses original provenance only on expansion', () => {
  const view = render(<StockTags instrumentId="STOCK:SH.600001" name="TEST分类标的" />);
  const preview = within(view.container.querySelector('.stock-tags-preview')! as HTMLElement);
  expect(preview.getByText('TEST行业原名')).toBeInTheDocument();
  expect(preview.getByText('概念待核实')).toBeInTheDocument();
  const details = view.container.querySelector('details')!;
  expect(details).not.toHaveAttribute('open');
  fireEvent.click(screen.getByText('分类详情'));
  expect(details).toHaveAttribute('open');
  const industry = within(screen.getByRole('region', { name: '行业分类依据' }));
  expect(industry.getByText('TEST分类标准')).toBeInTheDocument();
  expect(industry.getByText('来源未提供')).toBeInTheDocument();
  expect(industry.getByText('2026-12-08 13:00:00（上海时间）')).toHaveAttribute(
    'dateTime',
    '2026-12-08T05:00:00.123456Z',
  );
  expect(industry.getByRole('link', { name: '查看来源' })).toHaveAttribute(
    'href',
    'https://example.test/industry',
  );
  expect(fetch).not.toHaveBeenCalled();
});

it('previews at most two exact concept names and keeps every concept in the native disclosure', () => {
  const base = classification();
  const value: Classification = {
    ...base,
    concepts: {
      ...base.concepts,
      status: 'available',
      items: [
        { id: 'one', name: '原文AI概念' },
        { id: 'two', name: '<img src=x onerror=alert(1)>' },
        { id: 'three', name: '第三项原名' },
        { id: 'four', name: '很长且不含空格的概念原名ABCDEFGHIJKLMNOPQRSTUVWXYZ' },
      ],
      updatedOn: '2026-12-07',
      receivedAt: '2026-12-08T05:00:01Z',
    },
  };
  vi.mocked(getStockClassification).mockReturnValue(value);
  const view = render(<StockTags instrumentId="STOCK:SH.600001" name="TEST分类标的" />);
  const preview = view.container.querySelector('.stock-tags-preview')!;
  expect(preview.querySelectorAll('[data-tag-kind="concept"]')).toHaveLength(2);
  expect(within(preview as HTMLElement).queryByText('第三项原名')).toBeNull();
  expect(view.container.querySelector('img')).toBeNull();
  fireEvent.click(screen.getByText('分类详情'));
  expect(view.container.querySelectorAll('.stock-tags-all-concepts li')).toHaveLength(4);
  expect(screen.getByText('第三项原名')).toBeInTheDocument();
  expect(screen.getByText('2026-12-07')).toHaveAttribute('dateTime', '2026-12-07');
  expect(screen.getByRole('heading', { name: '已收录主题概念' })).toBeInTheDocument();
  expect(
    screen.getByText(
      '概念按东方财富板块口径收录，不含指数、交易资格及估值等分类；不代表主营业务认定或完整概念清单。',
    ),
  ).toBeInTheDocument();
  expect(screen.getByText('分类为资料快照，未随五分钟行情刷新。')).toBeInTheDocument();
});

it('rejects a classification returned for another identity or name', () => {
  const value = classification();
  vi.mocked(getStockClassification).mockReturnValue({ ...value, instrumentId: 'STOCK:SH.600002' });
  const view = render(<StockTags instrumentId="STOCK:SH.600001" name="TEST分类标的" />);
  expect(screen.getByText('分类待补充')).toBeInTheDocument();
  vi.mocked(getStockClassification).mockReturnValue({ ...value, name: 'TEST另一名称' });
  view.rerender(<StockTags instrumentId="STOCK:SH.600001" name="TEST分类标的" />);
  expect(screen.getByText('分类待补充')).toBeInTheDocument();
  expect(view.container.querySelector('details')).toBeNull();
});

it('distinguishes an unreported concept source and never creates unsafe provenance links', () => {
  const base = classification();
  const value: Classification = {
    ...base,
    industry: null,
    concepts: { ...base.concepts, status: 'not_reported', sourceUrl: 'javascript:alert(1)' },
  };
  vi.mocked(getStockClassification).mockReturnValue(value);
  const view = render(<StockTags instrumentId="STOCK:SH.600001" name="TEST分类标的" />);
  expect(screen.getByText('行业待补充')).toBeInTheDocument();
  expect(screen.getByText('概念未报告')).toBeInTheDocument();
  fireEvent.click(screen.getByText('分类详情'));
  expect(screen.getByText('概念未报告；所属情况仍需按来源核对。')).toBeInTheDocument();
  expect(view.container.querySelector('a')).toBeNull();
  expect(screen.getByText('来源链接未提供')).toBeInTheDocument();
  expect(fetch).not.toHaveBeenCalled();
});

it('formats receipt clocks in Shanghai while preserving UTC precision and the separate source day', () => {
  const base = classification();
  const value: Classification = {
    ...base,
    industry: {
      ...base.industry!,
      updatedOn: '2026-12-07',
      receivedAt: '2026-12-07T20:15:30.654321Z',
    },
  };
  vi.mocked(getStockClassification).mockReturnValue(value);
  render(<StockTags instrumentId="STOCK:SH.600001" name="TEST分类标的" />);
  fireEvent.click(screen.getByText('分类详情'));
  const industry = within(screen.getByRole('region', { name: '行业分类依据' }));
  expect(industry.getByText('2026-12-07')).toHaveAttribute('dateTime', '2026-12-07');
  expect(industry.getByText('2026-12-08 04:15:30（上海时间）')).toHaveAttribute(
    'dateTime',
    '2026-12-07T20:15:30.654321Z',
  );
  expect(fetch).not.toHaveBeenCalled();
});
