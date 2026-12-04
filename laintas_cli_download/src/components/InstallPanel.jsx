import { useEffect, useState } from 'react';
import { useLocation, useNavigate, useSearchParams } from 'react-router-dom';
import {
  ArrowDownToLine, Check, Code2, Copy, Laptop, Monitor, Package,
} from 'lucide-react';
import { Tabs, TabsList, TabsTrigger, TabsContent } from './ui/tabs';
import { useClipboard } from '../hooks/useClipboard';
import { useRelease } from '../hooks/useRelease';

// Shared install plumbing for the home page download section and the
// standalone /download page: one copy of the release constants, the
// platform state (URL-synced) and the Windows pointer lookup, so the two
// surfaces can never point at different commands or installers.

// The site mirrors the verified assets from the latest GitHub Release.
export const RELEASE_BASE = 'https://cli.laintas.com/releases/latest';
// laintas-cli-windows: the CLI in its own terminal window. It is published
// beside the Unix releases, apart from the Helpwow desktop channel in /windows/.
const WINDOWS_DOWNLOAD = 'https://cli.laintas.com/windows-cli/beta-v5/laintas-cli-windows_beta-v5_x64-setup.exe';
const WINDOWS_RELEASE = { version: 'beta v5', installer: WINDOWS_DOWNLOAD };
// The Windows channel publishes its own pointer file; read it live so this
// page can never point at a superseded installer again.
const WINDOWS_POINTER = 'https://cli.laintas.com/windows-cli/download.json';
export const INSTALL_COMMANDS = {
  linux: 'curl -fsSL https://cli.laintas.com/install.sh | bash',
  mac: 'curl -fsSL https://cli.laintas.com/install.sh | bash',
  windows: 'irm https://cli.laintas.com/install.ps1 | iex',
};

// The three tabs are equal-width flex items, so the indicator position is
// pure arithmetic on the active index -- no measurement, no spring.
const PLATFORM_INDEX = { linux: 0, mac: 1, windows: 2 };

// Direct packages, for people who do not pipe scripts into their shell.
// The rolling release pointer owns version and asset metadata.
export const PACKAGES = [
  { id: 'linux-amd64', icon: Package, file: 'laintas-cli_linux_amd64.tar.gz', names: { zh: 'Linux · x86_64', en: 'Linux · x86_64' } },
  { id: 'linux-arm64', icon: Package, file: 'laintas-cli_linux_arm64.tar.gz', names: { zh: 'Linux · arm64', en: 'Linux · arm64' } },
  { id: 'mac-arm', icon: Laptop, file: 'laintas-cli_darwin_arm64.tar.gz', names: { zh: 'macOS · Apple Silicon', en: 'macOS · Apple Silicon' } },
  { id: 'mac-intel', icon: Laptop, file: 'laintas-cli_darwin_amd64.tar.gz', names: { zh: 'macOS · Intel', en: 'macOS · Intel' } },
  { id: 'windows', icon: Monitor, href: WINDOWS_DOWNLOAD, names: { zh: 'Windows 桌面版', en: 'Windows desktop' }, tag: { zh: '无需 WSL', en: 'No WSL' } },
  { id: 'source', icon: Code2, file: 'laintas-cli_source.zip', names: { zh: '源码包', en: 'Source package' } },
];

export function packageHref(pkg, windowsRelease) {
  return pkg.id === 'windows' ? windowsRelease.installer : pkg.href || `${RELEASE_BASE}/${pkg.file}`;
}

// Platform selection lives in the URL (?platform=) so both install entry
// points -- and a shared link -- agree on the platform. Each page instance
// holds its own state; the Windows pointer is fetched once per mount.
export function useInstallState() {
  const release = useRelease();
  const [windowsRelease, setWindowsRelease] = useState(WINDOWS_RELEASE);
  const [params] = useSearchParams();
  const location = useLocation();
  const navigate = useNavigate();
  const [detectedPlatform] = useState(() => /Windows/i.test(navigator.userAgent) ? 'windows' : /Macintosh|Mac OS X/i.test(navigator.userAgent) ? 'mac' : 'linux');
  const platformParam = ['linux', 'mac', 'windows'].includes(params.get('platform')) ? params.get('platform') : detectedPlatform;
  const [platform, selectPlatform] = useState(platformParam);
  useEffect(() => selectPlatform(platformParam), [platformParam]);
  const setPlatform = nextPlatform => {
    selectPlatform(nextPlatform);
    const next = new URLSearchParams(params);
    next.set('platform', nextPlatform);
    navigate({ search: `?${next}`, hash: location.hash }, { preventScrollReset: true });
  };

  useEffect(() => {
    const controller = new AbortController();
    fetch(WINDOWS_POINTER, { signal: controller.signal })
      .then((response) => response.ok ? response.json() : Promise.reject(new Error('windows pointer lookup failed')))
      .then((data) => {
        if (!controller.signal.aborted && typeof data.label === 'string' && typeof data.installer === 'string'
          && data.installer.startsWith('https://cli.laintas.com/windows-cli/')) setWindowsRelease({ version: data.label, installer: data.installer });
      })
      .catch(() => {});
    return () => controller.abort();
  }, []);

  return { platform, setPlatform, windowsRelease, release };
}

