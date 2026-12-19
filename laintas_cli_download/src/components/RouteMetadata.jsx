import { useLayoutEffect } from 'react';
import { useLocation } from 'react-router-dom';
import { useLanguage } from '../contexts/LanguageContext';

// Per-route SEO head: title, description, keywords, canonical, Open Graph,
// Twitter card and a SoftwareApplication JSON-LD block. Entries are
// [title, description, keywords, canonicalPath?]. canonicalPath is only set
// when a route should canonicalise elsewhere (/login -> /download: the login
// screen is an account gate on the download site, not a landing page).
const OG_IMAGE = 'https://laintas.com/og-image.png';

const pages = {
  '/': ['Laintas CLI — Terminal AI Coding Agent in Your Terminal', 'Laintas CLI is an autonomous AI coding agent in your terminal: run commands, edit files and manage agent workflows with observable, policy controls.', 'Laintas CLI, terminal AI agent, AI coding agent, terminal coding agent, autonomous agent, CLI agent, similar to OpenCode, AI agent runtime'],
  '/docs': ['Laintas CLI Documentation — Terminal AI Agent Guide & Commands', 'Install Laintas CLI and learn terminal commands, agent workflows, permissions, plugins and local runtime integration for AI coding in your terminal.', 'Laintas CLI documentation, Laintas CLI docs, terminal commands, agent workflows, permissions, plugins, AI coding agent guide'],
  '/plugins': ['Laintas CLI Plugins — Extend the Terminal AI Coding Agent', 'Explore Laintas CLI plugins: extensions and integrations that add tools, workflows and providers to the autonomous terminal AI coding agent you run locally.', 'Laintas CLI plugins, Laintas CLI extensions, plugin marketplace, terminal agent integrations, AI coding agent plugins, MCP extensions'],
  '/apps': ['Laintas CLI Apps — Hosted Apps for the Terminal AI Agent', 'Browse official hosted applications for Laintas CLI, including com: read what each app does, check its version, and copy the install command to add it.', 'Laintas CLI apps, Laintas CLI applications, app marketplace, com app, hosted applications, terminal agent apps'],
  '/demo': ['Laintas CLI Demo — Watch the Terminal AI Coding Agent Work', 'Watch Laintas CLI in a real terminal session: the AI coding agent reads a codebase, edits files, runs tests and shows every step it takes, start to finish.', 'Laintas CLI demo, terminal AI agent demo, AI coding agent in action, real terminal session, live demo, Laintas CLI video, coding agent walkthrough'],
  '/download': ['Download Laintas CLI — Terminal AI Coding Agent', 'Download Laintas CLI, the terminal AI coding agent for Linux, macOS and Windows: one-command install or direct packages, with SHA256 checksums included.', 'Download Laintas CLI, Laintas CLI download, install Laintas CLI, terminal AI agent download, AI coding agent, Linux, macOS, Windows, one-command install'],
  '/login': ['Sign in — Laintas CLI', 'Sign in to Laintas CLI with your Laintas account to manage devices, sessions and settings for the terminal AI coding agent on your own machine.', 'Laintas CLI sign in, Laintas account, Laintas CLI login, terminal agent account', '/download'],
};
const chinesePages = {
  '/': ['Laintas CLI — 终端里的 AI 编程 Agent', '在熟悉的终端里运行命令，让 agent 读代码、改文件、跑测试。执行过程看得见，权限由你掌握。', pages['/'][2]],
  '/docs': ['Laintas CLI 文档 — 终端 AI Agent 安装与命令指南', '安装、登录、命令、工作流、安全策略与插件扩展。查找 Laintas CLI 的使用说明。', pages['/docs'][2]],
  '/plugins': ['Laintas CLI 插件市场 — 给终端 AI 编程 Agent 加能力', '查找官方与社区插件，复制安装命令，为 Laintas CLI 添加需要的能力。', pages['/plugins'][2]],
  '/apps': ['Laintas CLI 应用市场 — 终端 Agent 的托管应用', '查找官方托管应用（第一个是 com），复制安装命令，在 CLI 中安装。', pages['/apps'][2]],
  '/demo': ['演示 — Laintas CLI 终端 AI 编程 Agent 实录', '观看 Laintas CLI 在真实终端里读代码、改文件、跑测试的完整演示。', pages['/demo'][2]],
  '/download': ['下载 Laintas CLI — 终端 AI 编程 Agent', '下载 Linux、macOS 与 Windows 版 Laintas CLI：一键安装命令或直接下载安装包，附 SHA256 校验。', pages['/download'][2]],
  '/login': ['登录 — Laintas CLI', '用 Laintas 账户登录 Laintas CLI，管理设备、会话与设置。', pages['/login'][2], '/download'],
};

