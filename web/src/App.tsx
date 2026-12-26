import { lazy, Suspense, useEffect, useState } from 'react';
import {applyAppearance} from './appearance/runtime';
import {readAppearance} from './appearance/api';
import { Routes, Route, Navigate, Link, useParams } from 'react-router-dom';
import Layout from './components/Layout';
import { usePageRegistry } from './page-system/PageRegistry';
import Connections from './pages/Connections';
import Settings from './pages/Settings';
import Login from './pages/Login';
import CustomPage from './pages/CustomPage';
import PageHost from './page-system/PageHost';
import { PageRegistry } from './page-system/PageRegistry';
import { listPages, isStatic } from './page-system/transport';
import { useApi } from './hooks/useApi';
import { ErrorBox, Loading } from './components/States';
import HomePage from './r5/HomePage';
import ProjectPage from './r5/ProjectPage';
import ReviewPage from './r5/ReviewPage';
import CollaborationPage from './r6/CollaborationPage';
import IdeasPage from './pages/IdeasPage';
import UnifiedSchedulePage from './pages/UnifiedSchedulePage';

const LegacyIdeas = lazy(() => import('./r8/LegacyIdeas'));
const LegacyCalendar = lazy(() => import('./r8/LegacyCalendar'));

function PageById() {
  const { id } = useParams();
  const entry = usePageRegistry().find(page => page.id === id);
  return entry?.kind === 'dashboard' ? <PageHost id={entry.id} /> : <CustomPage id={id} />;
}

function MissingPage() {
  const pages = usePageRegistry();
  return <Layout title="页面不存在"><p className="mb-4 text-sm text-dim">这个地址没有对应的页面，请从导航中选择，或返回工作面板。</p><Link className="btn" to={pages.find(p=>p.id==='overview')?.route||'/'}>返回工作面板</Link></Layout>;
}

export default function App() {
  const [themeError,setThemeError]=useState('');
  const registry=useApi(listPages,[]);
  // 主题要等登录之后再读：登录前请求会拿到 401，那句话会一直挂在页面上，
  // 用户填完令牌进来还看着「主题配置错误」。
  useEffect(()=>{
    if(!registry.data)return;
    setThemeError('');
    readAppearance().then(t=>applyAppearance(t)).catch(e=>setThemeError('主题配置错误：'+e.message));
  },[registry.data]);
  if(registry.error){
    // 未登录时没有导航可点，「去设置里填」这种提示指了个到不了的地方。
    // 直接给输入框。
    const unauthorized=/401|403|Unauthorized|令牌/.test(registry.error);
    if(unauthorized)return <Login onDone={registry.reload} />;
    return <ErrorBox message={registry.error} onRetry={registry.reload} />;
  }
  if(!registry.data)return <Loading />;
  const pages=registry.data.pages;
  const genericPages = isStatic ? pages : pages.filter(page => page.id !== 'overview');
  const collaboration = !isStatic && pages.find(page => page.id === 'overview' && page.kind === 'dashboard')
    ? { id: 'collaboration', route: '/collaboration', label: '协作', kind: 'dashboard' as const } : null;
  return <PageRegistry.Provider value={collaboration ? [...pages, collaboration] : pages}>{themeError&&<ErrorBox message={themeError} />}<Routes>
    {collaboration && <Route path={collaboration.route} element={<CollaborationPage />} />}
    {!isStatic && <Route path="/projects/:slug/review/:docId" element={<ReviewPage />} />}
    {!isStatic && <Route path="/projects/:slug" element={<ProjectPage />} />}
    {!isStatic && <Route path="/" element={<HomePage />} />}
    {genericPages.map(page => {
      let view = <PageHost key={page.id} id={page.id} />;
      if (page.kind === 'system') view = page.id === 'settings' ? <Settings /> : <Connections />;
      else if (page.kind === 'legacy') view = <CustomPage id={page.id} />;
      else if (page.id === 'ideas' && !isStatic) view = page.legacy_view ? <LegacyIdeas /> : <IdeasPage />;
      else if (page.id === 'calendar' && !isStatic) view = page.legacy_view ? <LegacyCalendar /> : <UnifiedSchedulePage />;
      return <Route key={page.id} path={page.route} element={<Suspense fallback={<Loading />}>{view}</Suspense>} />;
    })}
    <Route path="/p/:id" element={<PageById />} />
    {pages.find(p=>p.id==='overview')?.route!=='/overview'&&<Route path="/overview" element={<Navigate to={pages.find(p=>p.id==='overview')?.route||'/'} replace />} />}
    <Route path="*" element={<MissingPage />} />
  </Routes></PageRegistry.Provider>;
}
