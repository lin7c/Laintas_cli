import { createContext, useContext, useState, useEffect } from 'react';

const ThemeContext = createContext(null);

const THEME_COOKIE = 'laintas-theme';

function readThemeCookie() {
  try {
    const m = document.cookie.match(/(?:^|;\s*)laintas-theme=([^;]+)/);
    const v = m ? decodeURIComponent(m[1]) : null;
    return v === 'dark' || v === 'light' ? v : null;
  } catch { return null; }
}

function writeThemeCookie(value) {
  try { document.cookie = THEME_COOKIE + '=' + value + '; domain=.laintas.com; path=/; max-age=31536000; SameSite=Lax'; } catch {}
}

export function ThemeProvider({ children }) {
  const [theme, setTheme] = useState(() => {
    try { const fromCookie = readThemeCookie(); if (fromCookie) return fromCookie; return localStorage.getItem('laintas-theme') === 'light' ? 'light' : 'dark'; }
    catch { return 'dark'; }
  });

  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme);
    document.documentElement.style.colorScheme = theme;
    document.querySelector('meta[name="theme-color"]')?.setAttribute('content', theme === 'dark' ? '#090b09' : '#f3f2ed');
    try { localStorage.setItem('laintas-theme', theme); } catch {}
    writeThemeCookie(theme);
  }, [theme]);

  const toggleTheme = () => setTheme(t => t === 'dark' ? 'light' : 'dark');

  return (
    <ThemeContext.Provider value={{ theme, toggleTheme }}>
      {children}
    </ThemeContext.Provider>
  );
}

export function useTheme() {
  const ctx = useContext(ThemeContext);
  if (!ctx) throw new Error('useTheme must be used within ThemeProvider');
  return ctx;
}
