import { useState } from 'react';

/**
 * 未登录时直接给一个输入框。
 *
 * 之前 401 只显示一句「右上角设置里填入」，但那时页面根本没渲染导航——用户
 * 到不了设置页，也没有任何输入控件。错误提示指向一个不存在的地方，等于没有。
 */
export default function Login({ onDone, reason }: { onDone: () => void; reason?: string }) {
  const [token, setToken] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    const value = token.trim();
    if (!value) {
      setError('先填令牌');
      return;
    }
    setBusy(true);
    setError('');
    try {
      const res = await fetch('/api/v1/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'same-origin',
        body: JSON.stringify({ token: value }),
      });
      if (!res.ok) {
        let detail = '令牌不对';
        try {
          const body = await res.json();
          detail = body.detail || detail;
        } catch {
          /* 不是 JSON */
        }
        throw new Error(detail);
      }
      onDone();
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="mx-auto mt-24 max-w-md">
      <h1 className="text-xl font-semibold">Loomind</h1>
      <p className="mt-1 text-sm text-dim">
        {reason || '这个实例开了访问令牌。填入令牌后就能读写。'}
      </p>
      <form onSubmit={submit} className="mt-6 flex flex-col gap-3">
        <label className="text-sm" htmlFor="loomind-token">
          令牌
        </label>
        <input
          id="loomind-token"
          type="password"
          autoComplete="current-password"
          className="w-full rounded border border-line bg-panel px-3 py-2 text-sm"
          placeholder="read_token 或 write_token"
          value={token}
          onChange={(e) => setToken(e.target.value)}
          disabled={busy}
          autoFocus
        />
        {error && <p className="text-sm text-bad">{error}</p>}
        <button type="submit" className="btn-primary" disabled={busy}>
          {busy ? '验证中…' : '进入'}
        </button>
      </form>
      <p className="mt-4 text-xs leading-relaxed text-faint">
        令牌在实例的 <code>instance/site.json</code> 里：
        <code>auth.read_token</code> 只能看，<code>auth.write_token</code> 能改。
      </p>
    </div>
  );
}
