import type { DatasetDefinition, DatasetRecord } from '../actions';

export type FieldDef = DatasetDefinition['fields'][number];

export function fieldBaseLabel(field: FieldDef): string {
  const label = typeof field.label === 'string' ? field.label.trim() : '';
  return label || field.id;
}

/** Header / form label derived from provider-declared label and unit (never guessed). */
export function fieldDisplayLabel(field: FieldDef): string {
  const label = fieldBaseLabel(field);
  const unit = typeof field.unit === 'string' ? field.unit.trim() : '';
  return unit ? `${label}（${unit}）` : label;
}

export function fieldValueText(field: FieldDef, value: unknown, options: { includeUnit?: boolean } = {}): string {
  if (value === null || value === undefined || value === '') return '—';
  if (field.type === 'boolean') return value ? '是' : '否';
  if (Array.isArray(value)) return value.length ? value.map(String).join(', ') : '—';
  if (typeof value === 'object') return JSON.stringify(value);
  const text = String(value);
  const unit = typeof field.unit === 'string' ? field.unit.trim() : '';
  if (options.includeUnit && unit && field.type === 'number') return `${text} ${unit}`;
  return text;
}

export function refDisplayText(field: FieldDef, record: DatasetRecord): string {
  const ref = record.refs?.[field.id];
  if (!ref) return '—';
  if (ref.status === 'unauthorized') return '无权查看引用';
  if (ref.status === 'missing') return '引用不可用';
  const title = ref.title || '—';
  return ref.context ? `${title}（${ref.context}）` : title;
}

export function recordFieldText(field: FieldDef, record: DatasetRecord, options: { includeUnit?: boolean } = {}): string {
  if (field.type === 'ref') return refDisplayText(field, record);
  return fieldValueText(field, record.fields?.[field.id], options);
}
