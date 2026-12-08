import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { expect, it } from 'vitest';
import { isStrategyRelease } from './api';
import { isObservationRuntime } from './observation-api';
import { parsePredictionInputPreview } from './prediction-input-api';

it.skipIf(process.env.LAICAI_PREDICTION_INPUT_CROSSSTACK !== '1')(
  '实际独立PG/HTTP响应由前端原解析器接受，不修改来源或原时点',
  () => {
    const xml = new DOMParser().parseFromString(
      readFileSync(
        resolve(process.cwd(), '../artifacts/prediction-input-preview-pg-final-20261020.xml'),
        'utf8',
      ),
      'application/xml',
    );
    expect(xml.querySelector('parsererror')).toBeNull();
    for (const suite of xml.querySelectorAll('testsuite'))
      for (const key of ['failures', 'errors', 'skipped'])
        expect(Number(suite.getAttribute(key))).toBe(0);
    const rows = [...xml.querySelectorAll('property[name="prediction_input_public_dto"]')];
    expect(rows).toHaveLength(1);
    const captured = JSON.parse(rows[0].getAttribute('value')!);
    expect(isStrategyRelease(captured.release)).toBe(true);
    expect(isObservationRuntime(captured.runtime, captured.release)).toBe(true);
    expect(captured.runtime.latest_observation).not.toBeNull();
    const parsed = parsePredictionInputPreview(
      captured.preview,
      captured.release,
      captured.runtime.latest_observation,
    );
    expect(parsed.data_mode).toBe('fixture');
    expect(parsed.market.sample_count).toBe(30);
    expect(parsed.status).toBe('not_checked');
    expect(parsed.checks[5]).toEqual({
      category: 'prediction_use',
      status: 'not_checked',
      reason_code: 'FIXTURE_PREVIEW_ONLY',
    });
    expect(parsed).toEqual(captured.preview);
  },
);
