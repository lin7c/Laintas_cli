import { Link } from 'react-router-dom';
import {
  ArrowRight, ArrowUpRight, BookOpen, Check, Play,
} from 'lucide-react';
import { useLanguage, LOCALES } from '@/contexts/LanguageContext';
import SiteFooter from './SiteFooter';
import DemoVideo from './DemoVideo';
import { InstallBar, PackageGrid, RELEASE_BASE, useInstallState } from './InstallPanel';

// Pricing shown on this page mirrors laintas.com/pricing (the authoritative
// source: laintas server/plans.js, served at laintas.com/api/plans). Values
// are kept in sync with the main site's plan cards; the full
// tier table and allowance comparison live on the pricing page itself.
const PLANS = [
  { id: 'free', price: '$0', period: '/ mo', title: { zh: '按量使用', en: 'Pay as you go', es: 'Pago por uso', ja: '従量課金', fr: 'Paiement à l’usage', de: 'Pay-as-you-go' }, badge: null, highlight: false },
  { id: 'go', price: '$5', period: '/ mo', title: { zh: 'Go', en: 'Go' }, badge: null, highlight: false },
  { id: 'pro', price: '$19.9', period: '/ mo', title: { zh: 'Pro', en: 'Pro' }, badge: { zh: '最受欢迎', en: 'Most popular', es: 'El más popular', ja: '最も人気', fr: 'Le plus populaire', de: 'Am beliebtesten' }, highlight: true },
  { id: 'gen', price: '$49.9', period: '/ mo', title: { zh: 'Gen', en: 'Gen' }, badge: null, highlight: false },
];

