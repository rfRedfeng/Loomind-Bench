import { useState } from "react";
import Layout from "../components/Layout";
import Card from "../components/Card";
import { getToken, setToken } from "../api";
import { THEMES, getTheme, applyTheme, getBackgroundImage, setBackgroundImage, ThemeId, COLOR_FIELDS, getCustomColors, applyCustomColors, type ThemeColors } from "../theme";

export default function Settings() {
  const [token, setTok] = useState(getToken());
  const [saved, setSaved] = useState(false);
  const [theme, setTheme] = useState<ThemeId>(getTheme());
  const [colors,setColors] = useState<ThemeColors>(getCustomColors());
  const [colorError,setColorError] = useState('');
  const [bg, setBg] = useState(getBackgroundImage());

  const saveToken = () => {
    setToken(token.trim());
    setSaved(true);
    setTimeout(() => setSaved(false), 1500);
  };

  const pickTheme = (id: ThemeId) => {
    setTheme(id);
    applyTheme(id);
  };

  const saveBg = () => {
    setBackgroundImage(bg.trim());
  };

  return (
    <Layout title="设置">
      <div className="grid max-w-2xl gap-4">
        <Card header="外观">
          <div className="grid gap-4">
            <div>
              <div className="label-dim mb-2">主题</div>
              <div className="flex flex-wrap gap-2">
                {THEMES.map((t) => (
                  <button
                    key={t.id}
                    onClick={() => pickTheme(t.id)}
                    className={`btn ${theme === t.id ? "border-accent text-accent" : ""}`}
                  >
                    {t.label}
                  </button>
                ))}
              </div>
            </div>

            <div>
              <div className="label-dim mb-2">页面背景图（留空恢复主题默认）</div>
              <div className="flex gap-2">
                <input
                  className="input"
                  value={bg}
                  onChange={(e) => setBg(e.target.value)}
                  placeholder="https://… 或 /custom-static/bg.jpg"
                />
                <button className="btn shrink-0" onClick={saveBg}>应用</button>
              </div>
              <p className="mt-1 text-xs text-faint">
                自定义图片放在 <code>instance/static/</code> 下，会以 /custom-static/ 提供。
              </p>
            </div>
          </div>
        </Card>

        <Card header="自定义主题颜色">
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">{COLOR_FIELDS.map(([key,label])=><label key={key} className="text-sm">{label}<input className="input mt-1" placeholder="#336699" value={colors[key]||''} onChange={e=>setColors({...colors,[key]:e.target.value})} /></label>)}</div>
          <div className="mt-3 flex flex-wrap items-center gap-2"><button className="btn-primary" onClick={()=>{try {applyCustomColors(colors);setColorError('');} catch(e){setColorError((e as Error).message);}}}>保存主题</button><button className="btn" onClick={()=>{setColors({});applyCustomColors({});setColorError('');}}>恢复主题默认</button></div>
          <p className="mt-2 text-xs text-dim">留空使用所选主题的默认颜色。自定义颜色保存在此浏览器。</p>{colorError&&<p role="alert" className="mt-2 text-sm text-bad">{colorError}</p>}
        </Card>

        <Card header="写权限令牌">
          <p className="text-xs text-dim">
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
            <button className="btn-primary" onClick={saveToken}>保存</button>
            {saved && <span className="text-xs text-ok">已保存</span>}
          </div>
        </Card>
      </div>
    </Layout>
  );
}
