import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { Check, Copy, Menu, Search, X, ArrowRight } from 'lucide-react';
import { useLanguage } from '../contexts/LanguageContext';
import SiteFooter from '../components/SiteFooter';
import { GROUPS } from '../docs/content';
import { useClipboard } from '../hooks/useClipboard';
import './docs.css';

// cli.laintas.com/docs. Content lives in ../docs/content.js as data — every
// string a { zh, en } pair with three inline marks (`code`, **bold**,
// [text](href)) — so this file only lays it out. Every section is #<id> and
// every subheading #<id>--<slug>, so any heading can be linked to.

const pick = (value, lang) => (value && typeof value === 'object' && !Array.isArray(value)
  ? (value[lang] ?? value.en)
  : value);

const slug = (text) => String(text).toLowerCase()
  .replace(/[`*[\]()]/g, '')
  .replace(/[^a-z0-9]+/g, '-')
  .replace(/^-+|-+$/g, '');

const INLINE = /(`[^`]+`|\*\*[^*]+\*\*|\[[^\]]+\]\([^)\s]+\))/g;

function Inline({ text }) {
  if (typeof text !== 'string') return text ?? null;
  return text.split(INLINE).map((part, i) => {
    if (!part) return null;
    if (part.length > 1 && part.startsWith('`') && part.endsWith('`')) return <code key={i}>{part.slice(1, -1)}</code>;
    if (part.length > 3 && part.startsWith('**') && part.endsWith('**')) return <strong key={i}>{part.slice(2, -2)}</strong>;
    const link = /^\[([^\]]+)\]\(([^)\s]+)\)$/.exec(part);
    if (link) {
      const [, label, href] = link;
      if (href.startsWith('#')) return <a key={i} href={href}>{label}</a>;
      if (href.startsWith('/') && !href.startsWith('//') && !href.startsWith('/#')) return <Link key={i} to={href}>{label}</Link>;
      const external = /^https?:/.test(href);
      return <a key={i} href={href} {...(external ? { target: '_blank', rel: 'noreferrer' } : {})}>{label}</a>;
    }
    return part;
  });
}

function CodeBlock({ label, code, lang }) {
  const { state, copy } = useClipboard(code);
  const { t: lt } = useLanguage();
  const u = lt.ui;
  return (
    <div className="cd-code">
      <div className="cd-code-bar">
        <span>{pick(label, lang) || ''}</span>
        <button type="button" onClick={copy} disabled={state === 'pending'} aria-label={u.copyCode}>
          {state === 'copied' ? <Check size={13} aria-hidden="true" /> : <Copy size={13} aria-hidden="true" />}
          <span aria-live="polite">{state === 'copied' ? lt.common.copied : lt.common.copy}</span>
        </button>
      </div>
      <pre><code>{code}</code></pre>
      {state === 'failed' && <p className="cd-copy-error" role="status">{u.copyCodeFailed}</p>}
    </div>
  );
}

function Block({ block, lang, sectionId }) {
  switch (block.t) {
    case 'p':
      return <p className="cd-p"><Inline text={pick(block, lang)} /></p>;
    case 'h':
      return <h3 tabIndex={-1} id={`${sectionId}--${block.id || slug(pick(block, 'en'))}`} className="cd-h3">{pick(block, lang)}</h3>;
    case 'list':
      return <ul className="cd-list">{pick(block, lang).map((item, i) => <li key={i}><Inline text={item} /></li>)}</ul>;
    case 'steps':
      return (
        <ol className="cd-steps">
          {pick(block, lang).map((item, i) => (
            <li key={i}><span className="cd-step-n">{String(i + 1).padStart(2, '0')}</span><span><Inline text={item} /></span></li>
          ))}
        </ol>
      );
    case 'code':
      return <CodeBlock label={block.label} code={block.code} lang={lang} />;
    case 'table': {
      const head = pick(block.head, lang);
      const rows = pick(block.rows, lang);
      return (
        <div className="cd-table-wrap">
          <table className="cd-table">
            <thead><tr>{head.map((h, i) => <th key={i}>{h}</th>)}</tr></thead>
            <tbody>
              {rows.map((row, ri) => (
                <tr key={ri}>{row.map((cell, ci) => <td key={ci}><Inline text={cell} /></td>)}</tr>
              ))}
            </tbody>
          </table>
        </div>
      );
    }
    case 'note':
    case 'warn':
      return (
        <div className={`cd-callout cd-callout-${block.t}`}>
          {block.title && <p className="cd-callout-title">{pick(block.title, lang)}</p>}
          <p className="cd-callout-body"><Inline text={pick(block, lang)} /></p>
        </div>
      );
    default:
      return null;
  }
}

