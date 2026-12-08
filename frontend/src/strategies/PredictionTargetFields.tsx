import {
  defaultPredictionTarget,
  predictionTargetIssue,
  type PredictionTarget,
} from './prediction-target';
import { ReadonlyFields } from './WorkspaceParts';

export function PredictionTargetSummary({ target }: { target?: PredictionTarget | null }) {
  if (!target) return <p className="sw-note">仅趋势观察 · 未设置明确预测目标，不计命中率。</p>;
  return (
    <div className="sw-prediction-summary">
      <ReadonlyFields
        fields={[
          ['预测对象', '方向 · 不复权收盘到收盘价格变化'],
          ['评价时点', `基准收盘 → 此后第 ${target.horizon_sessions} 个明确交易日的收盘`],
          ['偏多条件（含等号）', `价格变化比例 ≥ ${target.up_threshold}`],
          ['偏空条件（含等号）', `价格变化比例 ≤ ${target.down_threshold}`],
        ]}
      />
      <p className="sw-note">
        两阈值之间为中性；不以自然日代替交易日。不含分红再投资，不代表总回报。发布仅冻结目标，不产生预测记录，也不启用真实任务。
      </p>
    </div>
  );
}

export function PredictionTargetFields({
  target,
  disabled,
  onChange,
}: {
  target?: PredictionTarget | null;
  disabled: boolean;
  onChange: (target: PredictionTarget | null) => void;
}) {
  const issue = predictionTargetIssue(target);
  return (
    <div className="sw-subsection sw-prediction-target" role="group" aria-label="明确预测目标">
      <div className="sw-prediction-heading">
        <h3>明确预测目标</h3>
        <span className="badge badge-neutral">可选</span>
      </div>
      <label className="sw-prediction-toggle">
        <input
          type="checkbox"
          checked={Boolean(target)}
          disabled={disabled}
          onChange={(event) => onChange(event.target.checked ? defaultPredictionTarget() : null)}
        />
        启用明确预测目标
      </label>
      {target && (
        <div className="sw-form-grid sw-prediction-inputs">
          <label className="sw-field">
            预测跨度（交易日）
            <input
              aria-label="预测跨度（交易日）"
              type="number"
              min={1}
              max={60}
              step={1}
              value={target.horizon_sessions}
              disabled={disabled}
              onChange={(event) =>
                onChange({ ...target, horizon_sessions: Number(event.target.value) })
              }
            />
            <small>从基准收盘到此后第 N 个明确交易日收盘，默认 5。</small>
          </label>
          <label className="sw-field">
            上涨阈值（比例）
            <input
              aria-label="上涨阈值（比例）"
              inputMode="decimal"
              value={target.up_threshold}
              disabled={disabled}
              onChange={(event) => onChange({ ...target, up_threshold: event.target.value })}
            />
            <small>0.01 表示 +1%；允许 (0, 1]，等于阈值也计入偏多。</small>
          </label>
          <label className="sw-field">
            下跌阈值（比例）
            <input
              aria-label="下跌阈值（比例）"
              inputMode="decimal"
              value={target.down_threshold}
              disabled={disabled}
              onChange={(event) => onChange({ ...target, down_threshold: event.target.value })}
            />
            <small>-0.01 表示 -1%；允许 [-1, 0)，等于阈值也计入偏空。</small>
          </label>
        </div>
      )}
      {issue ? (
        <p className="sw-prediction-error" role="alert">
          {issue}
        </p>
      ) : (
        <PredictionTargetSummary target={target} />
      )}
    </div>
  );
}
