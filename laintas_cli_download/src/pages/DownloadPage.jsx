import { Link } from 'react-router-dom';
import {
  Apple, ArrowDownToLine, ArrowRight, Check, ClipboardCopy, Copy,
  MessagesSquare, SquareTerminal, UserRound,
} from 'lucide-react';
import { useLanguage, LOCALES } from '../contexts/LanguageContext';
import { useClipboard } from '../hooks/useClipboard';
import SiteFooter from '../components/SiteFooter';
import {
  INSTALL_COMMANDS, PACKAGES, RELEASE_BASE, packageHref, useInstallState,
} from '../components/InstallPanel';

// The standalone download page, laid out after the approved B-scheme
// concept: centred narrow column, platform pills, one install card, three
// steps, then every real package as a card. All commands, links and the
// version come from InstallPanel / useRelease -- nothing is hard-coded.

const ISSUES_URL = 'https://github.com/lin7c/Laintas_cli/issues';

const PLATFORMS = ['linux', 'mac', 'windows'];
const STEP_ICONS = [ClipboardCopy, MessagesSquare, UserRound];

// Platform glyphs drawn to sit beside the lucide set: lucide ships an
// Apple mark but no Linux or Windows glyph, so those two are inline SVG
// in the same stroke/fill weight. The penguin's belly and eyes are cut
// out with --glyph-belly, which each context sets to its own background.
function LinuxGlyph({ size = 20 }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <ellipse cx="5.2" cy="13.8" rx="1.4" ry="3.8" fill="currentColor" transform="rotate(14 5.2 13.8)" />
      <ellipse cx="18.8" cy="13.8" rx="1.4" ry="3.8" fill="currentColor" transform="rotate(-14 18.8 13.8)" />
      <ellipse cx="12" cy="12.4" rx="6.6" ry="8.8" fill="currentColor" />
      <ellipse cx="12" cy="15.4" rx="3.8" ry="5.3" className="dlp-glyph-belly" />
      <circle cx="9.9" cy="7.4" r="1" className="dlp-glyph-belly" />
      <circle cx="14.1" cy="7.4" r="1" className="dlp-glyph-belly" />
      <path d="M10.5 9.3h3L12 11.1z" className="dlp-glyph-beak" />
      <ellipse cx="7.4" cy="21.5" rx="2" ry="0.95" className="dlp-glyph-beak" />
      <ellipse cx="16.6" cy="21.5" rx="2" ry="0.95" className="dlp-glyph-beak" />
    </svg>
  );
}

function WindowsGlyph({ size = 20 }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <path fill="currentColor" d="M4 5.37 10.9 4.44v6.9H4zM12.1 4.27 20 3.23v8.11h-7.9zM4 12.66h6.9v6.9L4 18.63zM12.1 12.66H20v8.11l-7.9-1.04z" />
    </svg>
  );
}

function PlatformGlyph({ platform, size = 20 }) {
  if (platform === 'linux') return <LinuxGlyph size={size} />;
  if (platform === 'mac') return <Apple size={size} aria-hidden="true" />;
  return <WindowsGlyph size={size} />;
}

function PackageGlyph({ pkg, size = 34 }) {
  if (pkg.id.startsWith('linux')) return <LinuxGlyph size={size} />;
  if (pkg.id.startsWith('mac')) return <Apple size={size} strokeWidth={1.3} aria-hidden="true" />;
  if (pkg.id === 'windows') return <WindowsGlyph size={size} />;
  const Icon = pkg.icon;
  return <Icon size={size} strokeWidth={1.3} aria-hidden="true" />;
}

