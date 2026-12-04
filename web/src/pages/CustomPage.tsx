import { useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import Shell from "../components/Shell";
import { Card, Empty, ErrorBox, Loading } from "../components/ui";
import { api, CustomPage as CustomPageData } from "../api";
import { NAV, NAV_LOW } from "../App";

export default function CustomPage() {
  const { id } = useParams();
  const [page, setPage] = useState<CustomPageData | null>(null);
  const [err, setErr] = useState("");

  useEffect(() => {
    if (!id) return;
    api.customPage(id).then(setPage).catch((e) => setErr(e.message));
  }, [id]);

  if (err) return <Shell nav={NAV} navLow={NAV_LOW} title={id || "页面"}><ErrorBox message={err} /></Shell>;
  if (!page) return <Shell nav={NAV} navLow={NAV_LOW} title={id || "页面"}><Loading /></Shell>;

  const data = page.data as Record<string, unknown> | null;

  return (
    <Shell nav={NAV} navLow={NAV_LOW} title={page.label}>
      <div className="grid gap-4">
        {!data ? (
          <Empty>这个页面还没有数据。</Empty>
        ) : (
          <Card className="p-4">
            <pre className="overflow-auto text-xs text-dim">{JSON.stringify(data, null, 2)}</pre>
          </Card>
        )}
      </div>
    </Shell>
  );
}
