export function backtestDay(value: string): string {
  return new Date(value).toISOString().slice(0, 10);
}

export function backtestTime(value: string): string {
  return new Date(value).toISOString().replace('T', ' ').slice(0, 16) + ' UTC';
}
