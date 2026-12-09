// Preview values for unbound standard components. These never enter page data.
const chart = [
  {label: '一', value: 12}, {label: '二', value: 28},
  {label: '三', value: 20}, {label: '四', value: 36},
];
const records = [
  {title: '示例条目 A', status: '进行中', summary: '示例说明'},
  {title: '示例条目 B', status: '已完成', summary: '绑定数据后替换'},
];

export const standardSamples: Readonly<Record<string, unknown>> = {
  Metric: 42,
  Progress: {label: '完成度', pct: 65, note: '13 / 20'},
  Tiles: chart,
  BarChart: chart,
  StackedBars: {cols: chart.map(({label, value}) => ({
    label, total: String(value), segs: [{height: value * 2}, {height: value / 2, color: '#598760'}],
  }))},
  Heatmap: {cells: Array.from({length: 28}, (_, i) => ({
    date: `2026-01-${String(i + 1).padStart(2, '0')}`, level: i % 5, title: `示例 · ${i * 120} tokens`,
  }))},
  Calendar: {label: '示例月份', cells: Array.from({length: 28}, (_, i) => ({day: i + 1}))},
  DataTable: [{名称: '示例 A', 数值: 24}, {名称: '示例 B', 数值: 16}],
  StatusList: records.map(row => ({label: row.title, status: row.status})),
  Timeline: [{date: '2026-01-01', at: '10:30', kind: 'progress', summary: '示例进展'}],
  List: records,
  MasterDetail: records,
  Detail: records[0],
  Card: '示例卡片',
  Markdown: '这是一段示例文字。',
};
