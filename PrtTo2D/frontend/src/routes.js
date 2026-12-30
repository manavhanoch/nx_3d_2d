import { useEffect, useState } from 'react';

// The two pages, as hash routes: the FastAPI static mount serves only index.html, so a hash needs no server change.
export const PAGES = [
  { key: 'drawing', href: '#/3d-to-2d', label: '3D to 2D Drawing' },
  { key: 'excel', href: '#/drawing-to-excel', label: 'Drawing to Excel' },
];

/** The page for a location hash; anything unknown opens the 3D to 2D page. */
export const pageOf = (hash) => (PAGES.find((p) => p.href === hash) || PAGES[0]).key;

export function usePage() {
  const [page, setPage] = useState(() => pageOf(window.location.hash));
  useEffect(() => {
    const sync = () => setPage(pageOf(window.location.hash));
    window.addEventListener('hashchange', sync);
    return () => window.removeEventListener('hashchange', sync);
  }, []);
  return page;
}
