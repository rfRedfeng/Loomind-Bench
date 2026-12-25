import { useEffect } from 'react';
import { ErrorBox, Loading } from '../components/States';
import { useApi } from '../hooks/useApi';
import AgentRequests from './AgentRequests';
import { r5Api } from './api';

export default function CollaborationInbox() {
  const inbox = useApi(r5Api.home, []);
  useEffect(() => {
    const reload = () => inbox.reload();
    window.addEventListener('loomind:live-update', reload);
    return () => window.removeEventListener('loomind:live-update', reload);
  }, [inbox.reload]);
  if (!inbox.data) {
    return inbox.error ? <ErrorBox message={inbox.error} onRetry={inbox.reload} /> : <Loading what="加载协作指令" />;
  }
  return <AgentRequests
    requests={inbox.data.requests}
    proposals={inbox.data.proposals || []}
    canWrite={inbox.data.can_write !== false}
    onChanged={inbox.reload}
  />;
}
