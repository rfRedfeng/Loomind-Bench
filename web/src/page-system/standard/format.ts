export function formatValue(value: unknown, format: unknown): string {
  if (value === null || value === undefined) return '—';
  if ((format === 'currency' || format === 'compact') && (typeof value !== 'number' || !Number.isFinite(value))) throw new Error('数值格式化需要有效数字');
  if (format === 'percent') return typeof value === 'number' ? `${value}%` : String(value);
  if (format === 'currency') return new Intl.NumberFormat('en-US',{style:'currency',currency:'USD'}).format(Number(value));
  if (format === 'compact') return new Intl.NumberFormat('en-US',{notation:'compact',maximumFractionDigits:2}).format(Number(value));
  return typeof value === 'object' ? JSON.stringify(value) : String(value ?? '—');
}
