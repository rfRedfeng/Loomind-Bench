import { useEffect, useState } from 'react';
import { setWorkspaceColors } from './theme';
import { Routes, Route, Navigate } from 'react-router-dom';
import Projects from './pages/Projects';
import Connections from './pages/Connections';
import Settings from './pages/Settings';
import CustomPage from './pages/CustomPage';
import PageHost from './page-system/PageHost';
import { PageRegistry } from './page-system/PageRegistry';
import { listPages, isStatic, readTheme } from './page-system/transport';
import { useApi } from './hooks/useApi';
import { ErrorBox, Loading } from './components/States';

export default function App() {
  const [themeError,setThemeError]=useState('');
  useEffect(()=>{readTheme().then(t=>setWorkspaceColors(t.colors)).catch(e=>setThemeError('主题配置错误：'+e.message));},[]);
  const registry=useApi(listPages,[]);
  if(registry.error)return <ErrorBox message={registry.error} onRetry={registry.reload} />;
  if(!registry.data)return <Loading />;
  const pages=registry.data.pages;
  return <PageRegistry.Provider value={pages}>{themeError&&<ErrorBox message={themeError} />}<Routes>
    {!isStatic&&<Route path="/projects/:slug" element={<Projects />} />}
    {pages.map(page=><Route key={page.id} path={page.route} element={page.kind==='system'?(page.id==='settings'?<Settings />:<Connections />):page.kind==='legacy'?<CustomPage id={page.id} />:<PageHost key={page.id} id={page.id} />} />)}
    {!isStatic&&<Route path="/p/:id" element={<CustomPage />} />}
    <Route path="*" element={<Navigate to={pages[0]?.route||'/'} replace />} />
  </Routes></PageRegistry.Provider>;
}
