export type Row = Record<string, unknown>;

export const str = (v: unknown) => (v === null || v === undefined ? '' : String(v));

export function keys(config: unknown): string[] {
  return Array.isArray(config) ? config.map(String) : typeof config === 'string' && config ? [config] : [];
}


export function dateOnly(value: unknown): string {
  const text = str(value);
  return text.match(/^\d{4}-\d{2}-\d{2}(?=$|[T ])/u)?.[0] || text;
}

export function localDate(date: Date): string {
  return [date.getFullYear(), date.getMonth() + 1, date.getDate()]
    .map(part => String(part).padStart(2, '0')).join('-');
}
