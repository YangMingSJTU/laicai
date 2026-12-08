export type PublicMonitorConfig = Readonly<{
  contract: 'public-monitor-config/v1';
  public_api_origin: string;
  expected_host: string;
  base_path: string;
}>;

/** A build binds one explicit Funnel host; URLs never come from query strings or storage. */
export function publicMonitorConfig(env: Record<string, string | undefined>): PublicMonitorConfig {
  const origin = env.VITE_LAICAI_PUBLIC_API_ORIGIN;
  const host = env.VITE_LAICAI_PUBLIC_API_HOST;
  const base = env.VITE_LAICAI_PUBLIC_BASE_PATH ?? '/';
  const label = /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/;
  if (
    !host ||
    host.length > 253 ||
    !host.endsWith('.ts.net') ||
    host.split('.').length < 4 ||
    !host.split('.').every((part) => label.test(part))
  )
    throw new Error('PUBLIC_MONITOR_HOST_INVALID');
  if (!origin || !/^https:\/\/[a-z0-9.-]+\/?$/.test(origin))
    throw new Error('PUBLIC_MONITOR_ORIGIN_INVALID');
  const url = new URL(origin);
  if (
    url.protocol !== 'https:' ||
    url.hostname !== host ||
    url.port ||
    url.username ||
    url.password ||
    url.pathname !== '/' ||
    url.search ||
    url.hash
  )
    throw new Error('PUBLIC_MONITOR_ORIGIN_INVALID');
  if (
    base !== '/' &&
    (!/^\/(?:[A-Za-z0-9_-][A-Za-z0-9._-]*\/)+$/.test(base) ||
      base.split('/').some((segment) => segment === '.' || segment === '..'))
  )
    throw new Error('PUBLIC_MONITOR_BASE_PATH_INVALID');
  return Object.freeze({
    contract: 'public-monitor-config/v1',
    public_api_origin: url.origin,
    expected_host: host,
    base_path: base,
  });
}

export function validatedPublicMonitorConfig(config: PublicMonitorConfig): PublicMonitorConfig {
  if (config.contract !== 'public-monitor-config/v1')
    throw new Error('PUBLIC_MONITOR_CONFIG_INVALID');
  const valid = publicMonitorConfig({
    VITE_LAICAI_PUBLIC_API_ORIGIN: config.public_api_origin,
    VITE_LAICAI_PUBLIC_API_HOST: config.expected_host,
    VITE_LAICAI_PUBLIC_BASE_PATH: config.base_path,
  });
  if (
    Object.keys(config).length !== 4 ||
    !Object.keys(valid).every(
      (key) => config[key as keyof PublicMonitorConfig] === valid[key as keyof PublicMonitorConfig],
    )
  )
    throw new Error('PUBLIC_MONITOR_CONFIG_INVALID');
  return valid;
}
