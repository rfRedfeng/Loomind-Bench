type Props = {
  data: { label: string; value: number }[];
  height?: number;
  format?: (v: number) => string;
};

/** Compact bar chart for the usage page. No chart library. */
export default function BarChart({ data, height = 112, format }: Props) {
  const max = Math.max(1, ...data.map((d) => d.value));
  return (
    <div>
      <div className="flex items-end gap-1" style={{ height }}>
        {data.map((d) => (
          <div key={d.label} className="flex h-full min-w-0 flex-1 items-end" title={`${d.label}: ${format ? format(d.value) : d.value}`}>
            <div
              className="w-full rounded-t bg-accent/70 transition-all"
              style={{ height: `${(d.value / max) * 100}%` }}
            />
          </div>
        ))}
      </div>
      {data.length > 0 && (
        <div className="mt-1 flex justify-between text-[10px] text-faint">
          <span>{data[0].label}</span>
          <span>{data[data.length - 1].label}</span>
        </div>
      )}
    </div>
  );
}
