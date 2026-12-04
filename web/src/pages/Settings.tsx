import { useState } from "react";
import Shell from "../components/Shell";
import { Card } from "../components/ui";
import { getToken, setToken } from "../api";
import { NAV, NAV_LOW } from "../App";

export default function Settings() {
  const [token, setTok] = useState(getToken());
  const [saved, setSaved] = useState(false);

  const save = () => {
    setToken(token.trim());
    setSaved(true);
    setTimeout(() => setSaved(false), 1500);
  };

  return (
    <Shell nav={NAV} navLow={NAV_LOW} title="设置">
      <div className="grid max-w-xl gap-4">
        <Card className="p-4">
          <h2 className="text-sm font-medium">写权限令牌</h2>
          <p className="mt-1 text-xs text-dim">
            服务端开启认证后，写操作需要令牌。在 <code>instance/site.json</code> 的
            <code> auth.write_token</code> 里可以找到。令牌只存在本机浏览器。
          </p>
          <input
            className="input mt-3"
            type="password"
            value={token}
            onChange={(e) => setTok(e.target.value)}
            placeholder="粘贴 write_token"
          />
          <div className="mt-3 flex items-center gap-2">
            <button className="btn-primary" onClick={save}>保存</button>
            {saved && <span className="text-xs text-ok">已保存</span>}
          </div>
        </Card>
      </div>
    </Shell>
  );
}