const esPages = {
  '/': ['Laintas CLI — Agente de programación con IA en tu terminal', 'Laintas CLI es un agente de programación con IA autónomo en tu terminal: ejecuta comandos, edita archivos y gestiona flujos de agentes con controles observables y por políticas.', pages['/'][2]],
  '/docs': ['Documentación de Laintas CLI — Guía y comandos del agente de terminal', 'Instala Laintas CLI y aprende los comandos de terminal, flujos de agentes, permisos, plugins e integración local para programar con IA en tu terminal.', pages['/docs'][2]],
  '/plugins': ['Plugins de Laintas CLI — Extiende el agente de programación con IA', 'Explora los plugins de Laintas CLI: extensiones e integraciones que añaden herramientas, flujos y proveedores al agente autónomo que ejecutas localmente.', pages['/plugins'][2]],
  '/apps': ['Aplicaciones de Laintas CLI — Apps alojadas para el agente de terminal', 'Explora las aplicaciones alojadas oficiales de Laintas CLI, incluida com: lee qué hace cada app, consulta su versión y copia el comando de instalación.', pages['/apps'][2]],
  '/demo': ['Demo de Laintas CLI — Mira trabajar al agente de programación con IA', 'Mira a Laintas CLI en una sesión real de terminal: el agente lee un repositorio, edita archivos, ejecuta pruebas y muestra cada paso, de principio a fin.', pages['/demo'][2]],
  '/download': ['Descargar Laintas CLI — Agente de programación con IA para terminal', 'Descarga Laintas CLI, el agente de programación con IA para Linux, macOS y Windows: instalación en un comando o paquetes directos, con sumas SHA256 incluidas.', pages['/download'][2]],
  '/login': ['Iniciar sesión — Laintas CLI', 'Inicia sesión en Laintas CLI con tu cuenta Laintas para gestionar dispositivos, sesiones y ajustes del agente en tu propia máquina.', pages['/login'][2], '/download'],
};
const jaPages = {
  '/': ['Laintas CLI — ターミナルのAIコーディングエージェント', 'Laintas CLIはターミナルで動く自律型AIコーディングエージェントです：コマンド実行、ファイル編集、エージェントワークフロー管理を、観測可能でポリシー制御された形で。', pages['/'][2]],
  '/docs': ['Laintas CLIドキュメント — ターミナルAIエージェントのガイドとコマンド', 'Laintas CLIをインストールし、ターミナルコマンド、エージェントワークフロー、権限、プラグイン、ローカル統合を学びます。', pages['/docs'][2]],
  '/plugins': ['Laintas CLIプラグイン — ターミナルAIコーディングエージェントを拡張', 'Laintas CLIプラグインを探す：ローカルで実行する自律型ターミナルAIエージェントにツール、ワークフロー、プロバイダーを追加する拡張と統合。', pages['/plugins'][2]],
  '/apps': ['Laintas CLIアプリ — ターミナルエージェント向けホスト型アプリ', 'comを含むLaintas CLI公式ホスト型アプリケーションを探す：各アプリの機能を読み、バージョンを確認し、インストールコマンドをコピー。', pages['/apps'][2]],
  '/demo': ['Laintas CLIデモ — ターミナルAIコーディングエージェントの実演', '実際のターミナルセッションでLaintas CLIを見る：AIエージェントがコードベースを読み、ファイルを編集し、テストを実行し、すべてのステップを最初から最後まで表示します。', pages['/demo'][2]],
  '/download': ['Laintas CLIをダウンロード — ターミナルAIコーディングエージェント', 'Linux、macOS、Windows向けLaintas CLIをダウンロード：ワンコマンドインストールまたは直接パッケージ、SHA256チェックサム付き。', pages['/download'][2]],
  '/login': ['ログイン — Laintas CLI', 'LaintasアカウントでLaintas CLIにログインし、自分のマシンのデバイス、セッション、設定を管理します。', pages['/login'][2], '/download'],
};
const frPages = {
  '/': ['Laintas CLI — Agent de programmation IA dans votre terminal', 'Laintas CLI est un agent de programmation IA autonome dans votre terminal : exécutez des commandes, modifiez des fichiers et gérez des flux d’agents avec des contrôles observables et par politiques.', pages['/'][2]],
  '/docs': ['Documentation Laintas CLI — Guide et commandes de l’agent de terminal', 'Installez Laintas CLI et apprenez les commandes de terminal, les flux d’agents, les autorisations, les plugins et l’intégration locale pour programmer avec l’IA dans votre terminal.', pages['/docs'][2]],
  '/plugins': ['Plugins Laintas CLI — Étendre l’agent de programmation IA', 'Explorez les plugins Laintas CLI : extensions et intégrations qui ajoutent outils, flux et fournisseurs à l’agent autonome que vous exécutez localement.', pages['/plugins'][2]],
  '/apps': ['Applications Laintas CLI — Apps hébergées pour l’agent de terminal', 'Parcourez les applications hébergées officielles de Laintas CLI, dont com : lisez ce que fait chaque app, vérifiez sa version et copiez la commande d’installation.', pages['/apps'][2]],
  '/demo': ['Démo Laintas CLI — Regardez l’agent de programmation IA travailler', 'Regardez Laintas CLI dans une vraie session de terminal : l’agent lit un dépôt, modifie des fichiers, lance des tests et montre chaque étape, du début à la fin.', pages['/demo'][2]],
  '/download': ['Télécharger Laintas CLI — Agent de programmation IA pour terminal', 'Téléchargez Laintas CLI, l’agent de programmation IA pour Linux, macOS et Windows : installation en une commande ou paquets directs, sommes SHA256 incluses.', pages['/download'][2]],
  '/login': ['Se connecter — Laintas CLI', 'Connectez-vous à Laintas CLI avec votre compte Laintas pour gérer appareils, sessions et paramètres de l’agent sur votre propre machine.', pages['/login'][2], '/download'],
};
const dePages = {
  '/': ['Laintas CLI — KI-Coding-Agent in Ihrem Terminal', 'Laintas CLI ist ein autonomer KI-Coding-Agent in Ihrem Terminal: Befehle ausführen, Dateien bearbeiten und Agent-Workflows verwalten — mit beobachtbaren, richtliniengesteuerten Kontrollen.', pages['/'][2]],
  '/docs': ['Laintas CLI Dokumentation — Anleitung und Befehle für den Terminal-Agent', 'Installieren Sie Laintas CLI und lernen Sie Terminalbefehle, Agent-Workflows, Berechtigungen, Plugins und lokale Integration für KI-Coding in Ihrem Terminal.', pages['/docs'][2]],
  '/plugins': ['Laintas CLI Plugins — Den Terminal-KI-Coding-Agent erweitern', 'Entdecken Sie Laintas CLI Plugins: Erweiterungen und Integrationen, die dem autonomen Terminal-Agent, den Sie lokal ausführen, Tools, Workflows und Anbieter hinzufügen.', pages['/plugins'][2]],
  '/apps': ['Laintas CLI Apps — Gehostete Apps für den Terminal-Agent', 'Durchsuchen Sie offizielle gehostete Anwendungen für Laintas CLI, einschließlich com: Lesen Sie, was jede App tut, prüfen Sie ihre Version und kopieren Sie den Installationsbefehl.', pages['/apps'][2]],
  '/demo': ['Laintas CLI Demo — Dem Terminal-KI-Coding-Agent bei der Arbeit zusehen', 'Sehen Sie Laintas CLI in einer echten Terminalsitzung: Der KI-Agent liest eine Codebasis, bearbeitet Dateien, führt Tests aus und zeigt jeden Schritt von Anfang bis Ende.', pages['/demo'][2]],
  '/download': ['Laintas CLI herunterladen — Terminal-KI-Coding-Agent', 'Laden Sie Laintas CLI herunter, den Terminal-KI-Coding-Agent für Linux, macOS und Windows: Ein-Befehl-Installation oder direkte Pakete, mit SHA256-Prüfsummen.', pages['/download'][2]],
  '/login': ['Anmelden — Laintas CLI', 'Melden Sie sich mit Ihrem Laintas-Konto bei Laintas CLI an, um Geräte, Sitzungen und Einstellungen des Agent auf Ihrer eigenen Maschine zu verwalten.', pages['/login'][2], '/download'],
};
const localizedPages = { zh: chinesePages, en: pages, es: esPages, ja: jaPages, fr: frPages, de: dePages };