const COPY = {
  zh: {
    title: ['命令照常敲，', '其余交给 agent。'],
    lead: '在你原来的终端里读代码、改文件、跑测试，全程看得见，权限你说了算。',
    install: '安装 Laintas CLI', seeHow: '看它怎么工作',

    whyTitle: ['离你的文件', '最近的那个 agent。'],
    compareHead: ['', '聊天窗口', 'Laintas CLI'],
    compare: [
      ['上下文', '你粘贴的代码', '工作区、终端、记忆'],
      ['执行', '给你命令，自己跑', '自己跑完，定下一步'],
      ['出错时', '你转述报错', '同屏看到报错'],
      ['长任务', '关页就断', '落盘，/resume 续'],
    ],

    howTitle: ['一条指令进来，', '每一步都看得见。'],
    steps: ['分流', '组装上下文', '调用工具', '过闸', '执行并留痕'],
    gateTitle: ['并行，', '但不失控。'],
    gates: [
      ['放行', 'allow', ['读取项目文件', '运行测试', 'git status / diff']],
      ['询问', 'ask', ['写入或删除文件', 'git push', '读取 ~/.ssh 等凭据']],
      ['拒绝', 'deny', ['把凭据发往外部', '策略禁用的工具', '越权的子 agent 调用']],
    ],
    priceTitle: ['先装上，', '再决定用多少。'],
    priceIntro: '会员额度在支持的产品间共用一池，按方案规则扣减，超了可转按量付费。',
    perMonth: '/ 月', pricing: '查看完整定价与模型分档',
    ecoTitle: '同一个账号，也通向这些',
    eco: [
      ['Helpwow', 'https://helpwow.laintas.com/'],
      ['插件市场', '/plugins'],
      ['应用市场', '/apps'],
      ['Laintas 账户', 'https://laintas.com/dashboard'],
    ],

    downloadHeading: '下载',
    platformLabel: '选择安装平台', linux: 'Linux', mac: 'macOS', windows: 'Windows', copied: '已复制', copy: '复制',
    windowsAlt: '或直接下载安装包',
    afterInstall: '装好后运行 laintas-cli，登录即可。',
    afterInstallWindows: '装好后从开始菜单打开 laintas-cli-windows，登录即可。',
    packages: '安装包', download: '下载', checksums: 'SHA256',
    requirementsLink: '系统要求',
  },
  en: {
    title: ['Your shell, as usual.', 'Plus an agent.'],
    lead: 'Read code, edit files and run tests right in your own terminal — every step visible, permissions in your control.',
    install: 'Install Laintas CLI', seeHow: 'See how it works',

    whyTitle: ['The agent closest', 'to your files.'],
    compareHead: ['', 'Chat window', 'Laintas CLI'],
    compare: [
      ['Context', 'Code you paste in', 'Workspace, terminal, memory'],
      ['Execution', 'Hands you a command to run', 'Runs it, then decides'],
      ['On failure', 'You relay the error', 'Sees the same error screen'],
      ['Long tasks', 'Dies with the tab', 'Persisted; /resume picks up'],
    ],

    howTitle: ['One request in.', 'Every step visible.'],
    steps: ['Route', 'Assemble context', 'Call tools', 'Pass the gate', 'Run and record'],
    gateTitle: ['Parallel,', 'never out of hand.'],
    gates: [
      ['Allow', 'allow', ['Read project files', 'Run the tests', 'git status / diff']],
      ['Ask', 'ask', ['Write or delete files', 'git push', 'Read ~/.ssh and other credentials']],
      ['Deny', 'deny', ['Send credentials off the machine', 'Tools the policy disables', 'Sub-agent calls beyond their role']],
    ],
    priceTitle: ['Install first.', 'Decide how much later.'],
    priceIntro: 'One membership allowance pooled across the products that support it; overage can fall back to pay-as-you-go.',
    perMonth: '/ mo', pricing: 'Full pricing and model tiers',
    ecoTitle: 'The same account also opens',
    eco: [
      ['Helpwow', 'https://helpwow.laintas.com/'],
      ['Plugin market', '/plugins'],
      ['App market', '/apps'],
      ['Laintas account', 'https://laintas.com/dashboard'],
    ],

    downloadHeading: 'Download',
    platformLabel: 'Select install platform', linux: 'Linux', mac: 'macOS', windows: 'Windows', copied: 'Copied', copy: 'Copy',
    windowsAlt: 'Or download the installer',
    afterInstall: 'Run laintas-cli once it is installed, and sign in.',
    afterInstallWindows: 'Then open laintas-cli-windows from Start and sign in.',
    packages: 'Packages', download: 'Download', checksums: 'SHA256',
    requirementsLink: 'System requirements',
  },
  es: {
    title: ['Tus comandos, como siempre.', 'El resto, al agent.'],
    lead: 'Lee código, edita archivos y ejecuta pruebas en tu propia terminal: cada paso visible y los permisos bajo tu control.',
    install: 'Instalar Laintas CLI', seeHow: 'Ver cómo funciona',
    whyTitle: ['El agent más cercano', 'a tus archivos.'],
    compareHead: ['', 'Ventana de chat', 'Laintas CLI'],
    compare: [
      ['Contexto', 'El código que pegas', 'Espacio de trabajo, terminal, memoria'],
      ['Ejecución', 'Te da un comando para ejecutar', 'Lo ejecuta y decide el siguiente paso'],
      ['Ante un error', 'Tú le transmites el error', 'Ve la misma pantalla de error'],
      ['Tareas largas', 'Mueren al cerrar la pestaña', 'Persistidas; /resume continúa'],
    ],
    howTitle: ['Una instrucción entra.', 'Cada paso es visible.'],
    steps: ['Enrutar', 'Reunir contexto', 'Llamar herramientas', 'Pasar la puerta', 'Ejecutar y registrar'],
    gateTitle: ['En paralelo,', 'pero nunca sin control.'],
    gates: [
      ['Permitir', 'allow', ['Leer archivos del proyecto', 'Ejecutar las pruebas', 'git status / diff']],
      ['Preguntar', 'ask', ['Escribir o borrar archivos', 'git push', 'Leer ~/.ssh y otras credenciales']],
      ['Denegar', 'deny', ['Enviar credenciales fuera de la máquina', 'Herramientas desactivadas por la política', 'Llamadas de subagentes fuera de su rol']],
    ],
    priceTitle: ['Instálalo primero.', 'Decide cuánto después.'],
    priceIntro: 'Una asignación de membresía compartida entre los productos compatibles; el exceso puede pasar a pago por uso.',
    perMonth: '/ mes', pricing: 'Precios completos y niveles de modelos',
    ecoTitle: 'La misma cuenta también abre',
    eco: [
      ['Helpwow', 'https://helpwow.laintas.com/'],
      ['Mercado de plugins', '/plugins'],
      ['Mercado de aplicaciones', '/apps'],
      ['Cuenta Laintas', 'https://laintas.com/dashboard'],
    ],
    downloadHeading: 'Descargar',
    platformLabel: 'Seleccionar plataforma de instalación', linux: 'Linux', mac: 'macOS', windows: 'Windows', copied: 'Copiado', copy: 'Copiar',
    windowsAlt: 'O descargar el instalador',
    afterInstall: 'Ejecuta laintas-cli una vez instalado e inicia sesión.',
    afterInstallWindows: 'Luego abre laintas-cli-windows desde Inicio e inicia sesión.',
    packages: 'Paquetes', download: 'Descargar', checksums: 'SHA256',
    requirementsLink: 'Requisitos del sistema',
  },
  ja: {
    title: ['コマンドはいつも通り。', 'あとはagentへ。'],
    lead: '自分のターミナルでコードを読み、ファイルを編集し、テストを実行：すべてのステップが見え、権限はあなたの管理下にあります。',
    install: 'Laintas CLIをインストール', seeHow: '仕組みを見る',
    whyTitle: ['あなたのファイルに', '最も近いagent。'],
    compareHead: ['', 'チャットウィンドウ', 'Laintas CLI'],
    compare: [
      ['コンテキスト', '貼り付けたコード', 'ワークスペース、ターミナル、メモリ'],
      ['実行', '実行するコマンドを渡す', '実行して次を決める'],
      ['失敗時', 'あなたがエラーを伝える', '同じエラー画面を見る'],
      ['長時間タスク', 'タブを閉じると終了', '永続化され、/resumeで再開'],
    ],
    howTitle: ['リクエストが1つ入る。', 'すべてのステップが見える。'],
    steps: ['振り分け', 'コンテキスト収集', 'ツール呼び出し', 'ゲート通過', '実行と記録'],
    gateTitle: ['並列でも、', '決して制御不能にはならない。'],
    gates: [
      ['許可', 'allow', ['プロジェクトファイルを読む', 'テストを実行', 'git status / diff']],
      ['確認', 'ask', ['ファイルの書き込みや削除', 'git push', '~/.sshなどの認証情報を読む']],
      ['拒否', 'deny', ['認証情報をマシン外へ送信', 'ポリシーで無効化されたツール', '役割を超えたサブエージェント呼び出し']],
    ],
    priceTitle: ['まずインストール。', '量は後で決める。'],
    priceIntro: 'メンバーシップの枠は対応製品間で共有され、超過分は従量課金にフォールバックできます。',
    perMonth: '/ 月', pricing: '全価格とモデルティア',
    ecoTitle: '同じアカウントで開けるもの',
    eco: [
      ['Helpwow', 'https://helpwow.laintas.com/'],
      ['プラグインマーケット', '/plugins'],
      ['アプリマーケット', '/apps'],
      ['Laintasアカウント', 'https://laintas.com/dashboard'],
    ],
    downloadHeading: 'ダウンロード',
    platformLabel: 'インストールプラットフォームを選択', linux: 'Linux', mac: 'macOS', windows: 'Windows', copied: 'コピーしました', copy: 'コピー',
    windowsAlt: 'またはインストーラーをダウンロード',
    afterInstall: 'インストールしたら laintas-cli を実行し、ログインしてください。',
    afterInstallWindows: 'その後、スタートから laintas-cli-windows を開いてログインしてください。',
    packages: 'パッケージ', download: 'ダウンロード', checksums: 'SHA256',
    requirementsLink: 'システム要件',
  },
  fr: {
    title: ['Vos commandes, comme d’habitude.', 'Le reste, à l’agent.'],
    lead: 'Lisez du code, modifiez des fichiers et lancez des tests dans votre propre terminal — chaque étape visible, les autorisations sous votre contrôle.',
    install: 'Installer Laintas CLI', seeHow: 'Voir comment ça marche',
    whyTitle: ['L’agent le plus proche', 'de vos fichiers.'],
    compareHead: ['', 'Fenêtre de chat', 'Laintas CLI'],
    compare: [
      ['Contexte', 'Le code que vous collez', 'Espace de travail, terminal, mémoire'],
      ['Exécution', 'Vous donne une commande à lancer', 'L’exécute, puis décide'],
      ['En cas d’échec', 'Vous relayez l’erreur', 'Voit le même écran d’erreur'],
      ['Tâches longues', 'Meurent avec l’onglet', 'Persistées ; /resume reprend'],
    ],
    howTitle: ['Une demande entre.', 'Chaque étape visible.'],
    steps: ['Router', 'Assembler le contexte', 'Appeler les outils', 'Passer la porte', 'Exécuter et enregistrer'],
    gateTitle: ['En parallèle,', 'jamais hors de contrôle.'],
    gates: [
      ['Autoriser', 'allow', ['Lire les fichiers du projet', 'Lancer les tests', 'git status / diff']],
      ['Demander', 'ask', ['Écrire ou supprimer des fichiers', 'git push', 'Lire ~/.ssh et autres identifiants']],
      ['Refuser', 'deny', ['Envoyer des identifiants hors de la machine', 'Outils désactivés par la politique', 'Appels de sous-agents hors de leur rôle']],
    ],
    priceTitle: ['Installez d’abord.', 'Décidez de la quantité ensuite.'],
    priceIntro: 'Une allocation d’abonnement partagée entre les produits compatibles ; le dépassement peut basculer en paiement à l’usage.',
    perMonth: '/ mois', pricing: 'Tarifs complets et niveaux de modèles',
    ecoTitle: 'Le même compte ouvre aussi',
    eco: [
      ['Helpwow', 'https://helpwow.laintas.com/'],
      ['Marché de plugins', '/plugins'],
      ['Marché d’applications', '/apps'],
      ['Compte Laintas', 'https://laintas.com/dashboard'],
    ],
    downloadHeading: 'Télécharger',
    platformLabel: 'Choisir la plateforme d’installation', linux: 'Linux', mac: 'macOS', windows: 'Windows', copied: 'Copié', copy: 'Copier',
    windowsAlt: 'Ou télécharger l’installeur',
    afterInstall: 'Lancez laintas-cli une fois installé, et connectez-vous.',
    afterInstallWindows: 'Ouvrez ensuite laintas-cli-windows depuis Démarrer et connectez-vous.',
    packages: 'Paquets', download: 'Télécharger', checksums: 'SHA256',
    requirementsLink: 'Configuration requise',
  },
  de: {
    title: ['Ihre Befehle wie gewohnt.', 'Der Rest geht an den Agent.'],
    lead: 'Lesen Sie Code, bearbeiten Sie Dateien und führen Sie Tests in Ihrem eigenen Terminal aus — jeder Schritt sichtbar, Berechtigungen unter Ihrer Kontrolle.',
    install: 'Laintas CLI installieren', seeHow: 'Sehen, wie es funktioniert',
    whyTitle: ['Der Agent, der Ihren Dateien', 'am nächsten ist.'],
    compareHead: ['', 'Chatfenster', 'Laintas CLI'],
    compare: [
      ['Kontext', 'Code, den Sie einfügen', 'Arbeitsbereich, Terminal, Speicher'],
      ['Ausführung', 'Gibt Ihnen einen Befehl zum Ausführen', 'Führt ihn aus und entscheidet dann'],
      ['Bei Fehlern', 'Sie übermitteln den Fehler', 'Sieht denselben Fehlerbildschirm'],
      ['Lange Aufgaben', 'Sterben mit dem Tab', 'Persistiert; /resume macht weiter'],
    ],
    howTitle: ['Eine Anfrage kommt rein.', 'Jeder Schritt sichtbar.'],
    steps: ['Routen', 'Kontext sammeln', 'Tools aufrufen', 'Gate passieren', 'Ausführen und aufzeichnen'],
    gateTitle: ['Parallel,', 'aber nie außer Kontrolle.'],
    gates: [
      ['Erlauben', 'allow', ['Projektdateien lesen', 'Tests ausführen', 'git status / diff']],
      ['Fragen', 'ask', ['Dateien schreiben oder löschen', 'git push', '~/.ssh und andere Zugangsdaten lesen']],
      ['Ablehnen', 'deny', ['Zugangsdaten von der Maschine senden', 'Durch Richtlinie deaktivierte Tools', 'Sub-Agent-Aufrufe jenseits ihrer Rolle']],
    ],
    priceTitle: ['Erst installieren.', 'Menge später entscheiden.'],
    priceIntro: 'Ein Mitgliedschaftskontingent, das sich die unterstützenden Produkte teilen; Mehrverbrauch kann auf Pay-as-you-go zurückfallen.',
    perMonth: '/ Monat', pricing: 'Vollständige Preise und Modellstufen',
    ecoTitle: 'Dasselbe Konto öffnet auch',
    eco: [
      ['Helpwow', 'https://helpwow.laintas.com/'],
      ['Plugin-Markt', '/plugins'],
      ['App-Markt', '/apps'],
      ['Laintas-Konto', 'https://laintas.com/dashboard'],
    ],
    downloadHeading: 'Herunterladen',
    platformLabel: 'Installationsplattform wählen', linux: 'Linux', mac: 'macOS', windows: 'Windows', copied: 'Kopiert', copy: 'Kopieren',
    windowsAlt: 'Oder den Installer herunterladen',
    afterInstall: 'Führen Sie laintas-cli nach der Installation aus und melden Sie sich an.',
    afterInstallWindows: 'Öffnen Sie dann laintas-cli-windows über Start und melden Sie sich an.',
    packages: 'Pakete', download: 'Herunterladen', checksums: 'SHA256',
    requirementsLink: 'Systemanforderungen',
  },
};

