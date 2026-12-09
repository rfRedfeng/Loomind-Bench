import Table from '../../components/DataTable';
import {Empty} from '../../components/States';
import type {ComponentProps} from '../types';
import {formatValue} from './format';
import type {Row} from './shared';

type Column = {
  key: string;
  label: string;
  format?: string;
  align?: 'left' | 'right';
  dot?: string | boolean;
  type?: 'bar';
};

export default function DataTable({data, config}: ComponentProps) {
  const rows = data as Row[];
  if (!rows.length) return <Empty>暂无记录。</Empty>;
  const columns = (config.columns || Object.keys(rows[0]).map(key => ({key, label: key}))) as Column[];
  return <Table rows={rows} columns={columns.map(column => ({
    ...column,
    align: column.align || (rows.some(row => typeof row[column.key] === 'number') ? 'right' : 'left'),
    render: row => {
      const value = row[column.key];
      const text = formatValue(value, column.format || (column.type === 'bar' ? 'percent' : undefined));
      const dot = row[typeof column.dot === 'string' ? column.dot : 'color'];
      if (column.type === 'bar' && typeof value === 'number') return <span className="table-share">
        <span className="table-share-track" aria-hidden="true"><i style={{width: `${Math.min(100, Math.max(0, value))}%`}}/></span>
        {text}
      </span>;
      if (column.dot && typeof dot === 'string') return <span className="inline-flex items-center gap-2">
        <i className="h-2 w-2 rounded-full" style={{backgroundColor: dot}}/>{text}
      </span>;
      return text;
    },
  }))}/>;
}