// Spec lines use only facts the release data itself carries: the
// architecture in the package name, the live release tag, and the
// Windows channel's own version label and tag. No sizes are invented.
const SPECS = {
  zh: {
    'linux-amd64': (v) => `x86_64 · 64 位 · ${v}`,
    'linux-arm64': (v) => `arm64 · ${v}`,
    'mac-arm': (v) => `Apple Silicon · arm64 · ${v}`,
    'mac-intel': (v) => `Intel · x86_64 · ${v}`,
    source: (v) => `zip 压缩包 · ${v}`,
  },
  en: {
    'linux-amd64': (v) => `x86_64 · 64-bit · ${v}`,
    'linux-arm64': (v) => `arm64 · ${v}`,
    'mac-arm': (v) => `Apple Silicon · arm64 · ${v}`,
    'mac-intel': (v) => `Intel · x86_64 · ${v}`,
    source: (v) => `zip archive · ${v}`,
  },
es: {
    'linux-amd64': (v) => `x86_64 · 64 bits · ${v}`,
    'linux-arm64': (v) => `arm64 · ${v}`,
    'mac-arm': (v) => `Apple Silicon · arm64 · ${v}`,
    'mac-intel': (v) => `Intel · x86_64 · ${v}`,
    source: (v) => `archivo zip · ${v}`,
  },
  ja: {
    'linux-amd64': (v) => `x86_64 · 64ビット · ${v}`,
    'linux-arm64': (v) => `arm64 · ${v}`,
    'mac-arm': (v) => `Apple Silicon · arm64 · ${v}`,
    'mac-intel': (v) => `Intel · x86_64 · ${v}`,
    source: (v) => `zipアーカイブ · ${v}`,
  },
  fr: {
    'linux-amd64': (v) => `x86_64 · 64 bits · ${v}`,
    'linux-arm64': (v) => `arm64 · ${v}`,
    'mac-arm': (v) => `Apple Silicon · arm64 · ${v}`,
    'mac-intel': (v) => `Intel · x86_64 · ${v}`,
    source: (v) => `archive zip · ${v}`,
  },
  de: {
    'linux-amd64': (v) => `x86_64 · 64-Bit · ${v}`,
    'linux-arm64': (v) => `arm64 · ${v}`,
    'mac-arm': (v) => `Apple Silicon · arm64 · ${v}`,
    'mac-intel': (v) => `Intel · x86_64 · ${v}`,
    source: (v) => `zip-Archiv · ${v}`,
  },
};

