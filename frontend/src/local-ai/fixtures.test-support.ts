import type { LocalAiEvidence, LocalModel } from './contract';

export const evidence: LocalAiEvidence = {
  contract: 'local-ai-evidence/v1',
  as_of: '2026-12-08T02:00:00Z',
  scope: 'TEST:analysis-one',
  rule_version: 'screen/v1',
  items: [
    {
      instrument_id: 'STOCK:SH.600519',
      name: 'TEST 示例证券',
      facts: [{ label: '样本价格', value: '100.20' }],
      reasons: ['TEST 满足已列条件'],
      risks: ['TEST 缺少基本面证据'],
    },
  ],
};
export const model: LocalModel = { name: 'llama3:latest', digest: 'a'.repeat(64) };
