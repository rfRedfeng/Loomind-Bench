import { useEffect, useState, createElement } from "react";
import { useParams } from "react-router-dom";
import Layout from "../components/Layout";
import CustomBlocks, { PageData } from "../components/CustomBlocks";
import { ErrorBox, Loading } from "../components/States";
import { useCustomPage } from "../hooks/useData";
import { loadPageComponent } from "../lib/loadPage";

/** Wraps an instance-supplied component so React treats it as a real component. */
function MountedComponent({
  Comp,
  data,
  reload,
}: {
  Comp: (props: unknown) => unknown;
  data: unknown;
  reload: () => void;
}) {
  // createElement is used instead of JSX because Comp is a runtime value with
  // no type information.
  return createElement(Comp as never, { data, reload, api: (window as never as { __LOOMIND_API__: unknown }).__LOOMIND_API__ });
}

export default function CustomPage({ id: explicitId }: { id?: string }) {
  const { id: routeId } = useParams();
  const id = explicitId || routeId;
  const page = useCustomPage(id);

  const [Comp, setComp] = useState<((p: unknown) => unknown) | null>(null);
  const [compError, setCompError] = useState("");
  const [checked, setChecked] = useState(false);

  useEffect(() => {
    if (!id) return;
    let alive = true;
    setComp(null);
    setCompError("");
    setChecked(false);

    loadPageComponent(id)
      .then((c) => {
        if (!alive) return;
        setComp(() => c);
        setChecked(true);
      })
      .catch((e) => {
        if (!alive) return;
        setCompError(e.message);
        setChecked(true);
      });

    return () => {
      alive = false;
    };
  }, [id]);

  const title = page.data?.label || id || "页面";

  // While the metadata is still loading there is nothing to decide yet.
  if (page.loading) {
    return <Layout title={title}><Loading /></Layout>;
  }

  if (page.error) {
    return <Layout title={title}><ErrorBox message={page.error} /></Layout>;
  }

  // A component exists → it owns the whole page body.
  if (Comp) {
    return (
      <Layout title={title}>
        <MountedComponent Comp={Comp} data={page.data?.data} reload={page.reload} />
      </Layout>
    );
  }

  // Script failed → say so instead of silently falling back.
  if (compError) {
    return (
      <Layout title={title}>
        <ErrorBox message={`自定义组件加载失败：${compError}`} />
      </Layout>
    );
  }

  // No component file → render the data with the generic block renderer.
  if (checked) {
    return (
      <Layout title={title}>
        <CustomBlocks data={(page.data?.data || {}) as PageData} />
      </Layout>
    );
  }

  return <Layout title={title}><Loading /></Layout>;
}
