// Independent original receipt. Never fill a missing record from this constant.
export type PredictionReviewDocument = {
  name: string;
  method: 'GET' | 'POST';
  url: string;
  byte_length: number;
  sha256: string;
  received_at: string;
};
export type PredictionUseReview = {
  review_hash: string;
  payload: {
    contract: 'baostock-local-prediction-use-review/v1';
    reviewed_at: string;
    source_id: string;
    source_evidence_hash: string;
    instrument_id: string;
    calendar_year: number;
    purpose: 'personal_local_direction_research';
    documents: PredictionReviewDocument[];
    scope: {
      personal_local_only: boolean;
      direction_research: boolean;
      public_hosting: boolean;
      redistribution: boolean;
      derived_export: boolean;
      commercial_use: boolean;
      order_submission: boolean;
      simulation: boolean;
    };
    basis: string;
    remaining_ambiguity: string;
    official_authorization_letter: boolean;
  };
};

function freeze<T>(value: T): T {
  if (typeof value === 'object' && value !== null) {
    Object.values(value).forEach(freeze);
    Object.freeze(value);
  }
  return value;
}

// This fixed pair is the only supported review, independent of today's permissions.
// Exact recursive comparison also rejects unknown fields and receipt normalization.
export const ORIGINAL_PREDICTION_USE_REVIEW: PredictionUseReview = freeze({
  review_hash: 'a578f1a17285842c2ef292c90b7c84da4386c3d682cd0e0cc87f9facf620cf9c',
  payload: {
    contract: 'baostock-local-prediction-use-review/v1',
    reviewed_at: '2026-10-25T06:01:02.601608+00:00',
    source_id: 'baostock-etf-daily-v1',
    source_evidence_hash: '184768e419254b98ab964616f2b4f29fae3acb2d638d66091baded00d7c2cee3',
    instrument_id: 'XSHG:510300',
    calendar_year: 2026,
    purpose: 'personal_local_direction_research',
    documents: [
      {
        name: 'home.md',
        method: 'POST',
        url: 'https://www.baostock.com/helpdocs/api/markdown/home.md',
        byte_length: 10167,
        sha256: '6a931ebea4ff858c46cf89e6c8f448b755cceab10071a35265b576ff09545884',
        received_at: '2026-10-25T05:59:17.012280+00:00',
      },
      {
        name: 'DailyUpdates.md',
        method: 'POST',
        url: 'https://www.baostock.com/helpdocs/api/markdown/DailyUpdates.md',
        byte_length: 15120,
        sha256: 'ddb5f1e153c44ab0e76cebd4506ff0075def6d8884c7fd1d2cd523e2f75a70c8',
        received_at: '2026-10-25T05:59:17.188576+00:00',
      },
      {
        name: 'agreement',
        method: 'GET',
        url: 'https://www.baostock.com/articleMall/api/contract?contract_status=1&contract_type=1',
        byte_length: 17011,
        sha256: '71bd9741c9fe4617f3370bbcb546330865218986b549ccab5764f5a43ba023fb',
        received_at: '2026-10-25T05:59:17.340383+00:00',
      },
      {
        name: 'disclaimer',
        method: 'GET',
        url: 'https://www.baostock.com/articleMall/api/contract?contract_status=1&contract_type=5',
        byte_length: 2542,
        sha256: '4172ee9f39f0e33f12be4e84d319fa066a5b48655aa1ea572f6ce905159e9d13',
        received_at: '2026-10-25T05:59:17.509210+00:00',
      },
    ],
    scope: {
      personal_local_only: true,
      direction_research: true,
      public_hosting: false,
      redistribution: false,
      derived_export: false,
      commercial_use: false,
      order_submission: false,
      simulation: false,
    },
    basis:
      'Official API local storage/analysis and ETF moving-average analysis; existing private user scope.',
    remaining_ambiguity:
      'Marketplace content/derivative terms do not expressly resolve anonymous API numerical local analysis.',
    official_authorization_letter: false,
  },
});

function sameOriginal(value: unknown, original: unknown): boolean {
  if (typeof original !== 'object' || original === null) return value === original;
  if (typeof value !== 'object' || value === null) return false;
  if (Array.isArray(original)) {
    return (
      Array.isArray(value) &&
      value.length === original.length &&
      Object.keys(value).length === original.length &&
      original.every(
        (entry, index) => Object.hasOwn(value, index) && sameOriginal(value[index], entry),
      )
    );
  }
  if (Array.isArray(value)) return false;
  const expected = original as Record<string, unknown>;
  const supplied = value as Record<string, unknown>;
  return (
    Object.keys(supplied).length === Object.keys(expected).length &&
    Object.keys(expected).every(
      (key) => Object.hasOwn(supplied, key) && sameOriginal(supplied[key], expected[key]),
    )
  );
}

export function isOriginalPredictionUseReview(value: unknown): value is PredictionUseReview {
  return sameOriginal(value, ORIGINAL_PREDICTION_USE_REVIEW);
}
