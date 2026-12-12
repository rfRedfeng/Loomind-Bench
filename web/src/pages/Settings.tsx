import {useState} from 'react';
import Layout from '../components/Layout';
import Card from '../components/Card';
import {request} from '../api';
import {useApi} from '../hooks/useApi';
import ThemeManager from '../appearance/ThemeManager';
import {isStatic} from '../page-system/transport';

function SessionSettings() {
  const session = useApi(() => request<{auth_enabled: boolean}>('/api/v1/session'));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  async function logout() {
    setBusy(true);
    setError('');
    try {
      await request('/api/v1/logout', {method: 'POST'});
      window.location.reload();
    } catch (cause) {
      setError((cause as Error).message);
      setBusy(false);
    }
  }

  if (!session.data?.auth_enabled) return null;
  return <Card header="当前会话">
    <button type="button" className="btn" onClick={logout} disabled={busy}>{busy ? '退出中…' : '退出登录'}</button>
    {error && <p role="alert" className="mt-2 text-sm text-bad">{error}</p>}
  </Card>;
}

export default function Settings() {
  return <Layout title="设置">
    <div className="grid gap-6"><ThemeManager/>{!isStatic && <SessionSettings/>}</div>
  </Layout>;
}
