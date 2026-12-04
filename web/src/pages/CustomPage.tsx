import { useParams } from "react-router-dom";
import Layout from "../components/Layout";
import CustomBlocks, { PageData } from "../components/CustomBlocks";
import { Async } from "../components/States";
import { useCustomPage } from "../hooks/useData";

export default function CustomPage({ id: explicitId }: { id?: string }) {
  const { id: routeId } = useParams();
  const id = explicitId || routeId;
  const page = useCustomPage(id);

  return (
    <Layout title={page.data?.label || id || "页面"}>
      <Async state={page}>
        {(d) => <CustomBlocks data={(d.data || {}) as PageData} />}
      </Async>
    </Layout>
  );
}
