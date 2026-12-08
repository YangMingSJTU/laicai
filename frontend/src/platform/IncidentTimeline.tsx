import { useState, type ReactNode } from 'react';
import { ChevronDown } from 'lucide-react';
import { Button } from '../components/ui/button';
import type { AlertScope } from './alerts-api';
import type { IncidentRow } from './incident-api';
import { timelineError } from './incident-timeline-api';
import { useIncidentTimeline } from './use-incident-timeline';
import { TaskTransitionSummary } from './TaskTransitionSnapshot';
import { transitionAssessmentText } from './task-transition-api';
import { ConfirmationTransitionSummary } from './ConfirmationTransitionSnapshot';
import { confirmationAssessmentText } from './confirmation-transition-api';
import { ValuationTransitionSummary } from './ValuationTransitionSnapshot';
import { valuationAssessmentText } from './valuation-transition-api';
import { CorporateTransitionSummary } from './CorporateTransitionSnapshot';
import { corporateAssessmentText } from './corporate-transition-api';
import { ComparisonTransitionSummary } from './ComparisonTransitionSnapshot';
import { comparisonAssessmentText } from './comparison-transition-api';
import { DecisionTransitionSummary } from './DecisionTransitionSnapshot';
import { decisionAssessmentText } from './decision-transition-api';
import './incident-timeline.css';

