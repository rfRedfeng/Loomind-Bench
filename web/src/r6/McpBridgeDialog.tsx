import { useEffect, useRef, useState } from 'react';
import { r6Api, type R6McpInfo } from './api';
import './r6.css';

export default function McpBridgeDialog({
  open,
  onClose,
  projectSlug = '',
}: {
  open: boolean;
  onClose: () => void;
  projectSlug?: string;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const [info, setInfo] = useState<R6McpInfo | null>(null);
  const [probeState, setProbeState] = useState<'idle' | 'probing' | 'ok' | 'fail'>('idle');
  const [probeText, setProbeText] = useState('');
  const [copied, setCopied] = useState('');

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    if (open) {
      if (!el.open) el.showModal();
      r6Api.mcpInfo().then(setInfo).catch(() => setInfo(null));
    } else if (el.open) {
      el.close();
    }
  }, [open]);

  const mcpUrl = `${window.location.origin}${info?.endpoint_path || '/mcp'}`;
  const configJson = JSON.stringify({
    mcpServers: {
      loomind: {
        url: mcpUrl,
        ...(info?.auth_required ? { headers: { Authorization: 'Bearer <YOUR_AGENT_TOKEN>' } } : {}),
      },
    },
  }, null, 2);

  const planPrompt = [
    `请连接 Loomind-Bench MCP：${mcpUrl}`,
    projectSlug ? `目标项目：${projectSlug}` : '先调用 loomind_app(action="discover", view="project_compact") 查看当前授权项目。',
    '请先调用 loomind_work(action="inbox") 读取当前协作状态，再使用 loomind_workflow(action="propose") 提交工作流草案供我确认，不要直接覆盖正在执行的任务。',
  ].join('\n');

  const copy = async (label: string, text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(label);
      window.setTimeout(() => setCopied(''), 2000);
    } catch {
      setCopied('复制失败，请手动选取');
    }
  };

  const handleProbe = async () => {
    setProbeState('probing');
    setProbeText('');
    try {
      const res = await fetch(info?.endpoint_path || '/mcp', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Accept: 'application/json, text/event-stream',
        },
        body: JSON.stringify({
          jsonrpc: '2.0',
          id: 1,
          method: 'initialize',
          params: {
            protocolVersion: '2025-03-26',
            capabilities: {},
            clientInfo: { name: 'loomind-bench-ui-probe', version: '1.0.0' },
          },
        }),
      });
      const raw = await res.text();
      if (!res.ok) {
        setProbeState('fail');
        setProbeText(`握手失败（HTTP ${res.status}）${info?.auth_required ? '：当前实例启用鉴权，外部 Agent 需带 Bearer Token。' : ''}`);
        return;
      }
      const dataLine = raw.split('\n').find(line => line.startsWith('data:'));
      const jsonText = dataLine ? dataLine.slice(5).trim() : raw;
      const parsed = JSON.parse(jsonText);
      const serverName = parsed?.result?.serverInfo?.name || 'loomind';
      const proto = parsed?.result?.protocolVersion || 'unknown';
      setProbeState('ok');
      setProbeText(`握手成功：${serverName} · 协议 ${proto}`);
    } catch (e) {
      setProbeState('fail');
      setProbeText(e instanceof Error ? `探测异常：${e.message}` : '探测失败');
    }
  };

  return (
    <dialog ref={ref} className="r6-dialog r6-dialog-wide" aria-labelledby="r6-mcp-title" onClose={onClose}>
      <div className="r6-dialog-head">
        <div>
          <h2 id="r6-mcp-title" className="text-base font-semibold">接入外部 AI / MCP</h2>
          <p className="r6-muted mt-0.5">Bench 不内置模型，由外部 Agent 通过标准 MCP 读写并实时同步到这里。</p>
        </div>
        <button type="button" className="r6-btn" onClick={onClose}>关闭</button>
      </div>

      <div className="flex flex-col gap-3">
        <div className="r6-handoff-item">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <div className="r6-muted">MCP Streamable HTTP 地址</div>
              <code className="r6-mono font-semibold">{mcpUrl}</code>
            </div>
            <div className="flex flex-wrap gap-2">
              <button type="button" className="r6-btn" onClick={() => copy('url', mcpUrl)}>
                {copied === 'url' ? '已复制' : '复制地址'}
              </button>
              <button type="button" className="r6-btn primary" disabled={probeState === 'probing'} onClick={handleProbe}>
                {probeState === 'probing' ? '探测中...' : '测试 MCP 握手'}
              </button>
            </div>
          </div>
          {probeText && (
            <div className="text-xs" role="status" style={{ color: probeState === 'ok' ? 'rgb(var(--c-ok))' : 'rgb(var(--c-bad))' }}>
              {probeText}
            </div>
          )}
        </div>

        <div>
          <div className="flex items-center justify-between mb-1.5">
            <span className="text-xs font-semibold r6-muted">客户端配置 JSON（Claude Code / Codex / Cursor）</span>
            <button type="button" className="r6-btn" onClick={() => copy('cfg', configJson)}>
              {copied === 'cfg' ? '已复制配置' : '复制配置'}
            </button>
          </div>
          <pre className="r6-code-box">{configJson}</pre>
        </div>

        <div>
          <div className="flex items-center justify-between mb-1.5">
            <span className="text-xs font-semibold r6-muted">发给外部 AI 的开工提示词</span>
            <button type="button" className="r6-btn" onClick={() => copy('prompt', planPrompt)}>
              {copied === 'prompt' ? '已复制提示词' : '复制提示词'}
            </button>
          </div>
          <pre className="r6-code-box">{planPrompt}</pre>
        </div>

        {info && info.tools.length > 0 && (
          <div>
            <div className="text-xs font-semibold r6-muted mb-1.5">可用协作工具（{info.tools.length}）</div>
            <div className="r6-tool-grid">
              {info.tools.map(t => (
                <div key={t.name} className="r6-tool-item">
                  <code className="r6-mono font-semibold">{t.name}</code>
                  <div className="r6-muted">{t.summary}</div>
                </div>
              ))}
            </div>
          </div>
        )}
      </div>
    </dialog>
  );
}
