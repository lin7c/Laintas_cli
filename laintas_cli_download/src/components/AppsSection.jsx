import { useEffect, useMemo, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { Check, Copy, RefreshCw, Search, X } from 'lucide-react';
import { useLanguage, LOCALES } from '@/contexts/LanguageContext';
import { useClipboard } from '../hooks/useClipboard';
import './PluginMarket.css';

const COPY = {
  zh: {
    summaries: { com: '在浏览器里使用现有 CLI 团队：Agent、子终端与应用会话。' },
    title: '应用市场', all: '全部', official: '官方', community: '社区',
    search: '搜索应用、作者或功能', refresh: '刷新', loading: '正在加载…',
    errorOfficial: '官方目录暂不可用。', errorCommunity: '社区目录暂不可用。',
    empty: '暂无应用。', noResults: '没有匹配的应用。', emptyCommunity: '暂无社区应用。',
    cached: '缓存', cachedTitle: '社区目录更新失败，显示缓存结果。',
    copy: '复制安装命令', copied: '已复制', copyFailed: '无法复制，请手动选择命令。',
    docs: '开发文档', installation: '安装说明',
    installNote: '在 laintas-cli 中执行安装命令。安装不会自动信任应用；启动前需运行 /app trust <name> 并确认。内置随 CLI 附带的应用仍然自动受信任。',
    intro: '找到需要的托管应用，复制命令，在 CLI 中安装。',
    sourceLegend: '应用来源',
    resultCount: (n) => `找到 ${n} 个应用`,
    clear: '清除搜索',
    retry: '重试更新',
    reload: '重新加载',
  },
  en: {
    summaries: { com: 'A web workspace over the existing CLI team: agents, sub-terminals, and application sessions.' },
    title: 'App market', all: 'All', official: 'Official', community: 'Community',
    search: 'Search apps, authors, or capabilities', refresh: 'Refresh', loading: 'Loading…',
    errorOfficial: 'Official directory unavailable.', errorCommunity: 'Community directory unavailable.',
    empty: 'No apps available.', noResults: 'No matching apps.', emptyCommunity: 'No community apps yet.',
    cached: 'Cached', cachedTitle: 'The community directory could not refresh. Showing cached entries.',
    copy: 'Copy install command', copied: 'Copied', copyFailed: 'Copy unavailable. Select the command manually.',
    docs: 'Developer docs', installation: 'Installation',
    installNote: 'Run the install command in laintas-cli. Installation does not grant trust; review the app with /app trust <name> before /app start. Apps shipped with the CLI remain auto-trusted.',
    intro: 'Find a hosted application. Copy the command. Install it in your CLI.',
    sourceLegend: 'App source',
    resultCount: (n) => `${n} matching apps`,
    clear: 'Clear search',
    retry: 'Retry update',
    reload: 'Try again',
  },
es: {
    summaries: { com: 'Un espacio de trabajo web sobre el equipo CLI existente: agentes, subterminales y sesiones de aplicaciones.' },
    title: 'Mercado de aplicaciones', all: 'Todo', official: 'Oficial', community: 'Comunidad',
    search: 'Buscar aplicaciones, autores o funciones', refresh: 'Actualizar', loading: 'Cargando…',
    errorOfficial: 'Directorio oficial no disponible.', errorCommunity: 'Directorio de la comunidad no disponible.',
    empty: 'No hay aplicaciones disponibles.', noResults: 'No hay aplicaciones coincidentes.', emptyCommunity: 'Aún no hay aplicaciones de la comunidad.',
    cached: 'En caché', cachedTitle: 'El directorio de la comunidad no pudo actualizarse. Se muestran las entradas en caché.',
    copy: 'Copiar comando de instalación', copied: 'Copiado', copyFailed: 'Copia no disponible. Selecciona el comando manualmente.',
    docs: 'Documentación para desarrolladores', installation: 'Instalación',
    installNote: 'Ejecuta el comando de instalación en laintas-cli. La instalación no concede confianza; revisa la aplicación con /app trust <name> antes de /app start. Las aplicaciones incluidas con la CLI siguen siendo de confianza automática.',
    intro: 'Encuentra una aplicación alojada. Copia el comando. Instálala en tu CLI.',
    sourceLegend: 'Origen de la aplicación',
    resultCount: (n) => `${n} aplicaciones coincidentes`,
    clear: 'Borrar búsqueda',
    retry: 'Reintentar actualización',
    reload: 'Intentar de nuevo',
  },
  ja: {
    summaries: { com: '既存のCLIチームの上にあるWebワークスペース：エージェント、サブターミナル、アプリケーションセッション。' },
    title: 'アプリマーケット', all: 'すべて', official: '公式', community: 'コミュニティ',
    search: 'アプリ、作者、機能を検索', refresh: '更新', loading: '読み込み中…',
    errorOfficial: '公式ディレクトリは利用できません。', errorCommunity: 'コミュニティディレクトリは利用できません。',
    empty: '利用できるアプリはありません。', noResults: '一致するアプリはありません。', emptyCommunity: 'コミュニティアプリはまだありません。',
    cached: 'キャッシュ', cachedTitle: 'コミュニティディレクトリを更新できませんでした。キャッシュされたエントリを表示しています。',
    copy: 'インストールコマンドをコピー', copied: 'コピーしました', copyFailed: 'コピーできません。コマンドを手動で選択してください。',
    docs: '開発者ドキュメント', installation: 'インストール',
    installNote: 'laintas-cliでインストールコマンドを実行してください。インストールで信頼は付与されません。/app start の前に /app trust <name> でアプリを確認してください。CLIに同梱されたアプリは自動信頼のままです。',
    intro: 'ホスト型アプリケーションを見つけ、コマンドをコピーして、CLIにインストールします。',
    sourceLegend: 'アプリの出所',
    resultCount: (n) => `${n}件のアプリが一致`,
    clear: '検索をクリア',
    retry: '更新を再試行',
    reload: '再試行',
  },
  fr: {
    summaries: { com: 'Un espace de travail web par-dessus l’équipe CLI existante : agents, sous-terminaux et sessions d’applications.' },
    title: 'Marché d’applications', all: 'Tout', official: 'Officiel', community: 'Communauté',
    search: 'Rechercher des applications, auteurs ou fonctions', refresh: 'Actualiser', loading: 'Chargement…',
    errorOfficial: 'Répertoire officiel indisponible.', errorCommunity: 'Répertoire communautaire indisponible.',
    empty: 'Aucune application disponible.', noResults: 'Aucune application correspondante.', emptyCommunity: 'Aucune application communautaire pour le moment.',
    cached: 'En cache', cachedTitle: 'Le répertoire communautaire n’a pas pu s’actualiser. Affichage des entrées en cache.',
    copy: 'Copier la commande d’installation', copied: 'Copié', copyFailed: 'Copie indisponible. Sélectionnez la commande manuellement.',
    docs: 'Documentation développeur', installation: 'Installation',
    installNote: 'Exécutez la commande d’installation dans laintas-cli. L’installation n’accorde pas la confiance ; examinez l’application avec /app trust <name> avant /app start. Les applications livrées avec la CLI restent automatiquement de confiance.',
    intro: 'Trouvez une application hébergée. Copiez la commande. Installez-la dans votre CLI.',
    sourceLegend: 'Source de l’application',
    resultCount: (n) => `${n} applications correspondantes`,
    clear: 'Effacer la recherche',
    retry: 'Réessayer la mise à jour',
    reload: 'Réessayer',
  },
  de: {
    summaries: { com: 'Ein Web-Arbeitsbereich über dem bestehenden CLI-Team: Agents, Sub-Terminals und Anwendungssitzungen.' },
    title: 'App-Markt', all: 'Alle', official: 'Offiziell', community: 'Community',
    search: 'Apps, Autoren oder Fähigkeiten suchen', refresh: 'Aktualisieren', loading: 'Wird geladen…',
    errorOfficial: 'Offizielles Verzeichnis nicht verfügbar.', errorCommunity: 'Community-Verzeichnis nicht verfügbar.',
    empty: 'Keine Apps verfügbar.', noResults: 'Keine passenden Apps.', emptyCommunity: 'Noch keine Community-Apps.',
    cached: 'Zwischengespeichert', cachedTitle: 'Das Community-Verzeichnis konnte nicht aktualisiert werden. Zwischengespeicherte Einträge werden angezeigt.',
    copy: 'Installationsbefehl kopieren', copied: 'Kopiert', copyFailed: 'Kopieren nicht möglich. Wählen Sie den Befehl manuell aus.',
    docs: 'Entwicklerdokumentation', installation: 'Installation',
    installNote: 'Führen Sie den Installationsbefehl in laintas-cli aus. Die Installation gewährt kein Vertrauen; prüfen Sie die App mit /app trust <name> vor /app start. Mit der CLI ausgelieferte Apps bleiben automatisch vertrauenswürdig.',
    intro: 'Finden Sie eine gehostete Anwendung. Kopieren Sie den Befehl. Installieren Sie sie in Ihrer CLI.',
    sourceLegend: 'App-Quelle',
    resultCount: (n) => `${n} passende Apps`,
    clear: 'Suche löschen',
    retry: 'Aktualisierung erneut versuchen',
    reload: 'Erneut versuchen',
  },
};

function normalizeEntries(entries, source) {
  const latest = new Map();
  for (const entry of entries) {
    if (!entry || typeof entry.id !== 'string' || typeof entry.version !== 'string'
      || !(source === 'official' ? /^laintas\/[a-z0-9][a-z0-9._-]{0,31}$/ : /^@[a-z0-9][a-z0-9-]{1,38}[a-z0-9]\/[a-z0-9][a-z0-9-]{0,62}[a-z0-9]$/).test(entry.id)) continue;
    const name = source === 'official' ? entry.name || entry.id.split('/')[1] : entry.manifest?.displayName || entry.slug || entry.id.split('/')[1];
    const description = source === 'official' ? entry.description || '' : entry.manifest?.summary || entry.manifest?.description || '';
    if (typeof name !== 'string' || !name.trim() || typeof description !== 'string') continue;
    const previous = latest.get(entry.id);
    if (previous && Number(previous.publishedAt || 0) >= Number(entry.publishedAt || 0)) continue;
    latest.set(entry.id, {
      ...entry, source,
      name, description,
      publisher: source === 'official' ? 'Laintas' : entry.id.slice(1).split('/')[0],
    });
  }
  return [...latest.values()].sort((left, right) => left.id.localeCompare(right.id));
}

async function registry(url, signal) {
  const response = await fetch(url, { headers: { Accept: 'application/json' }, signal });
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  const body = await response.json();
  if (!body || !Array.isArray(body.apps)) throw new Error('Invalid application directory.');
  return body.apps;
}

export default function AppsSection({ standalone = false }) {
  const { lang } = useLanguage();
  const c = COPY[lang] || COPY.en;
  const [official, setOfficial] = useState([]);
  const [community, setCommunity] = useState([]);
  const [officialState, setOfficialState] = useState('loading');
  const [communityState, setCommunityState] = useState('loading');
  const [params, setParams] = useSearchParams();
  const sourceParam = ['official', 'community'].includes(params.get('source')) ? params.get('source') : 'all';
  const queryParam = params.get('q') || '';
  const [source, setSource] = useState(sourceParam);
  const [query, setQuery] = useState(queryParam);
  useEffect(() => setSource(sourceParam), [sourceParam]);
  useEffect(() => setQuery(queryParam), [queryParam]);
  const setFilter = (key, value) => {
    if (key === 'source') setSource(value); else setQuery(value);
    setParams(previous => {
      if (value && value !== 'all') previous.set(key, value); else previous.delete(key);
      return previous;
    }, { replace: key === 'q', preventScrollReset: true });
  };
  const [revision, setRevision] = useState(0);

  useEffect(() => {
    const controller = new AbortController(); let active = true;
    setOfficialState('loading'); setCommunityState('loading');
    const timeout = window.setTimeout(() => controller.abort(), 30_000);
    const officialRequest = registry('/applications/official-registry.json', controller.signal)
      .then(items => { if (active) { setOfficial(normalizeEntries(items, 'official')); setOfficialState('ready'); } })
      .catch(() => { if (active) { setOfficial([]); setOfficialState('error'); } });
    const communityRequest = (async () => {
      let snapshot = null;
      try {
        snapshot = normalizeEntries(await registry('/applications/community-snapshot.json', controller.signal), 'community');
        if (active) setCommunity(snapshot);
      } catch { /* The live registry can work without a snapshot. */ }
      try {
        const items = []; let offset = 0;
        while (true) {
          const page = await registry(`/api/apps/community?limit=200&offset=${offset}`, controller.signal);
          items.push(...page);
          if (page.length < 200) break;
          offset += page.length;
        }
        if (active) { setCommunity(normalizeEntries(items, 'community')); setCommunityState('ready'); }
      } catch {
        // No community registry is published yet; a successful empty snapshot
        // is the catalog, not a stale cache.
        if (active) { setCommunity(snapshot || []); setCommunityState(snapshot !== null ? 'ready' : 'error'); }
      }
    })();
    void Promise.allSettled([officialRequest, communityRequest]).finally(() => window.clearTimeout(timeout));
    return () => { active = false; controller.abort(); window.clearTimeout(timeout); };
  }, [revision]);

  const visible = useMemo(() => {
    const needle = query.trim().toLocaleLowerCase();
    return [...official, ...community].filter(entry => (source === 'all' || source === entry.source)
      && `${entry.name} ${entry.id} ${entry.publisher} ${entry.description} ${entry.source === 'official' ? c.summaries[entry.id.split('/')[1]] || '' : ''}`.toLocaleLowerCase().includes(needle));
  }, [official, community, source, query, c]);
  const loading = officialState === 'loading' || communityState === 'loading';
  const Heading = standalone ? 'h1' : 'h2';

  return <section id="apps-market" className={`cli-plugin-market plugin-market${standalone ? ' is-standalone' : ''}`} lang={LOCALES[lang] || 'en-US'}>
    <div className="plugin-market-heading"><Heading>{c.title}</Heading><Link className="plugin-market-docs" to="/docs#apps">{c.docs}</Link></div>
    <p className="plugin-market-intro">{c.intro}</p>
    <div className="plugin-market-search"><Search size={18} aria-hidden="true" /><input type="search" name="apps-search" autoComplete="off" maxLength={200} aria-label={c.search} placeholder={`${c.search}…`} value={query} onChange={event => setFilter('q', event.target.value)} /><button className={`plugin-market-refresh${loading ? ' is-loading' : ''}`} disabled={loading} onClick={() => setRevision(value => value + 1)} aria-label={c.refresh} title={c.refresh}><RefreshCw size={16} aria-hidden="true" /></button></div>
    <fieldset className="plugin-market-filters"><legend className="sr-only">{c.sourceLegend}</legend>
      {['all', 'official', 'community'].map(value => <label key={value} className={source === value ? 'is-selected' : ''}><input type="radio" name="app-source" value={value} checked={source === value} onChange={() => setFilter('source', value)} />{c[value]}</label>)}
      {loading && <span className="plugin-market-loading" role="status">{c.loading}</span>}
      {communityState === 'cached' && source !== 'official' && <span className="plugin-market-cached" title={c.cachedTitle}>{c.cached}</span>}
    </fieldset>
    {communityState === 'cached' && source !== 'official' && <p className="plugin-market-cache-note" role="status">{c.cachedTitle} <button type="button" onClick={() => setRevision(value => value + 1)}>{c.retry}</button></p>}
    {((officialState === 'error' && source !== 'community') || (communityState === 'error' && source !== 'official')) && <p className="plugin-market-error" role="alert">{officialState === 'error' && source !== 'community' ? c.errorOfficial : ''} {communityState === 'error' && source !== 'official' ? c.errorCommunity : ''} <button type="button" disabled={loading} onClick={() => setRevision(value => value + 1)}>{c.reload}</button></p>}
    {query.trim() && <div className="plugin-market-result-count"><span role="status">{c.resultCount(visible.length)}</span><button type="button" onClick={() => setFilter('q', '')}><X size={14} aria-hidden="true" />{c.clear}</button></div>}
    {['official', 'community'].map(group => {
      const entries = visible.filter(entry => entry.source === group);
      if (!entries.length) return null;
      return <section className="plugin-market-source" key={group} aria-label={c[group]}><h2 className="plugin-market-section">{c[group]}<span>{entries.length}</span></h2><div className="plugin-market-grid">
        {entries.map(app => <AppCard key={`${app.id}@${app.version}`} app={app} c={c} selected={params.get('app') === app.name || params.get('id') === app.id} />)}
      </div></section>;
    })}
    {!loading && visible.length === 0 && officialState !== 'error' && communityState !== 'error' && <p className="plugin-market-empty">{query.trim() ? c.noResults : c.empty}</p>}
    {!loading && !query.trim() && community.length === 0 && (communityState === 'ready' || communityState === 'cached') && source !== 'official' && official.length > 0 && <section className="plugin-market-source"><h2 className="plugin-market-section">{c.community}<span>0</span></h2><p className="plugin-market-empty">{c.emptyCommunity}</p></section>}
    <details className="plugin-market-help" open={Boolean(params.get('app') || params.get('id'))}><summary>{c.installation}</summary><p>{c.installNote}</p></details>
  </section>;
}

function AppCard({ app, c, selected }) {
  const command = `/app install ${app.id}`;
  const { state, copy } = useClipboard(command);
  return <article className={`plugin-market-card is-${app.source}${selected ? ' is-selected' : ''}`} id={`app-${app.name}`}>
    <div className="plugin-market-card-top"><span className="plugin-market-glyph" aria-hidden="true">{app.name.slice(0, 2).toUpperCase()}</span><div className="plugin-market-card-identity"><h3>{app.name}</h3><small>{app.source === 'official' ? app.publisher : `@${app.publisher}`}</small></div>{app.source === 'official' && <span className="plugin-market-badge">{c.official}</span>}</div>
    <p>{app.source === 'official' ? c.summaries[app.id.split('/')[1]] || app.description : app.description}</p>
    <div className="plugin-market-card-footer"><code>v{app.version}</code><button type="button" disabled={state === 'pending'} onClick={copy} title={command} aria-label={`${c.copy}: ${app.name}`}><span aria-live="polite">{state === 'copied' ? c.copied : c.copy}</span>{state === 'copied' ? <Check size={14} aria-hidden="true" /> : <Copy size={14} aria-hidden="true" />}</button></div>
    {state === 'failed' && <label className="plugin-market-copy-fallback"><span role="status">{c.copyFailed}</span><input readOnly value={command} onFocus={event => event.target.select()} /></label>}
  </article>;
}
