import { useLanguage, LOCALES } from '../contexts/LanguageContext';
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
es: {
    title: 'Demo',
    lead: 'Mira a Laintas CLI leer código, editar archivos y ejecutar pruebas, en tu propia terminal.',
  },
  ja: {
    title: 'デモ',
    lead: 'Laintas CLIがあなたのターミナルでコードを読み、ファイルを編集し、テストを実行する様子をご覧ください。',
  },
  fr: {
    title: 'Démo',
    lead: 'Regardez Laintas CLI lire du code, modifier des fichiers et lancer des tests, dans votre propre terminal.',
  },
  de: {
    title: 'Demo',
    lead: 'Sehen Sie Laintas CLI beim Lesen von Code, Bearbeiten von Dateien und Ausführen von Tests — in Ihrem eigenen Terminal.',
  },
};

export default function DemoPage() {
  const { lang } = useLanguage();
  const c = COPY[lang] || COPY.en;
  return (
    <main id="main-content" tabIndex={-1} className="product-page demo-page" lang={LOCALES[lang] || 'en-US'}>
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
