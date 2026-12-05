import { useEffect, useState } from 'react';
import { setWorkspaceColors } from './theme';
import { Routes, Route, Navigate } from 'react-router-dom';
import Projects from './pages/Projects';
import Connections from './pages/Connections';
import Settings from './pages/Settings';
import Login from './pages/Login';
import CustomPage from './pages/CustomPage';
import PageHost from './page-system/PageHost';
import { PageRegistry } from './page-system/PageRegistry';
import { listPages, isStatic, readTheme } from './page-system/transport';
import { useApi } from './hooks/useApi';
import { ErrorBox, Loading } from './components/States';

export default function App() {
  const [themeError,setThemeError]=useState('');
  const registry=useApi(listPages,[]);
  // 主题要等登录之后再读：登录前请求会拿到 401，那句话会一直挂在页面上，
  // 用户填完令牌进来还看着「主题配置错误」。
  useEffect(()=>{
    if(!registry.data)return;
    setThemeError('');
    readTheme().then(t=>setWorkspaceColors(t.colors)).catch(e=>setThemeError('主题配置错误：'+e.message));
  },[registry.data]);
  if(registry.error){
    // 未登录时没有导航可点，「去设置里填」这种提示指了个到不了的地方。
    // 直接给输入框。
    const unauthorized=/401|403|Unauthorized|令牌/.test(registry.error);
    if(unauthorized)return <Login onDone={registry.reload} reason={registry.error} />;
    return <ErrorBox message={registry.error} onRetry={registry.reload} />;
  }
  if(!registry.data)return <Loading />;
  const pages=registry.data.pages;
  return <PageRegistry.Provider value={pages}>{themeError&&<ErrorBox message={themeError} />}<Routes>
    {!isStatic&&<Route path="/projects/:slug" element={<Projects />} />}
    {pages.map(page=><Route key={page.id} path={page.route} element={page.kind==='system'?(page.id==='settings'?<Settings />:<Connections />):page.kind==='legacy'?<CustomPage id={page.id} />:<PageHost key={page.id} id={page.id} />} />)}
    {!isStatic&&<Route path="/p/:id" element={<CustomPage />} />}
    <Route path="*" element={<Navigate to={pages[0]?.route||'/'} replace />} />
  </Routes></PageRegistry.Provider>;
}
