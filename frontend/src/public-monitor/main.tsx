import React from 'react';
import ReactDOM from 'react-dom/client';
import { OpportunityHome } from '../opportunities/OpportunityHome';
import { validatedPublicMonitorConfig, type PublicMonitorConfig } from './config';
import { initializePublicTheme } from './theme-store';
import './public.css';

declare const __LAICAI_PUBLIC_CONFIG__: PublicMonitorConfig;

function start() {
  initializePublicTheme();
  const root = ReactDOM.createRoot(document.getElementById('root')!);
  try {
    const config = validatedPublicMonitorConfig(__LAICAI_PUBLIC_CONFIG__);
    root.render(
      <React.StrictMode>
        <OpportunityHome config={config} />
      </React.StrictMode>,
    );
  } catch {
    root.render(
      <main className="public-config-error">
        <h1>公开盯盘配置未完成</h1>
        <p>当前没有可核对的公开行情地址，请联系页面维护者。</p>
      </main>,
    );
  }
}
start();