const labels = {
  observed: '来源观测',
  not_reported: '本次未再报告（未证明恢复）',
  acknowledged: '人工知悉（不是恢复）',
};
const states = {
  open: '当时需处理',
  waiting: '当时待依据',
  recovered: '当时已有恢复依据',
  closed: '当时已关闭',
  unverified: '未证明恢复',
};
function stamp(value: string) {
  return (
    <time dateTime={value} title={value}>
      {new Intl.DateTimeFormat('zh-CN', {
        timeZone: 'Asia/Shanghai',
        year: 'numeric',
        month: '2-digit',
        day: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
        second: '2-digit',
        hour12: false,
      }).format(new Date(value))}
    </time>
  );
}
type Props = {
  scope: AlertScope;
  outer: IncidentRow;
  watermark: number;
  withdraw: (error: unknown, currentQueryKey?: readonly unknown[]) => void;
  renderSnapshot: (row: IncidentRow) => ReactNode;
};
function TimelineList({ scope, outer, watermark, withdraw, renderSnapshot }: Props) {
  const timeline = useIncidentTimeline(scope, outer, watermark, withdraw);
  return (
    <div className="incident-timeline-content">
      <p className="incident-timeline-boundary">
        仅查看所选事件头之前已保留的变化，不是完整故障历史，也不代表当前健康。旧知悉不作用于新事件；此处不能确认、重试或补做历史事件。
      </p>
      {!!timeline.error && (
        <p className="incident-notice incident-error" role="alert">
          {timelineError(timeline.error)}
          {timeline.snapshot && '保留的是固定时点的旧事件，未追加不可信记录。'}
        </p>
      )}
      {!timeline.snapshot && timeline.pending && (
        <p role="status" className="incident-notice">
          正在读取此记录的变化历史，其他内容仍可使用。
        </p>
      )}
      {timeline.snapshot && (
        <>
          <p className="incident-timeline-reading">
            固定水位 {timeline.snapshot.watermark} · 读取 {stamp(timeline.snapshot.checked_at)} ·
            北京时间 · 所选头 v{timeline.snapshot.total_events}
          </p>
          <ol className="incident-timeline-events" aria-label="此记录已保留的事件">
            {timeline.items.map((entry) => {
              const row = entry.record;
              return (
                <li key={row.event_id} data-event-type={entry.event_type}>
                  <div className="incident-timeline-event-heading">
                    <h5>
                      v{row.version} ·{' '}
                      {entry.event_type === 'observed' &&
                      (row.snapshot.task_transition ||
                        row.snapshot.confirmation_transition ||
                        row.snapshot.valuation_transition ||
                        row.snapshot.corporate_transition ||
                        row.snapshot.comparison_transition ||
                        row.snapshot.decision_transition)
                        ? '来源转换记录'
                        : labels[entry.event_type]}
                    </h5>
                    <span>
                      {row.snapshot.decision_transition
                        ? decisionAssessmentText(row.snapshot.decision_transition)
                        : row.snapshot.comparison_transition
                          ? comparisonAssessmentText(row.snapshot.comparison_transition)
                          : row.snapshot.corporate_transition
                            ? corporateAssessmentText(row.snapshot.corporate_transition)
                            : row.snapshot.valuation_transition
                              ? valuationAssessmentText(row.snapshot.valuation_transition)
                              : row.snapshot.confirmation_transition
                                ? confirmationAssessmentText(row.snapshot.confirmation_transition)
                                : row.snapshot.task_transition
                                  ? transitionAssessmentText(row.snapshot.task_transition)
                                  : states[row.state]}
                    </span>
                  </div>
                  <p className="incident-timeline-time">
                    平台记录 {stamp(row.recorded_at)} · 观测 {stamp(row.detected_at)} · 北京时间
                  </p>
                  <TaskTransitionSummary row={row} />
                  <ConfirmationTransitionSummary row={row} />
                  <ValuationTransitionSummary row={row} />
                  <CorporateTransitionSummary row={row} />
                  <ComparisonTransitionSummary row={row} />
                  <DecisionTransitionSummary row={row} />
                  {entry.event_type === 'not_reported' && (
                    <p className="incident-timeline-warning">
                      本次未再报告，未证明恢复；保留的是之前的来源快照。
                    </p>
                  )}
                  {entry.event_type === 'acknowledged' && (
                    <p className="incident-timeline-boundary">
                      只知悉当时所见事件版本，不隐藏问题，也不证明任务成功或资金已释放。
                    </p>
                  )}
                  {row.history_terminal && (
                    <p className="incident-timeline-warning">历史终态仅供核对，不可补做。</p>
                  )}
                  <details className="incident-evidence">
                    <summary>
                      展开此事件的当时依据 <ChevronDown size={13} />
                    </summary>
                    <dl>
                      <div>
                        <dt>事件编号</dt>
                        <dd>
                          <code>{row.event_id}</code>
                        </dd>
                      </div>
                      <div>
                        <dt>前一事件</dt>
                        <dd>
                          <code>
                            {entry.previous_event_id ?? '首次平台观测，没有更早的已保留事件'}
                          </code>
                        </dd>
                      </div>
                      <div>
                        <dt>全局事件水位</dt>
                        <dd>{entry.sequence}（不是金融账本版本）</dd>
                      </div>
                      <div>
                        <dt>原来源发生时点</dt>
                        <dd>{row.source_occurred_at ? stamp(row.source_occurred_at) : '未记录'}</dd>
                      </div>
                      {renderSnapshot(row)}
                      {row.acknowledgement && (
                        <>
                          <div>
                            <dt>当时知悉的事件</dt>
                            <dd>
                              <code>{row.acknowledgement.acknowledged_event_id}</code>
                            </dd>
                          </div>
                          <div>
                            <dt>当时知悉时点</dt>
                            <dd>{stamp(row.acknowledgement.acknowledged_at)} · 北京时间</dd>
                          </div>
                        </>
                      )}
                    </dl>
                  </details>
                </li>
              );
            })}
          </ol>
          <div className="incident-timeline-pagination">
            <p>
              已显示 {timeline.items.length} / {timeline.snapshot.total_events} 个事件 ·
              新变化需刷新上层异常记录
            </p>
            {timeline.next && (
              <Button
                size="small"
                variant="outline"
                disabled={timeline.loadingMore || timeline.changed}
                onClick={() => void timeline.append()}
              >
                {timeline.loadingMore ? '正在读取更早事件' : '再加载 20 个更早事件'}
              </Button>
            )}
          </div>
        </>
      )}
    </div>
  );
}
export function IncidentTimeline(props: Props) {
  const [expanded, setExpanded] = useState(false);
  return (
    <section className="incident-timeline" aria-label="此记录的变化历史">
      <Button
        className="incident-timeline-toggle"
        size="small"
        variant="ghost"
        aria-expanded={expanded}
        onClick={() => setExpanded(!expanded)}
      >
        查看此记录的变化历史 <ChevronDown size={13} />
      </Button>
      {expanded && <TimelineList {...props} />}
    </section>
  );
}
