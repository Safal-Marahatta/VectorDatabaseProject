import { Route, Routes } from 'react-router-dom';

import { Header } from './components/Header';
import { FindCatPage } from './pages/FindCatPage';
import { HomePage } from './pages/HomePage';
import { NotFoundPage } from './pages/NotFoundPage';

export function App() {
  return (
    <>
      <Header />
      <Routes>
        <Route path="/" element={<HomePage />} />
        <Route path="/find" element={<FindCatPage />} />
        <Route path="*" element={<NotFoundPage />} />
      </Routes>
    </>
  );
}