function setMeta(selector, attrs) {
  let element = document.head.querySelector(selector);
  if (!element) {
    element = document.createElement('meta');
    document.head.appendChild(element);
  }
  for (const [name, value] of Object.entries(attrs)) element.setAttribute(name, value);
}

function setJsonLd(url, description) {
  let element = document.head.querySelector('script#laintas-jsonld');
  if (!element) {
    element = document.createElement('script');
    element.id = 'laintas-jsonld';
    element.type = 'application/ld+json';
    document.head.appendChild(element);
  }
  element.textContent = JSON.stringify({
    '@context': 'https://schema.org',
    '@type': 'SoftwareApplication',
    name: 'Laintas CLI',
    operatingSystem: 'Linux, macOS, Windows',
    applicationCategory: 'DeveloperApplication',
    offers: { '@type': 'Offer', price: '0', priceCurrency: 'USD' },
    url,
    description,
  });
}

export default function RouteMetadata() {
  const { pathname } = useLocation();
  const { lang } = useLanguage();
  useLayoutEffect(() => {
    // The static server can hand the app a trailing-slash URL (/demo/ for
    // /demo, because dist/ contains a demo/ directory); without this the
    // lookup missed and the page kept the shell's head.
    const path = pathname.length > 1 ? pathname.replace(/\/+$/, '') : pathname;
    const page = (localizedPages[lang] || pages)[path];
    if (!page) return;
    const [title, description, keywords, canonicalPath] = page;
    const url = `https://cli.laintas.com${path}`;
    const canonical = `https://cli.laintas.com${canonicalPath || path}`;
    document.title = title;
    setMeta('meta[name="description"]', { name: 'description', content: description });
    setMeta('meta[name="keywords"]', { name: 'keywords', content: keywords });
    setMeta('meta[property="og:title"]', { property: 'og:title', content: title });
    setMeta('meta[property="og:description"]', { property: 'og:description', content: description });
    setMeta('meta[property="og:url"]', { property: 'og:url', content: url });
    setMeta('meta[property="og:type"]', { property: 'og:type', content: 'website' });
    setMeta('meta[property="og:image"]', { property: 'og:image', content: OG_IMAGE });
    setMeta('meta[name="twitter:card"]', { name: 'twitter:card', content: 'summary_large_image' });
    setMeta('meta[name="twitter:title"]', { name: 'twitter:title', content: title });
    setMeta('meta[name="twitter:description"]', { name: 'twitter:description', content: description });
    setMeta('meta[name="twitter:image"]', { name: 'twitter:image', content: OG_IMAGE });
    document.head.querySelector('link[rel="canonical"]')?.setAttribute('href', canonical);
    setJsonLd(url, description);
  }, [pathname, lang]);
  return null;
}
