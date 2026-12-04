import { useLanguage } from '../contexts/LanguageContext';
import DemoVideo from '../components/DemoVideo';
import SiteFooter from '../components/SiteFooter';

// One screen, one video: the demo on its own page, reusing the same
// DemoVideo component as the home hero so the two can never drift apart.
const COPY = {
  zh: {
    title: '演示',
    lead: '在你原来的终端里，看 Laintas CLI 读代码、改文件、跑测试。',
  },
  en: {
    title: 'Demo',
    lead: 'Watch Laintas CLI read code, edit files and run tests, right in your own terminal.',
  },
};

export default function DemoPage() {
  const { lang } = useLanguage();
  const c = COPY[lang] || COPY.en;
  return (
    <main id="main-content" tabIndex={-1} className="product-page demo-page" lang={lang === 'zh' ? 'zh-CN' : 'en'}>
      <div className="page-shell">
        <header className="st-head">
          <h1 className="st-display">{c.title}</h1>
          <p>{c.lead}</p>
        </header>
        <DemoVideo lang={lang} c={c} />
      </div>
      <SiteFooter compact />
    </main>
  );
}