const COPY = {
  zh: {
    title: '下载 Laintas CLI',
    lead: '一条命令，把 Laintas CLI 装到你的机器上。安全、快速，让 AI 进入你的终端。',
    platformLabel: '选择安装平台',
    platformNames: { linux: 'Linux', mac: 'macOS', windows: 'Windows' },
    installTitle: '一键安装',
    installDesc: '在终端里运行这条命令，安装最新版本。',
    copy: '复制', copied: '已复制', copying: '复制中…',
    hintShell: '在终端中运行 · 自动识别 CPU 架构',
    hintWindows: '在 PowerShell 中运行 · 无需 WSL',
    copiedHint: '已复制。粘贴到终端运行，然后按下方步骤启动。',
    failedHint: '无法自动复制，请选中上方命令后手动复制。',
    steps: [
      ['复制命令', '复制上方的一键安装命令'],
      ['在终端运行', '粘贴到你的终端或 shell 里执行'],
      ['运行 laintas-cli 登录', '登录后即可开始使用 Laintas CLI'],
    ],
    packagesTitle: '安装包下载',
    download: '下载',
    helpLead: '需要帮助？查看', docs: '文档', checksums: '校验和', report: '报告问题',
  },
  en: {
    title: 'Download Laintas CLI',
    lead: 'One command to install the Laintas CLI on your machine. Secure, fast, and ready for AI in your terminal.',
    platformLabel: 'Select install platform',
    platformNames: { linux: 'Linux', mac: 'macOS', windows: 'Windows' },
    installTitle: 'One-click install',
    installDesc: 'Run this in your terminal to install the latest version.',
    copy: 'Copy', copied: 'Copied', copying: 'Copying…',
    hintShell: 'Run in your terminal · Detects your CPU architecture',
    hintWindows: 'Run in PowerShell · No WSL needed',
    copiedHint: 'Copied. Paste into your terminal, then follow the launch steps below.',
    failedHint: 'Copy unavailable. Select the command above and copy it manually.',
    steps: [
      ['Copy command', 'Copy the install command above'],
      ['Run in terminal', 'Paste and run it in your terminal/shell'],
      ['Run laintas-cli to log in', 'Authenticate and start using Laintas CLI'],
    ],
    packagesTitle: 'Package downloads',
    download: 'Download',
    helpLead: 'Need help? See the', docs: 'documentation', checksums: 'Verify checksums', report: 'Report an issue',
  },
es: {
    title: 'Descargar Laintas CLI',
    lead: 'Un comando para instalar Laintas CLI en tu máquina. Seguro, rápido y listo para la IA en tu terminal.',
    platformLabel: 'Seleccionar plataforma de instalación',
    platformNames: { linux: 'Linux', mac: 'macOS', windows: 'Windows' },
    installTitle: 'Instalación en un clic',
    installDesc: 'Ejecuta esto en tu terminal para instalar la última versión.',
    copy: 'Copiar', copied: 'Copiado', copying: 'Copiando…',
    hintShell: 'Ejecutar en tu terminal · Detecta la arquitectura de tu CPU',
    hintWindows: 'Ejecutar en PowerShell · Sin WSL',
    copiedHint: 'Copiado. Pégalo en tu terminal y luego sigue los pasos de inicio de abajo.',
    failedHint: 'Copia no disponible. Selecciona el comando de arriba y cópialo manualmente.',
    steps: [
      ['Copiar el comando', 'Copia el comando de instalación de arriba'],
      ['Ejecutar en la terminal', 'Pégalo y ejecútalo en tu terminal/shell'],
      ['Ejecutar laintas-cli para iniciar sesión', 'Autentícate y empieza a usar Laintas CLI'],
    ],
    packagesTitle: 'Descarga de paquetes',
    download: 'Descargar',
    helpLead: '¿Necesitas ayuda? Consulta la', docs: 'documentación', checksums: 'Verificar sumas', report: 'Informar de un problema',
  },
  ja: {
    title: 'Laintas CLIをダウンロード',
    lead: 'コマンド1つでLaintas CLIをあなたのマシンにインストール。安全で高速、ターミナルでAIを使う準備が整います。',
    platformLabel: 'インストールプラットフォームを選択',
    platformNames: { linux: 'Linux', mac: 'macOS', windows: 'Windows' },
    installTitle: 'ワンクリックインストール',
    installDesc: 'ターミナルでこれを実行すると最新版がインストールされます。',
    copy: 'コピー', copied: 'コピーしました', copying: 'コピー中…',
    hintShell: 'ターミナルで実行 · CPUアーキテクチャを自動検出',
    hintWindows: 'PowerShellで実行 · WSL不要',
    copiedHint: 'コピーしました。ターミナルに貼り付けて実行し、下の起動ステップに従ってください。',
    failedHint: 'コピーできません。上のコマンドを選択して手動でコピーしてください。',
    steps: [
      ['コマンドをコピー', '上のインストールコマンドをコピー'],
      ['ターミナルで実行', 'ターミナル/シェルに貼り付けて実行'],
      ['laintas-cliを実行してログイン', '認証してLaintas CLIを使い始める'],
    ],
    packagesTitle: 'パッケージのダウンロード',
    download: 'ダウンロード',
    helpLead: 'お困りですか？こちらをご覧ください', docs: 'ドキュメント', checksums: 'チェックサムを検証', report: '問題を報告',
  },
  fr: {
    title: 'Télécharger Laintas CLI',
    lead: 'Une commande pour installer Laintas CLI sur votre machine. Sûr, rapide, et prêt pour l’IA dans votre terminal.',
    platformLabel: 'Choisir la plateforme d’installation',
    platformNames: { linux: 'Linux', mac: 'macOS', windows: 'Windows' },
    installTitle: 'Installation en un clic',
    installDesc: 'Exécutez ceci dans votre terminal pour installer la dernière version.',
    copy: 'Copier', copied: 'Copié', copying: 'Copie…',
    hintShell: 'À exécuter dans votre terminal · Détecte l’architecture de votre processeur',
    hintWindows: 'À exécuter dans PowerShell · WSL non requis',
    copiedHint: 'Copié. Collez-le dans votre terminal, puis suivez les étapes de lancement ci-dessous.',
    failedHint: 'Copie indisponible. Sélectionnez la commande ci-dessus et copiez-la manuellement.',
    steps: [
      ['Copier la commande', 'Copiez la commande d’installation ci-dessus'],
      ['Exécuter dans le terminal', 'Collez-la et exécutez-la dans votre terminal/shell'],
      ['Lancer laintas-cli pour se connecter', 'Authentifiez-vous et commencez à utiliser Laintas CLI'],
    ],
    packagesTitle: 'Téléchargement des paquets',
    download: 'Télécharger',
    helpLead: 'Besoin d’aide ? Voir la', docs: 'documentation', checksums: 'Vérifier les sommes', report: 'Signaler un problème',
  },
  de: {
    title: 'Laintas CLI herunterladen',
    lead: 'Ein Befehl, um Laintas CLI auf Ihrer Maschine zu installieren. Sicher, schnell und bereit für KI in Ihrem Terminal.',
    platformLabel: 'Installationsplattform wählen',
    platformNames: { linux: 'Linux', mac: 'macOS', windows: 'Windows' },
    installTitle: 'Installation mit einem Klick',
    installDesc: 'Führen Sie dies in Ihrem Terminal aus, um die neueste Version zu installieren.',
    copy: 'Kopieren', copied: 'Kopiert', copying: 'Wird kopiert…',
    hintShell: 'In Ihrem Terminal ausführen · Erkennt Ihre CPU-Architektur',
    hintWindows: 'In PowerShell ausführen · Kein WSL nötig',
    copiedHint: 'Kopiert. Fügen Sie ihn in Ihr Terminal ein und folgen Sie dann den Startschritten unten.',
    failedHint: 'Kopieren nicht möglich. Wählen Sie den Befehl oben aus und kopieren Sie ihn manuell.',
    steps: [
      ['Befehl kopieren', 'Kopieren Sie den Installationsbefehl oben'],
      ['Im Terminal ausführen', 'Fügen Sie ihn in Ihr Terminal/Ihre Shell ein und führen Sie ihn aus'],
      ['laintas-cli ausführen und anmelden', 'Authentifizieren Sie sich und nutzen Sie Laintas CLI'],
    ],
    packagesTitle: 'Paket-Downloads',
    download: 'Herunterladen',
    helpLead: 'Brauchen Sie Hilfe? Siehe', docs: 'Dokumentation', checksums: 'Prüfsummen verifizieren', report: 'Ein Problem melden',
  },
};