export default function DownloadSection() {
  const { lang, t: lt } = useLanguage();
  const c = COPY[lang] || COPY.en;
  const { platform: installPlatform, setPlatform: setInstallPlatform, windowsRelease, release } = useInstallState();

  return (
    <main id="main-content" tabIndex={-1} className="product-page" lang={LOCALES[lang] || 'en-US'}>
      <div className="page-shell">
        {/* ── Hero: one line, one command, one real session ─────────────── */}
        <section id="top" className="hp-hero">
          <div className="hp-intro-grid">
            <div className="hp-intro">
              <h1 className="st-display hp-display"><Title parts={c.title} /></h1>
              <p className="st-lead">{c.lead}</p>
              <div className="hp-hero-links"><a href="#demo"><Play size={15} aria-hidden="true" />{c.seeHow}</a><Link to="/docs#install"><BookOpen size={15} aria-hidden="true" />{lt.ui.installGuide}</Link></div>
            </div>
            <div className="hp-quickstart">
              <InstallBar platform={installPlatform} setPlatform={setInstallPlatform} c={c} windowsRelease={windowsRelease} lang={lang} />
              <Link className="hp-download-link" to={`/download?platform=${installPlatform}`}>{lt.ui.installSteps}<ArrowRight size={15} aria-hidden="true" /></Link>
            </div>
          </div>

          <DemoVideo lang={lang} c={c} />
        </section>

        {/* ── Why, and the boundary that keeps it safe ──────────────────── */}
        <section id="operations" className="hp-section">
          <ChapterHead title={c.whyTitle} />
          <div className="st-compare" role="table">
            <div className="st-compare-row st-compare-head" role="row">
              {c.compareHead.map((label, index) => <span role="columnheader" key={index}>{label}</span>)}
            </div>
            {c.compare.map(([label, chat, cli]) => (
              <div className="st-compare-row" role="row" key={label}>
                <span role="rowheader">{label}</span>
                <span role="cell" data-label={c.compareHead[1]}>{chat}</span>
                <span role="cell" data-label={c.compareHead[2]}><Check size={14} />{cli}</span>
              </div>
            ))}
          </div>
          <div id="workflow" className="hp-flow-block">
            <ChapterHead title={c.howTitle} small />
            <ol className="hp-flow">
              {c.steps.map((title, index) => (
                <li key={title}>
                  <span className="hp-flow-num">0{index + 1}</span>
                  <span className="hp-flow-title">{title}</span>
                  {index < c.steps.length - 1 && <ArrowRight className="hp-flow-arrow" size={13} />}
                </li>
              ))}
            </ol>
          </div>

          <div id="security" className="st-gate-block">
            <ChapterHead title={c.gateTitle} small />
            <div className="st-gates">
              {c.gates.map(([label, tone, items]) => (
                <div className={`st-gate st-gate-${tone}`} key={tone}>
                  <p><i />{label}</p>
                  <ul>{items.map((item) => <li key={item}>{item}</li>)}</ul>
                </div>
              ))}
            </div>
          </div>
        </section>

        {/* ── Pricing ───────────────────────────────────────────────────── */}
        <section id="pricing" className="hp-section">
          <ChapterHead title={c.priceTitle} />
          <p className="st-note">{c.priceIntro}</p>
          <div className="st-plans">
            {PLANS.map((plan) => {
              const badge = plan.badge ? (plan.badge[lang] || plan.badge.en) : null;
              return (
                <a className={`st-plan${plan.highlight ? ' st-plan-highlight' : ''}`} key={plan.id} href={`https://laintas.com/pricing${plan.id === 'free' ? '#allowance-comparison' : ''}`} target="_blank" rel="noreferrer">
                  <div className="st-plan-price">
                    <p>{plan.title[lang] || plan.title.en}{badge && <em>{badge}</em>}</p>
                    <strong>{plan.price}<small>{c.perMonth}</small></strong>
                  </div>
                  <ArrowUpRight className="st-plan-arrow" size={18} />
                </a>
              );
            })}
          </div>
          <a className="st-link" href="https://laintas.com/pricing" target="_blank" rel="noreferrer">{c.pricing}<ArrowUpRight size={14} /></a>
          <div className="st-eco">
            <p className="st-eco-title">{c.ecoTitle}</p>
            {c.eco.map(([name, href]) => (
              <a key={name} href={href} {...(href.startsWith('http') ? { target: '_blank', rel: 'noreferrer' } : {})}>
                <strong>{name}</strong><ArrowUpRight size={16} />
              </a>
            ))}
          </div>
        </section>

        {/* ── Download ──────────────────────────────────────────────────── */}
        <section id="download" className="hp-section">
          <h2 className="st-display st-download-title">{c.downloadHeading}</h2>
          <InstallBar minimal platform={installPlatform} setPlatform={setInstallPlatform} c={c} windowsRelease={windowsRelease} lang={lang} />
          <p className="st-note st-after-install">{installPlatform === 'windows' ? c.afterInstallWindows : c.afterInstall}</p>
          <p className="st-eco-title">{c.packages}</p>
          <PackageGrid c={c} lang={lang} release={release} windowsRelease={windowsRelease} />
          <div className="st-download-links">
            <a className="st-link" href={`${RELEASE_BASE}/SHA256SUMS.txt`}>{c.checksums}<ArrowUpRight size={14} /></a>
            <Link className="st-link" to="/docs#install--requirements">{c.requirementsLink}<ArrowRight size={14} /></Link>
          </div>
        </section>
      </div>

      <SiteFooter />
    </main>
  );
}

function Title({ parts: [plain, emphasised] }) {
  return <>{plain}<br /><em>{emphasised}</em></>;
}

function ChapterHead({ title, intro, small = false }) {
  return <header className={`st-head${small ? ' st-head-small' : ''}`}>
    <h2 className="st-display"><Title parts={title} /></h2>
    {intro && <p>{intro}</p>}
  </header>;
}
