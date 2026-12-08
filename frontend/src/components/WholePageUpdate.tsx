import './whole-page-update.css';
import { wholePageUpdateUrl } from './whole-page-update-url';

/** Native link navigation only; no automatic reload, version check or storage mutation. */
export function WholePageUpdate() {
  return (
    <div className="whole-page-update">
      <a
        href={wholePageUpdateUrl(window.location.href)}
        onClick={(event) => {
          // An anchor may have changed since render. Preserve the URL at the user's click.
          event.currentTarget.href = wholePageUpdateUrl(window.location.href);
        }}
      >
        更新整个页面
      </a>
      <span>已保存的本地数据会保留；未提交的输入请先保存。</span>
    </div>
  );
}
