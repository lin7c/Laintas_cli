import { useEffect, useMemo, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { Check, Copy, RefreshCw, Search, X } from 'lucide-react';
import { useLanguage, LOCALES } from '@/contexts/LanguageContext';
import { useClipboard } from '../hooks/useClipboard';
import './PluginMarket.css';

const COPY = {
  zh: {
    summaries: { 'ai-acc': '用当前会话模型为代码库生成外部 AI 注释阅读站，不改动源码。', 'ai-pow': '记录 Git 提交的工作过程与验证日志。', canvas: '在终端查看和编辑 Excalidraw 白板。', project: '维护项目注册表与依赖图，可扫描磁盘草拟关系。', ssh: '结合 /vault 密码库连接已保存主机，进入远程 CLI、子终端或 Shell。', whatsapp: '通过 WhatsApp 提交任务并接收执行结果。' },
    title: '插件市场', all: '全部', official: '官方', community: '社区',
    search: '搜索插件、作者或功能', refresh: '刷新', loading: '正在加载…',
    errorOfficial: '官方目录暂不可用。', errorCommunity: '社区目录暂不可用。',
    empty: '暂无插件。', noResults: '没有匹配的插件。', emptyCommunity: '暂无社区插件。',
    cached: '缓存', cachedTitle: '社区目录更新失败，显示缓存结果。',
    copy: '复制安装命令', copied: '已复制', copyFailed: '无法复制，请手动选择命令。',
    docs: '开发文档', installation: '安装说明',
    installNote: '在 laintas-cli 中执行安装命令。社区扩展安装前会进行 AI 辅助源码审查，并由你确认。',
    intro: '找到需要的能力，复制命令，在 CLI 中安装。',
    sourceLegend: '插件来源',
    resultCount: (n) => `找到 ${n} 个插件`,
    clear: '清除搜索',
    retry: '重试更新',
    reload: '重新加载',
  },
  en: {
    summaries: {},
    title: 'Plugin market', all: 'All', official: 'Official', community: 'Community',
    search: 'Search plugins, authors, or capabilities', refresh: 'Refresh', loading: 'Loading…',
    errorOfficial: 'Official directory unavailable.', errorCommunity: 'Community directory unavailable.',
    empty: 'No plugins available.', noResults: 'No matching plugins.', emptyCommunity: 'No community plugins yet.',
    cached: 'Cached', cachedTitle: 'The community directory could not refresh. Showing cached entries.',
    copy: 'Copy install command', copied: 'Copied', copyFailed: 'Copy unavailable. Select the command manually.',
    docs: 'Developer docs', installation: 'Installation',
    installNote: 'Run the install command in laintas-cli. Community extensions receive an AI-assisted source review and require your confirmation.',
    intro: 'Find a capability. Copy the command. Install it in your CLI.',
    sourceLegend: 'Plugin source',
    resultCount: (n) => `${n} matching plugins`,
    clear: 'Clear search',
    retry: 'Retry update',
    reload: 'Try again',
  },
es: {
    summaries: { 'ai-acc': 'Genera anotaciones externas de IA para un código base y un sitio estático de lectura sin modificar los archivos fuente.', 'ai-pow': 'Registra el proceso de trabajo y los registros de verificación de los commits de Git.', canvas: 'Ver y editar pizarras Excalidraw en la terminal.', project: 'Registro de proyectos y grafo de dependencias con escaneo de directorios.', ssh: 'Conecta a hosts guardados usando /vault para entrar al CLI remoto, adjuntarlo o abrir un shell.', whatsapp: 'Envía tareas por WhatsApp y recibe los resultados.' },
    title: 'Mercado de plugins', all: 'Todo', official: 'Oficial', community: 'Comunidad',
    search: 'Buscar plugins, autores o funciones', refresh: 'Actualizar', loading: 'Cargando…',
    errorOfficial: 'Directorio oficial no disponible.', errorCommunity: 'Directorio de la comunidad no disponible.',
    empty: 'No hay plugins disponibles.', noResults: 'No hay plugins coincidentes.', emptyCommunity: 'Aún no hay plugins de la comunidad.',
    cached: 'En caché', cachedTitle: 'El directorio de la comunidad no pudo actualizarse. Se muestran las entradas en caché.',
    copy: 'Copiar comando de instalación', copied: 'Copiado', copyFailed: 'Copia no disponible. Selecciona el comando manualmente.',
    docs: 'Documentación para desarrolladores', installation: 'Instalación',
    installNote: 'Ejecuta el comando de instalación en laintas-cli. Las extensiones de la comunidad reciben una revisión de código asistida por IA y requieren tu confirmación.',
    intro: 'Encuentra una capacidad. Copia el comando. Instálala en tu CLI.',
    sourceLegend: 'Origen del plugin',
    resultCount: (n) => `${n} plugins coincidentes`,
    clear: 'Borrar búsqueda',
    retry: 'Reintentar actualización',
    reload: 'Intentar de nuevo',
  },
  ja: {
    summaries: { 'ai-acc': 'ソースファイルを変更せずにコードベースの外部AI注釈リーダーサイトを生成します。', 'ai-pow': 'Gitコミットの作業過程と検証ログを記録します。', canvas: 'ターミナルでExcalidrawホワイトボードを表示・編集します。', project: 'プロジェクト登録と依存関係グラフを管理し、ディスクから自動検出します。', ssh: '/vault のパスワードで保存済みホストへ接続し、リモート CLI・子ターミナル・シェルを開きます。', whatsapp: 'WhatsApp経由でタスクを送り、実行結果を受け取ります。' },
    title: 'プラグインマーケット', all: 'すべて', official: '公式', community: 'コミュニティ',
    search: 'プラグイン、作者、機能を検索', refresh: '更新', loading: '読み込み中…',
    errorOfficial: '公式ディレクトリは利用できません。', errorCommunity: 'コミュニティディレクトリは利用できません。',
    empty: '利用できるプラグインはありません。', noResults: '一致するプラグインはありません。', emptyCommunity: 'コミュニティプラグインはまだありません。',
    cached: 'キャッシュ', cachedTitle: 'コミュニティディレクトリを更新できませんでした。キャッシュされたエントリを表示しています。',
    copy: 'インストールコマンドをコピー', copied: 'コピーしました', copyFailed: 'コピーできません。コマンドを手動で選択してください。',
    docs: '開発者ドキュメント', installation: 'インストール',
    installNote: 'laintas-cliでインストールコマンドを実行してください。コミュニティ拡張機能はAI支援のソースレビューを受け、あなたの確認が必要です。',
    intro: '必要な機能を見つけ、コマンドをコピーして、CLIにインストールします。',
    sourceLegend: 'プラグインの出所',
    resultCount: (n) => `${n}件のプラグインが一致`,
    clear: '検索をクリア',
    retry: '更新を再試行',
    reload: '再試行',
  },
  fr: {
    summaries: { 'ai-acc': 'Génère des annotations IA externes pour une base de code sous forme de site lecteur statique sans toucher aux sources.', 'ai-pow': 'Enregistre le processus de travail et les journaux de vérification des commits Git.', canvas: 'Affichez et modifiez des tableaux Excalidraw dans le terminal.', project: 'Registre de projets et graphe de dépendances avec analyse de répertoires.', ssh: 'Connecte aux hôtes enregistrés via /vault pour ouvrir la CLI distante, un terminal enfant ou un shell.', whatsapp: 'Envoyez des tâches via WhatsApp et recevez les résultats.' },
    title: 'Marché de plugins', all: 'Tout', official: 'Officiel', community: 'Communauté',
    search: 'Rechercher des plugins, auteurs ou fonctions', refresh: 'Actualiser', loading: 'Chargement…',
    errorOfficial: 'Répertoire officiel indisponible.', errorCommunity: 'Répertoire communautaire indisponible.',
    empty: 'Aucun plugin disponible.', noResults: 'Aucun plugin correspondant.', emptyCommunity: 'Aucun plugin communautaire pour le moment.',
    cached: 'En cache', cachedTitle: 'Le répertoire communautaire n’a pas pu s’actualiser. Affichage des entrées en cache.',
    copy: 'Copier la commande d’installation', copied: 'Copié', copyFailed: 'Copie indisponible. Sélectionnez la commande manuellement.',
    docs: 'Documentation développeur', installation: 'Installation',
    installNote: 'Exécutez la commande d’installation dans laintas-cli. Les extensions communautaires reçoivent une revue de code assistée par IA et exigent votre confirmation.',
    intro: 'Trouvez une capacité. Copiez la commande. Installez-la dans votre CLI.',
    sourceLegend: 'Source du plugin',
    resultCount: (n) => `${n} plugins correspondants`,
    clear: 'Effacer la recherche',
    retry: 'Réessayer la mise à jour',
    reload: 'Réessayer',
  },
  de: {
    summaries: { 'ai-acc': 'Erzeugt externe KI-Annotationen für eine Codebasis als statische Leseseite, ohne Quelldateien zu verändern.', 'ai-pow': 'Zeichnet den Arbeitsprozess und die Verifizierungsprotokolle von Git-Commits auf.', canvas: 'Excalidraw-Whiteboards im Terminal ansehen und bearbeiten.', project: 'Projektverzeichnis und Abhängigkeitsgraph mit Verzeichnis-Scanner.', ssh: 'Verbindet gespeicherte Hosts mit /vault für Remote-CLI, Unterterminal oder Shell.', whatsapp: 'Aufgaben über WhatsApp einreichen und Ausführungsergebnisse erhalten.' },
    title: 'Plugin-Markt', all: 'Alle', official: 'Offiziell', community: 'Community',
    search: 'Plugins, Autoren oder Fähigkeiten suchen', refresh: 'Aktualisieren', loading: 'Wird geladen…',
    errorOfficial: 'Offizielles Verzeichnis nicht verfügbar.', errorCommunity: 'Community-Verzeichnis nicht verfügbar.',
    empty: 'Keine Plugins verfügbar.', noResults: 'Keine passenden Plugins.', emptyCommunity: 'Noch keine Community-Plugins.',
    cached: 'Zwischengespeichert', cachedTitle: 'Das Community-Verzeichnis konnte nicht aktualisiert werden. Zwischengespeicherte Einträge werden angezeigt.',
    copy: 'Installationsbefehl kopieren', copied: 'Kopiert', copyFailed: 'Kopieren nicht möglich. Wählen Sie den Befehl manuell aus.',
    docs: 'Entwicklerdokumentation', installation: 'Installation',
    installNote: 'Führen Sie den Installationsbefehl in laintas-cli aus. Community-Erweiterungen erhalten eine KI-gestützte Quellprüfung und erfordern Ihre Bestätigung.',
    intro: 'Finden Sie eine Fähigkeit. Kopieren Sie den Befehl. Installieren Sie sie in Ihrer CLI.',
    sourceLegend: 'Plugin-Quelle',
    resultCount: (n) => `${n} passende Plugins`,
    clear: 'Suche löschen',
    retry: 'Aktualisierung erneut versuchen',
    reload: 'Erneut versuchen',
  },
};

function normalizeEntries(entries, source) {
  const latest = new Map();
  for (const entry of entries) {
    if (!entry || typeof entry.id !== 'string' || typeof entry.version !== 'string'
      || !(source === 'official' ? /^laintas\/[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/ : /^@[a-z0-9][a-z0-9-]{1,38}[a-z0-9]\/[a-z0-9][a-z0-9-]{0,62}[a-z0-9]$/).test(entry.id)) continue;
    // Retired official extensions; never list them again.
    if (source === 'official' && ['issues', 'swebench', 'blindpick'].includes(entry.id.split('/')[1])) continue;
    const name = source === 'official' ? entry.name || entry.id.split('/')[1] : entry.manifest?.displayName || entry.slug || entry.id.split('/')[1];
    const description = source === 'official' ? entry.description || '' : entry.manifest?.summary || entry.manifest?.description || '';
    if (typeof name !== 'string' || !name.trim() || typeof description !== 'string') continue;
    const previous = latest.get(entry.id);
    // The CLI resolves community identities by publication time, not lexical version order.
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
  if (!body || !Array.isArray(body.extensions)) throw new Error('Invalid extension directory.');
  return body.extensions;
}

export default function ExtensionsSection({ standalone = false }) {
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
    const officialRequest = registry('/extensions/official-registry.json', controller.signal)
      .then(items => { if (active) { setOfficial(normalizeEntries(items, 'official')); setOfficialState('ready'); } })
      .catch(() => { if (active) { setOfficial([]); setOfficialState('error'); } });
    const communityRequest = (async () => {
      let snapshot = null;
      try {
        snapshot = normalizeEntries(await registry('/extensions/community-snapshot.json', controller.signal), 'community');
        if (active) setCommunity(snapshot);
      } catch { /* The live registry can work without a snapshot. */ }
      try {
        const items = []; let offset = 0;
        // Fetch every page so search and publisher counts describe the whole catalog.
        while (true) {
          const page = await registry(`/api/extensions/community?limit=200&offset=${offset}`, controller.signal);
          items.push(...page);
          if (page.length < 200) break;
          offset += page.length;
        }
        if (active) { setCommunity(normalizeEntries(items, 'community')); setCommunityState('ready'); }
      } catch {
        if (active) { setCommunity(snapshot || []); setCommunityState(snapshot ? 'cached' : 'error'); }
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

  return <section id="extensions" className={`cli-plugin-market plugin-market${standalone ? ' is-standalone' : ''}`} lang={LOCALES[lang] || 'en-US'}>
    <div className="plugin-market-heading"><Heading>{c.title}</Heading><Link className="plugin-market-docs" to="/docs#extensions">{c.docs}</Link></div>
    <p className="plugin-market-intro">{c.intro}</p>
    <div className="plugin-market-search"><Search size={18} aria-hidden="true" /><input type="search" name="plugins-search" autoComplete="off" maxLength={200} aria-label={c.search} placeholder={`${c.search}…`} value={query} onChange={event => setFilter('q', event.target.value)} /><button className={`plugin-market-refresh${loading ? ' is-loading' : ''}`} disabled={loading} onClick={() => setRevision(value => value + 1)} aria-label={c.refresh} title={c.refresh}><RefreshCw size={16} aria-hidden="true" /></button></div>
    <fieldset className="plugin-market-filters"><legend className="sr-only">{c.sourceLegend}</legend>
      {['all', 'official', 'community'].map(value => <label key={value} className={source === value ? 'is-selected' : ''}><input type="radio" name="plugin-source" value={value} checked={source === value} onChange={() => setFilter('source', value)} />{c[value]}</label>)}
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
        {entries.map(extension => <ExtensionCard key={`${extension.id}@${extension.version}`} extension={extension} c={c} />)}
      </div></section>;
    })}
    {!loading && visible.length === 0 && officialState !== 'error' && communityState !== 'error' && <p className="plugin-market-empty">{query.trim() ? c.noResults : c.empty}</p>}
    {!loading && !query.trim() && community.length === 0 && communityState === 'ready' && source !== 'official' && official.length > 0 && <section className="plugin-market-source"><h2 className="plugin-market-section">{c.community}<span>0</span></h2><p className="plugin-market-empty">{c.emptyCommunity}</p></section>}
    <details className="plugin-market-help"><summary>{c.installation}</summary><p>{c.installNote}</p></details>
  </section>;
}

function ExtensionCard({ extension, c }) {
  const command = `/extensions install ${extension.id}`;
  const { state, copy } = useClipboard(command);
  return <article className={`plugin-market-card is-${extension.source}`}>
    <div className="plugin-market-card-top"><span className="plugin-market-glyph" aria-hidden="true">{extension.name.slice(0, 2).toUpperCase()}</span><div className="plugin-market-card-identity"><h3>{extension.name}</h3><small>{extension.source === 'official' ? extension.publisher : `@${extension.publisher}`}</small></div>{extension.source === 'official' && <span className="plugin-market-badge">{c.official}</span>}</div>
    <p>{extension.source === 'official' ? c.summaries[extension.id.split('/')[1]] || extension.description : extension.description}</p>
    <div className="plugin-market-card-footer"><code>v{extension.version}</code><button type="button" disabled={state === 'pending'} onClick={copy} title={command} aria-label={`${c.copy}: ${extension.name}`}><span aria-live="polite">{state === 'copied' ? c.copied : c.copy}</span>{state === 'copied' ? <Check size={14} aria-hidden="true" /> : <Copy size={14} aria-hidden="true" />}</button></div>
    {state === 'failed' && <label className="plugin-market-copy-fallback"><span role="status">{c.copyFailed}</span><input readOnly value={command} onFocus={event => event.target.select()} /></label>}
  </article>;
}
