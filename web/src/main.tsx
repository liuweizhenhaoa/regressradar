import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { BrowserRouter } from 'react-router-dom';
import { DataProvider } from './store';
import { App } from './App';
import './styles.css';
document.documentElement.dataset.theme = localStorage.getItem('radar-theme') === 'dark' ? 'dark' : 'light';
// useTransitions=false：location 提交必须同步，否则连续筛选会用旧 params 闭包复活已清除的 URL 条件
createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <BrowserRouter useTransitions={false}>
      <DataProvider>
        <App />
      </DataProvider>
    </BrowserRouter>
  </StrictMode>,
);