export default function DownloadPage() {
  const { lang } = useLanguage();
  const c = COPY[lang] || COPY.en;
  const specs = SPECS[lang] || SPECS.en;
  const { platform, setPlatform, windowsRelease, release } = useInstallState();
  const { state, copy } = useClipboard(INSTALL_COMMANDS[platform]);

  const feedback = state === 'failed' ? c.failedHint
    : state === 'copied' ? c.copiedHint
    : platform === 'windows' ? c.hintWindows : c.hintShell;

  return (
    <main id="main-content" tabIndex={-1} className="product-page dlp-page" lang={LOCALES[lang] || 'en-US'}>
      <div className="dlp-shell">
        <header className="dlp-head">
          <h1 className="st-display dlp-title">{c.title} {release}</h1>
          <p className="dlp-lead">{c.lead}</p>
        </header>

        <div className="dlp-pills" role="group" aria-label={c.platformLabel}>
          {PLATFORMS.map((p) => (
            <button
              type="button"
              key={p}
              className="dlp-pill"
              aria-pressed={platform === p}
              onClick={() => setPlatform(p)}
            >
              <PlatformGlyph platform={p} />
              <span>{c.platformNames[p]}</span>
            </button>
          ))}
        </div>

        <section className="dlp-install-card" aria-label={c.installTitle}>
          <h2 className="dlp-install-title"><SquareTerminal size={21} aria-hidden="true" />{c.installTitle}</h2>
          <p className="dlp-install-desc">{c.installDesc}</p>
          <div className="dlp-command">
            <code translate="no"><span aria-hidden="true">{platform === 'windows' ? 'PS>' : '$'}</span>{INSTALL_COMMANDS[platform]}</code>
            <button type="button" className="dlp-copy" onClick={copy} disabled={state === 'pending'} data-state={state}>
              {state === 'copied' ? <Check size={16} aria-hidden="true" /> : <Copy size={16} aria-hidden="true" />}
              {state === 'copied' ? c.copied : state === 'pending' ? c.copying : c.copy}
            </button>
          </div>
          <p className="dlp-feedback" role="status" data-state={state}>{feedback}</p>
        </section>

        <ol className="dlp-steps">
          {c.steps.map(([title, desc], index) => {
            const StepIcon = STEP_ICONS[index];
            return (
              <li className="dlp-step" key={title}>
                <span className="dlp-step-icon"><StepIcon size={20} aria-hidden="true" /></span>
                <p className="dlp-step-title"><span className="dlp-step-num" aria-hidden="true">{index + 1}</span>{title}</p>
                <p className="dlp-step-desc">{desc}</p>
              </li>
            );
          })}
        </ol>

        <section className="dlp-packages-block">
          <h2 className="st-display dlp-packages-title">{c.packagesTitle}</h2>
          <div className="dlp-packages">
            {PACKAGES.map((pkg) => {
              const tag = pkg.tag ? (pkg.tag[lang] || pkg.tag.en) : null;
              const spec = pkg.id === 'windows'
                ? `${windowsRelease.version} · ${tag}`
                : specs[pkg.id](release);
              return (
                <a className="dlp-card" href={packageHref(pkg, windowsRelease)} key={pkg.id}>
                  <span className="dlp-card-glyph"><PackageGlyph pkg={pkg} /></span>
                  <strong className="dlp-card-name">{pkg.names[lang] || pkg.names.en}</strong>
                  <span className="dlp-card-spec">{spec}</span>
                  <span className="dlp-card-btn"><ArrowDownToLine size={16} aria-hidden="true" />{c.download}</span>
                </a>
              );
            })}
          </div>
        </section>

        <p className="dlp-helplinks">
          <span>{c.helpLead}</span>
          <Link to="/docs">{c.docs}<ArrowRight size={14} aria-hidden="true" /></Link>
          <span className="dlp-dot" aria-hidden="true">·</span>
          <a href={`${RELEASE_BASE}/SHA256SUMS.txt`}>{c.checksums}</a>
          <span className="dlp-dot" aria-hidden="true">·</span>
          <a href={ISSUES_URL} target="_blank" rel="noreferrer">{c.report}</a>
        </p>
      </div>

      <SiteFooter compact />
    </main>
  );
}