export default function DocsPage() {
  const { lang, t: lt } = useLanguage();
  const u = lt.ui;
  const navigate = useNavigate();
  const sections = useMemo(() => GROUPS.flatMap(g => g.sections), []);
  const [active, setActive] = useState(sections[0].id);
  const [drawer, setDrawer] = useState(false);
  const [query, setQuery] = useState('');
  const dialogRef = useRef(null);
  const searchRef = useRef(null);
  const results = useMemo(() => {
    const needle = query.trim().toLocaleLowerCase();
    if (!needle) return [];
    const text = value => {
      if (value == null) return '';
      if (Array.isArray(value)) return value.map(text).join(' ');
      if (typeof value === 'object') {
        if ('zh' in value || 'en' in value) return text(pick(value, lang));
        return Object.values(value).map(text).join(' ');
      }
      return String(value);
    };
    return sections.map(section => ({ section, title: pick(section.title, lang), content: text(section) }))
      .filter(result => result.content.toLocaleLowerCase().includes(needle))
      .sort((a, b) => Number(b.title.toLocaleLowerCase().includes(needle)) - Number(a.title.toLocaleLowerCase().includes(needle)));
  }, [query, sections, lang]);

  useEffect(() => {
    if (!drawer) return;
    const dialog = dialogRef.current;
    const overflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    dialog?.showModal();
    return () => { dialog?.close(); document.body.style.overflow = overflow; };
  }, [drawer]);

  // Scroll-spy from positions: the active section is the last one whose top
  // has passed below the fixed header.
  useEffect(() => {
    let frame = 0;
    const update = () => {
      frame = 0;
      let current = sections[0].id;
      for (const s of sections) {
        const el = document.getElementById(s.id);
        if (el && el.getBoundingClientRect().top <= 130) current = s.id;
      }
      if (window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 4) {
        current = sections[sections.length - 1].id;
      }
      setActive(current);
    };
    const onScroll = () => { if (!frame) frame = requestAnimationFrame(update); };
    update();
    window.addEventListener('scroll', onScroll, { passive: true });
    window.addEventListener('resize', onScroll);
    return () => {
      window.removeEventListener('scroll', onScroll);
      window.removeEventListener('resize', onScroll);
      if (frame) cancelAnimationFrame(frame);
    };
  }, [sections]);

  const go = useCallback((id) => {
    setDrawer(false);
    const el = document.getElementById(id);
    if (!el) return;
    el.focus({ preventScroll: true });
    const hash = `#${encodeURIComponent(id)}`;
    if (window.location.hash === hash) el.scrollIntoView({ block: 'start' });
    else navigate({ hash }, { preventScrollReset: true });
  }, [navigate]);

  const onContentClick = (event) => {
    if (event.defaultPrevented) return;
    const anchor = event.target.closest('a[href^="#"]');
    if (!anchor) return;
    event.preventDefault();
    try { go(decodeURIComponent(anchor.getAttribute('href').slice(1))); } catch { /* Ignore malformed fragment URLs. */ }
  };

  const activeSection = sections.find(s => s.id === active);
  const outline = (activeSection?.blocks || []).filter(b => b.t === 'h');

  const nav = (
    <nav className="cd-nav" aria-label={u.docsContents}>
      {GROUPS.map(group => (
        <div key={group.title.en} className="cd-nav-group">
          <p className="cd-nav-title">{pick(group.title, lang)}</p>
          {group.sections.map(s => (
            <a key={s.id} href={`#${s.id}`} onClick={(e) => { e.preventDefault(); go(s.id); }}
              className={active === s.id ? 'is-active' : undefined}
              aria-current={active === s.id ? 'location' : undefined}>
              {pick(s.title, lang)}
            </a>
          ))}
        </div>
      ))}
    </nav>
  );

  return (
    <main id="main-content" tabIndex={-1} className="product-page cd-page">
      <div className="cd-grid page-shell">
        <aside className="cd-sidebar">{nav}</aside>

        <article className="cd-article" onClick={onContentClick}>
          <header className="cd-hero">
            <h1>{u.docsTitle}</h1>
            <p>
              {u.docsLead}
            </p>
          </header>

          <div className="cd-search-area">
            <label className="cd-search"><Search size={18} aria-hidden="true" /><span className="sr-only">{u.searchDocs}</span>
              <input ref={searchRef} name="docs-search" type="search" autoComplete="off" placeholder={u.searchPlaceholder} value={query} onChange={event => setQuery(event.target.value)} onKeyDown={event => { if (event.key === 'Escape') { setQuery(''); event.stopPropagation(); } }} aria-controls={query.trim() ? 'docs-search-results' : undefined} />
            </label>
            {query.trim() && <div id="docs-search-results" className="cd-search-results">
              <p role="status">{results.length ? u.matchingSections(results.length) : u.noMatches}</p>
              {results.map(({ section, title }) => <a key={section.id} href={`#${section.id}`} onClick={event => { event.preventDefault(); setQuery(''); go(section.id); }}>{title}<ArrowRight size={15} aria-hidden="true" /></a>)}
              <button type="button" onClick={() => { setQuery(''); searchRef.current?.focus(); }}>{u.clearSearch}</button>
            </div>}
          </div>

          {GROUPS.map(group => group.sections.map(s => (
            <section key={s.id} id={s.id} tabIndex={-1} className="cd-section" aria-labelledby={`${s.id}-title`}>
              <h2 id={`${s.id}-title`}><a className="cd-anchor" href={`#${s.id}`}>{pick(s.title, lang)}</a></h2>
              {s.lead && <p className="cd-lead"><Inline text={pick(s.lead, lang)} /></p>}
              {s.blocks.map((b, i) => <Block key={i} block={b} lang={lang} sectionId={s.id} />)}
            </section>
          )))}
        </article>

        <aside className="cd-outline" aria-label={u.inSection}>
          {outline.length > 0 && <>
            <p className="cd-nav-title">{u.inSection}</p>
            {outline.map(h => {
              const id = `${activeSection.id}--${h.id || slug(pick(h, 'en'))}`;
              return <a key={id} href={`#${id}`} onClick={(e) => { e.preventDefault(); go(id); }}>{pick(h, lang)}</a>;
            })}
          </>}
        </aside>
      </div>

      <button type="button" className="cd-drawer-button" onClick={() => setDrawer(true)}
        aria-label={u.openContents}>
        <Menu size={15} /><span>{pick(activeSection?.title, lang)}</span>
      </button>
      <dialog ref={dialogRef} className="cd-drawer-layer" aria-labelledby="contents-title" onClose={() => setDrawer(false)} onClick={event => { if (event.target === event.currentTarget) setDrawer(false); }}>
          <div className="cd-drawer">
            <h2 id="contents-title">{u.contents}</h2>
            <button type="button" className="cd-drawer-close" onClick={() => setDrawer(false)} aria-label={u.close}>
              <X size={17} />
            </button>
            {nav}
          </div>
      </dialog>

      <SiteFooter />
    </main>
  );
}
