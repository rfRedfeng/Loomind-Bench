import {useRef, useState, type FormEvent} from 'react';
import {request} from '../api';

export default function Login({onDone}: {onDone: () => void}) {
  const input = useRef<HTMLInputElement>(null);
  const [visible, setVisible] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const token = input.current?.value.trim();
    if (!token) {
      setError('请输入用户令牌。');
      input.current?.focus();
      return;
    }
    setBusy(true);
    setError('');
    try {
      await request('/api/v1/login', {method: 'POST', body: JSON.stringify({token})});
      onDone();
    } catch (cause) {
      setError((cause as Error).message);
      input.current?.focus();
      input.current?.select();
    } finally {
      setBusy(false);
    }
  }

  return <main className="mx-auto mt-16 max-w-md px-4">
    <h1 className="text-xl font-semibold">登录 Loomind</h1>
    <p id="loomind-login-help" className="mt-2 text-sm text-dim">使用用户令牌登录后，可管理整个工作台。这台浏览器会记住登录状态。AI 令牌仅用于接口调用。</p>
    <form method="post" action="/api/v1/login" onSubmit={submit} aria-busy={busy} className="mt-6 flex flex-col gap-3">
      <label className="text-sm" htmlFor="loomind-token">用户令牌</label>
      <div className="flex gap-2">
        <input ref={input} id="loomind-token" name="token" type={visible ? 'text' : 'password'}
          required autoComplete="current-password" autoCapitalize="none" spellCheck={false} enterKeyHint="go"
          aria-invalid={Boolean(error)} aria-describedby={error ? 'loomind-login-error' : 'loomind-login-help'}
          onChange={() => setError('')} className="input min-h-12 min-w-0 flex-1 text-base"/>
        <button type="button" className="btn min-h-12" aria-pressed={visible} onClick={() => setVisible(!visible)}>显示令牌</button>
      </div>
      {error && <p id="loomind-login-error" role="alert" className="text-sm text-bad">{error}</p>}
      <button type="submit" className="btn-primary min-h-12" disabled={busy}>{busy ? '登录中…' : '登录'}</button>
    </form>
  </main>;
}
