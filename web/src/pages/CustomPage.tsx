import { useParams } from "react-router-dom";
import Layout from "../components/Layout";
import Card from "../components/Card";
import { Async, Empty } from "../components/States";
import { useCustomPage } from "../hooks/useData";

export default function CustomPage() {
  const { id } = useParams();
  const page = useCustomPage(id);

  return (
    <Layout title={page.data?.label || id || "页面"}>
      <Async state={page} isEmpty={(d) => !d.data} empty={<Empty>这个页面还没有数据。</Empty>}>
        {(d) => (
          <Card>
            <pre className="overflow-auto text-xs text-dim">{JSON.stringify(d.data, null, 2)}</pre>
          </Card>
        )}
      </Async>
    </Layout>
  );
}