/* The two install entry points share platform state through the URL. */
export function InstallBar({ platform, setPlatform, c, windowsRelease, lang, minimal = false }) {
  const { state, copy } = useClipboard(INSTALL_COMMANDS[platform]);
  const zh = lang === 'zh';
  return <div className="hp-install">
    <Tabs className="st-install" value={platform} onValueChange={setPlatform}>
      <TabsList variant="install" className="st-install-tabs" aria-label={c.platformLabel} style={{ '--tab-index': PLATFORM_INDEX[platform] ?? 0 }}>
        <span className="install-tab-indicator" aria-hidden="true" />
        {['linux', 'mac', 'windows'].map(p => <TabsTrigger variant="install" value={p} key={p}>
          <span>{c[p]}</span>
        </TabsTrigger>)}
      </TabsList>
      {['linux', 'mac', 'windows'].map(p => <TabsContent variant="install" value={p} key={p}>
        <div className="st-install-line">
          <code translate="no"><span aria-hidden="true">{p === 'windows' ? 'PS>' : '$'}</span>{INSTALL_COMMANDS[p]}</code>
          <button type="button" className="st-copy" onClick={copy} disabled={state === 'pending'} data-state={state} aria-label={zh ? '复制安装命令' : 'Copy install command'}>
            {state === 'copied' ? <Check size={15} aria-hidden="true" /> : <Copy size={15} aria-hidden="true" />}
            {state === 'copied' ? c.copied : state === 'pending' ? (zh ? '复制中…' : 'Copying…') : c.copy}
          </button>
        </div>
      </TabsContent>)}
      {minimal ? (state === 'failed' && <p className="install-feedback" role="status" data-state={state}>
        {zh ? '无法自动复制，请选中上方命令后手动复制。' : 'Copy unavailable. Select the command above and copy it manually.'}
      </p>) : <p className="install-feedback" role="status" data-state={state}>
        {state === 'failed' ? (zh ? '无法自动复制，请选中上方命令后手动复制。' : 'Copy unavailable. Select the command above and copy it manually.')
          : state === 'copied' ? (zh ? '已复制。粘贴到终端运行，然后按下方步骤启动。' : 'Copied. Paste into your terminal, then follow the launch steps below.')
          : platform === 'windows' ? (zh ? '在 PowerShell 中运行 · 无需 WSL' : 'Run in PowerShell · No WSL needed')
          : (zh ? '在终端中运行 · 自动识别 CPU 架构' : 'Run in your terminal · Detects your CPU architecture')}
      </p>}
    </Tabs>
    {!minimal && <a className={`st-link install-alt-link${platform === 'windows' ? '' : ' is-off'}`} href={windowsRelease.installer} aria-hidden={platform !== 'windows'} tabIndex={platform === 'windows' ? undefined : -1}><ArrowDownToLine size={16} aria-hidden="true" />{c.windowsAlt} · {windowsRelease.version}</a>}
  </div>;
}

/* The home page package list: one row per package in PACKAGES. */
export function PackageGrid({ c, lang, release, windowsRelease }) {
  return (
    <div className="st-packages">
      {PACKAGES.map((pkg) => {
        const { id, icon: Icon, names, tag } = pkg;
        return (
          <a href={packageHref(pkg, windowsRelease)} key={id}>
            <Icon size={18} strokeWidth={1.6} />
            <span><strong>{names[lang] || names.en}{tag && <i className="st-pkg-tag">{tag[lang] || tag.en}</i>}</strong></span>
            <code>{id === 'windows' ? windowsRelease.version : release}</code>
            <em>{c.download}<ArrowDownToLine size={15} /></em>
          </a>
        );
      })}
    </div>
  );
}
