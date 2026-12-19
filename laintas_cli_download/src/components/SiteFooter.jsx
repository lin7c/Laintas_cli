import * as LegalReact from 'react';
import { createLegalLinks } from '../../../../laintas/shared/legal-links.js';
const LegalLinks = createLegalLinks(LegalReact);
import { useLanguage } from '../contexts/LanguageContext';
import { Link } from 'react-router-dom';
import BrandMark from './BrandMark';

// One footer for every page. It lived inside DownloadSection, so the plugin
// market grew a hand-written copy of it that drifted immediately — different
// text, an icon the original does not have. Anything added here now shows up
// on both pages, which is the only way two footers stay one footer.
const COPY = {
  zh: { docs: '阅读文档', source: '查看源码', pricing: '查看 Laintas 定价',
        footer: 'Local runtime. Observable work. Controlled execution.' },
  en: { docs: 'Read the docs', source: 'View source', pricing: 'View Laintas pricing',
        footer: 'Local runtime. Observable work. Controlled execution.' },
es: { docs: 'Leer la documentación', source: 'Ver el código', pricing: 'Ver los precios de Laintas',
        footer: 'Local runtime. Observable work. Controlled execution.' },
  ja: { docs: 'ドキュメントを読む', source: 'ソースを見る', pricing: 'Laintasの価格を見る',
        footer: 'Local runtime. Observable work. Controlled execution.' },
  fr: { docs: 'Lire la documentation', source: 'Voir les sources', pricing: 'Voir les tarifs Laintas',
        footer: 'Local runtime. Observable work. Controlled execution.' },
  de: { docs: 'Dokumentation lesen', source: 'Quellcode ansehen', pricing: 'Laintas-Preise ansehen',
        footer: 'Local runtime. Observable work. Controlled execution.' },
};

export default function SiteFooter({ compact = false }) {
  const { lang } = useLanguage();
  const c = COPY[lang] || COPY.en;
  return (
    <footer className={`product-footer page-shell${compact ? ' is-compact' : ''}`}>
      <BrandMark compact />
      <p>{compact ? `© ${new Date().getFullYear()} Laintas` : c.footer}</p>
      <nav>
        <Link to="/docs">{c.docs}</Link>
        <a href="https://github.com/lin7c/Laintas_cli" target="_blank" rel="noreferrer">{c.source}</a>
        <a href="https://laintas.com/pricing" target="_blank" rel="noreferrer">{c.pricing}</a>
      </nav>
      <LegalLinks product="cli" lang={lang} />
    </footer>
  );
}
