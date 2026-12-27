// cli.laintas.com/docs — Laintas CLI documentation.
//
// Written against the released CLI (the latest GitHub release), not the
// working tree: a command that exists only in an unreleased checkout is not
// documented here until it ships. The command reference mirrors the
// CommandSpec registry in laintas_cli.py (`/help` prints the same list), and
// the state layout mirrors README.md — update them together.
//
// Account, balance, allowance and refunds are platform topics and are linked
// to https://laintas.com/docs rather than repeated here.

const L = (zh, en, es, ja, fr, de) => ({ zh, en, es: es ?? en, ja: ja ?? en, fr: fr ?? en, de: de ?? en });

const PLATFORM = 'https://laintas.com/docs';

export const GROUPS = [
  // ────────────────────────────────────────────────────────── start
  {
    title: L('开始', 'Get started', "Primeros pasos", "はじめに", "Premiers pas", "Erste Schritte"),
    sections: [
      {
        id: 'overview',
        title: L('概述', 'Overview', "Resumen", "概要", "Aperçu", "Überblick"),
        lead: L(
          'Laintas CLI 把一个普通的交互式 Shell 和一个 AI Agent 运行时放在同一个终端里。你照常输入命令，命令就照常执行；输入一句自然语言，Agent 会读取工作区、调用工具、执行命令并根据结果继续，直到任务完成。',
          'Laintas CLI puts an ordinary interactive shell and an AI agent runtime in the same terminal. Type a command and it runs as it always would; type a sentence and the agent inspects the workspace, calls tools, runs commands and continues from the results until the task is done.', "Laintas CLI reúne un shell interactivo ordinario y un entorno de ejecución de agentes de AI en el mismo terminal. Escribes un comando y se ejecuta como siempre; escribes una frase y el agente inspecciona el espacio de trabajo, llama a herramientas, ejecuta comandos y continúa a partir de los resultados hasta completar la tarea.", "Laintas CLI は、通常の対話型シェルと AI エージェントのランタイムを同じターミナルに収めたものです。コマンドを入力すれば従来どおり実行され、文章を入力すれば、エージェントがワークスペースを確認し、ツールを呼び出し、コマンドを実行し、その結果をもとにタスクが完了するまで処理を続けます。", "Laintas CLI réunit un shell interactif ordinaire et un environnement d'exécution d'agent AI dans le même terminal. Tapez une commande et elle s'exécute comme toujours ; tapez une phrase et l'agent inspecte l'espace de travail, appelle des outils, exécute des commandes et poursuit à partir des résultats jusqu'à la fin de la tâche.", "Laintas CLI vereint eine gewöhnliche interaktive Shell und eine AI-Agent-Laufzeitumgebung in demselben Terminal. Geben Sie einen Befehl ein, und er läuft wie immer; geben Sie einen Satz ein, und der Agent prüft den Arbeitsbereich, ruft Tools auf, führt Befehle aus und arbeitet anhand der Ergebnisse weiter, bis die Aufgabe erledigt ist."
        ),
        blocks: [
          { t: 'h', ...L('每一行输入怎么处理', 'How each line is handled', "Cómo se procesa cada línea", "各行の処理方法", "Comment chaque ligne est traitée", "Wie jede Zeile verarbeitet wird") },
          {
            t: 'table',
            head: L(['输入', '处理方式', '经过模型？'], ['Input', 'What happens', 'Model involved?'], ["Entrada","Qué ocurre","¿Interviene el modelo?"], ["入力","処理内容","モデルの関与"], ["Entrée","Ce qui se passe","Modèle impliqué ?"], ["Eingabe","Was geschieht","Modell beteiligt?"]),
            rows: L([
              ['以 `/` 开头', '内置命令或扩展命令，在本地执行', '否'],
              ['首个单词是 PATH 上的程序或 Shell 内建命令', '直接在主终端 `term0` 里运行，就像普通终端：实时输出、键盘输入、`Ctrl+C` 只中断这条命令；`Ctrl+]` 让它转入后台，`/fg` 切回来', '否'],
              ['其他内容', '作为任务交给 Agent：可观察、可随时打断的工具调用循环', '是'],
            ], [
              ['Starts with `/`', 'A built-in or extension command, handled locally', 'No'],
              ['First word is a program on PATH or a shell builtin', 'Runs directly in the main terminal `term0`, like any terminal: live output, keyboard input, and `Ctrl+C` interrupts only that command; `Ctrl+]` detaches it and `/fg` brings it back', 'No'],
              ['Anything else', 'Becomes a task for the agent: an observable, interruptible tool-use loop', 'Yes'],
            ], [["Comienza con `/`","Un comando integrado o de extensión, gestionado localmente","No"],["La primera palabra es un programa del PATH o un comando interno del shell","Se ejecuta directamente en el terminal principal `term0`, como en cualquier terminal: salida en vivo, entrada de teclado, y `Ctrl+C` interrumpe solo ese comando; `Ctrl+]` lo desacopla y `/fg` lo trae de vuelta","No"],["Cualquier otra cosa","Se convierte en una tarea para el agente: un bucle de uso de herramientas observable e interrumpible","Sí"]], [["`/` で始まる","組み込みコマンドまたは拡張コマンドで、ローカルで処理されます","いいえ"],["最初の単語が PATH 上のプログラムまたはシェルの組み込みコマンド","通常のターミナルと同じように、メインターミナル `term0` で直接実行されます：リアルタイム出力、キーボード入力、`Ctrl+C` はそのコマンドだけを中断します；`Ctrl+]` で切り離し、`/fg` で戻します","いいえ"],["それ以外","エージェントへのタスクになります：観察可能で中断可能なツール使用ループです","はい"]], [["Commence par `/`","Une commande intégrée ou d'extension, traitée localement","Non"],["Le premier mot est un programme du PATH ou une commande interne du shell","S'exécute directement dans le terminal principal `term0`, comme dans n'importe quel terminal : sortie en direct, saisie au clavier, et `Ctrl+C` n'interrompt que cette commande ; `Ctrl+]` la détache et `/fg` la ramène","Non"],["Tout le reste","Devient une tâche pour l'agent : une boucle d'utilisation d'outils observable et interruptible","Oui"]], [["Beginnt mit `/`","Ein integrierter oder Erweiterungsbefehl, lokal verarbeitet","Nein"],["Das erste Wort ist ein Programm im PATH oder ein Shell-Builtin","Läuft direkt im Hauptterminal `term0`, wie in jedem Terminal: Live-Ausgabe, Tastatureingabe, und `Ctrl+C` unterbricht nur diesen Befehl; `Ctrl+]` löst ihn ab und `/fg` holt ihn zurück","Nein"],["Alles andere","Wird zu einer Aufgabe für den Agenten: eine beobachtbare, unterbrechbare Tool-Schleife","Ja"]]),
          },
          { t: 'h', ...L('它适合做什么', 'What it is for', "Para qué sirve", "用途", "À quoi ça sert", "Wofür es gedacht ist") },
          {
            t: 'list', ...L([
              '在代码仓库里修 bug、跑测试、改配置——Agent 离文件系统和终端最近，不需要来回复制粘贴。',
              '服务器运维：查日志、看进程、改 nginx 配置，每一步命令都经过安全策略判断。',
              '长时间运行的工作：命名子终端、多个 Agent 并行、可恢复的工作流。',
            ], [
              'Fixing bugs, running tests and changing configuration inside a repository — the agent sits next to the files and the terminal, so there is nothing to copy back and forth.',
              'Server operations: reading logs, inspecting processes, editing an nginx config — with every command checked by the security policy.',
              'Long-running work: named sub-terminals, several agents in parallel, resumable workflows.',
            ], ["Corregir errores, ejecutar pruebas y cambiar la configuración dentro de un repositorio: el agente está junto a los archivos y al terminal, así que no hay nada que copiar de un lado a otro.","Operaciones de servidor: leer registros, inspeccionar procesos, editar una configuración de nginx, con cada comando verificado por la política de seguridad.","Trabajo de larga duración: subterminales con nombre, varios agentes en paralelo, flujos de trabajo reanudables."], ["リポジトリ内でバグを修正し、テストを実行し、設定を変更すること — エージェントはファイルとターミナルのすぐそばにいるため、コピー＆ペーストの往復は不要です。","サーバー運用：ログの確認、プロセスの検査、nginx 設定の編集 — すべてのコマンドがセキュリティポリシーでチェックされます。","長時間の作業：名前付きサブターミナル、複数のエージェントの並行実行、再開可能なワークフロー。"], ["Corriger des bugs, lancer des tests et modifier la configuration dans un dépôt : l'agent est à côté des fichiers et du terminal, il n'y a donc rien à copier d'un côté à l'autre.","Exploitation de serveurs : lire les journaux, inspecter les processus, modifier une configuration nginx — chaque commande étant vérifiée par la politique de sécurité.","Travaux de longue durée : sous-terminaux nommés, plusieurs agents en parallèle, flux de travail reprenables."], ["Fehler beheben, Tests ausführen und Konfiguration in einem Repository ändern — der Agent sitzt direkt neben den Dateien und dem Terminal, also muss nichts hin- und herkopiert werden.","Serverbetrieb: Logs lesen, Prozesse prüfen, eine nginx-Konfiguration bearbeiten — wobei jeder Befehl von der Sicherheitsrichtlinie geprüft wird.","Lang laufende Arbeit: benannte Sub-Terminals, mehrere Agenten parallel, wiederaufnehmbare Workflows."]),
          },
          {
            t: 'note', title: L('账户与计费', 'Account and billing', "Cuenta y facturación", "アカウントと請求", "Compte et facturation", "Konto und Abrechnung"),
            ...L(`CLI 本身免费。使用 Laintas 官方后端时，AI 调用从你的 Laintas 账户付款（会员额度、试用次数或余额）。规则见 [账户与计费文档](${PLATFORM}#how-billing-works)。`,
              `The CLI itself is free. With the official Laintas backend, AI calls are paid from your Laintas account — allowance, trial calls or balance. See the [account and billing documentation](${PLATFORM}#how-billing-works).`, "La CLI en sí es gratuita. Con el backend oficial de Laintas, las llamadas de AI se pagan desde tu cuenta de Laintas: asignación, llamadas de prueba o saldo. Consulta la [documentación de cuenta y facturación](https://laintas.com/docs#how-billing-works).", "CLI 自体は無料です。Laintas の公式バックエンドを使用する場合、AI の呼び出しは Laintas アカウントから支払われます — 割り当て、試用呼び出し、または残高です。詳しくは[アカウントと請求のドキュメント](https://laintas.com/docs#how-billing-works)をご覧ください。", "La CLI elle-même est gratuite. Avec le backend officiel de Laintas, les appels AI sont payés depuis votre compte Laintas : allocation, appels d'essai ou solde. Voir la [documentation sur le compte et la facturation](https://laintas.com/docs#how-billing-works).", "Die CLI selbst ist kostenlos. Mit dem offiziellen Laintas-Backend werden AI-Aufrufe von Ihrem Laintas-Konto bezahlt — Kontingent, Testaufrufe oder Guthaben. Siehe die [Dokumentation zu Konto und Abrechnung](https://laintas.com/docs#how-billing-works)."),
          },
        ],
      },
      {
        id: 'install',
        title: L('安装', 'Install', "Instalación", "インストール", "Installation", "Installation"),
        blocks: [
          { t: 'note', title: L('Helpwow windows 桌面版', 'Helpwow windows desktop edition', "Edición de escritorio Helpwow para Windows", "Helpwow Windows デスクトップ版", "Édition bureau Helpwow pour Windows", "Helpwow Windows Desktop-Edition"),
            ...L('想在 Windows 桌面使用 Helpwow 的对话、编辑器、预览和多个 Agent，请下载 [Helpwow windows](https://cli.laintas.com/#helpwo-windows)（原名 laintas-Helpwo-cli-for-windows）。它默认使用本机工作区的文件和终端；安装与使用见 [Helpwow windows 文档](https://helpwow.laintas.com/docs/#windows)。本节下面的 laintas-cli-windows 是独立的终端产品。',
              'For Helpwow chat, editor, preview and agents in a Windows desktop window, download [Helpwow windows](https://cli.laintas.com/#helpwo-windows), formerly laintas-Helpwo-cli-for-windows. It uses local workspace files and terminals by default; see the [Helpwow windows guide](https://helpwow.laintas.com/docs/#windows). The laintas-cli-windows described below is a separate terminal product.', "Para usar el chat, el editor, la vista previa y los agentes de Helpwow en una ventana de escritorio de Windows, descarga [Helpwow windows](https://cli.laintas.com/#helpwo-windows), antes laintas-Helpwo-cli-for-windows. Usa por defecto los archivos y terminales del espacio de trabajo local; consulta la [guía de Helpwow windows](https://helpwow.laintas.com/docs/#windows). El laintas-cli-windows descrito a continuación es un producto de terminal independiente.", "Windows のデスクトップウィンドウで Helpwow のチャット、エディタ、プレビュー、エージェントを使うには、[Helpwow windows](https://cli.laintas.com/#helpwo-windows)（旧称 laintas-Helpwo-cli-for-windows）をダウンロードしてください。デフォルトでローカルワークスペースのファイルとターミナルを使用します。詳しくは [Helpwow windows ガイド](https://helpwow.laintas.com/docs/#windows) をご覧ください。以下で説明する laintas-cli-windows は別のターミナル製品です。", "Pour utiliser le chat, l'éditeur, l'aperçu et les agents Helpwow dans une fenêtre de bureau Windows, téléchargez [Helpwow windows](https://cli.laintas.com/#helpwo-windows), anciennement laintas-Helpwo-cli-for-windows. Il utilise par défaut les fichiers et terminaux de l'espace de travail local ; voir le [guide Helpwow windows](https://helpwow.laintas.com/docs/#windows). Le laintas-cli-windows décrit ci-dessous est un produit terminal distinct.", "Für Helpwow-Chat, Editor, Vorschau und Agenten in einem Windows-Desktopfenster laden Sie [Helpwow windows](https://cli.laintas.com/#helpwo-windows) herunter, früher laintas-Helpwo-cli-for-windows. Es nutzt standardmäßig Dateien und Terminals des lokalen Arbeitsbereichs; siehe den [Helpwow-Windows-Leitfaden](https://helpwow.laintas.com/docs/#windows). Das unten beschriebene laintas-cli-windows ist ein separates Terminalprodukt.") },
          { t: 'h', ...L('系统要求', 'Requirements', "Requisitos", "要件", "Configuration requise", "Anforderungen") },
          {
            t: 'table',
            head: L(['平台', '要求', '安装包'], ['Platform', 'Requirements', 'Package'], ["Plataforma","Requisitos","Paquete"], ["プラットフォーム","要件","パッケージ"], ["Plateforme","Configuration requise","Paquet"], ["Plattform","Anforderungen","Paket"]),
            rows: L([
              ['Linux x86_64', '64 位，glibc', '独立二进制，无需 Python'],
              ['Linux aarch64', '64 位 ARM，glibc', '独立二进制，无需 Python'],
              ['macOS Apple Silicon / Intel', 'arm64 / x86_64', '原生终端二进制，无需 Python'],
              ['Windows', 'Windows 10 2004+ 或 Windows 11，64 位', 'laintas-cli-windows 安装器，自带终端窗口'],
              ['其他（Alpine/musl、32 位等）', 'Python 3.10+', '源码包'],
            ], [
              ['Linux x86_64', '64-bit, glibc', 'Standalone binary, no Python needed'],
              ['Linux aarch64', '64-bit ARM, glibc', 'Standalone binary, no Python needed'],
              ['macOS Apple Silicon / Intel', 'arm64 / x86_64', 'Native terminal binary, no Python needed'],
              ['Windows', 'Windows 10 2004+ or Windows 11, 64-bit', 'laintas-cli-windows installer with its own terminal window'],
              ['Anything else (Alpine/musl, 32-bit …)', 'Python 3.10+', 'Source package'],
            ], [["Linux x86_64","64 bits, glibc","Binario independiente, no necesita Python"],["Linux aarch64","ARM de 64 bits, glibc","Binario independiente, no necesita Python"],["macOS Apple Silicon / Intel","arm64 / x86_64","Binario de terminal nativo, no necesita Python"],["Windows","Windows 10 2004+ o Windows 11, 64 bits","Instalador de laintas-cli-windows con su propia ventana de terminal"],["Cualquier otra cosa (Alpine/musl, 32 bits…)","Python 3.10+","Paquete de código fuente"]], [["Linux x86_64","64 ビット、glibc","スタンドアロンバイナリ、Python 不要"],["Linux aarch64","64 ビット ARM、glibc","スタンドアロンバイナリ、Python 不要"],["macOS Apple Silicon / Intel","arm64 / x86_64","ネイティブターミナルバイナリ、Python 不要"],["Windows","Windows 10 2004+ または Windows 11、64 ビット","独自のターミナルウィンドウを持つ laintas-cli-windows インストーラ"],["その他（Alpine/musl、32 ビットなど）","Python 3.10+","ソースパッケージ"]], [["Linux x86_64","64 bits, glibc","Binaire autonome, Python non requis"],["Linux aarch64","ARM 64 bits, glibc","Binaire autonome, Python non requis"],["macOS Apple Silicon / Intel","arm64 / x86_64","Binaire terminal natif, Python non requis"],["Windows","Windows 10 2004+ ou Windows 11, 64 bits","Installateur laintas-cli-windows avec sa propre fenêtre de terminal"],["Tout le reste (Alpine/musl, 32 bits…)","Python 3.10+","Paquet source"]], [["Linux x86_64","64-Bit, glibc","Eigenständige Binärdatei, kein Python nötig"],["Linux aarch64","64-Bit ARM, glibc","Eigenständige Binärdatei, kein Python nötig"],["macOS Apple Silicon / Intel","arm64 / x86_64","Native Terminal-Binärdatei, kein Python nötig"],["Windows","Windows 10 2004+ oder Windows 11, 64-Bit","laintas-cli-windows-Installer mit eigenem Terminalfenster"],["Alles andere (Alpine/musl, 32-Bit …)","Python 3.10+","Quellpaket"]]),
          },
          { t: 'h', ...L('Linux', 'Linux', "Linux", "Linux", "Linux", "Linux") },
          {
            t: 'p', ...L('安装脚本会根据 CPU 架构自动选择对应的二进制包：', 'The installer picks the binary that matches your CPU architecture:', "El instalador elige el binario que coincide con la arquitectura de tu CPU:", "インストーラは CPU アーキテクチャに合ったバイナリを選択します：", "L'installateur choisit le binaire adapté à l'architecture de votre processeur :", "Das Installationsprogramm wählt die Binärdatei, die zu Ihrer CPU-Architektur passt:"),
          },
          { t: 'code', label: 'bash', code: 'curl -fsSL https://cli.laintas.com/install.sh | bash\nlaintas-cli' },
          {
            t: 'p', ...L('不确定机器是否兼容时，先检查架构、位数和 glibc 版本：', 'If you are unsure the machine is compatible, check the architecture, word size and glibc version first:', "Si no estás seguro de que la máquina sea compatible, comprueba primero la arquitectura, el tamaño de palabra y la versión de glibc:", "マシンの互換性が不明な場合は、まずアーキテクチャ、ワードサイズ、glibc のバージョンを確認してください：", "Si vous n'êtes pas sûr que la machine soit compatible, vérifiez d'abord l'architecture, la taille de mot et la version de glibc :", "Wenn Sie unsicher sind, ob der Rechner kompatibel ist, prüfen Sie zuerst Architektur, Wortbreite und glibc-Version:"),
          },
          { t: 'code', label: 'bash', code: 'uname -m\ngetconf LONG_BIT\nldd --version' },
          { t: 'h', ...L('macOS', 'macOS', "macOS", "macOS", "macOS", "macOS") },
          { t: 'code', label: 'bash', code: 'curl -fsSL https://cli.laintas.com/install.sh | bash\nlaintas-cli' },
          {
            t: 'p', ...L(
              '安装脚本会选择 Apple Silicon 或 Intel 安装包，校验 SHA-256 后安装到 `~/.local/bin`。Mac 版不包含 Helpwow Kernel。',
              'The installer chooses the Apple Silicon or Intel archive, verifies its SHA-256 checksum and installs to `~/.local/bin`. The Mac build does not include Helpwow Kernel.', "El instalador elige el paquete de Apple Silicon o Intel, verifica su suma de comprobación SHA-256 y lo instala en `~/.local/bin`. La versión para Mac no incluye Helpwow Kernel.", "インストーラは Apple Silicon 用または Intel 用のアーカイブを選択し、SHA-256 チェックサムを検証して `~/.local/bin` にインストールします。Mac 版には Helpwow Kernel は含まれていません。", "L'installateur choisit l'archive Apple Silicon ou Intel, vérifie sa somme de contrôle SHA-256 et l'installe dans `~/.local/bin`. La version Mac n'inclut pas Helpwow Kernel.", "Das Installationsprogramm wählt das Archiv für Apple Silicon oder Intel, prüft seine SHA-256-Prüfsumme und installiert es nach `~/.local/bin`. Die Mac-Version enthält Helpwow Kernel nicht."
            ),
          },
          { t: 'h', ...L('Windows', 'Windows', "Windows", "Windows", "Windows", "Windows") },
          { t: 'code', label: 'PowerShell', code: 'irm https://cli.laintas.com/install.ps1 | iex' },
          { t: 'p', ...L('在 PowerShell 中执行以上指令，脚本会下载最新的 laintas-cli-windows 安装包、校验大小和 SHA-256，然后打开安装器。先执行 `$env:LAINTAS_INSTALL_SILENT=1` 可跳过安装向导。也可以直接下载。', 'Run the command in PowerShell to download the latest laintas-cli-windows installer, verify its size and SHA-256 and open it. Run `$env:LAINTAS_INSTALL_SILENT=1` first to skip the wizard. You can also download it directly.', "Ejecuta el comando en PowerShell para descargar el instalador más reciente de laintas-cli-windows, verificar su tamaño y SHA-256 y abrirlo. Ejecuta antes `$env:LAINTAS_INSTALL_SILENT=1` para saltarte el asistente. También puedes descargarlo directamente.", "PowerShell でこのコマンドを実行すると、最新の laintas-cli-windows インストーラをダウンロードし、サイズと SHA-256 を検証して開きます。ウィザードをスキップするには、先に `$env:LAINTAS_INSTALL_SILENT=1` を実行してください。直接ダウンロードすることもできます。", "Exécutez la commande dans PowerShell pour télécharger le dernier installateur laintas-cli-windows, vérifier sa taille et son SHA-256, puis l'ouvrir. Exécutez d'abord `$env:LAINTAS_INSTALL_SILENT=1` pour ignorer l'assistant. Vous pouvez aussi le télécharger directement.", "Führen Sie den Befehl in PowerShell aus, um den neuesten laintas-cli-windows-Installer herunterzuladen, seine Größe und SHA-256 zu prüfen und ihn zu öffnen. Führen Sie vorher `$env:LAINTAS_INSTALL_SILENT=1` aus, um den Assistenten zu überspringen. Sie können ihn auch direkt herunterladen.") },
          { t: 'p', ...L('[下载 laintas-cli-windows beta v5](https://cli.laintas.com/windows-cli/beta-v5/laintas-cli-windows_beta-v5_x64-setup.exe)，双击安装（无需管理员权限），然后从开始菜单启动 laintas-cli-windows。', '[Download laintas-cli-windows beta v5](https://cli.laintas.com/windows-cli/beta-v5/laintas-cli-windows_beta-v5_x64-setup.exe), open the installer (no administrator rights needed), then launch laintas-cli-windows from Start.', "[Descargar laintas-cli-windows beta v5](https://cli.laintas.com/windows-cli/beta-v5/laintas-cli-windows_beta-v5_x64-setup.exe), abre el instalador (no se necesitan derechos de administrador) y luego inicia laintas-cli-windows desde el menú Inicio.", "[laintas-cli-windows beta v5 をダウンロード](https://cli.laintas.com/windows-cli/beta-v5/laintas-cli-windows_beta-v5_x64-setup.exe)し、インストーラを開き（管理者権限は不要）、スタートメニューから laintas-cli-windows を起動してください。", "[Télécharger laintas-cli-windows beta v5](https://cli.laintas.com/windows-cli/beta-v5/laintas-cli-windows_beta-v5_x64-setup.exe), ouvrez l'installateur (aucun droit d'administrateur requis), puis lancez laintas-cli-windows depuis le menu Démarrer.", "[laintas-cli-windows beta v5 herunterladen](https://cli.laintas.com/windows-cli/beta-v5/laintas-cli-windows_beta-v5_x64-setup.exe), öffnen Sie den Installer (keine Administratorrechte nötig) und starten Sie laintas-cli-windows anschließend über das Startmenü.") },
          {
            t: 'p', ...L(
              'laintas-cli-windows 是同一个 Laintas CLI，运行在自带的终端窗口里：不需要 WSL，也不使用 Windows 自带的控制台，界面、配色和快捷操作与 Linux、macOS 上一致。命令在随附的 bash 环境中执行，磁盘路径写作 `/c/Users/...`。需要 Windows 10/11 x86_64 和 WebView2；安装器可联网安装 WebView2。',
              'laintas-cli-windows is the same Laintas CLI in a terminal window of its own: it needs no WSL and does not use the Windows console, so the interface, colors and keys match Linux and macOS. Commands run in the bundled bash environment, where drives appear as `/c/Users/...`. It requires Windows 10/11 x86_64 and WebView2; the installer can download WebView2.', "laintas-cli-windows es la misma Laintas CLI en una ventana de terminal propia: no necesita WSL ni usa la consola de Windows, por lo que la interfaz, los colores y las teclas coinciden con Linux y macOS. Los comandos se ejecutan en el entorno bash incluido, donde las unidades aparecen como `/c/Users/...`. Requiere Windows 10/11 x86_64 y WebView2; el instalador puede descargar WebView2.", "laintas-cli-windows は、独自のターミナルウィンドウで動作する同じ Laintas CLI です：WSL は不要で、Windows コンソールも使用しないため、インターフェース、色、キーは Linux や macOS と一致します。コマンドは同梱の bash 環境で実行され、ドライブは `/c/Users/...` のように表示されます。Windows 10/11 x86_64 と WebView2 が必要です。WebView2 はインストーラでダウンロードできます。", "laintas-cli-windows est la même Laintas CLI dans sa propre fenêtre de terminal : elle n'a pas besoin de WSL et n'utilise pas la console Windows, donc l'interface, les couleurs et les touches correspondent à Linux et macOS. Les commandes s'exécutent dans l'environnement bash fourni, où les lecteurs apparaissent sous la forme `/c/Users/...`. Elle requiert Windows 10/11 x86_64 et WebView2 ; l'installateur peut télécharger WebView2.", "laintas-cli-windows ist dieselbe Laintas CLI in einem eigenen Terminalfenster: Sie braucht kein WSL und nutzt nicht die Windows-Konsole, daher stimmen Oberfläche, Farben und Tasten mit Linux und macOS überein. Befehle laufen in der mitgelieferten bash-Umgebung, in der Laufwerke als `/c/Users/...` erscheinen. Erforderlich sind Windows 10/11 x86_64 und WebView2; der Installer kann WebView2 herunterladen."
            ),
          },
          {
            t: 'note', title: L('测试版与 SmartScreen 提示', 'Beta and SmartScreen', "Beta y SmartScreen", "ベータ版と SmartScreen", "Bêta et SmartScreen", "Beta und SmartScreen"),
            ...L('这是首个测试版，安装程序暂未代码签名，首次运行时 Windows 可能提示「已保护你的电脑」。选择「更多信息 → 仍要运行」；如需确认文件来源，请对照 [SHA-256 校验值](https://cli.laintas.com/windows-cli/beta-v5/SHA256SUMS.txt)。',
              'This is the first beta and the installer is not code-signed yet, so Windows may say it protected your PC on first run. Choose "More info → Run anyway"; to be sure the file is ours, compare it with the [SHA-256 checksum](https://cli.laintas.com/windows-cli/beta-v5/SHA256SUMS.txt).', "Esta es la primera beta y el instalador aún no está firmado con código, por lo que Windows puede indicar que protegió tu PC en la primera ejecución. Elige «Más información → Ejecutar de todos modos»; para asegurarte de que el archivo es nuestro, compáralo con la [suma de comprobación SHA-256](https://cli.laintas.com/windows-cli/beta-v5/SHA256SUMS.txt).", "これは最初のベータ版で、インストーラにはまだコード署名がされていないため、初回実行時に Windows が PC を保護したと表示する場合があります。「詳細情報 → 実行」を選択してください。ファイルが当社のものであることを確認するには、[SHA-256 チェックサム](https://cli.laintas.com/windows-cli/beta-v5/SHA256SUMS.txt) と比較してください。", "C'est la première bêta et l'installateur n'est pas encore signé, donc Windows peut indiquer qu'il a protégé votre PC lors de la première exécution. Choisissez « Informations complémentaires → Exécuter quand même » ; pour être sûr que le fichier est bien le nôtre, comparez-le à la [somme de contrôle SHA-256](https://cli.laintas.com/windows-cli/beta-v5/SHA256SUMS.txt).", "Dies ist die erste Beta und der Installer ist noch nicht code-signiert, daher kann Windows beim ersten Start melden, dass Ihr PC geschützt wurde. Wählen Sie „Weitere Informationen → Trotzdem ausführen“; um sicherzugehen, dass die Datei von uns stammt, vergleichen Sie sie mit der [SHA-256-Prüfsumme](https://cli.laintas.com/windows-cli/beta-v5/SHA256SUMS.txt)."),
          },
          { t: 'p', ...L('登录页会在默认浏览器里打开；窗口里的链接可以按住 Ctrl 点击。Ctrl+C 在有选中文字时复制，否则中断当前命令；Ctrl+V 粘贴。账号数据保存在用户目录下的 `.laintas`，重装不会丢失。', 'The sign-in page opens in your default browser, and links in the window open with Ctrl+click. Ctrl+C copies when text is selected and interrupts otherwise; Ctrl+V pastes. Account data is kept in `.laintas` in your user profile and survives a reinstall.', "La página de inicio de sesión se abre en tu navegador predeterminado, y los enlaces de la ventana se abren con Ctrl+clic. Ctrl+C copia cuando hay texto seleccionado e interrumpe en caso contrario; Ctrl+V pega. Los datos de la cuenta se guardan en `.laintas` en tu perfil de usuario y se conservan tras una reinstalación.", "サインインページはデフォルトのブラウザで開き、ウィンドウ内のリンクは Ctrl+クリックで開きます。Ctrl+C はテキストが選択されているときはコピーし、それ以外のときは中断します。Ctrl+V は貼り付けです。アカウントデータはユーザープロファイルの `.laintas` に保存され、再インストール後も残ります。", "La page de connexion s'ouvre dans votre navigateur par défaut, et les liens dans la fenêtre s'ouvrent avec Ctrl+clic. Ctrl+C copie lorsqu'un texte est sélectionné et interrompt sinon ; Ctrl+V colle. Les données du compte sont conservées dans `.laintas` dans votre profil utilisateur et survivent à une réinstallation.", "Die Anmeldeseite öffnet sich in Ihrem Standardbrowser, und Links im Fenster öffnen sich mit Strg+Klick. Strg+C kopiert, wenn Text ausgewählt ist, und unterbricht andernfalls; Strg+V fügt ein. Kontodaten werden in `.laintas` in Ihrem Benutzerprofil gespeichert und bleiben bei einer Neuinstallation erhalten.") },
          { t: 'h', ...L('源码包', 'Source package', "Paquete de código fuente", "ソースパッケージ", "Paquet source", "Quellpaket") },
          {
            t: 'p', ...L('用于不支持独立二进制的平台，或者你想审计、调试、修改 CLI：', 'For platforms without a standalone build, or when you want to audit, debug or modify the CLI:', "Para plataformas sin una versión independiente, o cuando quieres auditar, depurar o modificar la CLI:", "スタンドアロンビルドのないプラットフォーム向け、または CLI を監査、デバッグ、変更したい場合：", "Pour les plateformes sans version autonome, ou lorsque vous voulez auditer, déboguer ou modifier la CLI :", "Für Plattformen ohne eigenständigen Build, oder wenn Sie die CLI prüfen, debuggen oder ändern möchten:"),
          },
          { t: 'code', label: 'bash', code: 'unzip laintas-cli_source.zip\ncd laintas-cli-source\npython3 -m pip install -r requirements.txt\npython3 laintas_cli.py' },
          {
            t: 'p', ...L(
              'Linux 和 macOS 双架构安装包、Debian 包、源码包以及 SHA-256 校验文件都发布在 [GitHub Releases](https://github.com/lin7c/Laintas_cli/releases)，并同步到 `cli.laintas.com/releases/latest/`；[下载页](/#download) 的安装脚本会自动选择 Linux 或 Mac 架构。',
              'Linux and macOS archives for both architectures, the Debian package, source package and SHA-256 checksums are published on [GitHub Releases](https://github.com/lin7c/Laintas_cli/releases) and mirrored at `cli.laintas.com/releases/latest/`; the [download section](/#download) offers an installer that picks the Linux or Mac architecture automatically.', "Los paquetes de Linux y macOS para ambas arquitecturas, el paquete Debian, el paquete de código fuente y las sumas SHA-256 se publican en [GitHub Releases](https://github.com/lin7c/Laintas_cli/releases) y se replican en `cli.laintas.com/releases/latest/`; la [sección de descarga](/#download) ofrece un instalador que elige automáticamente la arquitectura de Linux o Mac.", "両アーキテクチャ向けの Linux および macOS アーカイブ、Debian パッケージ、ソースパッケージ、SHA-256 チェックサムは [GitHub Releases](https://github.com/lin7c/Laintas_cli/releases) で公開され、`cli.laintas.com/releases/latest/` にミラーされています。[ダウンロードセクション](/#download) では、Linux または Mac のアーキテクチャを自動で選択するインストーラを提供しています。", "Les archives Linux et macOS pour les deux architectures, le paquet Debian, le paquet source et les sommes SHA-256 sont publiés sur [GitHub Releases](https://github.com/lin7c/Laintas_cli/releases) et reflétés sur `cli.laintas.com/releases/latest/` ; la [section de téléchargement](/#download) propose un installateur qui choisit automatiquement l'architecture Linux ou Mac.", "Linux- und macOS-Archive für beide Architekturen, das Debian-Paket, das Quellpaket und die SHA-256-Prüfsummen werden auf [GitHub Releases](https://github.com/lin7c/Laintas_cli/releases) veröffentlicht und unter `cli.laintas.com/releases/latest/` gespiegelt; der [Download-Bereich](/#download) bietet einen Installer, der die Linux- oder Mac-Architektur automatisch wählt."
            ),
          },
        ],
      },
      {
        id: 'first-run',
        title: L('首次运行与登录', 'First run and sign-in', "Primera ejecución e inicio de sesión", "初回実行とサインイン", "Première exécution et connexion", "Erster Start und Anmeldung"),
        blocks: [
          {
            t: 'steps', ...L([
              '在想要工作的目录里运行 `laintas-cli`。启动时所在的目录就是 Agent 的工作区。',
              '第一次启动会打印一个授权链接。在任意设备的浏览器中打开它，登录 Laintas 账户并批准。',
              '批准后 CLI 自动完成登录，出现输入提示符。直接输入命令或任务即可开始。',
            ], [
              'Run `laintas-cli` in the directory you want to work in. The directory it starts in is the agent’s workspace.',
              'The first start prints an authorization link. Open it in a browser on any device, sign in to your Laintas account and approve.',
              'The CLI finishes signing in by itself and shows its prompt. Type a command or a task to begin.',
            ], ["Ejecuta `laintas-cli` en el directorio en el que quieres trabajar. El directorio en el que se inicia es el espacio de trabajo del agente.","El primer inicio imprime un enlace de autorización. Ábrelo en un navegador en cualquier dispositivo, inicia sesión en tu cuenta de Laintas y aprueba.","La CLI completa el inicio de sesión por sí sola y muestra su símbolo del sistema. Escribe un comando o una tarea para empezar."], ["作業したいディレクトリで `laintas-cli` を実行してください。起動したディレクトリがエージェントのワークスペースになります。","初回起動時に認可リンクが表示されます。任意のデバイスのブラウザで開き、Laintas アカウントにサインインして承認してください。","CLI が自動的にサインインを完了し、プロンプトを表示します。コマンドまたはタスクを入力して開始してください。"], ["Exécutez `laintas-cli` dans le répertoire où vous voulez travailler. Le répertoire de démarrage est l'espace de travail de l'agent.","Le premier démarrage affiche un lien d'autorisation. Ouvrez-le dans un navigateur sur n'importe quel appareil, connectez-vous à votre compte Laintas et approuvez.","La CLI termine la connexion d'elle-même et affiche son invite. Tapez une commande ou une tâche pour commencer."], ["Führen Sie `laintas-cli` in dem Verzeichnis aus, in dem Sie arbeiten möchten. Das Startverzeichnis ist der Arbeitsbereich des Agenten.","Beim ersten Start wird ein Autorisierungslink ausgegeben. Öffnen Sie ihn in einem Browser auf einem beliebigen Gerät, melden Sie sich bei Ihrem Laintas-Konto an und genehmigen Sie.","Die CLI schließt die Anmeldung selbst ab und zeigt ihre Eingabeaufforderung. Geben Sie einen Befehl oder eine Aufgabe ein, um zu beginnen."]),
          },
          {
            t: 'p', ...L(
              `登录状态保存在 \`~/.laintas/session.json\`，只有当前用户可读。设备授权的细节见 [账户与计费文档](${PLATFORM}#device-login)。`,
              `The session is stored in \`~/.laintas/session.json\`, readable only by your user. See the [account and billing documentation](${PLATFORM}#device-login) for how device authorization works.`, "La sesión se guarda en `~/.laintas/session.json`, legible solo por tu usuario. Consulta la [documentación de cuenta y facturación](https://laintas.com/docs#device-login) para saber cómo funciona la autorización de dispositivos.", "セッションは `~/.laintas/session.json` に保存され、あなたのユーザーだけが読み取れます。デバイス認可の仕組みについては、[アカウントと請求のドキュメント](https://laintas.com/docs#device-login) をご覧ください。", "La session est stockée dans `~/.laintas/session.json`, lisible uniquement par votre utilisateur. Voir la [documentation sur le compte et la facturation](https://laintas.com/docs#device-login) pour le fonctionnement de l'autorisation d'appareil.", "Die Sitzung wird in `~/.laintas/session.json` gespeichert und ist nur für Ihren Benutzer lesbar. Wie die Geräteautorisierung funktioniert, steht in der [Dokumentation zu Konto und Abrechnung](https://laintas.com/docs#device-login)."
            ),
          },
          {
            t: 'table',
            head: L(['命令', '作用'], ['Command', 'Effect'], ["Comando","Efecto"], ["コマンド","効果"], ["Commande","Effet"], ["Befehl","Wirkung"]),
            rows: L([
              ['`/login`', '重新登录（例如换账户）'],
              ['`/quit`、`/q`', '退出，**保留**登录状态'],
              ['`/exit`', '**退出登录**并退出'],
            ], [
              ['`/login`', 'Sign in again, e.g. to switch accounts'],
              ['`/quit`, `/q`', 'Exit and **keep** the session'],
              ['`/exit`', '**Sign out** and exit'],
            ], [["`/login`","Iniciar sesión de nuevo, p. ej. para cambiar de cuenta"],["`/quit`, `/q`","Salir y **mantener** la sesión"],["`/exit`","**Cerrar sesión** y salir"]], [["`/login`","再度サインインします（例：アカウントの切り替え）"],["`/quit`、`/q`","終了し、セッションを**保持**します"],["`/exit`","**サインアウト**して終了します"]], [["`/login`","Se reconnecter, p. ex. pour changer de compte"],["`/quit`, `/q`","Quitter et **conserver** la session"],["`/exit`","**Se déconnecter** et quitter"]], [["`/login`","Erneut anmelden, z. B. um das Konto zu wechseln"],["`/quit`, `/q`","Beenden und die Sitzung **behalten**"],["`/exit`","**Abmelden** und beenden"]]),
          },
          {
            t: 'note', title: L('不用 Laintas 账户', 'Without a Laintas account', "Sin una cuenta de Laintas", "Laintas アカウントなしで", "Sans compte Laintas", "Ohne Laintas-Konto"),
            ...L('CLI 也可以连接你自己的模型端点（见 [后端配置](#backends)）。本地回环后端不需要登录，自定义后端的调用不经过 Laintas 计费。',
              'The CLI can also talk to a model endpoint of your own (see [Backends](#backends)). A loopback backend needs no sign-in, and calls to a custom backend are not billed by Laintas.', "La CLI también puede comunicarse con un endpoint de modelo propio (ver [Backends](#backends)). Un backend local (loopback) no necesita inicio de sesión, y las llamadas a un backend personalizado no las factura Laintas.", "CLI は独自のモデルエンドポイントと通信することもできます（[バックエンド](#backends) を参照）。ループバックバックエンドはサインイン不要で、カスタムバックエンドへの呼び出しは Laintas から請求されません。", "La CLI peut aussi communiquer avec votre propre endpoint de modèle (voir [Backends](#backends)). Un backend local (loopback) ne requiert aucune connexion, et les appels vers un backend personnalisé ne sont pas facturés par Laintas.", "Die CLI kann auch mit einem eigenen Modell-Endpunkt sprechen (siehe [Backends](#backends)). Ein Loopback-Backend braucht keine Anmeldung, und Aufrufe an ein eigenes Backend werden nicht von Laintas abgerechnet."),
          },
        ],
      },
      {
        id: 'update',
        title: L('更新', 'Updating', "Actualización", "アップデート", "Mise à jour", "Aktualisierung"),
        blocks: [
          {
            t: 'table',
            head: L(['命令', '作用'], ['Command', 'Effect'], ["Comando","Efecto"], ["コマンド","効果"], ["Commande","Effet"], ["Befehl","Wirkung"]),
            rows: L([
              ['`/v`', '显示当前版本'],
              ['`/v check`', '检查是否有新版本'],
              ['`/v update`', '下载并安装最新版本；`--force` 在版本相同时也重新安装'],
            ], [
              ['`/v`', 'Show the installed version'],
              ['`/v check`', 'Check for a newer release'],
              ['`/v update`', 'Download and install the latest release; `--force` reinstalls even when the version matches'],
            ], [["`/v`","Mostrar la versión instalada"],["`/v check`","Comprobar si hay una versión más reciente"],["`/v update`","Descargar e instalar la última versión; `--force` reinstala aunque la versión coincida"]], [["`/v`","インストールされているバージョンを表示"],["`/v check`","新しいリリースがあるか確認"],["`/v update`","最新リリースをダウンロードしてインストール；`--force` はバージョンが同じでも再インストールします"]], [["`/v`","Afficher la version installée"],["`/v check`","Vérifier s'il existe une version plus récente"],["`/v update`","Télécharger et installer la dernière version ; `--force` réinstalle même si la version correspond"]], [["`/v`","Die installierte Version anzeigen"],["`/v check`","Prüfen, ob es eine neuere Version gibt"],["`/v update`","Die neueste Version herunterladen und installieren; `--force` installiert auch bei gleicher Version neu"]]),
          },
          {
            t: 'p', ...L(
              '所有平台的 `/v update` 都读取 `cli.laintas.com/releases/latest/`。laintas-cli-windows 的窗口和运行环境随安装包更新：下载新版安装包覆盖安装即可。',
              '`/v update` reads `cli.laintas.com/releases/latest/` on every platform. The laintas-cli-windows window and runtime are updated by the installer: download the new installer and install over the old one.', "`/v update` lee `cli.laintas.com/releases/latest/` en todas las plataformas. La ventana y el entorno de laintas-cli-windows se actualizan con el instalador: descarga el nuevo instalador e instálalo sobre el anterior.", "`/v update` はすべてのプラットフォームで `cli.laintas.com/releases/latest/` を読み取ります。laintas-cli-windows のウィンドウとランタイムはインストーラで更新されます：新しいインストーラをダウンロードして上書きインストールしてください。", "`/v update` lit `cli.laintas.com/releases/latest/` sur toutes les plateformes. La fenêtre et l'environnement de laintas-cli-windows sont mis à jour par l'installateur : téléchargez le nouvel installateur et installez-le par-dessus l'ancien.", "`/v update` liest auf jeder Plattform `cli.laintas.com/releases/latest/`. Fenster und Laufzeitumgebung von laintas-cli-windows werden über den Installer aktualisiert: Laden Sie den neuen Installer herunter und installieren Sie ihn über den alten."
            ),
          },
        ],
      },
    ],
  },

  // ────────────────────────────────────────────────────────── use
  {
    title: L('日常使用', 'Everyday use', "Uso diario", "日常的な使い方", "Utilisation quotidienne", "Alltägliche Nutzung"),
    sections: [
      {
        id: 'tasks',
        title: L('给 Agent 下任务', 'Giving the agent a task', "Dar una tarea al agente", "エージェントにタスクを与える", "Donner une tâche à l'agent", "Dem Agenten eine Aufgabe geben"),
        blocks: [
          {
            t: 'p', ...L(
              '用自然语言描述你要的结果，例如「跑一下测试，修掉失败的那个」。Agent 会逐步读取文件、执行命令、修改代码；每一步都会显示在终端里。',
              'Describe the outcome you want in plain language — for example "run the tests and fix the one that fails". The agent reads files, runs commands and edits code step by step, and every step is shown in the terminal.', "Describe el resultado que quieres en lenguaje sencillo, por ejemplo «ejecuta las pruebas y corrige la que falla». El agente lee archivos, ejecuta comandos y edita código paso a paso, y cada paso se muestra en el terminal.", "希望する結果を平易な言葉で説明してください — 例えば「テストを実行して、失敗しているものを修正して」。エージェントはファイルの読み取り、コマンドの実行、コードの編集を段階的に行い、各ステップがターミナルに表示されます。", "Décrivez le résultat souhaité en langage simple — par exemple « lance les tests et corrige celui qui échoue ». L'agent lit les fichiers, exécute des commandes et modifie le code étape par étape, et chaque étape s'affiche dans le terminal.", "Beschreiben Sie das gewünschte Ergebnis in einfacher Sprache — zum Beispiel „führe die Tests aus und behebe den fehlschlagenden“. Der Agent liest Dateien, führt Befehle aus und bearbeitet Code Schritt für Schritt, und jeder Schritt wird im Terminal angezeigt."
            ),
          },
          {
            t: 'list', ...L([
              '**补充**：任务运行时可以直接输入新的说明，Agent 会在下一步看到它。',
              '**打断**：按 `Esc` 停止当前任务（模型思考中也有效；已经在运行的工具会先执行完）。运行期间单按一次 `Ctrl+C` 会被忽略，快速连按两次则强制退出 CLI。',
              '**审批**：需要审批的操作会暂停并询问你批准或拒绝。哪些操作需要审批由 [模式](#modes) 和 [安全策略](#security) 决定。',
              '**为什么失败**：`/why` 解释最近一次工具失败的原因；`/detail on` 记录每一轮的完整执行细节，之后用 `/detail trace` 浏览。',
              '**上下文**：`/prop` 查看这一轮实际发送给模型的完整上下文和系统提示词。',
            ], [
              '**Add to it** — type a new instruction while a task runs; the agent sees it at its next step.',
              '**Interrupt** — press `Esc` to stop the current task (this works while the model is thinking; a tool already running finishes first). A single `Ctrl+C` is ignored during a run; pressing it twice quickly force-exits the CLI.',
              '**Approve** — an action that needs approval pauses and asks you to approve or reject it. [Modes](#modes) and the [security policy](#security) decide what needs approval.',
              '**Why did it fail** — `/why` explains the most recent tool failure; `/detail on` records full execution detail for each turn, browsable later with `/detail trace`.',
              '**Context** — `/prop` shows the exact context and system prompt sent to the model for a turn.',
            ], ["**Añadir indicaciones**: escribe una nueva instrucción mientras se ejecuta una tarea; el agente la verá en su siguiente paso.","**Interrumpir**: pulsa `Esc` para detener la tarea actual (funciona mientras el modelo está pensando; una herramienta ya en ejecución termina primero). Un solo `Ctrl+C` se ignora durante una ejecución; pulsarlo dos veces rápidamente fuerza la salida de la CLI.","**Aprobar**: una acción que necesita aprobación se pausa y te pide que la apruebes o rechaces. Los [modos](#modes) y la [política de seguridad](#security) deciden qué necesita aprobación.","**Por qué falló**: `/why` explica el fallo de herramienta más reciente; `/detail on` registra el detalle completo de ejecución de cada turno, consultable después con `/detail trace`.","**Contexto**: `/prop` muestra el contexto exacto y el prompt del sistema enviados al modelo en un turno."], ["**追加指示** — タスクの実行中に新しい指示を入力すると、エージェントは次のステップでそれを確認します。","**中断** — `Esc` を押すと現在のタスクが停止します（モデルが考えている間も有効です；すでに実行中のツールは先に完了します）。実行中の `Ctrl+C` 1 回は無視され、素早く 2 回押すと CLI が強制終了します。","**承認** — 承認が必要な操作は一時停止し、承認するか拒否するかを求めます。何に承認が必要かは[モード](#modes)と[セキュリティポリシー](#security)で決まります。","**失敗の理由** — `/why` は直近のツール失敗の理由を説明します；`/detail on` は各ターンの実行詳細をすべて記録し、後で `/detail trace` で参照できます。","**コンテキスト** — `/prop` は、あるターンでモデルに送信された正確なコンテキストとシステムプロンプトを表示します。"], ["**Compléter** — tapez une nouvelle instruction pendant l'exécution d'une tâche ; l'agent la verra à l'étape suivante.","**Interrompre** — appuyez sur `Échap` pour arrêter la tâche en cours (cela fonctionne pendant que le modèle réfléchit ; un outil déjà en cours se termine d'abord). Un seul `Ctrl+C` est ignoré pendant une exécution ; l'appuyer deux fois rapidement force la fermeture de la CLI.","**Approuver** — une action qui requiert une approbation se met en pause et vous demande de l'approuver ou de la rejeter. Les [modes](#modes) et la [politique de sécurité](#security) décident de ce qui requiert une approbation.","**Pourquoi ça a échoué** — `/why` explique l'échec d'outil le plus récent ; `/detail on` enregistre le détail complet d'exécution de chaque tour, consultable ensuite avec `/detail trace`.","**Contexte** — `/prop` affiche le contexte exact et le prompt système envoyés au modèle pour un tour."], ["**Ergänzen** — Geben Sie während einer laufenden Aufgabe eine neue Anweisung ein; der Agent sieht sie bei seinem nächsten Schritt.","**Unterbrechen** — Drücken Sie `Esc`, um die aktuelle Aufgabe zu stoppen (das funktioniert auch, während das Modell nachdenkt; ein bereits laufendes Tool wird zuerst beendet). Ein einzelnes `Ctrl+C` wird während eines Laufs ignoriert; zweimal schnell gedrückt beendet es die CLI zwangsweise.","**Genehmigen** — Eine Aktion, die eine Genehmigung braucht, pausiert und bittet Sie um Zustimmung oder Ablehnung. [Modi](#modes) und die [Sicherheitsrichtlinie](#security) entscheiden, was eine Genehmigung braucht.","**Warum es fehlschlug** — `/why` erklärt den jüngsten Tool-Fehler; `/detail on` zeichnet die vollständigen Ausführungsdetails jeder Runde auf, später mit `/detail trace` einsehbar.","**Kontext** — `/prop` zeigt den genauen Kontext und den System-Prompt, die für eine Runde an das Modell gesendet wurden."]),
          },
          { t: 'h', ...L('项目说明', 'Project instructions', "Instrucciones del proyecto", "プロジェクト指示", "Instructions du projet", "Projektanweisungen") },
          {
            t: 'p', ...L(
              '在项目根目录的 `.laintas/cli.prop` 中写下这个仓库的约定——测试命令、代码风格、不要碰的目录。它会附加到每一轮的项目指令里。它是纯文本，不执行任何代码。',
              'Write the repository’s conventions — test commands, code style, directories to leave alone — in `.laintas/cli.prop` at the project root. It is appended to the project instructions every turn. It is plain text and executes nothing.', "Escribe las convenciones del repositorio (comandos de prueba, estilo de código, directorios que no se deben tocar) en `.laintas/cli.prop` en la raíz del proyecto. Se añade a las instrucciones del proyecto en cada turno. Es texto plano y no ejecuta nada.", "リポジトリの規約 — テストコマンド、コードスタイル、触れてはいけないディレクトリ — をプロジェクトルートの `.laintas/cli.prop` に記述してください。毎ターン、プロジェクト指示に追加されます。これはプレーンテキストであり、何も実行しません。", "Écrivez les conventions du dépôt — commandes de test, style de code, répertoires à ne pas toucher — dans `.laintas/cli.prop` à la racine du projet. Il est ajouté aux instructions du projet à chaque tour. C'est du texte brut qui n'exécute rien.", "Schreiben Sie die Konventionen des Repositorys — Testbefehle, Code-Stil, Verzeichnisse, die in Ruhe gelassen werden sollen — in `.laintas/cli.prop` im Projektstamm. Es wird jede Runde an die Projektanweisungen angehängt. Es ist reiner Text und führt nichts aus."
            ),
          },
          { t: 'h', ...L('记忆与规则', 'Memory and rules', "Memoria y reglas", "メモリとルール", "Mémoire et règles", "Speicher und Regeln") },
          {
            t: 'p', ...L(
              '`/memory` 管理跨会话保留的事实（分为全局和项目两级），`/rule` 管理需要一直遵守的约束。它们每一轮都会占用上下文，所以写得越精炼越好；它们是行为指导，不是权限控制——要限制 Agent 能做什么，请用 [模式](#modes) 和 [安全策略](#security)。',
              '`/memory` manages facts kept across sessions (global and per-project), and `/rule` manages constraints to follow every time. Both take up context every turn, so keep them short. They guide behaviour; they do not grant or remove permissions — use [modes](#modes) and the [security policy](#security) for that.', "`/memory` gestiona los datos que se conservan entre sesiones (globales y por proyecto), y `/rule` gestiona las restricciones que deben cumplirse siempre. Ambos ocupan contexto en cada turno, así que conviene que sean breves. Orientan el comportamiento; no conceden ni retiran permisos: para eso usa los [modos](#modes) y la [política de seguridad](#security).", "`/memory` はセッションをまたいで保持される事実（グローバルとプロジェクトごと）を管理し、`/rule` は常に従うべき制約を管理します。どちらも毎ターン、コンテキストを消費するため、短く保ってください。これらは振る舞いを導くものであり、権限を与えたり取り除いたりするものではありません — そのためには[モード](#modes)と[セキュリティポリシー](#security)を使用してください。", "`/memory` gère les faits conservés d'une session à l'autre (globaux et par projet), et `/rule` gère les contraintes à suivre en permanence. Les deux occupent du contexte à chaque tour, donc gardez-les courts. Ils guident le comportement ; ils n'accordent ni ne retirent de permissions — utilisez pour cela les [modes](#modes) et la [politique de sécurité](#security).", "`/memory` verwaltet Fakten, die über Sitzungen hinweg erhalten bleiben (global und pro Projekt), und `/rule` verwaltet Einschränkungen, die immer gelten sollen. Beide belegen jede Runde Kontext, halten Sie sie also kurz. Sie lenken das Verhalten; sie erteilen oder entziehen keine Berechtigungen — nutzen Sie dafür [Modi](#modes) und die [Sicherheitsrichtlinie](#security)."
            ),
          },
        ],
      },
      {
        id: 'sessions',
        title: L('会话与上下文', 'Sessions and context', "Sesiones y contexto", "セッションとコンテキスト", "Sessions et contexte", "Sitzungen und Kontext"),
        blocks: [
          {
            t: 'table',
            head: L(['命令', '作用'], ['Command', 'Effect'], ["Comando","Efecto"], ["コマンド","効果"], ["Commande","Effet"], ["Befehl","Wirkung"]),
            rows: L([
              ['`/new`', '开始一个新会话（别名 `/clear`）'],
              ['`/resume [N|all|latest]`', '打开会话选择器，切换到已保存的会话；不会创建分支'],
              ['`/fork [name]`', '从当前上下文分出一个独立分支'],
              ['`/compact`', '立即压缩当前上下文；`/compact status` 查看阈值与后台压缩状态'],
              ['`/told`', '回放之前的提示词或某个 Agent 的对话'],
            ], [
              ['`/new`', 'Start a new session (alias `/clear`)'],
              ['`/resume [N|all|latest]`', 'Open the session picker and switch to a saved session, without creating a branch'],
              ['`/fork [name]`', 'Branch an independent session off the current context'],
              ['`/compact`', 'Compact the current context now; `/compact status` shows thresholds and the background worker'],
              ['`/told`', 'Replay earlier prompts or one agent’s conversation'],
            ], [["`/new`","Iniciar una nueva sesión (alias `/clear`)"],["`/resume [N|all|latest]`","Abrir el selector de sesiones y cambiar a una sesión guardada, sin crear una rama"],["`/fork [name]`","Crear una sesión independiente a partir del contexto actual"],["`/compact`","Compactar el contexto actual ahora; `/compact status` muestra los umbrales y el proceso en segundo plano"],["`/told`","Reproducir prompts anteriores o la conversación de un agente"]], [["`/new`","新しいセッションを開始します（エイリアス `/clear`）"],["`/resume [N|all|latest]`","セッションピッカーを開いて保存済みセッションに切り替えます。ブランチは作成しません"],["`/fork [name]`","現在のコンテキストから独立したセッションを分岐させます"],["`/compact`","現在のコンテキストを今すぐ圧縮します；`/compact status` はしきい値とバックグラウンドワーカーを表示します"],["`/told`","以前のプロンプトや 1 つのエージェントの会話を再生します"]], [["`/new`","Démarrer une nouvelle session (alias `/clear`)"],["`/resume [N|all|latest]`","Ouvrir le sélecteur de session et passer à une session enregistrée, sans créer de branche"],["`/fork [name]`","Créer une session indépendante à partir du contexte actuel"],["`/compact`","Compacter le contexte actuel maintenant ; `/compact status` affiche les seuils et le processus en arrière-plan"],["`/told`","Rejouer les prompts précédents ou la conversation d'un agent"]], [["`/new`","Eine neue Sitzung starten (Alias `/clear`)"],["`/resume [N|all|latest]`","Die Sitzungsauswahl öffnen und zu einer gespeicherten Sitzung wechseln, ohne einen Zweig zu erstellen"],["`/fork [name]`","Eine unabhängige Sitzung vom aktuellen Kontext abzweigen"],["`/compact`","Den aktuellen Kontext jetzt komprimieren; `/compact status` zeigt Schwellenwerte und den Hintergrundprozess"],["`/told`","Frühere Prompts oder die Konversation eines Agenten wiedergeben"]]),
          },
          {
            t: 'p', ...L(
              '上下文达到可用预算的 70% 时，CLI 会在后台开始压缩；达到 90% 时，Agent 会等待后台结果或在前台压缩。压缩期间新输入的消息会被保留。启动时的 `--resume` 与 `--continue` 参数等同于 `/resume`。',
              'When the context reaches 70% of the usable budget, the CLI starts compacting in the background; at 90% the agent waits for that result or compacts in the foreground. Messages you type meanwhile are preserved. The `--resume` and `--continue` flags at startup behave like `/resume`.', "Cuando el contexto alcanza el 70 % del presupuesto utilizable, la CLI empieza a compactar en segundo plano; al 90 %, el agente espera ese resultado o compacta en primer plano. Los mensajes que escribas mientras tanto se conservan. Las opciones `--resume` y `--continue` al inicio se comportan como `/resume`.", "コンテキストが利用可能予算の 70% に達すると、CLI はバックグラウンドで圧縮を開始します；90% に達すると、エージェントはその結果を待つか、フォアグラウンドで圧縮します。その間に入力したメッセージは保持されます。起動時の `--resume` フラグと `--continue` フラグは `/resume` と同様に動作します。", "Lorsque le contexte atteint 70 % du budget utilisable, la CLI commence à compacter en arrière-plan ; à 90 %, l'agent attend ce résultat ou compacte au premier plan. Les messages que vous tapez entre-temps sont conservés. Les options `--resume` et `--continue` au démarrage se comportent comme `/resume`.", "Wenn der Kontext 70 % des nutzbaren Budgets erreicht, beginnt die CLI im Hintergrund zu komprimieren; bei 90 % wartet der Agent auf dieses Ergebnis oder komprimiert im Vordergrund. Nachrichten, die Sie in der Zwischenzeit eingeben, bleiben erhalten. Die Flags `--resume` und `--continue` beim Start verhalten sich wie `/resume`."
            ),
          },
          {
            t: 'warn', title: L('同一会话不能同时打开两次', 'One session, one terminal', "Una sesión, un terminal", "1 セッションにつき 1 ターミナル", "Une session, un terminal", "Eine Sitzung, ein Terminal"),
            ...L('正在另一个终端里打开的会话不能同时被恢复。先在那个终端切走或关闭它。',
              'A session that is open in another terminal cannot be resumed at the same time. Switch away from it or close that terminal first.', "Una sesión que está abierta en otro terminal no puede reanudarse al mismo tiempo. Sal de ella o cierra primero ese terminal.", "別のターミナルで開いているセッションは、同時に再開できません。先にそのセッションから切り替えるか、そのターミナルを閉じてください。", "Une session ouverte dans un autre terminal ne peut pas être reprise en même temps. Quittez-la ou fermez d'abord ce terminal.", "Eine Sitzung, die in einem anderen Terminal geöffnet ist, kann nicht gleichzeitig wieder aufgenommen werden. Wechseln Sie zuerst von ihr weg oder schließen Sie dieses Terminal."),
          },
        ],
      },
      {
        id: 'models',
        title: L('模型与用量', 'Models and usage', "Modelos y uso", "モデルと使用量", "Modèles et utilisation", "Modelle und Nutzung"),
        blocks: [
          {
            t: 'table',
            head: L(['命令', '作用'], ['Command', 'Effect'], ["Comando","Efecto"], ["コマンド","効果"], ["Commande","Effet"], ["Befehl","Wirkung"]),
            rows: L([
              ['`/model`', '列出可用模型并为当前终端选择模型；`/model reset` 恢复默认'],
              ['`/model aux`', '选择辅助任务（如压缩摘要）使用的模型'],
              ['`/usage [7d|30d|90d]`', '本地 token 统计加上 Laintas 账户的用量与额度'],
              ['`/usage buy calls|storage`', '购买积分加油包或存储'],
            ], [
              ['`/model`', 'List available models and choose one for this terminal; `/model reset` restores the default'],
              ['`/model aux`', 'Choose the model used for auxiliary work such as compaction summaries'],
              ['`/usage [7d|30d|90d]`', 'Local token statistics plus usage and allowance from your Laintas account'],
              ['`/usage buy calls|storage`', 'Buy a credit pack or storage'],
            ], [["`/model`","Listar los modelos disponibles y elegir uno para este terminal; `/model reset` restaura el predeterminado"],["`/model aux`","Elegir el modelo usado para tareas auxiliares como los resúmenes de compactación"],["`/usage [7d|30d|90d]`","Estadísticas locales de tokens más el uso y la asignación de tu cuenta de Laintas"],["`/usage buy calls|storage`","Comprar un paquete de créditos o almacenamiento"]], [["`/model`","利用可能なモデルを一覧し、このターミナル用に選択します；`/model reset` はデフォルトに戻します"],["`/model aux`","圧縮サマリーなどの補助作業に使うモデルを選択します"],["`/usage [7d|30d|90d]`","ローカルのトークン統計と、Laintas アカウントの使用量と割り当て"],["`/usage buy calls|storage`","クレジットパックまたはストレージを購入します"]], [["`/model`","Lister les modèles disponibles et en choisir un pour ce terminal ; `/model reset` restaure la valeur par défaut"],["`/model aux`","Choisir le modèle utilisé pour les tâches auxiliaires comme les résumés de compactage"],["`/usage [7d|30d|90d]`","Statistiques locales de tokens, plus l'utilisation et l'allocation de votre compte Laintas"],["`/usage buy calls|storage`","Acheter un pack de crédits ou du stockage"]], [["`/model`","Verfügbare Modelle auflisten und eines für dieses Terminal wählen; `/model reset` stellt den Standard wieder her"],["`/model aux`","Das Modell für Hilfsaufgaben wie Komprimierungszusammenfassungen wählen"],["`/usage [7d|30d|90d]`","Lokale Token-Statistiken plus Nutzung und Kontingent Ihres Laintas-Kontos"],["`/usage buy calls|storage`","Ein Credit-Paket oder Speicher kaufen"]]),
          },
          {
            t: 'p', ...L(
              '模型由 Laintas 网关提供：默认开启分级路由，模型列表里是 `laintas-model-lite`（轻快）、`laintas-model-core`（均衡）、`laintas-model-max`（旗舰）三档；在 [控制台](https://laintas.com/dashboard) 关闭分级路由后，改为直接选用具体模型。供应通道默认是已验证上游（Verified），也可以在控制台开启低价的 Eco 通道。免费试用只涵盖小模型。使用余额时按余额价计费，符合条件的会员调用按会员价扣积分。各模型的价格见 [定价页](https://laintas.com/pricing#token-pricing)，档位与通道的说明见 [账户与计费文档](https://laintas.com/docs#tiers)。',
              'Models come from the Laintas gateway. Tier Routing is on by default, so the model list offers three tiers: `laintas-model-lite` (fast), `laintas-model-core` (balanced) and `laintas-model-max` (frontier); turn Tier Routing off in the [console](https://laintas.com/dashboard) to pick concrete models directly. Calls use Verified Upstream by default, and you can opt in to the low-cost Eco channel in the console. The free trial covers small models only. Balance-funded calls use the balance price, and eligible member calls use the member price in credits. See the [pricing page](https://laintas.com/pricing#token-pricing) for each model’s rates and the [account and billing docs](https://laintas.com/docs#tiers) for tiers and channels.',
              'Los modelos los sirve la pasarela de Laintas. El Enrutamiento por niveles está activado por defecto, así que la lista ofrece tres niveles: `laintas-model-lite` (rápido), `laintas-model-core` (equilibrado) y `laintas-model-max` (insignia); desactívalo en la [consola](https://laintas.com/dashboard) para elegir modelos concretos directamente. Las llamadas usan Upstream Verificado por defecto, y puedes activar el canal Eco de bajo coste en la consola. La prueba gratuita solo cubre modelos pequeños. Las llamadas pagadas con saldo usan el precio de saldo, y las llamadas de miembro elegibles usan el precio de miembro en créditos. Consulta la [página de precios](https://laintas.com/pricing#token-pricing) para las tarifas de cada modelo y la [documentación de cuenta y facturación](https://laintas.com/docs#tiers) para niveles y canales.',
              'モデルは Laintas ゲートウェイが提供します。ティア・ルーティングはデフォルトでオンのため、モデル一覧には `laintas-model-lite`（軽快）、`laintas-model-core`（バランス）、`laintas-model-max`（フラッグシップ）の3段階が並びます。[コンソール](https://laintas.com/dashboard) でオフにすると、具体的なモデルを直接選べます。呼び出しはデフォルトで検証済みアップストリーム（Verified）を使い、コンソールで低価格の Eco チャネルを有効にすることもできます。無料試用は小型モデルのみが対象です。残高で支払う呼び出しは残高価格を、対象となるメンバー呼び出しはクレジットによるメンバー価格を使用します。各モデルの料金は[料金ページ](https://laintas.com/pricing#token-pricing)、ティアとチャネルの説明は[アカウントと課金のドキュメント](https://laintas.com/docs#tiers)をご覧ください。',
              'Les modèles sont fournis par la passerelle Laintas. Le routage par niveaux est activé par défaut : la liste propose trois niveaux, `laintas-model-lite` (rapide), `laintas-model-core` (équilibré) et `laintas-model-max` (phare) ; désactivez-le dans la [console](https://laintas.com/dashboard) pour choisir directement des modèles concrets. Les appels passent par l’Upstream Vérifié par défaut, et vous pouvez activer le canal Eco à bas coût dans la console. L’essai gratuit ne couvre que les petits modèles. Les appels financés par le solde utilisent le prix solde, et les appels membre éligibles utilisent le prix membre en crédits. Voir la [page des tarifs](https://laintas.com/pricing#token-pricing) pour les tarifs de chaque modèle et la [documentation compte et facturation](https://laintas.com/docs#tiers) pour les niveaux et les canaux.',
              'Die Modelle stellt das Laintas-Gateway bereit. Tier Auto-Routing ist standardmäßig an, daher bietet die Modellliste drei Stufen: `laintas-model-lite` (schnell), `laintas-model-core` (ausgewogen) und `laintas-model-max` (Spitzenklasse); schalten Sie es in der [Konsole](https://laintas.com/dashboard) aus, um konkrete Modelle direkt zu wählen. Aufrufe laufen standardmäßig über Verified Upstream; den günstigen Eco-Kanal können Sie in der Konsole zuschalten. Die kostenlose Testphase umfasst nur kleine Modelle. Über das Guthaben finanzierte Aufrufe nutzen den Guthabenpreis, berechtigte Mitgliederaufrufe den Mitgliederpreis in Credits. Die Tarife der einzelnen Modelle finden Sie auf der [Preisseite](https://laintas.com/pricing#token-pricing), Stufen und Kanäle in der [Konto- und Abrechnungsdokumentation](https://laintas.com/docs#tiers).'
            ),
          },
        ],
      },
      {
        id: 'terminals',
        title: L('终端与子终端', 'Terminals and sub-terminals', "Terminales y subterminales", "ターミナルとサブターミナル", "Terminaux et sous-terminaux", "Terminals und Sub-Terminals"),
        lead: L(
          '主终端叫 `term0`。需要长时间运行的程序（开发服务器、日志跟踪、交互式 REPL）放进命名子终端，它们跨任务存活，Agent 每一轮都能看到它们最新的输出。',
          'The main terminal is `term0`. Put long-running programs — dev servers, log tails, interactive REPLs — in named sub-terminals. They survive across tasks, and the agent sees their latest output every turn.', "El terminal principal se llama `term0`. Coloca los programas de larga duración (servidores de desarrollo, seguimiento de registros, REPL interactivos) en subterminales con nombre. Sobreviven entre tareas, y el agente ve su salida más reciente en cada turno.", "メインターミナルは `term0` と呼ばれます。長時間実行されるプログラム — 開発サーバー、ログの追跡、対話型 REPL — は名前付きサブターミナルに入れてください。これらはタスクをまたいで存続し、エージェントは毎ターンその最新出力を確認します。", "Le terminal principal s'appelle `term0`. Placez les programmes de longue durée — serveurs de développement, suivis de journaux, REPL interactifs — dans des sous-terminaux nommés. Ils survivent d'une tâche à l'autre, et l'agent voit leur dernière sortie à chaque tour.", "Das Hauptterminal heißt `term0`. Legen Sie lang laufende Programme — Entwicklungsserver, Log-Tails, interaktive REPLs — in benannte Sub-Terminals. Sie überdauern Aufgaben, und der Agent sieht jede Runde ihre neueste Ausgabe."
        ),
        blocks: [
          {
            t: 'table',
            head: L(['命令', '作用'], ['Command', 'Effect'], ["Comando","Efecto"], ["コマンド","効果"], ["Commande","Effet"], ["Befehl","Wirkung"]),
            rows: L([
              ['`/t`', '打开终端浏览器：`n` 新建、`e` 进入、`o` 观察、连按两次 `x` 关闭'],
              ['`/term <name>`', '新建一个命名子终端；`/term rename <old> <new>` 改名'],
              ['`/back`', '从子终端回到父终端，子终端继续运行'],
              ['`/send <name> <command>`', '向某个终端发送输入；`--wait <秒>` 等待输出'],
              ['`/terminate <name>`', '关闭终端及其下的所有资源'],
              ['`/bash <command>`', '通过 `term0` 执行一条命令'],
            ], [
              ['`/t`', 'Open the terminal browser: `n` new, `e` enter, `o` observe, `x` twice to close'],
              ['`/term <name>`', 'Create a named sub-terminal; `/term rename <old> <new>` renames one'],
              ['`/back`', 'Return from a sub-terminal to its parent; the child keeps running'],
              ['`/send <name> <command>`', 'Send input to a terminal; `--wait <seconds>` waits for output'],
              ['`/terminate <name>`', 'Close a terminal and everything under it'],
              ['`/bash <command>`', 'Run one command through `term0`'],
            ], [["`/t`","Abrir el explorador de terminales: `n` nuevo, `e` entrar, `o` observar, `x` dos veces para cerrar"],["`/term <name>`","Crear un subterminal con nombre; `/term rename <old> <new>` cambia el nombre de uno"],["`/back`","Volver de un subterminal a su padre; el hijo sigue ejecutándose"],["`/send <name> <command>`","Enviar entrada a un terminal; `--wait <segundos>` espera la salida"],["`/terminate <name>`","Cerrar un terminal y todo lo que contiene"],["`/bash <command>`","Ejecutar un comando a través de `term0`"]], [["`/t`","ターミナルブラウザを開きます：`n` 新規、`e` 入る、`o` 観察、`x` 2 回で閉じる"],["`/term <name>`","名前付きサブターミナルを作成します；`/term rename <old> <new>` で名前を変更"],["`/back`","サブターミナルから親に戻ります。子は実行を続けます"],["`/send <name> <command>`","ターミナルに入力を送ります；`--wait <秒>` で出力を待ちます"],["`/terminate <name>`","ターミナルとその中のすべてを閉じます"],["`/bash <command>`","`term0` を通じて 1 つのコマンドを実行します"]], [["`/t`","Ouvrir l'explorateur de terminaux : `n` nouveau, `e` entrer, `o` observer, `x` deux fois pour fermer"],["`/term <name>`","Créer un sous-terminal nommé ; `/term rename <old> <new>` en renomme un"],["`/back`","Revenir d'un sous-terminal à son parent ; l'enfant continue de tourner"],["`/send <name> <command>`","Envoyer une entrée à un terminal ; `--wait <secondes>` attend la sortie"],["`/terminate <name>`","Fermer un terminal et tout ce qu'il contient"],["`/bash <command>`","Exécuter une commande via `term0`"]], [["`/t`","Den Terminal-Browser öffnen: `n` neu, `e` betreten, `o` beobachten, zweimal `x` zum Schließen"],["`/term <name>`","Ein benanntes Sub-Terminal erstellen; `/term rename <old> <new>` benennt eines um"],["`/back`","Von einem Sub-Terminal zum übergeordneten zurückkehren; das Kind läuft weiter"],["`/send <name> <command>`","Eingabe an ein Terminal senden; `--wait <Sekunden>` wartet auf Ausgabe"],["`/terminate <name>`","Ein Terminal und alles darin schließen"],["`/bash <command>`","Einen Befehl über `term0` ausführen"]]),
          },
          {
            t: 'p', ...L('在子终端里 `Ctrl+\\` 是强制脱离的快捷键。在 tmux 中运行时，交互程序会在新的 tmux 窗口里原生运行。',
              'Inside a sub-terminal, `Ctrl+\\` force-detaches. When running under tmux, interactive programs open natively in a new tmux window.', "Dentro de un subterminal, `Ctrl+\\` fuerza el desacoplamiento. Cuando se ejecuta bajo tmux, los programas interactivos se abren de forma nativa en una nueva ventana de tmux.", "サブターミナル内では、`Ctrl+\\` で強制的に切り離します。tmux の下で実行している場合、対話型プログラムは新しい tmux ウィンドウでネイティブに開きます。", "Dans un sous-terminal, `Ctrl+\\` force le détachement. Sous tmux, les programmes interactifs s'ouvrent nativement dans une nouvelle fenêtre tmux.", "In einem Sub-Terminal löst `Ctrl+\\` das Ablösen zwangsweise aus. Unter tmux öffnen sich interaktive Programme nativ in einem neuen tmux-Fenster."),
          },
          {
            t: 'p', ...L('直接输入的命令在 `term0` 里以「附着」方式运行，需要真实终端和 bash 4.4+ 或 zsh；在管道、`/agents` 视图等没有终端可附着的场合，会退回到逐条执行、执行完再显示输出的方式。',
              'Commands you type run attached to `term0`, which needs a real terminal and bash 4.4+ or zsh; where there is no terminal to attach to (pipes, the `/agents` view), they fall back to running one at a time and showing the output when done.', "Los comandos que escribes se ejecutan adjuntos a `term0`, lo que requiere un terminal real y bash 4.4+ o zsh; donde no hay terminal al que adjuntarse (tuberías, la vista `/agents`), se recurre a ejecutarlos de uno en uno y mostrar la salida al terminar.", "入力したコマンドは `term0` にアタッチされて実行されます。これには実際のターミナルと bash 4.4+ または zsh が必要です。アタッチできるターミナルがない場所（パイプ、`/agents` ビュー）では、1 つずつ実行して完了時に出力を表示する方法にフォールバックします。", "Les commandes que vous tapez s'exécutent attachées à `term0`, ce qui requiert un vrai terminal et bash 4.4+ ou zsh ; là où il n'y a pas de terminal auquel s'attacher (tuyaux, vue `/agents`), elles retombent sur une exécution une à la fois, avec l'affichage de la sortie à la fin.", "Eingegebene Befehle laufen an `term0` angehängt, was ein echtes Terminal und bash 4.4+ oder zsh erfordert; wo es kein Terminal zum Anhängen gibt (Pipes, die `/agents`-Ansicht), fallen sie darauf zurück, einzeln zu laufen und die Ausgabe am Ende zu zeigen."),
          },
        ],
      },
      {
        id: 'agents',
        title: L('多个 Agent', 'Multiple agents', "Varios agentes", "複数のエージェント", "Plusieurs agents", "Mehrere Agenten"),
        lead: L(
          '一个 CLI 进程里可以有多个持久的 Agent（「员工」）。每个 Agent 有自己的对话历史、终端、模型和工具策略；工作目录、项目记忆和工具注册表是共享的。',
          'One CLI process can hold several persistent agents ("employees"). Each has its own conversation, terminals, model and tool policy; the working directory, project memory and tool registry are shared.', "Un proceso de la CLI puede albergar varios agentes persistentes («empleados»). Cada uno tiene su propio historial de conversación, terminales, modelo y política de herramientas; el directorio de trabajo, la memoria del proyecto y el registro de herramientas se comparten.", "1 つの CLI プロセスには、複数の永続エージェント（「従業員」）を置くことができます。各エージェントは独自の会話履歴、ターミナル、モデル、ツールポリシーを持ちます。作業ディレクトリ、プロジェクトメモリ、ツールレジストリは共有されます。", "Un processus de la CLI peut contenir plusieurs agents persistants (« employés »). Chacun a son propre historique de conversation, ses terminaux, son modèle et sa politique d'outils ; le répertoire de travail, la mémoire du projet et le registre d'outils sont partagés.", "Ein CLI-Prozess kann mehrere dauerhafte Agenten („Mitarbeiter“) enthalten. Jeder hat seinen eigenen Konversationsverlauf, Terminals, sein Modell und seine Tool-Richtlinie; Arbeitsverzeichnis, Projektspeicher und Tool-Registry werden geteilt."
        ),
        blocks: [
          {
            t: 'table',
            head: L(['命令', '作用'], ['Command', 'Effect'], ["Comando","Efecto"], ["コマンド","効果"], ["Commande","Effet"], ["Befehl","Wirkung"]),
            rows: L([
              ['`/hire [name]`', '雇佣一个 Agent，可指定 `--profile`、`--model`、`--tools`、`--terminal`；雇佣不会立即开始工作'],
              ['`/agent <name>`', '把前台对话切换到该 Agent；它在后台完成的工作会保留'],
              ['`/agents`', '全屏查看所有 Agent 的活动；回车给正在工作的 Agent 补充信息，或给空闲的 Agent 布置新任务'],
              ['`/spawn [name:] <task>`', '派生一个子 Agent 处理子任务'],
              ['`/tell <agent> <message>`', '给某个 Agent 发消息'],
              ['`/abort <agent>`', '中止某个 Agent'],
              ['`/station`', '实时的 Agent 与终端管理器：分派任务、绑定终端、查看路由建议'],
            ], [
              ['`/hire [name]`', 'Hire an agent, optionally with `--profile`, `--model`, `--tools`, `--terminal`; hiring does not start any work'],
              ['`/agent <name>`', 'Switch the foreground conversation to that agent; work it finished in the background is kept'],
              ['`/agents`', 'Full-screen view of every agent’s activity; Enter sends an update to a working agent or a new task to an idle one'],
              ['`/spawn [name:] <task>`', 'Spawn a sub-agent for a subtask'],
              ['`/tell <agent> <message>`', 'Send a message to an agent'],
              ['`/abort <agent>`', 'Abort an agent'],
              ['`/station`', 'Live manager for agents and terminals: assign work, bind terminals, preview routing'],
            ], [["`/hire [name]`","Contratar un agente, opcionalmente con `--profile`, `--model`, `--tools`, `--terminal`; contratar no inicia ningún trabajo"],["`/agent <name>`","Cambiar la conversación en primer plano a ese agente; el trabajo que terminó en segundo plano se conserva"],["`/agents`","Vista a pantalla completa de la actividad de todos los agentes; Intro envía una actualización a un agente que trabaja o una nueva tarea a uno inactivo"],["`/spawn [name:] <task>`","Crear un subagente para una subtarea"],["`/tell <agent> <message>`","Enviar un mensaje a un agente"],["`/abort <agent>`","Abortar un agente"],["`/station`","Gestor en vivo de agentes y terminales: asignar trabajo, vincular terminales, previsualizar el enrutamiento"]], [["`/hire [name]`","エージェントを雇用します。任意で `--profile`、`--model`、`--tools`、`--terminal` を指定できます；雇用しても作業は開始されません"],["`/agent <name>`","フォアグラウンドの会話をそのエージェントに切り替えます；バックグラウンドで完了した作業は保持されます"],["`/agents`","すべてのエージェントの活動を全画面で表示；Enter で作業中のエージェントに更新を送るか、待機中のエージェントに新しいタスクを与えます"],["`/spawn [name:] <task>`","サブタスク用にサブエージェントを生成します"],["`/tell <agent> <message>`","エージェントにメッセージを送ります"],["`/abort <agent>`","エージェントを中止します"],["`/station`","エージェントとターミナルのライブマネージャ：作業の割り当て、ターミナルのバインド、ルーティングのプレビュー"]], [["`/hire [name]`","Embaucher un agent, avec en option `--profile`, `--model`, `--tools`, `--terminal` ; l'embauche ne lance aucun travail"],["`/agent <name>`","Basculer la conversation au premier plan vers cet agent ; le travail qu'il a terminé en arrière-plan est conservé"],["`/agents`","Vue plein écran de l'activité de tous les agents ; Entrée envoie une mise à jour à un agent qui travaille ou une nouvelle tâche à un agent inactif"],["`/spawn [name:] <task>`","Créer un sous-agent pour une sous-tâche"],["`/tell <agent> <message>`","Envoyer un message à un agent"],["`/abort <agent>`","Interrompre un agent"],["`/station`","Gestionnaire en direct des agents et terminaux : attribuer du travail, lier des terminaux, prévisualiser le routage"]], [["`/hire [name]`","Einen Agenten einstellen, optional mit `--profile`, `--model`, `--tools`, `--terminal`; das Einstellen startet keine Arbeit"],["`/agent <name>`","Die Vordergrund-Konversation zu diesem Agenten wechseln; Arbeit, die er im Hintergrund beendet hat, bleibt erhalten"],["`/agents`","Vollbildansicht der Aktivität aller Agenten; Enter sendet eine Aktualisierung an einen arbeitenden Agenten oder eine neue Aufgabe an einen untätigen"],["`/spawn [name:] <task>`","Einen Sub-Agenten für eine Teilaufgabe erzeugen"],["`/tell <agent> <message>`","Eine Nachricht an einen Agenten senden"],["`/abort <agent>`","Einen Agenten abbrechen"],["`/station`","Live-Manager für Agenten und Terminals: Arbeit zuweisen, Terminals binden, Routing-Vorschau"]]),
          },
          {
            t: 'note', title: L('权限不会扩大', 'Permissions never widen', "Los permisos nunca se amplían", "権限が拡大することはありません", "Les permissions ne s'élargissent jamais", "Berechtigungen erweitern sich nie"),
            ...L('子 Agent 和自动分派的任务只能在父级权限范围内工作；角色选择和路由永远不会给它们比父级更多的工具。自动执行的写入任务需要 Git worktree 隔离。',
              'Sub-agents and auto-routed work run inside their parent’s permissions; role selection and routing never grant more tools than the parent has. Automatic writing tasks require Git worktree isolation.', "Los subagentes y el trabajo enrutado automáticamente se ejecutan dentro de los permisos de su padre; la selección de roles y el enrutamiento nunca conceden más herramientas que las que tiene el padre. Las tareas de escritura automáticas requieren aislamiento con Git worktree.", "サブエージェントと自動ルーティングされる作業は、親の権限の範囲内で実行されます。役割の選択やルーティングによって、親以上のツールが与えられることは決してありません。自動書き込みタスクには Git worktree による分離が必要です。", "Les sous-agents et le travail routé automatiquement s'exécutent dans les limites des permissions de leur parent ; la sélection de rôle et le routage n'accordent jamais plus d'outils que le parent n'en a. Les tâches d'écriture automatiques requièrent une isolation par Git worktree.", "Sub-Agenten und automatisch geroutete Arbeit laufen innerhalb der Berechtigungen ihres übergeordneten Agenten; Rollenauswahl und Routing gewähren nie mehr Tools, als der übergeordnete hat. Automatische Schreibaufgaben erfordern Git-Worktree-Isolation."),
          },
        ],
      },
      {
        id: 'planning',
        title: L('计划、任务与工作流', 'Plans, tasks and workflows', "Planes, tareas y flujos de trabajo", "プラン、タスク、ワークフロー", "Plans, tâches et flux de travail", "Pläne, Aufgaben und Workflows"),
        blocks: [
          {
            t: 'table',
            head: L(['命令', '作用'], ['Command', 'Effect'], ["Comando","Efecto"], ["コマンド","効果"], ["Commande","Effet"], ["Befehl","Wirkung"]),
            rows: L([
              ['`/plan enter <task>`', '进入计划模式：Agent 先只读探索并写出计划，你审阅（`revise`）、批准（`approve`）后才开始执行'],
              ['`/task`', '项目任务清单：添加、开始、完成、子任务、进度'],
              ['`/retask`', '打开 AI 交给你来完成的待办清单（`Alt+R`）'],
              ['`/workflow`', '多阶段工作流：每个阶段有自己的工具范围，按阶段推进和审批'],
              ['`/hwo <file>`', '运行 HWO 编排文件：多个 Agent 的实时协作'],
              ['`/hwg <file.hwg>`', '编译并运行 HWG 图工作流：持久、可恢复，`/hwg resume` 从中断处继续'],
              ['`/work`', '查看或恢复统一的工作图状态'],
            ], [
              ['`/plan enter <task>`', 'Enter plan mode: the agent explores read-only and writes a plan; it executes only after you revise and approve it'],
              ['`/task`', 'Project task list: add, start, finish, subtasks, progress'],
              ['`/retask`', 'Open the checklist of work the AI handed to you (`Alt+R`)'],
              ['`/workflow`', 'Multi-phase workflows: each phase has its own tool scope and is advanced and approved in turn'],
              ['`/hwo <file>`', 'Run an HWO orchestration file: live collaboration between agents'],
              ['`/hwg <file.hwg>`', 'Compile and run an HWG graph workflow: durable and resumable, `/hwg resume` continues after an interruption'],
              ['`/work`', 'Inspect or resume unified work-graph state'],
            ], [["`/plan enter <task>`","Entrar en modo de planificación: el agente explora en solo lectura y escribe un plan; solo se ejecuta después de que lo revises y apruebes"],["`/task`","Lista de tareas del proyecto: añadir, iniciar, terminar, subtareas, progreso"],["`/retask`","Abrir la lista de trabajo que la AI te entregó a ti (`Alt+R`)"],["`/workflow`","Flujos de trabajo multifase: cada fase tiene su propio alcance de herramientas y se avanza y aprueba por turnos"],["`/hwo <file>`","Ejecutar un archivo de orquestación HWO: colaboración en vivo entre agentes"],["`/hwg <file.hwg>`","Compilar y ejecutar un flujo de trabajo gráfico HWG: duradero y reanudable, `/hwg resume` continúa tras una interrupción"],["`/work`","Inspeccionar o reanudar el estado unificado del grafo de trabajo"]], [["`/plan enter <task>`","プランモードに入ります：エージェントは読み取り専用で探索し、プランを書きます；あなたが確認して承認した後にのみ実行されます"],["`/task`","プロジェクトのタスクリスト：追加、開始、完了、サブタスク、進捗"],["`/retask`","AI があなたに渡した作業のチェックリストを開きます（`Alt+R`）"],["`/workflow`","多段階ワークフロー：各段階には独自のツール範囲があり、順に進めて承認します"],["`/hwo <file>`","HWO オーケストレーションファイルを実行します：エージェント間のライブコラボレーション"],["`/hwg <file.hwg>`","HWG グラフワークフローをコンパイルして実行します：永続的で再開可能、`/hwg resume` で中断後に続行します"],["`/work`","統一されたワークグラフの状態を確認または再開します"]], [["`/plan enter <task>`","Entrer en mode plan : l'agent explore en lecture seule et écrit un plan ; il ne s'exécute qu'après votre révision et votre approbation"],["`/task`","Liste des tâches du projet : ajouter, démarrer, terminer, sous-tâches, progression"],["`/retask`","Ouvrir la liste du travail que l'AI vous a confié (`Alt+R`)"],["`/workflow`","Flux de travail multiphases : chaque phase a son propre périmètre d'outils et est avancée et approuvée à son tour"],["`/hwo <file>`","Exécuter un fichier d'orchestration HWO : collaboration en direct entre agents"],["`/hwg <file.hwg>`","Compiler et exécuter un flux de travail graphique HWG : durable et reprenable, `/hwg resume` continue après une interruption"],["`/work`","Inspecter ou reprendre l'état unifié du graphe de travail"]], [["`/plan enter <task>`","In den Planmodus wechseln: Der Agent erkundet schreibgeschützt und schreibt einen Plan; ausgeführt wird erst, nachdem Sie ihn geprüft und genehmigt haben"],["`/task`","Projekt-Aufgabenliste: hinzufügen, starten, abschließen, Teilaufgaben, Fortschritt"],["`/retask`","Die Checkliste der Arbeit öffnen, die die AI Ihnen übergeben hat (`Alt+R`)"],["`/workflow`","Mehrphasige Workflows: Jede Phase hat ihren eigenen Tool-Umfang und wird der Reihe nach vorangetrieben und genehmigt"],["`/hwo <file>`","Eine HWO-Orchestrierungsdatei ausführen: Live-Zusammenarbeit zwischen Agenten"],["`/hwg <file.hwg>`","Einen HWG-Graph-Workflow kompilieren und ausführen: dauerhaft und wiederaufnehmbar, `/hwg resume` setzt nach einer Unterbrechung fort"],["`/work`","Den vereinheitlichten Zustand des Arbeitsgraphen prüfen oder wieder aufnehmen"]]),
          },
          { t: 'h', ...L('Git 检查点', 'Git checkpoints', "Puntos de control de Git", "Git チェックポイント", "Points de contrôle Git", "Git-Prüfpunkte") },
          {
            t: 'p', ...L('`/snapshot [label]` 创建检查点，`/snapshots` 列出，`/undo [sha]` 恢复到某个检查点。在让 Agent 做大范围修改前打一个检查点是个好习惯。',
              '`/snapshot [label]` creates a checkpoint, `/snapshots` lists them, and `/undo [sha]` restores one. Taking a checkpoint before a wide-ranging change is a good habit.', "`/snapshot [label]` crea un punto de control, `/snapshots` los lista y `/undo [sha]` restaura uno. Crear un punto de control antes de un cambio amplio es un buen hábito.", "`/snapshot [label]` はチェックポイントを作成し、`/snapshots` はそれらを一覧し、`/undo [sha]` は 1 つを復元します。広範囲な変更の前にチェックポイントを作成するのは良い習慣です。", "`/snapshot [label]` crée un point de contrôle, `/snapshots` les liste, et `/undo [sha]` en restaure un. Créer un point de contrôle avant un changement d'ampleur est une bonne habitude.", "`/snapshot [label]` erstellt einen Prüfpunkt, `/snapshots` listet sie auf, und `/undo [sha]` stellt einen wieder her. Vor einer weitreichenden Änderung einen Prüfpunkt zu setzen, ist eine gute Gewohnheit."),
          },
        ],
      },
    ],
  },

  // ────────────────────────────────────────────────────────── control
  {
    title: L('控制与安全', 'Control and safety', "Control y seguridad", "制御と安全性", "Contrôle et sécurité", "Kontrolle und Sicherheit"),
    sections: [
      {
        id: 'modes',
        title: L('模式', 'Modes', "Modos", "モード", "Modes", "Modi"),
        lead: L('模式决定 Agent 的工作姿态：能用哪些工具、哪些操作自动放行。用 `/mode <name>` 切换。',
          'A mode sets the agent’s working posture — which tools it may use and what is approved automatically. Switch with `/mode <name>`.', "Un modo define la postura de trabajo del agente: qué herramientas puede usar y qué se aprueba automáticamente. Cambia con `/mode <name>`.", "モードはエージェントの作業姿勢 — 使用できるツールと自動的に承認されるもの — を設定します。`/mode <name>` で切り替えます。", "Un mode définit la posture de travail de l'agent : quels outils il peut utiliser et ce qui est approuvé automatiquement. Basculez avec `/mode <name>`.", "Ein Modus legt die Arbeitshaltung des Agenten fest — welche Tools er nutzen darf und was automatisch genehmigt wird. Wechseln Sie mit `/mode <name>`."),
        blocks: [
          {
            t: 'table',
            head: L(['模式', '用途'], ['Mode', 'Use'], ["Modo","Uso"], ["モード","用途"], ["Mode","Usage"], ["Modus","Verwendung"]),
            rows: L([
              ['`act`', '默认模式，正常执行'],
              ['`review`', '只读的代码与设计审查，不修改工作区'],
              ['`study`', '只读，专注于倾听并把要点写入记忆'],
              ['`auto`', '自主执行，需要确认的操作会给出一个限时确认窗口'],
              ['`step`', '每次只运行一轮模型迭代，按回车（`/continue`）推进'],
            ], [
              ['`act`', 'Default; normal execution'],
              ['`review`', 'Read-only code and design review; the workspace is not modified'],
              ['`study`', 'Read-only; listens and writes what matters to memory'],
              ['`auto`', 'Autonomous execution; actions that need confirmation get a timed confirmation window'],
              ['`step`', 'Runs one model iteration at a time; press Enter (`/continue`) to advance'],
            ], [["`act`","Predeterminado; ejecución normal"],["`review`","Revisión de código y diseño en solo lectura; el espacio de trabajo no se modifica"],["`study`","Solo lectura; escucha y escribe lo importante en la memoria"],["`auto`","Ejecución autónoma; las acciones que necesitan confirmación tienen una ventana de confirmación con tiempo limitado"],["`step`","Ejecuta una iteración del modelo cada vez; pulsa Intro (`/continue`) para avanzar"]], [["`act`","デフォルト；通常の実行"],["`review`","読み取り専用のコードと設計のレビュー；ワークスペースは変更されません"],["`study`","読み取り専用；聞き取り、重要なことをメモリに書き込みます"],["`auto`","自律実行；確認が必要な操作には時間制限付きの確認ウィンドウが表示されます"],["`step`","モデルのイテレーションを 1 回ずつ実行します；Enter（`/continue`）で進みます"]], [["`act`","Par défaut ; exécution normale"],["`review`","Revue de code et de conception en lecture seule ; l'espace de travail n'est pas modifié"],["`study`","Lecture seule ; écoute et écrit ce qui compte dans la mémoire"],["`auto`","Exécution autonome ; les actions qui requièrent une confirmation ont une fenêtre de confirmation limitée dans le temps"],["`step`","Exécute une itération du modèle à la fois ; appuyez sur Entrée (`/continue`) pour avancer"]], [["`act`","Standard; normale Ausführung"],["`review`","Schreibgeschützte Code- und Designprüfung; der Arbeitsbereich wird nicht geändert"],["`study`","Schreibgeschützt; hört zu und schreibt das Wichtige in den Speicher"],["`auto`","Autonome Ausführung; Aktionen, die eine Bestätigung brauchen, erhalten ein zeitlich begrenztes Bestätigungsfenster"],["`step`","Führt jeweils eine Modelliteration aus; drücken Sie Enter (`/continue`), um fortzufahren"]]),
          },
          { t: 'h', ...L('自定义模式', 'Custom modes', "Modos personalizados", "カスタムモード", "Modes personnalisés", "Benutzerdefinierte Modi") },
          {
            t: 'p', ...L('用命令创建一个只读的文档审查模式：', 'Create a read-only documentation review mode from the command line:', "Crea un modo de revisión de documentación de solo lectura desde la línea de comandos:", "コマンドラインから読み取り専用のドキュメントレビューモードを作成します：", "Créez un mode de revue de documentation en lecture seule depuis la ligne de commande :", "Erstellen Sie einen schreibgeschützten Modus zur Dokumentationsprüfung über die Befehlszeile:"),
          },
          { t: 'code', label: 'laintas-cli', code: '/mode create docs-review --tools "fs.read,fs.grep,fs.glob" --deny "shell.*,fs.write,fs.edit" --auto-approve none' },
          {
            t: 'p', ...L('也可以直接写进项目的 `.laintas/modes.json`：', 'Or declare it in the project’s `.laintas/modes.json`:', "O decláralo en el `.laintas/modes.json` del proyecto:", "または、プロジェクトの `.laintas/modes.json` で宣言します：", "Ou déclarez-le dans le `.laintas/modes.json` du projet :", "Oder deklarieren Sie ihn in der `.laintas/modes.json` des Projekts:"),
          },
          {
            t: 'code', label: '.laintas/modes.json', code: `{
  "version": 1,
  "active": "docs-review",
  "modes": {
    "docs-review": {
      "description": "Review documentation without modifying the workspace",
      "instructions": "Check correctness, structure, examples, and broken references.",
      "allowed_tools": ["fs.read", "fs.grep", "fs.glob"],
      "denied_tools": ["shell.*", "fs.write", "fs.edit"],
      "auto_approve": "none"
    }
  }
}`,
          },
          {
            t: 'list', ...L([
              '`denied_tools` 优先于 `allowed_tools`；工具名支持通配符。',
              '`auto_approve` 可选 `none`、`writes`、`commands`、`all`。',
              '模式只能收窄权限：最终可用的工具还要与工作流阶段、角色、全局策略和信任状态取交集，模式不能放开其他层禁止的东西。',
            ], [
              '`denied_tools` wins over `allowed_tools`; tool names accept glob patterns.',
              '`auto_approve` is one of `none`, `writes`, `commands`, `all`.',
              'A mode can only narrow: the effective tool set is intersected with the workflow phase, role, global policy and trust state, so a mode cannot re-open what another layer denies.',
            ], ["`denied_tools` tiene prioridad sobre `allowed_tools`; los nombres de herramientas aceptan patrones glob.","`auto_approve` es uno de `none`, `writes`, `commands`, `all`.","Un modo solo puede restringir: el conjunto efectivo de herramientas se intersecta con la fase del flujo de trabajo, el rol, la política global y el estado de confianza, por lo que un modo no puede reabrir lo que otra capa deniega."], ["`denied_tools` は `allowed_tools` より優先されます；ツール名は glob パターンをサポートします。","`auto_approve` は `none`、`writes`、`commands`、`all` のいずれかです。","モードは範囲を狭めることしかできません：有効なツールセットはワークフローの段階、役割、グローバルポリシー、信頼状態と交差するため、モードが他のレイヤーで拒否されたものを再び開くことはできません。"], ["`denied_tools` l'emporte sur `allowed_tools` ; les noms d'outils acceptent les motifs glob.","`auto_approve` vaut l'un de `none`, `writes`, `commands`, `all`.","Un mode ne peut que restreindre : l'ensemble d'outils effectif est intersecté avec la phase du flux de travail, le rôle, la politique globale et l'état de confiance, donc un mode ne peut pas rouvrir ce qu'une autre couche refuse."], ["`denied_tools` hat Vorrang vor `allowed_tools`; Tool-Namen akzeptieren Glob-Muster.","`auto_approve` ist eines von `none`, `writes`, `commands`, `all`.","Ein Modus kann nur einschränken: Die wirksame Tool-Menge wird mit Workflow-Phase, Rolle, globaler Richtlinie und Vertrauensstatus geschnitten, daher kann ein Modus nicht wieder öffnen, was eine andere Ebene verweigert."]),
          },
        ],
      },
      {
        id: 'security',
        title: L('安全策略', 'Security policy', "Política de seguridad", "セキュリティポリシー", "Politique de sécurité", "Sicherheitsrichtlinie"),
        lead: L(
          'Agent 要执行的每一条命令，在执行前都会经过策略引擎，得到三种结果之一：放行（allow）、需要审批（needs_approval）或拒绝（deny）。每个决定都会写入审计日志。',
          'Every command the agent wants to run goes through the policy engine first and gets one of three decisions: allow, needs_approval or deny. Every decision is written to an audit log.', "Cada comando que el agente quiere ejecutar pasa primero por el motor de políticas y obtiene una de tres decisiones: allow, needs_approval o deny. Cada decisión se escribe en un registro de auditoría.", "エージェントが実行したいすべてのコマンドは、まずポリシーエンジンを通過し、allow、needs_approval、deny の 3 つの判断のいずれかを受けます。すべての判断は監査ログに記録されます。", "Chaque commande que l'agent veut exécuter passe d'abord par le moteur de politique et reçoit l'une de trois décisions : allow, needs_approval ou deny. Chaque décision est écrite dans un journal d'audit.", "Jeder Befehl, den der Agent ausführen will, durchläuft zuerst die Richtlinien-Engine und erhält eine von drei Entscheidungen: allow, needs_approval oder deny. Jede Entscheidung wird in ein Audit-Protokoll geschrieben."
        ),
        blocks: [
          { t: 'h', ...L('策略模式', 'Policy modes', "Modos de política", "ポリシーモード", "Modes de politique", "Richtlinienmodi") },
          {
            t: 'table',
            head: L(['模式', '行为'], ['Mode', 'Behaviour'], ["Modo","Comportamiento"], ["モード","動作"], ["Mode","Comportement"], ["Modus","Verhalten"]),
            rows: L([
              ['`audit`（默认）', '拒绝规则生效；普通的审批规则只记录警告、不打断；下面列出的高风险操作仍然每次都询问'],
              ['`enforce`', '所有审批规则都会暂停等待确认，包括 `sudo` 和工作区之外的写入'],
              ['`disabled`', '关闭策略检查。需要 `--yes` 确认，只建议在一次性的隔离环境里使用'],
            ], [
              ['`audit` (default)', 'Deny rules apply; ordinary approval rules only log a warning; the high-risk actions below still always ask'],
              ['`enforce`', 'Every approval rule pauses for confirmation, including `sudo` and writes outside the workspace'],
              ['`disabled`', 'Turns policy checks off. Requires `--yes`; only for a throwaway, isolated environment'],
            ], [["`audit` (predeterminado)","Las reglas de denegación se aplican; las reglas de aprobación ordinarias solo registran una advertencia; las acciones de alto riesgo siguientes siempre preguntan"],["`enforce`","Toda regla de aprobación se pausa para confirmación, incluido `sudo` y las escrituras fuera del espacio de trabajo"],["`disabled`","Desactiva las comprobaciones de política. Requiere `--yes`; solo para un entorno aislado y desechable"]], [["`audit`（デフォルト）","拒否ルールが適用されます；通常の承認ルールは警告を記録するだけです；以下の高リスク操作は常時確認されます"],["`enforce`","すべての承認ルールが確認のために一時停止します。`sudo` やワークスペース外への書き込みも含まれます"],["`disabled`","ポリシーチェックを無効にします。`--yes` が必要です；使い捨ての隔離環境でのみ使用してください"]], [["`audit` (par défaut)","Les règles de refus s'appliquent ; les règles d'approbation ordinaires ne font qu'enregistrer un avertissement ; les actions à haut risque ci-dessous demandent toujours"],["`enforce`","Chaque règle d'approbation se met en pause pour confirmation, y compris `sudo` et les écritures hors de l'espace de travail"],["`disabled`","Désactive les contrôles de politique. Requiert `--yes` ; uniquement pour un environnement isolé et jetable"]], [["`audit` (Standard)","Verweigerungsregeln gelten; gewöhnliche Genehmigungsregeln protokollieren nur eine Warnung; die unten aufgeführten Hochrisiko-Aktionen fragen immer nach"],["`enforce`","Jede Genehmigungsregel pausiert zur Bestätigung, einschließlich `sudo` und Schreiben außerhalb des Arbeitsbereichs"],["`disabled`","Schaltet Richtlinienprüfungen aus. Erfordert `--yes`; nur für eine wegwerfbare, isolierte Umgebung"]]),
          },
          { t: 'h', ...L('无论哪种模式都会询问的操作', 'Always asked, in audit and enforce alike', "Siempre se pregunta, tanto en audit como en enforce", "audit でも enforce でも常に確認される操作", "Toujours demandé, en audit comme en enforce", "Wird immer gefragt, in audit wie in enforce") },
          {
            t: 'list', ...L([
              '删除命令（包括包在 `bash -c "…"` 等外壳里的删除）。',
              '破坏性的 git 操作：`reset --hard`、`clean -fdx`、`push --force`、`branch -D`、`stash drop` 等。',
              '读取密钥、Cookie、令牌或凭据存储的命令。读取凭据并在同一条命令里发往外部的，直接拒绝。',
              '在工作目录之外、没有深度限制的递归遍历。',
            ], [
              'Delete commands — including deletes wrapped in `bash -c "…"` and similar shells.',
              'Destructive git: `reset --hard`, `clean -fdx`, `push --force`, `branch -D`, `stash drop` and the like.',
              'Commands that read keys, cookies, tokens or a credential store. Reading credentials and sending them off the machine in the same command is denied outright.',
              'Unbounded recursive walks outside the working directory.',
            ], ["Comandos de eliminación, incluidos los envueltos en `bash -c \"…\"` y shells similares.","Git destructivo: `reset --hard`, `clean -fdx`, `push --force`, `branch -D`, `stash drop` y similares.","Comandos que leen claves, cookies, tokens o un almacén de credenciales. Leer credenciales y enviarlas fuera de la máquina en el mismo comando se deniega directamente.","Recorridos recursivos sin límites fuera del directorio de trabajo."], ["削除コマンド — `bash -c \"…\"` などのシェルに包まれた削除も含みます。","破壊的な git：`reset --hard`、`clean -fdx`、`push --force`、`branch -D`、`stash drop` など。","キー、Cookie、トークン、または認証情報ストアを読み取るコマンド。認証情報を読み取り、同じコマンドでマシンの外へ送信することは即座に拒否されます。","作業ディレクトリ外での、深さ制限のない再帰的な走査。"], ["Commandes de suppression — y compris les suppressions enveloppées dans `bash -c \"…\"` et les shells similaires.","Git destructif : `reset --hard`, `clean -fdx`, `push --force`, `branch -D`, `stash drop` et similaires.","Commandes qui lisent des clés, des cookies, des tokens ou un magasin d'identifiants. Lire des identifiants et les envoyer hors de la machine dans la même commande est refusé d'emblée.","Parcours récursifs sans limite en dehors du répertoire de travail."], ["Löschbefehle — einschließlich Löschungen, die in `bash -c \"…\"` und ähnliche Shells verpackt sind.","Destruktives Git: `reset --hard`, `clean -fdx`, `push --force`, `branch -D`, `stash drop` und dergleichen.","Befehle, die Schlüssel, Cookies, Tokens oder einen Anmeldedatenspeicher lesen. Anmeldedaten zu lesen und sie im selben Befehl vom Rechner zu senden, wird sofort verweigert.","Unbegrenzte rekursive Durchläufe außerhalb des Arbeitsverzeichnisses."]),
          },
          {
            t: 'p', ...L(
              '判断基于命令解析，而不只是字符串匹配：多余的空格、引号拼接、包装命令等混淆写法会先被还原再检查。',
              'Decisions are made on the parsed command, not only on the typed string: extra spaces, quote splicing, wrapper commands and similar obfuscations are resolved before matching.', "Las decisiones se toman sobre el comando analizado, no solo sobre la cadena escrita: los espacios extra, la concatenación de comillas, los comandos envoltorio y ofuscaciones similares se resuelven antes de la comparación.", "判断は入力された文字列だけでなく、解析されたコマンドに基づいて行われます：余分なスペース、引用符の連結、ラッパーコマンドなどの難読化は、照合前に解決されます。", "Les décisions sont prises sur la commande analysée, et pas seulement sur la chaîne tapée : les espaces supplémentaires, la concaténation de guillemets, les commandes d'enveloppement et les obfuscations similaires sont résolus avant la comparaison.", "Entscheidungen werden auf Grundlage des analysierten Befehls getroffen, nicht nur der eingegebenen Zeichenkette: zusätzliche Leerzeichen, Anführungszeichen-Verkettung, Wrapper-Befehle und ähnliche Verschleierungen werden vor dem Abgleich aufgelöst."
            ),
          },
          {
            t: 'table',
            head: L(['位置 / 命令', '说明'], ['File / command', 'Notes'], ["Archivo / comando","Notas"], ["ファイル / コマンド","備考"], ["Fichier / commande","Remarques"], ["Datei / Befehl","Hinweise"]),
            rows: L([
              ['`~/.laintas/policy.json`', '策略规则（allow / needs_approval / deny 三个正则列表），首次加载时生成安全默认值，修改后无需重启'],
              ['`~/.laintas/audit.log`', 'JSONL 审计日志，每个决定一行，超过 10 MB 自动轮转'],
              ['`/policy [audit|enforce|disabled|reset]`', '查看或切换策略模式；`reset` 恢复默认规则'],
            ], [
              ['`~/.laintas/policy.json`', 'The rules (allow / needs_approval / deny regex lists). Safe defaults are written on first load; edits apply without a restart'],
              ['`~/.laintas/audit.log`', 'JSONL audit log, one line per decision, rotated at 10 MB'],
              ['`/policy [audit|enforce|disabled|reset]`', 'Show or switch the policy mode; `reset` restores the default rules'],
            ], [["`~/.laintas/policy.json`","Las reglas (listas de expresiones regulares allow / needs_approval / deny). Los valores seguros predeterminados se escriben en la primera carga; las ediciones se aplican sin reiniciar"],["`~/.laintas/audit.log`","Registro de auditoría JSONL, una línea por decisión, con rotación a los 10 MB"],["`/policy [audit|enforce|disabled|reset]`","Mostrar o cambiar el modo de política; `reset` restaura las reglas predeterminadas"]], [["`~/.laintas/policy.json`","ルール（allow / needs_approval / deny の正規表現リスト）。安全なデフォルトは初回読み込み時に書き込まれます；編集は再起動なしで適用されます"],["`~/.laintas/audit.log`","JSONL 監査ログ、1 判断につき 1 行、10 MB でローテーションします"],["`/policy [audit|enforce|disabled|reset]`","ポリシーモードを表示または切り替えます；`reset` はデフォルトルールに戻します"]], [["`~/.laintas/policy.json`","Les règles (listes d'expressions régulières allow / needs_approval / deny). Les valeurs sûres par défaut sont écrites à la première charge ; les modifications s'appliquent sans redémarrage"],["`~/.laintas/audit.log`","Journal d'audit JSONL, une ligne par décision, rotation à 10 Mo"],["`/policy [audit|enforce|disabled|reset]`","Afficher ou changer le mode de politique ; `reset` restaure les règles par défaut"]], [["`~/.laintas/policy.json`","Die Regeln (Regex-Listen allow / needs_approval / deny). Sichere Standardwerte werden beim ersten Laden geschrieben; Änderungen gelten ohne Neustart"],["`~/.laintas/audit.log`","JSONL-Audit-Protokoll, eine Zeile pro Entscheidung, Rotation bei 10 MB"],["`/policy [audit|enforce|disabled|reset]`","Den Richtlinienmodus anzeigen oder wechseln; `reset` stellt die Standardregeln wieder her"]]),
          },
          { t: 'h', ...L('项目信任', 'Project trust', "Confianza del proyecto", "プロジェクトの信頼", "Confiance du projet", "Projektvertrauen") },
          {
            t: 'p', ...L(
              '项目里会被执行的文件——`.laintas/commands.py`、`.laintas/loop.py`、项目扩展——只有在你用 `/trust allow` 批准了它们**当前内容的哈希**之后才会运行。文件一改，批准自动失效，需要重新审阅。克隆一个陌生仓库不会让其中的代码在你的 CLI 里静默执行。`/trust status` 查看，`/trust revoke` 撤销。',
              'Executable project files — `.laintas/commands.py`, `.laintas/loop.py` and project extensions — run only after you approve the **hash of their current content** with `/trust allow`. Any change invalidates the approval and needs a fresh review, so cloning an unfamiliar repository cannot make its code run silently in your CLI. `/trust status` shows the state; `/trust revoke` removes it.', "Los archivos ejecutables del proyecto (`.laintas/commands.py`, `.laintas/loop.py` y las extensiones del proyecto) solo se ejecutan después de que apruebes el **hash de su contenido actual** con `/trust allow`. Cualquier cambio invalida la aprobación y requiere una nueva revisión, por lo que clonar un repositorio desconocido no puede hacer que su código se ejecute silenciosamente en tu CLI. `/trust status` muestra el estado; `/trust revoke` lo elimina.", "実行可能なプロジェクトファイル — `.laintas/commands.py`、`.laintas/loop.py`、プロジェクト拡張機能 — は、`/trust allow` で**現在のコンテンツのハッシュ**を承認した後にのみ実行されます。変更があると承認は無効になり、新たな確認が必要になります。そのため、見知らぬリポジトリをクローンしても、そのコードがあなたの CLI で密かに実行されることはありません。`/trust status` で状態を表示し、`/trust revoke` で取り消します。", "Les fichiers exécutables du projet — `.laintas/commands.py`, `.laintas/loop.py` et les extensions du projet — ne s'exécutent qu'après que vous avez approuvé le **hash de leur contenu actuel** avec `/trust allow`. Toute modification invalide l'approbation et requiert un nouvel examen, donc cloner un dépôt inconnu ne peut pas faire exécuter son code silencieusement dans votre CLI. `/trust status` affiche l'état ; `/trust revoke` le retire.", "Ausführbare Projektdateien — `.laintas/commands.py`, `.laintas/loop.py` und Projekterweiterungen — laufen erst, nachdem Sie den **Hash ihres aktuellen Inhalts** mit `/trust allow` genehmigt haben. Jede Änderung macht die Genehmigung ungültig und erfordert eine erneute Prüfung, sodass das Klonen eines unbekannten Repositorys dessen Code nicht stillschweigend in Ihrer CLI ausführen kann. `/trust status` zeigt den Zustand; `/trust revoke` entfernt ihn."
            ),
          },
        ],
      },
      {
        id: 'config',
        title: L('配置与文件位置', 'Configuration and files', "Configuración y archivos", "設定とファイル", "Configuration et fichiers", "Konfiguration und Dateien"),
        blocks: [
          {
            t: 'p', ...L('`/config` 查看全部运行时配置；`/config <key> <value>` 修改；`/config export <file>` 与 `/config import <file>` 在机器之间迁移配置。`/theme dark|light|mono` 切换配色。',
              '`/config` shows every runtime setting; `/config <key> <value>` changes one; `/config export <file>` and `/config import <file>` move settings between machines. `/theme dark|light|mono` switches the colour scheme.', "`/config` muestra todos los ajustes de ejecución; `/config <key> <value>` cambia uno; `/config export <file>` y `/config import <file>` trasladan los ajustes entre máquinas. `/theme dark|light|mono` cambia el esquema de colores.", "`/config` はすべてのランタイム設定を表示します；`/config <key> <value>` で 1 つを変更します；`/config export <file>` と `/config import <file>` でマシン間で設定を移行します。`/theme dark|light|mono` で配色を切り替えます。", "`/config` affiche tous les réglages d'exécution ; `/config <key> <value>` en change un ; `/config export <file>` et `/config import <file>` déplacent les réglages entre machines. `/theme dark|light|mono` change le schéma de couleurs.", "`/config` zeigt alle Laufzeiteinstellungen; `/config <key> <value>` ändert eine; `/config export <file>` und `/config import <file>` übertragen Einstellungen zwischen Rechnern. `/theme dark|light|mono` wechselt das Farbschema."),
          },
          {
            t: 'table',
            head: L(['位置', '内容', '范围'], ['Location', 'Contents', 'Scope'], ["Ubicación","Contenido","Ámbito"], ["場所","内容","範囲"], ["Emplacement","Contenu","Portée"], ["Ort","Inhalt","Bereich"]),
            rows: L([
              ['`~/.laintas/config.json`', '运行时偏好', '用户'],
              ['`~/.laintas/session.json`', '登录状态（私有）', '用户'],
              ['`~/.laintas/policy.json`', '全局命令与工具策略', '用户'],
              ['`~/.laintas/backends.json`', '后端配置与凭据引用', '用户'],
              ['`~/.laintas/mcp.json`', 'MCP 服务器定义', '用户'],
              ['`~/.laintas/hooks.json`、`hooks.py`', '生命周期钩子', '用户'],
              ['`~/.laintas/skills/`、`extensions/`', '用户安装的技能与扩展', '用户'],
              ['`~/.laintas/memory/`、`sessions/`、`agents/`', '记忆、会话与 Agent 数据', '用户'],
              ['`.laintas/cli.prop`', '项目说明', '项目'],
              ['`.laintas/memory.json`、`rules.json`', '项目记忆与规则', '项目'],
              ['`.laintas/modes.json`', '自定义模式', '项目'],
              ['`.laintas/commands.py`、`loop.py`、`extensions/`', '项目可执行定制（需信任）', '项目'],
            ], [
              ['`~/.laintas/config.json`', 'Runtime preferences', 'User'],
              ['`~/.laintas/session.json`', 'Sign-in state (private)', 'User'],
              ['`~/.laintas/policy.json`', 'Global command and tool policy', 'User'],
              ['`~/.laintas/backends.json`', 'Backend profiles and credential references', 'User'],
              ['`~/.laintas/mcp.json`', 'MCP server definitions', 'User'],
              ['`~/.laintas/hooks.json`, `hooks.py`', 'Lifecycle hooks', 'User'],
              ['`~/.laintas/skills/`, `extensions/`', 'User-installed skills and extensions', 'User'],
              ['`~/.laintas/memory/`, `sessions/`, `agents/`', 'Memory, sessions and agent data', 'User'],
              ['`.laintas/cli.prop`', 'Project instructions', 'Project'],
              ['`.laintas/memory.json`, `rules.json`', 'Project memory and rules', 'Project'],
              ['`.laintas/modes.json`', 'Custom modes', 'Project'],
              ['`.laintas/commands.py`, `loop.py`, `extensions/`', 'Executable project customisation (trust required)', 'Project'],
            ], [["`~/.laintas/config.json`","Preferencias de ejecución","Usuario"],["`~/.laintas/session.json`","Estado de sesión (privado)","Usuario"],["`~/.laintas/policy.json`","Política global de comandos y herramientas","Usuario"],["`~/.laintas/backends.json`","Perfiles de backend y referencias de credenciales","Usuario"],["`~/.laintas/mcp.json`","Definiciones de servidores MCP","Usuario"],["`~/.laintas/hooks.json`, `hooks.py`","Hooks de ciclo de vida","Usuario"],["`~/.laintas/skills/`, `extensions/`","Habilidades y extensiones instaladas por el usuario","Usuario"],["`~/.laintas/memory/`, `sessions/`, `agents/`","Datos de memoria, sesiones y agentes","Usuario"],["`.laintas/cli.prop`","Instrucciones del proyecto","Proyecto"],["`.laintas/memory.json`, `rules.json`","Memoria y reglas del proyecto","Proyecto"],["`.laintas/modes.json`","Modos personalizados","Proyecto"],["`.laintas/commands.py`, `loop.py`, `extensions/`","Personalización ejecutable del proyecto (requiere confianza)","Proyecto"]], [["`~/.laintas/config.json`","ランタイム設定","ユーザー"],["`~/.laintas/session.json`","サインイン状態（プライベート）","ユーザー"],["`~/.laintas/policy.json`","グローバルなコマンドとツールのポリシー","ユーザー"],["`~/.laintas/backends.json`","バックエンドプロファイルと認証情報の参照","ユーザー"],["`~/.laintas/mcp.json`","MCP サーバーの定義","ユーザー"],["`~/.laintas/hooks.json`、`hooks.py`","ライフサイクルフック","ユーザー"],["`~/.laintas/skills/`、`extensions/`","ユーザーがインストールしたスキルと拡張機能","ユーザー"],["`~/.laintas/memory/`、`sessions/`、`agents/`","メモリ、セッション、エージェントのデータ","ユーザー"],["`.laintas/cli.prop`","プロジェクト指示","プロジェクト"],["`.laintas/memory.json`、`rules.json`","プロジェクトのメモリとルール","プロジェクト"],["`.laintas/modes.json`","カスタムモード","プロジェクト"],["`.laintas/commands.py`、`loop.py`、`extensions/`","実行可能なプロジェクトカスタマイズ（信頼が必要）","プロジェクト"]], [["`~/.laintas/config.json`","Préférences d'exécution","Utilisateur"],["`~/.laintas/session.json`","État de connexion (privé)","Utilisateur"],["`~/.laintas/policy.json`","Politique globale de commandes et d'outils","Utilisateur"],["`~/.laintas/backends.json`","Profils de backend et références d'identifiants","Utilisateur"],["`~/.laintas/mcp.json`","Définitions des serveurs MCP","Utilisateur"],["`~/.laintas/hooks.json`, `hooks.py`","Hooks de cycle de vie","Utilisateur"],["`~/.laintas/skills/`, `extensions/`","Compétences et extensions installées par l'utilisateur","Utilisateur"],["`~/.laintas/memory/`, `sessions/`, `agents/`","Données de mémoire, de sessions et d'agents","Utilisateur"],["`.laintas/cli.prop`","Instructions du projet","Projet"],["`.laintas/memory.json`, `rules.json`","Mémoire et règles du projet","Projet"],["`.laintas/modes.json`","Modes personnalisés","Projet"],["`.laintas/commands.py`, `loop.py`, `extensions/`","Personnalisation exécutable du projet (confiance requise)","Projet"]], [["`~/.laintas/config.json`","Laufzeiteinstellungen","Benutzer"],["`~/.laintas/session.json`","Anmeldezustand (privat)","Benutzer"],["`~/.laintas/policy.json`","Globale Befehls- und Tool-Richtlinie","Benutzer"],["`~/.laintas/backends.json`","Backend-Profile und Anmeldedaten-Referenzen","Benutzer"],["`~/.laintas/mcp.json`","MCP-Serverdefinitionen","Benutzer"],["`~/.laintas/hooks.json`, `hooks.py`","Lifecycle-Hooks","Benutzer"],["`~/.laintas/skills/`, `extensions/`","Vom Benutzer installierte Skills und Erweiterungen","Benutzer"],["`~/.laintas/memory/`, `sessions/`, `agents/`","Speicher-, Sitzungs- und Agentendaten","Benutzer"],["`.laintas/cli.prop`","Projektanweisungen","Projekt"],["`.laintas/memory.json`, `rules.json`","Projektspeicher und -regeln","Projekt"],["`.laintas/modes.json`","Benutzerdefinierte Modi","Projekt"],["`.laintas/commands.py`, `loop.py`, `extensions/`","Ausführbare Projektanpassung (Vertrauen erforderlich)","Projekt"]]),
          },
          {
            t: 'p', ...L('私有文件和目录以受限权限创建；可执行的项目定制会拒绝符号链接和属主不安全的文件。',
              'Private files and directories are created with restrictive permissions; executable project customisation rejects symlinks and unsafe ownership.', "Los archivos y directorios privados se crean con permisos restrictivos; la personalización ejecutable del proyecto rechaza los enlaces simbólicos y la propiedad insegura.", "プライベートなファイルとディレクトリは制限的な権限で作成されます。実行可能なプロジェクトカスタマイズは、シンボリックリンクと安全でない所有権を拒否します。", "Les fichiers et répertoires privés sont créés avec des permissions restrictives ; la personnalisation exécutable du projet rejette les liens symboliques et les propriétés dangereuses.", "Private Dateien und Verzeichnisse werden mit restriktiven Berechtigungen erstellt; ausführbare Projektanpassung verweigert symbolische Links und unsichere Eigentumsverhältnisse."),
          },
        ],
      },
    ],
  },

  // ────────────────────────────────────────────────────────── extend
  {
    title: L('定制', 'Customise', "Personalizar", "カスタマイズ", "Personnaliser", "Anpassen"),
    sections: [
      {
        id: 'choosing',
        title: L('选择合适的扩展方式', 'Choosing a customisation surface', "Elegir la vía de personalización adecuada", "適切なカスタマイズ手段の選択", "Choisir la bonne voie de personnalisation", "Die richtige Anpassungsfläche wählen"),
        lead: L('优先选能解决问题的最窄的一层：不执行代码的方式不需要信任审批。',
          'Use the narrowest surface that solves the problem — the ones that execute no code need no trust approval.', "Usa la vía más estrecha que resuelva el problema: las que no ejecutan código no necesitan aprobación de confianza.", "問題を解決できる最も狭い手段を使ってください — コードを実行しないものは信頼の承認が不要です。", "Utilisez la voie la plus étroite qui résout le problème — celles qui n'exécutent aucun code n'ont pas besoin d'approbation de confiance.", "Nutzen Sie die engste Fläche, die das Problem löst — diejenigen, die keinen Code ausführen, brauchen keine Vertrauensgenehmigung."),
        blocks: [
          {
            t: 'table',
            head: L(['需求', '推荐方式', '执行代码？'], ['Need', 'Use', 'Runs code?'], ["Necesidad","Usar","¿Ejecuta código?"], ["ニーズ","使用するもの","コードを実行？"], ["Besoin","À utiliser","Exécute du code ?"], ["Bedarf","Verwenden","Führt Code aus?"]),
            rows: L([
              ['改变通用行为', '`/config`', '否'],
              ['给项目加说明', '`.laintas/cli.prop`', '否'],
              ['保存事实或约束', '`/memory`、`/rule`', '否'],
              ['限制某种工作方式的工具', '`.laintas/modes.json`', '否'],
              ['可复用的操作指南', '技能 `SKILL.md`', '否'],
              ['小型项目命令', '`.laintas/commands.py`', '是（需信任）'],
              ['可复用的进程内工具', '技能 `skill.py`', '是（需信任）'],
              ['连接外部工具服务', 'MCP', '子进程（需信任）'],
              ['命令 + 工具 + 生命周期', '[扩展](#extensions)', '是（签名或哈希信任）'],
              ['拦截运行时事件', '钩子', '视情况'],
              ['使用别的推理端点', '后端配置', '远程服务'],
            ], [
              ['Change general behaviour', '`/config`', 'No'],
              ['Add project instructions', '`.laintas/cli.prop`', 'No'],
              ['Keep facts or constraints', '`/memory`, `/rule`', 'No'],
              ['Restrict tools for a way of working', '`.laintas/modes.json`', 'No'],
              ['Reusable guidance', 'Skill `SKILL.md`', 'No'],
              ['A small project command', '`.laintas/commands.py`', 'Yes (trusted)'],
              ['Reusable in-process tools', 'Skill `skill.py`', 'Yes (trusted)'],
              ['An external tool server', 'MCP', 'Child process (trusted)'],
              ['Commands, tools and lifecycle', '[Extension](#extensions)', 'Yes (signature or hash trust)'],
              ['Intercept runtime events', 'Hooks', 'Depends'],
              ['Another inference endpoint', 'Backend profile', 'Remote service'],
            ], [["Cambiar el comportamiento general","`/config`","No"],["Añadir instrucciones del proyecto","`.laintas/cli.prop`","No"],["Guardar datos o restricciones","`/memory`, `/rule`","No"],["Restringir herramientas para una forma de trabajar","`.laintas/modes.json`","No"],["Orientación reutilizable","Skill `SKILL.md`","No"],["Un comando de proyecto pequeño","`.laintas/commands.py`","Sí (con confianza)"],["Herramientas reutilizables en proceso","Skill `skill.py`","Sí (con confianza)"],["Un servidor de herramientas externo","MCP","Proceso hijo (con confianza)"],["Comandos, herramientas y ciclo de vida","[Extensión](#extensions)","Sí (confianza por firma o hash)"],["Interceptar eventos de ejecución","Hooks","Depende"],["Otro endpoint de inferencia","Perfil de backend","Servicio remoto"]], [["一般的な振る舞いを変更","`/config`","いいえ"],["プロジェクト指示を追加","`.laintas/cli.prop`","いいえ"],["事実や制約を保持","`/memory`、`/rule`","いいえ"],["作業方法に応じてツールを制限","`.laintas/modes.json`","いいえ"],["再利用可能なガイダンス","スキル `SKILL.md`","いいえ"],["小さなプロジェクトコマンド","`.laintas/commands.py`","はい（信頼が必要）"],["再利用可能なインプロセスツール","スキル `skill.py`","はい（信頼が必要）"],["外部ツールサーバー","MCP","子プロセス（信頼が必要）"],["コマンド、ツール、ライフサイクル","[拡張機能](#extensions)","はい（署名またはハッシュによる信頼）"],["ランタイムイベントを傍受","フック","場合による"],["別の推論エンドポイント","バックエンドプロファイル","リモートサービス"]], [["Changer le comportement général","`/config`","Non"],["Ajouter des instructions de projet","`.laintas/cli.prop`","Non"],["Conserver des faits ou des contraintes","`/memory`, `/rule`","Non"],["Restreindre les outils pour une façon de travailler","`.laintas/modes.json`","Non"],["Conseils réutilisables","Skill `SKILL.md`","Non"],["Une petite commande de projet","`.laintas/commands.py`","Oui (confiance)"],["Outils en processus réutilisables","Skill `skill.py`","Oui (confiance)"],["Un serveur d'outils externe","MCP","Processus enfant (confiance)"],["Commandes, outils et cycle de vie","[Extension](#extensions)","Oui (confiance par signature ou hash)"],["Intercepter les événements d'exécution","Hooks","Ça dépend"],["Un autre endpoint d'inférence","Profil de backend","Service distant"]], [["Allgemeines Verhalten ändern","`/config`","Nein"],["Projektanweisungen hinzufügen","`.laintas/cli.prop`","Nein"],["Fakten oder Einschränkungen behalten","`/memory`, `/rule`","Nein"],["Tools für eine Arbeitsweise einschränken","`.laintas/modes.json`","Nein"],["Wiederverwendbare Anleitung","Skill `SKILL.md`","Nein"],["Ein kleiner Projektbefehl","`.laintas/commands.py`","Ja (vertraut)"],["Wiederverwendbare In-Prozess-Tools","Skill `skill.py`","Ja (vertraut)"],["Ein externer Tool-Server","MCP","Kindprozess (vertraut)"],["Befehle, Tools und Lebenszyklus","[Erweiterung](#extensions)","Ja (Signatur- oder Hash-Vertrauen)"],["Laufzeitereignisse abfangen","Hooks","Hängt davon ab"],["Ein anderer Inferenz-Endpunkt","Backend-Profil","Remote-Dienst"]]),
          },
        ],
      },
      {
        id: 'skills',
        title: L('技能', 'Skills', "Habilidades", "スキル", "Compétences", "Skills"),
        blocks: [
          {
            t: 'p', ...L('技能是 `~/.laintas/skills/<name>/` 下的一个目录。启动时只索引 `SKILL.md` 的简短头信息；只有技能被用到时才加载完整说明，参考资料按需读取——这样技能再多也不会拖慢启动或挤占上下文。',
              'A skill is a directory under `~/.laintas/skills/<name>/`. Only the short front matter of `SKILL.md` is indexed at startup; the full instructions load when the skill is used, and references load on demand — so many skills cost neither startup time nor context.', "Una habilidad es un directorio en `~/.laintas/skills/<name>/`. Solo el breve front matter de `SKILL.md` se indexa al inicio; las instrucciones completas se cargan cuando se usa la habilidad, y las referencias se cargan bajo demanda, por lo que muchas habilidades no cuestan ni tiempo de inicio ni contexto.", "スキルは `~/.laintas/skills/<name>/` 配下のディレクトリです。起動時にインデックスされるのは `SKILL.md` の短いフロントマターのみで、完全な指示はスキル使用時に読み込まれ、リファレンスは必要に応じて読み込まれます — そのため、多くのスキルがあっても起動時間もコンテキストも消費しません。", "Une compétence est un répertoire sous `~/.laintas/skills/<name>/`. Seul le court front matter de `SKILL.md` est indexé au démarrage ; les instructions complètes se chargent lorsque la compétence est utilisée, et les références à la demande — donc de nombreuses compétences ne coûtent ni temps de démarrage ni contexte.", "Ein Skill ist ein Verzeichnis unter `~/.laintas/skills/<name>/`. Beim Start wird nur das kurze Front Matter von `SKILL.md` indexiert; die vollständigen Anweisungen laden, wenn der Skill genutzt wird, und Referenzen bei Bedarf — so kosten viele Skills weder Startzeit noch Kontext."),
          },
          {
            t: 'code', label: L('目录结构', 'Layout', "Estructura", "レイアウト", "Structure", "Aufbau"), code: `my-skill/
├── SKILL.md          # name, description, version, instructions
├── references/       # loaded only when the skill needs them
├── skill.py          # optional: get_tools()
└── extension.json    # required when skill.py provides tools`,
          },
          {
            t: 'p', ...L('只有 `SKILL.md` 的技能不执行任何代码。带 `skill.py` 的技能提供工具，必须在 `extension.json` 中声明能力并通过哈希信任后才会注册。用户技能会覆盖同名的内置技能。管理命令：`/skill`。',
              'A skill with only `SKILL.md` runs no code. A skill with `skill.py` provides tools; it must declare its capabilities in `extension.json` and pass hash trust before it is registered. A user skill overrides a bundled skill of the same name. Manage skills with `/skill`.', "Una habilidad con solo `SKILL.md` no ejecuta código. Una habilidad con `skill.py` proporciona herramientas; debe declarar sus capacidades en `extension.json` y pasar la confianza por hash antes de registrarse. Una habilidad del usuario prevalece sobre una incluida con el mismo nombre. Gestiona las habilidades con `/skill`.", "`SKILL.md` のみのスキルはコードを実行しません。`skill.py` を持つスキルはツールを提供します；`extension.json` で能力を宣言し、登録前にハッシュ信頼を通過しなければなりません。ユーザースキルは同名の同梱スキルより優先されます。スキルは `/skill` で管理します。", "Une compétence avec seulement `SKILL.md` n'exécute aucun code. Une compétence avec `skill.py` fournit des outils ; elle doit déclarer ses capacités dans `extension.json` et passer la confiance par hash avant d'être enregistrée. Une compétence utilisateur l'emporte sur une compétence intégrée du même nom. Gérez les compétences avec `/skill`.", "Ein Skill nur mit `SKILL.md` führt keinen Code aus. Ein Skill mit `skill.py` stellt Tools bereit; er muss seine Fähigkeiten in `extension.json` deklarieren und vor der Registrierung das Hash-Vertrauen bestehen. Ein Benutzer-Skill überschreibt einen mitgelieferten gleichen Namens. Verwalten Sie Skills mit `/skill`."),
          },
        ],
      },
      {
        id: 'mcp',
        title: L('MCP 服务器', 'MCP servers', "Servidores MCP", "MCP サーバー", "Serveurs MCP", "MCP-Server"),
        blocks: [
          {
            t: 'p', ...L('已经作为独立服务运行的工具，或需要自己依赖环境的工具，适合用 MCP 接入。在 `~/.laintas/mcp.json` 中配置：',
              'MCP suits tools that already run as a separate service or need their own dependency environment. Configure servers in `~/.laintas/mcp.json`:', "MCP es adecuado para herramientas que ya se ejecutan como un servicio independiente o necesitan su propio entorno de dependencias. Configura los servidores en `~/.laintas/mcp.json`:", "MCP は、すでに独立したサービスとして動作しているツールや、独自の依存環境が必要なツールに適しています。サーバーは `~/.laintas/mcp.json` で設定します：", "MCP convient aux outils qui fonctionnent déjà comme un service séparé ou qui ont besoin de leur propre environnement de dépendances. Configurez les serveurs dans `~/.laintas/mcp.json` :", "MCP eignet sich für Tools, die bereits als separater Dienst laufen oder ihre eigene Abhängigkeitsumgebung brauchen. Konfigurieren Sie Server in `~/.laintas/mcp.json`:"),
          },
          {
            t: 'code', label: '~/.laintas/mcp.json', code: `{
  "servers": {
    "example": {
      "command": "/absolute/path/to/example-server",
      "args": ["--stdio"],
      "env": {"EXAMPLE_TOKEN": "..."},
      "cwd": "/absolute/path/to/workspace",
      "enabled": true,
      "call_timeout": 30,
      "capabilities": ["fs.read"]
    }
  }
}`,
          },
          {
            t: 'list', ...L([
              '工具以 `mcp.<server>.<tool>` 的名字出现在统一工具注册表中。',
              '子进程只继承最小环境变量加上你显式配置的变量。',
              '信任绑定在服务器配置的哈希上：修改启动配置后需要重新审阅。',
              '`/mcp list`、`/mcp connect`、`/mcp tools`、`/mcp trust` 管理服务器。',
            ], [
              'Tools appear in the unified registry as `mcp.<server>.<tool>`.',
              'Child processes get a minimal environment plus the variables you configure explicitly.',
              'Trust is bound to the hash of the server configuration: changing how it launches requires a fresh review.',
              'Manage servers with `/mcp list`, `/mcp connect`, `/mcp tools` and `/mcp trust`.',
            ], ["Las herramientas aparecen en el registro unificado como `mcp.<server>.<tool>`.","Los procesos hijo reciben un entorno mínimo más las variables que configures explícitamente.","La confianza está vinculada al hash de la configuración del servidor: cambiar cómo se inicia requiere una nueva revisión.","Gestiona los servidores con `/mcp list`, `/mcp connect`, `/mcp tools` y `/mcp trust`."], ["ツールは統一レジストリに `mcp.<server>.<tool>` として表示されます。","子プロセスには最小限の環境と、明示的に設定した変数が渡されます。","信頼はサーバー設定のハッシュに結びついています：起動方法を変更すると、新たな確認が必要になります。","サーバーは `/mcp list`、`/mcp connect`、`/mcp tools`、`/mcp trust` で管理します。"], ["Les outils apparaissent dans le registre unifié sous la forme `mcp.<server>.<tool>`.","Les processus enfants reçoivent un environnement minimal plus les variables que vous configurez explicitement.","La confiance est liée au hash de la configuration du serveur : changer son mode de lancement requiert un nouvel examen.","Gérez les serveurs avec `/mcp list`, `/mcp connect`, `/mcp tools` et `/mcp trust`."], ["Tools erscheinen in der vereinheitlichten Registry als `mcp.<server>.<tool>`.","Kindprozesse erhalten eine minimale Umgebung plus die Variablen, die Sie ausdrücklich konfigurieren.","Das Vertrauen ist an den Hash der Serverkonfiguration gebunden: Eine Änderung des Startwegs erfordert eine erneute Prüfung.","Verwalten Sie Server mit `/mcp list`, `/mcp connect`, `/mcp tools` und `/mcp trust`."]),
          },
        ],
      },
      {
        id: 'hooks',
        title: L('钩子', 'Hooks', "Hooks", "フック", "Hooks", "Hooks"),
        blocks: [
          {
            t: 'p', ...L('钩子可以观察或拦截运行时事件：命令与工具执行、会话开始与结束、错误、记忆变更等。',
              'Hooks observe or gate runtime events: command and tool execution, session start and end, errors, memory changes and more.', "Los hooks observan o controlan eventos de ejecución: ejecución de comandos y herramientas, inicio y fin de sesión, errores, cambios de memoria y más.", "フックはランタイムイベントを観察または制御します：コマンドとツールの実行、セッションの開始と終了、エラー、メモリの変更など。", "Les hooks observent ou contrôlent les événements d'exécution : exécution de commandes et d'outils, début et fin de session, erreurs, changements de mémoire, et plus encore.", "Hooks beobachten oder steuern Laufzeitereignisse: Befehls- und Tool-Ausführung, Sitzungsbeginn und -ende, Fehler, Speicheränderungen und mehr."),
          },
          {
            t: 'list', ...L([
              '**声明式钩子**（`~/.laintas/hooks.json`）：以参数数组方式运行程序（不经过 Shell），事件 JSON 从标准输入传入，支持条件、超时和 `block_on_failure`。',
              '**Python 钩子**（`~/.laintas/hooks.py`）：进程内回调，能力更强，需要可执行信任。',
            ], [
              '**Declarative hooks** (`~/.laintas/hooks.json`) run a program as an argument vector — no shell — with the event JSON on standard input, and support conditions, timeouts and `block_on_failure`.',
              '**Python hooks** (`~/.laintas/hooks.py`) are in-process callbacks with more power; they require executable trust.',
            ], ["**Hooks declarativos** (`~/.laintas/hooks.json`) ejecutan un programa como vector de argumentos —sin shell— con el JSON del evento en la entrada estándar, y admiten condiciones, tiempos límite y `block_on_failure`.","**Hooks de Python** (`~/.laintas/hooks.py`) son callbacks en proceso con más poder; requieren confianza ejecutable."], ["**宣言的フック**（`~/.laintas/hooks.json`）は、プログラムを引数ベクトルとして — シェルなしで — 実行し、標準入力にイベント JSON を渡します。条件、タイムアウト、`block_on_failure` をサポートします。","**Python フック**（`~/.laintas/hooks.py`）はより強力なインプロセスコールバックです；実行可能信頼が必要です。"], ["**Hooks déclaratifs** (`~/.laintas/hooks.json`) exécutent un programme comme vecteur d'arguments — sans shell — avec le JSON de l'événement sur l'entrée standard, et prennent en charge les conditions, les délais et `block_on_failure`.","**Hooks Python** (`~/.laintas/hooks.py`) sont des callbacks en processus plus puissants ; ils requièrent la confiance exécutable."], ["**Deklarative Hooks** (`~/.laintas/hooks.json`) führen ein Programm als Argumentvektor aus — ohne Shell — mit dem Ereignis-JSON auf der Standardeingabe und unterstützen Bedingungen, Zeitlimits und `block_on_failure`.","**Python-Hooks** (`~/.laintas/hooks.py`) sind In-Prozess-Callbacks mit mehr Macht; sie erfordern ausführbares Vertrauen."]),
          },
          {
            t: 'p', ...L('审计转发、确定性检查用声明式钩子即可；只有事件确实需要本地程序逻辑时才用 Python。配置为阻塞的钩子失败时按「拒绝」处理。管理命令：`/hooks`。',
              'Declarative hooks are enough for audit forwarding and deterministic checks; use Python only when the event genuinely needs local program logic. A hook configured to block fails closed. Manage hooks with `/hooks`.', "Los hooks declarativos bastan para el reenvío de auditoría y las comprobaciones deterministas; usa Python solo cuando el evento realmente necesite lógica de programa local. Un hook configurado para bloquear falla en modo cerrado. Gestiona los hooks con `/hooks`.", "宣言的フックは、監査の転送や決定的なチェックには十分です。イベントが本当にローカルなプログラムロジックを必要とする場合にのみ Python を使用してください。ブロックするよう設定されたフックは、失敗時に閉じた状態（フェイルクローズ）になります。フックは `/hooks` で管理します。", "Les hooks déclaratifs suffisent pour le transfert d'audit et les contrôles déterministes ; n'utilisez Python que lorsque l'événement a vraiment besoin d'une logique de programme locale. Un hook configuré pour bloquer échoue en mode fermé. Gérez les hooks avec `/hooks`.", "Deklarative Hooks genügen für Audit-Weiterleitung und deterministische Prüfungen; nutzen Sie Python nur, wenn das Ereignis wirklich lokale Programmlogik braucht. Ein zum Blockieren konfigurierter Hook schlägt geschlossen fehl. Verwalten Sie Hooks mit `/hooks`."),
          },
        ],
      },
      {
        id: 'backends',
        title: L('后端配置', 'Backends', "Backends", "バックエンド", "Backends", "Backends"),
        lead: L('后端配置（`~/.laintas/backends.json`）把推理端点分成三个信任域，用 `/backend` 管理。',
          'Backend profiles in `~/.laintas/backends.json` divide inference endpoints into three trust domains. Manage them with `/backend`.', "Los perfiles de backend en `~/.laintas/backends.json` dividen los endpoints de inferencia en tres dominios de confianza. Gestiónalos con `/backend`.", "`~/.laintas/backends.json` のバックエンドプロファイルは、推論エンドポイントを 3 つの信頼ドメインに分けます。`/backend` で管理します。", "Les profils de backend dans `~/.laintas/backends.json` divisent les endpoints d'inférence en trois domaines de confiance. Gérez-les avec `/backend`.", "Backend-Profile in `~/.laintas/backends.json` teilen Inferenz-Endpunkte in drei Vertrauensdomänen. Verwalten Sie sie mit `/backend`."),
        blocks: [
          {
            t: 'table',
            head: L(['信任域', '说明'], ['Domain', 'Meaning'], ["Dominio","Significado"], ["ドメイン","意味"], ["Domaine","Signification"], ["Domäne","Bedeutung"]),
            rows: L([
              ['official', '精确匹配的 Laintas 官方地址；可以收到你的 Laintas 会话，按账户计费'],
              ['custom', '你指定的 HTTPS 端点，使用单独的凭据引用（`env:VARIABLE` 或 `keyring:service/user`）；不经过 Laintas 计费'],
              ['local', '本机回环开发端点，不需要认证，也不需要 Laintas 登录'],
            ], [
              ['official', 'Exact Laintas origins; may receive your Laintas session and bills your account'],
              ['custom', 'An HTTPS endpoint you name, with its own credential reference (`env:VARIABLE` or `keyring:service/user`); not billed by Laintas'],
              ['local', 'A loopback development endpoint; no authentication and no Laintas sign-in'],
            ], [["official","Orígenes exactos de Laintas; pueden recibir tu sesión de Laintas y facturan a tu cuenta"],["custom","Un endpoint HTTPS que tú nombras, con su propia referencia de credencial (`env:VARIABLE` o `keyring:service/user`); no lo factura Laintas"],["local","Un endpoint local de desarrollo (loopback); sin autenticación ni inicio de sesión de Laintas"]], [["official","正確な Laintas のオリジン；あなたの Laintas セッションを受け取ることができ、アカウントに請求します"],["custom","あなたが指定する HTTPS エンドポイントで、独自の認証情報参照（`env:VARIABLE` または `keyring:service/user`）を持ちます；Laintas からは請求されません"],["local","ループバックの開発用エンドポイント；認証も Laintas のサインインもありません"]], [["official","Origines Laintas exactes ; peuvent recevoir votre session Laintas et facturent votre compte"],["custom","Un endpoint HTTPS que vous nommez, avec sa propre référence d'identifiant (`env:VARIABLE` ou `keyring:service/user`) ; non facturé par Laintas"],["local","Un endpoint de développement local (loopback) ; pas d'authentification ni de connexion Laintas"]], [["official","Exakte Laintas-Ursprünge; dürfen Ihre Laintas-Sitzung erhalten und rechnen über Ihr Konto ab"],["custom","Ein von Ihnen benannter HTTPS-Endpunkt mit eigener Anmeldedaten-Referenz (`env:VARIABLE` oder `keyring:service/user`); wird nicht von Laintas abgerechnet"],["local","Ein Loopback-Endpunkt für die Entwicklung; keine Authentifizierung und keine Laintas-Anmeldung"]]),
          },
          {
            t: 'list', ...L([
              '自定义端点不能把自己声明为 official。',
              'Laintas 凭据绝不会发往自定义地址，自定义端点的令牌也绝不会发往官方地址；带认证的请求不跟随跨源重定向。',
              '不要把密钥写进 URL 或提交到仓库的文件里。',
            ], [
              'A custom endpoint cannot declare itself official.',
              'Laintas credentials are never sent to a custom host, and a custom token is never sent to an official origin; authenticated requests do not follow cross-origin redirects.',
              'Never put secrets in a URL or in a file you commit.',
            ], ["Un endpoint personalizado no puede declararse oficial.","Las credenciales de Laintas nunca se envían a un host personalizado, y un token personalizado nunca se envía a un origen oficial; las solicitudes autenticadas no siguen redirecciones entre orígenes.","Nunca pongas secretos en una URL ni en un archivo que confirmes (commit)."], ["カスタムエンドポイントが自らを公式と宣言することはできません。","Laintas の認証情報がカスタムホストに送られることは決してなく、カスタムトークンが公式オリジンに送られることも決してありません；認証済みリクエストはクロスオリジンのリダイレクトに従いません。","シークレットを URL やコミットするファイルに入れないでください。"], ["Un endpoint personnalisé ne peut pas se déclarer officiel.","Les identifiants Laintas ne sont jamais envoyés à un hôte personnalisé, et un token personnalisé n'est jamais envoyé à une origine officielle ; les requêtes authentifiées ne suivent pas les redirections entre origines.","Ne mettez jamais de secrets dans une URL ni dans un fichier que vous validez (commit)."], ["Ein eigener Endpunkt kann sich nicht selbst als offiziell deklarieren.","Laintas-Anmeldedaten werden nie an einen eigenen Host gesendet, und ein eigenes Token nie an einen offiziellen Ursprung; authentifizierte Anfragen folgen keinen ursprungsübergreifenden Weiterleitungen.","Legen Sie niemals Geheimnisse in eine URL oder in eine Datei, die Sie committen."]),
          },
        ],
      },
    ],
  },

  // ────────────────────────────────────────────────────────── extensions
  // Kept apart from the core on purpose: nothing in this group ships with the
  // CLI. Each extension is installed separately and its commands appear only
  // after it is. The official list mirrors dist/extensions/official-registry.json.
  {
    title: L('扩展（插件）', 'Extensions (plugins)', "Extensiones (plugins)", "拡張機能（プラグイン）", "Extensions (plugins)", "Erweiterungen (Plugins)"),
    sections: [
      {
        id: 'extensions',
        title: L('扩展与插件市场', 'Extensions and the plugin market', "Extensiones y el mercado de plugins", "拡張機能とプラグインマーケット", "Extensions et le marché de plugins", "Erweiterungen und der Plugin-Markt"),
        lead: L('扩展不属于 CLI 本体：它们需要单独安装，安装后才会出现对应的命令和工具，卸载后随之消失。官方扩展和社区扩展都在 [插件市场](/plugins) 中浏览。',
          'Extensions are not part of the CLI itself: each is installed separately, its commands and tools appear only once it is, and they go away when it is removed. Browse official and community extensions in the [plugin market](/plugins).', "Las extensiones no forman parte de la CLI en sí: cada una se instala por separado, sus comandos y herramientas aparecen solo una vez instalada, y desaparecen cuando se elimina. Explora las extensiones oficiales y de la comunidad en el [mercado de plugins](/plugins).", "拡張機能は CLI 自体の一部ではありません：それぞれ個別にインストールされ、そのコマンドとツールはインストール後にのみ表示され、削除すると消えます。公式およびコミュニティの拡張機能は[プラグインマーケット](/plugins)で閲覧できます。", "Les extensions ne font pas partie de la CLI elle-même : chacune s'installe séparément, ses commandes et outils n'apparaissent qu'une fois installée, et ils disparaissent lorsqu'elle est retirée. Parcourez les extensions officielles et communautaires dans le [marché de plugins](/plugins).", "Erweiterungen sind nicht Teil der CLI selbst: Jede wird separat installiert, ihre Befehle und Tools erscheinen erst nach der Installation und verschwinden beim Entfernen. Durchsuchen Sie offizielle und Community-Erweiterungen im [Plugin-Markt](/plugins)."),
        blocks: [
          {
            t: 'table',
            head: L(['命令', '作用'], ['Command', 'Effect'], ["Comando","Efecto"], ["コマンド","効果"], ["Commande","Effet"], ["Befehl","Wirkung"]),
            rows: L([
              ['`/extensions available [official|community]`', '浏览市场中的扩展'],
              ['`/extensions search <keyword>`', '在官方和社区扩展中搜索'],
              ['`/extensions install <source>`', '安装扩展（来源格式见下表）'],
              ['`/extensions list`', '列出本机已安装的扩展'],
              ['`/extensions info <name>`、`remove <name>`', '查看详情、卸载'],
            ], [
              ['`/extensions available [official|community]`', 'Browse the market'],
              ['`/extensions search <keyword>`', 'Search official and community extensions'],
              ['`/extensions install <source>`', 'Install an extension (source formats below)'],
              ['`/extensions list`', 'List extensions installed on this machine'],
              ['`/extensions info <name>`, `remove <name>`', 'Show details, uninstall'],
            ], [["`/extensions available [official|community]`","Explorar el mercado"],["`/extensions search <keyword>`","Buscar extensiones oficiales y de la comunidad"],["`/extensions install <source>`","Instalar una extensión (formatos de origen a continuación)"],["`/extensions list`","Listar las extensiones instaladas en esta máquina"],["`/extensions info <name>`, `remove <name>`","Mostrar detalles, desinstalar"]], [["`/extensions available [official|community]`","マーケットを閲覧"],["`/extensions search <keyword>`","公式およびコミュニティの拡張機能を検索"],["`/extensions install <source>`","拡張機能をインストール（ソース形式は以下）"],["`/extensions list`","このマシンにインストールされた拡張機能を一覧"],["`/extensions info <name>`、`remove <name>`","詳細表示、アンインストール"]], [["`/extensions available [official|community]`","Parcourir le marché"],["`/extensions search <keyword>`","Rechercher des extensions officielles et communautaires"],["`/extensions install <source>`","Installer une extension (formats de source ci-dessous)"],["`/extensions list`","Lister les extensions installées sur cette machine"],["`/extensions info <name>`, `remove <name>`","Afficher les détails, désinstaller"]], [["`/extensions available [official|community]`","Den Markt durchsuchen"],["`/extensions search <keyword>`","Offizielle und Community-Erweiterungen suchen"],["`/extensions install <source>`","Eine Erweiterung installieren (Quellformate unten)"],["`/extensions list`","Auf diesem Rechner installierte Erweiterungen auflisten"],["`/extensions info <name>`, `remove <name>`","Details anzeigen, deinstallieren"]]),
          },
          { t: 'h', ...L('来源与信任', 'Sources and trust', "Fuentes y confianza", "ソースと信頼", "Sources et confiance", "Quellen und Vertrauen") },
          {
            t: 'table',
            head: L(['来源', '安装命令', '信任机制'], ['Source', 'Install with', 'Trust'], ["Fuente","Instalar con","Confianza"], ["ソース","インストール方法","信頼"], ["Source","Installer avec","Confiance"], ["Quelle","Installieren mit","Vertrauen"]),
            rows: L([
              ['官方', '`/extensions install laintas/<name>`', '官方注册表哈希 + 你的明确批准'],
              ['社区', '`/extensions install @author/<name>`', '不可变的包哈希、每次安装都重新做静态检查和 AI 源码审查、你的明确批准'],
              ['本地', '`/extensions install <path-or-url>`', '内容哈希 + 你的明确批准'],
            ], [
              ['Official', '`/extensions install laintas/<name>`', 'Official registry hash plus your explicit approval'],
              ['Community', '`/extensions install @author/<name>`', 'Immutable package hash, a fresh static check and AI source review on every install, and your explicit approval'],
              ['Local', '`/extensions install <path-or-url>`', 'Content hash plus your explicit approval'],
            ], [["Oficial","`/extensions install laintas/<name>`","Hash del registro oficial más tu aprobación explícita"],["Comunidad","`/extensions install @author/<name>`","Hash inmutable del paquete, una nueva comprobación estática y revisión del código por AI en cada instalación, y tu aprobación explícita"],["Local","`/extensions install <path-or-url>`","Hash del contenido más tu aprobación explícita"]], [["公式","`/extensions install laintas/<name>`","公式レジストリのハッシュと、あなたの明示的な承認"],["コミュニティ","`/extensions install @author/<name>`","不変のパッケージハッシュ、インストールごとの新たな静的チェックと AI によるソースレビュー、そしてあなたの明示的な承認"],["ローカル","`/extensions install <path-or-url>`","コンテンツハッシュと、あなたの明示的な承認"]], [["Officielle","`/extensions install laintas/<name>`","Hash du registre officiel plus votre approbation explicite"],["Communauté","`/extensions install @author/<name>`","Hash immuable du paquet, un nouveau contrôle statique et une revue du code par AI à chaque installation, et votre approbation explicite"],["Locale","`/extensions install <path-or-url>`","Hash du contenu plus votre approbation explicite"]], [["Offiziell","`/extensions install laintas/<name>`","Hash der offiziellen Registry plus Ihre ausdrückliche Genehmigung"],["Community","`/extensions install @author/<name>`","Unveränderlicher Paket-Hash, eine neue statische Prüfung und AI-Quellprüfung bei jeder Installation sowie Ihre ausdrückliche Genehmigung"],["Lokal","`/extensions install <path-or-url>`","Inhalts-Hash plus Ihre ausdrückliche Genehmigung"]]),
          },
          {
            t: 'warn', title: L('社区扩展不是沙箱', 'Community extensions are not sandboxed', "Las extensiones de la comunidad no están en un sandbox", "コミュニティ拡張機能はサンドボックス化されていません", "Les extensions communautaires ne sont pas en bac à sable", "Community-Erweiterungen sind nicht sandboxed"),
            ...L('AI 审查报告只是参考：社区扩展的 Python 代码仍以你的用户权限运行。发现严重问题会阻止安装，扫描失败也会停止安装，但每次安装前请自己确认来源可信。',
              'The AI review is advisory: community Python still runs with your user’s permissions. Critical findings block installation and a failed scan stops it, but confirm you trust the author before every install.', "La revisión por AI es orientativa: el Python de la comunidad sigue ejecutándose con los permisos de tu usuario. Los hallazgos críticos bloquean la instalación y un escaneo fallido la detiene, pero confirma que confías en el autor antes de cada instalación.", "AI レビューは助言的なものです：コミュニティの Python は引き続きあなたのユーザーの権限で実行されます。重大な指摘があるとインストールはブロックされ、スキャンに失敗すると停止しますが、インストールのたびに著者を信頼できるか確認してください。", "La revue par AI est consultative : le Python communautaire s'exécute toujours avec les permissions de votre utilisateur. Les résultats critiques bloquent l'installation et un scan échoué l'arrête, mais vérifiez que vous faites confiance à l'auteur avant chaque installation.", "Die AI-Prüfung ist beratend: Community-Python läuft weiterhin mit den Berechtigungen Ihres Benutzers. Kritische Befunde blockieren die Installation und ein fehlgeschlagener Scan stoppt sie, aber bestätigen Sie vor jeder Installation, dass Sie dem Autor vertrauen."),
          },
        ],
      },
      {
        id: 'official-extensions',
        title: L('官方扩展', 'Official extensions', "Extensiones oficiales", "公式拡張機能", "Extensions officielles", "Offizielle Erweiterungen"),
        lead: L('由 Laintas 维护和发布。其中 `project`、`ai-acc`、`ssh` 随 CLI 默认内置（仍可随时卸载），其余扩展按需使用 `/extensions install` 手动安装。',
          'Maintained and published by Laintas. `project`, `ai-acc` and `ssh` ship bundled with the CLI (and stay removable like any other extension); the rest are installed on demand with `/extensions install`.', "Mantenidas y publicadas por Laintas. `project`, `ai-acc` y `ssh` vienen integradas con la CLI (y pueden desinstalarse como cualquier otra extensión); el resto se instala bajo demanda con `/extensions install`.", "Laintas が保守・公開しています。`project`・`ai-acc`・`ssh` は CLI に同梱されています（他の拡張機能と同様に削除可能）。その他は `/extensions install` で必要に応じてインストールします。", "Maintenues et publiées par Laintas. `project`, `ai-acc` et `ssh` sont livrées avec la CLI (et restent supprimables comme toute extension) ; les autres s'installent à la demande avec `/extensions install`.", "Von Laintas gepflegt und veröffentlicht. `project`, `ai-acc` und `ssh` werden standardmäßig mit der CLI ausgeliefert (und bleiben wie jede andere Erweiterung entfernbar); die übrigen werden bei Bedarf mit `/extensions install` installiert."),
        blocks: [
          {
            t: 'table',
            head: L(['扩展', '命令', '用途'], ['Extension', 'Command', 'What it does'], ["Extensión","Comando","Qué hace"], ["拡張機能","コマンド","機能"], ["Extension","Commande","Ce qu'elle fait"], ["Erweiterung","Befehl","Was sie tut"]),
            rows: L([
              ['`laintas/project`', '`/project`', '项目注册表与依赖图，支持扫描磁盘草拟关系（随 CLI 内置）'],
              ['`laintas/ai-acc`', '`/acc`', '用当前会话模型为代码库生成外部 AI 注释静态阅读站，注释不写入源码（随 CLI 内置）'],
              ['`laintas/ssh`', '`/ssh`', '结合 `/vault` 密码库连接已保存主机，进入远程 CLI、挂接为子终端或打开 Shell（随 CLI 内置）'],
              ['`laintas/ai-pow`', '`/pow`', '为每个 Git 提交记录过程评分和可验证的工作日志'],
              ['`laintas/canvas`', '`/canvas`', '终端里的白板：查看和绘制 `.excalidraw` 画板，也让 Agent 在上面画'],
              ['`laintas/whatsapp`', '`/whatsapp`', '通过 WhatsApp 给 CLI 发任务，执行后回报结果'],
            ], [
              ['`laintas/project`', '`/project`', 'Project registry and dependency graph, with a directory scanner that drafts both from disk (bundled)'],
              ['`laintas/ai-acc`', '`/acc`', 'External AI annotations for a codebase browsed as a static reader site; never modifies source files (bundled)'],
              ['`laintas/ssh`', '`/ssh`', 'Connect to saved hosts with passwords from `/vault` — enter a remote CLI, attach as a child terminal, or open a shell (bundled)'],
              ['`laintas/ai-pow`', '`/pow`', 'A process score and verifiable work journal for every Git commit'],
              ['`laintas/canvas`', '`/canvas`', 'Whiteboards in the terminal: view and draw `.excalidraw` boards, and let the agent draw on them'],
              ['`laintas/whatsapp`', '`/whatsapp`', 'Send the CLI a task over WhatsApp; it runs it and reports back'],
            ], [["`laintas/project`","`/project`","Registro de proyectos y grafo de dependencias con escaneo de directorios (integrada)"],["`laintas/ai-acc`","`/acc`","Anotaciones externas de IA para un código base en un sitio estático sin tocar los archivos fuente (integrada)"],["`laintas/ssh`","`/ssh`","Conectar a hosts guardados usando `/vault`: entrar a la CLI remota, adjuntar subterminal o abrir shell (integrada)"],["`laintas/ai-pow`","`/pow`","Una puntuación de proceso y un diario de trabajo verificable para cada commit de Git"],["`laintas/canvas`","`/canvas`","Pizarras en el terminal: ver y dibujar tableros `.excalidraw`, y dejar que el agente dibuje en ellos"],["`laintas/whatsapp`","`/whatsapp`","Enviar una tarea a la CLI por WhatsApp; la ejecuta e informa de vuelta"]], [["`laintas/project`","`/project`","プロジェクト登録と依存関係グラフ、ディスクからの自動スキャン（同梱）"],["`laintas/ai-acc`","`/acc`","ソースを変更せずにコードベースの外部 AI 注釈リーダーサイトを生成（同梱）"],["`laintas/ssh`","`/ssh`","`/vault` のパスワードで保存済みホストへ接続し、リモート CLI・子ターミナル・シェルを開く（同梱）"],["`laintas/ai-pow`","`/pow`","すべての Git コミットに対するプロセススコアと検証可能な作業ジャーナル"],["`laintas/canvas`","`/canvas`","ターミナル内のホワイトボード：`.excalidraw` ボードを表示・描画し、エージェントにも描かせます"],["`laintas/whatsapp`","`/whatsapp`","WhatsApp 経由で CLI にタスクを送ります；実行して結果を返します"]], [["`laintas/project`","`/project`","Registre de projets et graphe de dépendances avec analyse de répertoires (intégrée)"],["`laintas/ai-acc`","`/acc`","Annotations IA externes pour une base de code en site lecteur statique sans modifier les sources (intégrée)"],["`laintas/ssh`","`/ssh`","Connexion aux hôtes enregistrés via `/vault` : CLI distante, terminal enfant ou shell (intégrée)"],["`laintas/ai-pow`","`/pow`","Un score de processus et un journal de travail vérifiable pour chaque commit Git"],["`laintas/canvas`","`/canvas`","Tableaux blancs dans le terminal : afficher et dessiner des tableaux `.excalidraw`, et laisser l'agent y dessiner"],["`laintas/whatsapp`","`/whatsapp`","Envoyer une tâche à la CLI par WhatsApp ; elle l'exécute et rend compte"]], [["`laintas/project`","`/project`","Projektverzeichnis und Abhängigkeitsgraph mit Verzeichnis-Scanner (integriert)"],["`laintas/ai-acc`","`/acc`","Externe KI-Annotationen als statische Leseseite ohne Änderung der Quelldateien (integriert)"],["`laintas/ssh`","`/ssh`","Verbindung zu gespeicherten Hosts mit `/vault`: Remote-CLI, Unterterminal oder Shell (integriert)"],["`laintas/ai-pow`","`/pow`","Ein Prozess-Score und ein überprüfbares Arbeitsjournal für jeden Git-Commit"],["`laintas/canvas`","`/canvas`","Whiteboards im Terminal: `.excalidraw`-Boards ansehen und zeichnen und den Agenten darauf zeichnen lassen"],["`laintas/whatsapp`","`/whatsapp`","Der CLI eine Aufgabe über WhatsApp senden; sie führt sie aus und meldet sich zurück"]]),
          },
          { t: 'code', label: L('安装示例', 'Example', "Ejemplo", "例", "Exemple", "Beispiel"), code: '/extensions install laintas/canvas\n/canvas' },
          {
            t: 'p', ...L('每个扩展的具体用法，在安装后用 `/help <command>` 查看，或在 [插件市场](/plugins) 的扩展卡片上查看。',
              'For how to use an extension, run `/help <command>` after installing it, or see its card in the [plugin market](/plugins).', "Para saber cómo usar una extensión, ejecuta `/help <command>` después de instalarla, o consulta su tarjeta en el [mercado de plugins](/plugins).", "拡張機能の使い方については、インストール後に `/help <command>` を実行するか、[プラグインマーケット](/plugins) でそのカードをご覧ください。", "Pour savoir comment utiliser une extension, exécutez `/help <command>` après l'avoir installée, ou consultez sa fiche dans le [marché de plugins](/plugins).", "Wie Sie eine Erweiterung nutzen, erfahren Sie nach der Installation mit `/help <command>` oder auf ihrer Karte im [Plugin-Markt](/plugins)."),
          },
        ],
      },
      {
        id: 'writing-extensions',
        title: L('编写与发布扩展', 'Writing and publishing extensions', "Escribir y publicar extensiones", "拡張機能の作成と公開", "Écrire et publier des extensions", "Erweiterungen schreiben und veröffentlichen"),
        lead: L('扩展是最完整的定制单元，可以注册斜杠命令、工具、循环处理器和清理逻辑。',
          'An extension is the broadest customisation unit: it can register slash commands, tools, loop handlers and teardown logic.', "Una extensión es la unidad de personalización más amplia: puede registrar comandos slash, herramientas, controladores de bucle y lógica de cierre.", "拡張機能は最も幅広いカスタマイズ単位です：スラッシュコマンド、ツール、ループハンドラ、ティアダウンロジックを登録できます。", "Une extension est l'unité de personnalisation la plus large : elle peut enregistrer des commandes slash, des outils, des gestionnaires de boucle et une logique de nettoyage.", "Eine Erweiterung ist die breiteste Anpassungseinheit: Sie kann Slash-Befehle, Tools, Loop-Handler und Teardown-Logik registrieren."),
        blocks: [
          {
            t: 'code', label: 'extension.json', code: `{
  "schemaVersion": 2,
  "name": "example",
  "version": "0.1.0",
  "entrypoint": "main.py",
  "description": "Example Laintas extension",
  "author": {"name": "Your Name"},
  "license": "MIT",
  "toolPrefix": "example."
}`,
          },
          {
            t: 'list', ...L([
              '`main.py` 导出 `setup(ctx)`；上下文只提供收窄后的注册与后端调用接口，官方登录凭据不会交给扩展。',
              '`toolPrefix` 必须小写并以点结尾。',
              '项目扩展放在 `.laintas/extensions/<name>/`，全局扩展放在 `~/.laintas/extensions/<name>/`；同名时项目扩展优先。',
              '`/extensions create` 生成脚手架，`/extensions pack` 打包为 `.lext`，`/extensions publish <name>` 发布到社区注册表。社区包不能使用 `laintas` 发布者命名空间。',
              '`/evolve` 可以让 Agent 为当前项目生成、测试并热加载扩展，支持回滚。',
            ], [
              '`main.py` exports `setup(ctx)`; the context offers narrowed registration and backend-call helpers, and official sign-in credentials are never handed to the extension.',
              '`toolPrefix` must be lower-case and end with a dot.',
              'Project extensions live in `.laintas/extensions/<name>/`, global ones in `~/.laintas/extensions/<name>/`; a project extension shadows a global one of the same name.',
              '`/extensions create` scaffolds a package, `/extensions pack` builds a `.lext`, and `/extensions publish <name>` publishes to the community registry. Community packages cannot use the `laintas` publisher namespace.',
              '`/evolve` lets the agent generate, test and hot-load an extension for the current project, with rollback.',
            ], ["`main.py` exporta `setup(ctx)`; el contexto ofrece helpers de registro restringido y de llamadas al backend, y las credenciales oficiales de inicio de sesión nunca se entregan a la extensión.","`toolPrefix` debe estar en minúsculas y terminar con un punto.","Las extensiones de proyecto viven en `.laintas/extensions/<name>/`, las globales en `~/.laintas/extensions/<name>/`; una extensión de proyecto prevalece sobre una global con el mismo nombre.","`/extensions create` crea la estructura de un paquete, `/extensions pack` construye un `.lext`, y `/extensions publish <name>` publica en el registro de la comunidad. Los paquetes de la comunidad no pueden usar el espacio de nombres de editor `laintas`.","`/evolve` permite que el agente genere, pruebe y cargue en caliente una extensión para el proyecto actual, con reversión."], ["`main.py` は `setup(ctx)` をエクスポートします；コンテキストは範囲を絞った登録ヘルパーとバックエンド呼び出しヘルパーを提供し、公式のサインイン認証情報が拡張機能に渡されることは決してありません。","`toolPrefix` は小文字で、末尾にドットが必要です。","プロジェクト拡張機能は `.laintas/extensions/<name>/` に、グローバルなものは `~/.laintas/extensions/<name>/` に置かれます；プロジェクト拡張機能は同名のグローバルなものより優先されます。","`/extensions create` はパッケージの雛形を作成し、`/extensions pack` は `.lext` を構築し、`/extensions publish <name>` はコミュニティレジストリに公開します。コミュニティパッケージは `laintas` の発行者名前空間を使用できません。","`/evolve` により、エージェントは現在のプロジェクト向けの拡張機能を生成、テスト、ホットロードでき、ロールバックも可能です。"], ["`main.py` exporte `setup(ctx)` ; le contexte offre des helpers d'enregistrement restreint et d'appel au backend, et les identifiants officiels de connexion ne sont jamais remis à l'extension.","`toolPrefix` doit être en minuscules et se terminer par un point.","Les extensions de projet vivent dans `.laintas/extensions/<name>/`, les globales dans `~/.laintas/extensions/<name>/` ; une extension de projet l'emporte sur une globale du même nom.","`/extensions create` échafaude un paquet, `/extensions pack` construit un `.lext`, et `/extensions publish <name>` publie dans le registre communautaire. Les paquets communautaires ne peuvent pas utiliser l'espace de noms d'éditeur `laintas`.","`/evolve` permet à l'agent de générer, tester et charger à chaud une extension pour le projet actuel, avec retour arrière."], ["`main.py` exportiert `setup(ctx)`; der Kontext bietet eingeschränkte Registrierungs- und Backend-Aufruf-Helfer, und offizielle Anmeldedaten werden nie an die Erweiterung übergeben.","`toolPrefix` muss klein geschrieben sein und mit einem Punkt enden.","Projekterweiterungen liegen in `.laintas/extensions/<name>/`, globale in `~/.laintas/extensions/<name>/`; eine Projekterweiterung überschattet eine globale gleichen Namens.","`/extensions create` erstellt ein Paketgerüst, `/extensions pack` baut eine `.lext`, und `/extensions publish <name>` veröffentlicht in die Community-Registry. Community-Pakete dürfen den Publisher-Namespace `laintas` nicht nutzen.","`/evolve` lässt den Agenten eine Erweiterung für das aktuelle Projekt erzeugen, testen und heiß laden, mit Rollback."]),
          },
        ],
      },
    ],
  },

  // ────────────────────────────────────────────────────────── connect
  {
    title: L('连接', 'Connect', "Conectar", "接続", "Connecter", "Verbinden"),
    sections: [
      {
        id: 'helpwo',
        title: L('与 Helpwow 一起使用', 'Using it with Helpwow', "Usarlo con Helpwow", "Helpwow と一緒に使う", "L'utiliser avec Helpwow", "Mit Helpwow nutzen"),
        lead: L('[Helpwow](https://helpwow.laintas.com) 是浏览器里的 AI 工作台。CLI 可以把所在的机器作为 Helpwow 的运行环境，也可以在本地直接运行 Helpwow。',
          '[Helpwow](https://helpwow.laintas.com) is an AI workspace in the browser. The CLI can make its machine a runtime environment for Helpwow, or run Helpwow locally.', "[Helpwow](https://helpwow.laintas.com) es un espacio de trabajo de AI en el navegador. La CLI puede convertir su máquina en un entorno de ejecución para Helpwow, o ejecutar Helpwow localmente.", "[Helpwow](https://helpwow.laintas.com) はブラウザ上の AI ワークスペースです。CLI はそのマシンを Helpwow のランタイム環境にしたり、Helpwow をローカルで実行したりできます。", "[Helpwow](https://helpwow.laintas.com) est un espace de travail AI dans le navigateur. La CLI peut faire de sa machine un environnement d'exécution pour Helpwow, ou exécuter Helpwow localement.", "[Helpwow](https://helpwow.laintas.com) ist ein AI-Arbeitsbereich im Browser. Die CLI kann ihren Rechner zu einer Laufzeitumgebung für Helpwow machen oder Helpwow lokal ausführen."),
        blocks: [
          {
            t: 'table',
            head: L(['命令', '作用'], ['Command', 'Effect'], ["Comando","Efecto"], ["コマンド","効果"], ["Commande","Effet"], ["Befehl","Wirkung"]),
            rows: L([
              ['`/helpwo --remote`', '让这台机器上线为 Helpwow 的运行环境：在 helpwow.laintas.com 中可以浏览它的文件、打开终端、让 AI 在这里执行命令'],
              ['`/helpwo`', '在名为 `helpwo` 的子终端里本地运行 Helpwow；当前目录就是它的工作区，登录、数据和对话按目录保存'],
              ['`/helpwo stop`', '关闭 Helpwow 子终端及其中的一切'],
              ['`/shared`', '通过 Laintas 存储与 Helpwow 共享文件（push / pull / list）'],
            ], [
              ['`/helpwo --remote`', 'Bring this machine online as a Helpwow runtime environment: on helpwow.laintas.com you can browse its files, open terminals and let the AI run commands here'],
              ['`/helpwo`', 'Run Helpwow locally in a sub-terminal named `helpwo`; the current folder is its workspace, and sign-in, data and conversation are kept per folder'],
              ['`/helpwo stop`', 'Close the Helpwow sub-terminal and everything in it'],
              ['`/shared`', 'Share files with Helpwow through Laintas storage (push / pull / list)'],
            ], [["`/helpwo --remote`","Poner esta máquina en línea como entorno de ejecución de Helpwow: en helpwow.laintas.com puedes explorar sus archivos, abrir terminales y dejar que la AI ejecute comandos aquí"],["`/helpwo`","Ejecutar Helpwow localmente en un subterminal llamado `helpwo`; la carpeta actual es su espacio de trabajo, y el inicio de sesión, los datos y la conversación se conservan por carpeta"],["`/helpwo stop`","Cerrar el subterminal de Helpwow y todo lo que contiene"],["`/shared`","Compartir archivos con Helpwow a través del almacenamiento de Laintas (push / pull / list)"]], [["`/helpwo --remote`","このマシンを Helpwow のランタイム環境としてオンラインにします：helpwow.laintas.com でそのファイルを閲覧し、ターミナルを開き、AI にここでコマンドを実行させることができます"],["`/helpwo`","Helpwow を `helpwo` という名前のサブターミナルでローカルに実行します；現在のフォルダがそのワークスペースとなり、サインイン、データ、会話はフォルダごとに保持されます"],["`/helpwo stop`","Helpwow のサブターミナルとその中のすべてを閉じます"],["`/shared`","Laintas ストレージを通じて Helpwow とファイルを共有します（push / pull / list）"]], [["`/helpwo --remote`","Mettre cette machine en ligne comme environnement d'exécution Helpwow : sur helpwow.laintas.com, vous pouvez parcourir ses fichiers, ouvrir des terminaux et laisser l'AI y exécuter des commandes"],["`/helpwo`","Exécuter Helpwow localement dans un sous-terminal nommé `helpwo` ; le dossier actuel est son espace de travail, et la connexion, les données et la conversation sont conservés par dossier"],["`/helpwo stop`","Fermer le sous-terminal Helpwow et tout ce qu'il contient"],["`/shared`","Partager des fichiers avec Helpwow via le stockage Laintas (push / pull / list)"]], [["`/helpwo --remote`","Diesen Rechner als Helpwow-Laufzeitumgebung online bringen: Auf helpwow.laintas.com können Sie seine Dateien durchsuchen, Terminals öffnen und die AI hier Befehle ausführen lassen"],["`/helpwo`","Helpwow lokal in einem Sub-Terminal namens `helpwo` ausführen; der aktuelle Ordner ist sein Arbeitsbereich, und Anmeldung, Daten und Konversation werden pro Ordner aufbewahrt"],["`/helpwo stop`","Das Helpwow-Sub-Terminal und alles darin schließen"],["`/shared`","Dateien über den Laintas-Speicher mit Helpwow teilen (push / pull / list)"]]),
          },
          {
            t: 'p', ...L('远程模式下，文件内容通过点对点连接直接在浏览器和这台机器之间传输，不经过 Helpwow 服务器。Helpwow 侧的用法见 [Helpwow 文档](https://helpwow.laintas.com/docs/#environments)。',
              'In remote mode, file contents travel peer-to-peer between the browser and this machine, not through Helpwow’s servers. For the Helpwow side, see the [Helpwow docs](https://helpwow.laintas.com/docs/#environments).', "En modo remoto, el contenido de los archivos viaja de igual a igual entre el navegador y esta máquina, no a través de los servidores de Helpwow. Para el lado de Helpwow, consulta la [documentación de Helpwow](https://helpwow.laintas.com/docs/#environments).", "リモートモードでは、ファイルの内容は Helpwow のサーバーを経由せず、ブラウザとこのマシンの間でピアツーピアでやり取りされます。Helpwow 側については、[Helpwow のドキュメント](https://helpwow.laintas.com/docs/#environments) をご覧ください。", "En mode distant, le contenu des fichiers voyage en pair à pair entre le navigateur et cette machine, et non via les serveurs de Helpwow. Pour le côté Helpwow, voir la [documentation Helpwow](https://helpwow.laintas.com/docs/#environments).", "Im Remote-Modus reisen Dateiinhalte peer-to-peer zwischen dem Browser und diesem Rechner, nicht über die Server von Helpwow. Für die Helpwow-Seite siehe die [Helpwow-Dokumentation](https://helpwow.laintas.com/docs/#environments)."),
          },
        ],
      },
      {
        id: 'apps',
        title: L('托管应用', 'Hosted applications', "Aplicaciones alojadas", "ホスト型アプリケーション", "Applications hébergées", "Gehostete Anwendungen"),
        blocks: [
          {
            t: 'p', ...L('`/app` 在独立的子终端里运行一个已登记的应用，并给它配一个专属 Agent。官方应用在 [应用市场](/apps) 中浏览，用 `/app install laintas/<name>` 安装：包解压到 `~/.laintas/app-packages/<name>/`，清单写入 `~/.laintas/apps/<name>.json`。你也可以继续手工把清单放到 `~/.laintas/apps/*.json` 或 `./.laintas/apps/*.json`。非内置应用在启动前必须用 `/app trust <name>` 信任，清单一改就要重新信任。安装本身不会授予信任。',
              '`/app` runs a registered application in its own sub-terminal with a dedicated agent. Browse official apps in the [app market](/apps) and install with `/app install laintas/<name>`: the package unpacks into `~/.laintas/app-packages/<name>/` and the manifest is written to `~/.laintas/apps/<name>.json`. You can still place a manifest yourself in `~/.laintas/apps/*.json` or `./.laintas/apps/*.json`. A non-builtin app must be trusted with `/app trust <name>` before it starts, and again after it changes. Installation does not grant trust.', "`/app` ejecuta una aplicación registrada en su propio subterminal con un agente dedicado. Explora las aplicaciones oficiales en el [mercado de aplicaciones](/apps) e instálalas con `/app install laintas/<name>`: el paquete se descomprime en `~/.laintas/app-packages/<name>/` y el manifiesto se escribe en `~/.laintas/apps/<name>.json`. También puedes colocar un manifiesto tú mismo en `~/.laintas/apps/*.json` o `./.laintas/apps/*.json`. Una aplicación no integrada debe recibir confianza con `/app trust <name>` antes de iniciarse, y de nuevo después de que cambie. La instalación no concede confianza.", "`/app` は、登録されたアプリケーションを専用エージェントとともに独自のサブターミナルで実行します。公式アプリは[アプリマーケット](/apps)で閲覧し、`/app install laintas/<name>` でインストールします：パッケージは `~/.laintas/app-packages/<name>/` に展開され、マニフェストは `~/.laintas/apps/<name>.json` に書き込まれます。マニフェストを自分で `~/.laintas/apps/*.json` または `./.laintas/apps/*.json` に置くこともできます。組み込みでないアプリは、開始前に `/app trust <name>` で信頼しなければならず、変更後も再度信頼が必要です。インストールしても信頼は付与されません。", "`/app` exécute une application enregistrée dans son propre sous-terminal avec un agent dédié. Parcourez les applications officielles dans le [marché d'applications](/apps) et installez-les avec `/app install laintas/<name>` : le paquet se décompresse dans `~/.laintas/app-packages/<name>/` et le manifeste est écrit dans `~/.laintas/apps/<name>.json`. Vous pouvez aussi placer vous-même un manifeste dans `~/.laintas/apps/*.json` ou `./.laintas/apps/*.json`. Une application non intégrée doit être approuvée avec `/app trust <name>` avant de démarrer, et à nouveau après modification. L'installation n'accorde pas la confiance.", "`/app` führt eine registrierte Anwendung in ihrem eigenen Sub-Terminal mit einem dedizierten Agenten aus. Durchsuchen Sie offizielle Apps im [App-Markt](/apps) und installieren Sie sie mit `/app install laintas/<name>`: Das Paket entpackt sich nach `~/.laintas/app-packages/<name>/` und das Manifest wird nach `~/.laintas/apps/<name>.json` geschrieben. Sie können ein Manifest auch selbst in `~/.laintas/apps/*.json` oder `./.laintas/apps/*.json` ablegen. Eine nicht eingebaute App muss vor dem Start mit `/app trust <name>` vertraut werden, und erneut, nachdem sie sich geändert hat. Die Installation gewährt kein Vertrauen."),
          },
          {
            t: 'table',
            head: L(['命令', '作用'], ['Command', 'Effect'], ["Comando","Efecto"], ["コマンド","効果"], ["Commande","Effet"], ["Befehl","Wirkung"]),
            rows: L([
              ['`/app available [official|community]`', '浏览市场中的应用'],
              ['`/app search <keyword>`', '在官方（以及将来的社区）应用中搜索'],
              ['`/app install laintas/<name>`', '从官方市场安装；也可使用路径、URL 或 `.lapp`'],
              ['`/app remove <name>`', '卸载市场安装的应用及其用户清单'],
              ['`/app trust <name>`、`start`、`stop`、`revoke`', '信任、启动、停止、撤销信任'],
            ], [
              ['`/app available [official|community]`', 'Browse the market'],
              ['`/app search <keyword>`', 'Search official (and, later, community) apps'],
              ['`/app install laintas/<name>`', 'Install from the official market; a path, URL, or `.lapp` also works'],
              ['`/app remove <name>`', 'Uninstall a market-installed app and its user manifest'],
              ['`/app trust <name>`, `start`, `stop`, `revoke`', 'Trust, start, stop, or revoke trust'],
            ], [["`/app available [official|community]`","Explorar el mercado"],["`/app search <keyword>`","Buscar aplicaciones oficiales (y, más adelante, de la comunidad)"],["`/app install laintas/<name>`","Instalar desde el mercado oficial; también funciona una ruta, una URL o un `.lapp`"],["`/app remove <name>`","Desinstalar una aplicación instalada desde el mercado y su manifiesto de usuario"],["`/app trust <name>`, `start`, `stop`, `revoke`","Confiar, iniciar, detener o revocar la confianza"]], [["`/app available [official|community]`","マーケットを閲覧"],["`/app search <keyword>`","公式（および後にはコミュニティの）アプリを検索"],["`/app install laintas/<name>`","公式マーケットからインストール；パス、URL、`.lapp` も使用できます"],["`/app remove <name>`","マーケットからインストールしたアプリとそのユーザーマニフェストをアンインストール"],["`/app trust <name>`、`start`、`stop`、`revoke`","信頼、開始、停止、または信頼の取り消し"]], [["`/app available [official|community]`","Parcourir le marché"],["`/app search <keyword>`","Rechercher des applications officielles (et, plus tard, communautaires)"],["`/app install laintas/<name>`","Installer depuis le marché officiel ; un chemin, une URL ou un `.lapp` fonctionne aussi"],["`/app remove <name>`","Désinstaller une application installée depuis le marché et son manifeste utilisateur"],["`/app trust <name>`, `start`, `stop`, `revoke`","Approuver, démarrer, arrêter ou révoquer la confiance"]], [["`/app available [official|community]`","Den Markt durchsuchen"],["`/app search <keyword>`","Offizielle (und später Community-) Apps suchen"],["`/app install laintas/<name>`","Aus dem offiziellen Markt installieren; ein Pfad, eine URL oder eine `.lapp` geht auch"],["`/app remove <name>`","Eine aus dem Markt installierte App und ihr Benutzermanifest deinstallieren"],["`/app trust <name>`, `start`, `stop`, `revoke`","Vertrauen, starten, stoppen oder Vertrauen entziehen"]]),
          },
          {
            t: 'code', label: L('安装示例', 'Example', "Ejemplo", "例", "Exemple", "Beispiel"), code: '/app install laintas/com\n/app trust com\n/app start com',
          },
          {
            t: 'code', label: L('应用清单', 'Manifest', "Manifiesto", "マニフェスト", "Manifeste", "Manifest"), code: `{"name": "notes", "description": "…", "command": "node server.js",
 "app_url": "http://127.0.0.1:3000",
 "prompt": "What this app's agent is for.", "persistence": "none", "port": 8123,
 "session_tools": ["shell.exec"], "auto_approve": false,
 "max_sessions": 10, "session_idle_minutes": 30}`,
          },
          {
            t: 'p', ...L('应用可以为它的每个用户申请一个隔离会话（独立的子终端和 Agent）。CLI 只提供隔离；用户、计费和协议由应用自己负责。',
              'An application can ask for an isolated session per user — its own sub-terminal and agent. The CLI provides the isolation; users, billing and protocol are the application’s to define.', "Una aplicación puede pedir una sesión aislada por usuario: su propio subterminal y agente. La CLI proporciona el aislamiento; los usuarios, la facturación y el protocolo los define la aplicación.", "アプリケーションは、ユーザーごとに分離されたセッション — 独自のサブターミナルとエージェント — を要求できます。CLI が分離を提供します；ユーザー、請求、プロトコルはアプリケーションが定義します。", "Une application peut demander une session isolée par utilisateur — son propre sous-terminal et son agent. La CLI fournit l'isolation ; les utilisateurs, la facturation et le protocole sont à définir par l'application.", "Eine Anwendung kann eine isolierte Sitzung pro Benutzer verlangen — ihr eigenes Sub-Terminal und ihren Agenten. Die CLI stellt die Isolation bereit; Benutzer, Abrechnung und Protokoll definiert die Anwendung."),
          },
          {
            t: 'warn', title: L('隔离的边界', 'Where isolation ends', "Dónde termina el aislamiento", "分離の限界", "Où s'arrête l'isolation", "Wo die Isolation endet"),
            ...L('所有会话都以运行 CLI 的操作系统用户身份执行。独立的 home 目录只能防止 Agent 互相加载数据，不能阻止 Shell 命令读取别的目录。面向不受信任的用户并开放 `shell.exec` 时，请在容器或专用账户中运行 CLI。',
              'Every session runs as the operating-system user running the CLI. Separate homes keep agents from loading each other’s data; they do not stop a shell command from reading another folder. If end users are untrusted and have `shell.exec`, run the CLI in a container or under a dedicated account.', "Cada sesión se ejecuta como el usuario del sistema operativo que ejecuta la CLI. Los hogares separados impiden que los agentes carguen los datos de otros; no impiden que un comando de shell lea otra carpeta. Si los usuarios finales no son de confianza y tienen `shell.exec`, ejecuta la CLI en un contenedor o bajo una cuenta dedicada.", "すべてのセッションは、CLI を実行しているオペレーティングシステムのユーザーとして実行されます。ホームを分けることで、エージェントが互いのデータを読み込むことは防げますが、シェルコマンドが別のフォルダを読むことは止められません。エンドユーザーが信頼できず、`shell.exec` を持っている場合は、CLI をコンテナ内または専用アカウントで実行してください。", "Chaque session s'exécute comme l'utilisateur du système d'exploitation qui fait tourner la CLI. Des dossiers personnels séparés empêchent les agents de charger les données les uns des autres ; ils n'empêchent pas une commande shell de lire un autre dossier. Si les utilisateurs finaux ne sont pas fiables et disposent de `shell.exec`, exécutez la CLI dans un conteneur ou sous un compte dédié.", "Jede Sitzung läuft als der Betriebssystem-Benutzer, der die CLI ausführt. Getrennte Home-Verzeichnisse hindern Agenten daran, die Daten der anderen zu laden; sie hindern einen Shell-Befehl nicht daran, einen anderen Ordner zu lesen. Wenn Endbenutzer nicht vertrauenswürdig sind und `shell.exec` haben, führen Sie die CLI in einem Container oder unter einem dedizierten Konto aus."),
          },
        ],
      },
    ],
  },

  // ────────────────────────────────────────────────────────── reference
  {
    title: L('参考', 'Reference', "Referencia", "リファレンス", "Référence", "Referenz"),
    sections: [
      {
        id: 'commands',
        title: L('命令一览', 'Command reference', "Referencia de comandos", "コマンドリファレンス", "Référence des commandes", "Befehlsreferenz"),
        lead: L('以下是 CLI 本体的命令。`/help` 会列出你所安装版本的完整命令，包括已安装扩展的命令（扩展命令见 [官方扩展](#official-extensions)）；`/help <command>` 显示某个命令的用法。',
          'These are the CLI’s built-in commands. `/help` lists everything in your installed version, including commands from installed extensions (see [Official extensions](#official-extensions)); `/help <command>` shows one command’s usage.', "Estos son los comandos integrados de la CLI. `/help` lista todo lo de tu versión instalada, incluidos los comandos de las extensiones instaladas (ver [Extensiones oficiales](#official-extensions)); `/help <command>` muestra el uso de un comando.", "これらは CLI の組み込みコマンドです。`/help` はインストールされているバージョンのすべてを一覧します。インストールされた拡張機能のコマンドも含まれます（[公式拡張機能](#official-extensions) を参照）；`/help <command>` は 1 つのコマンドの使い方を表示します。", "Voici les commandes intégrées de la CLI. `/help` liste tout ce qui se trouve dans votre version installée, y compris les commandes des extensions installées (voir [Extensions officielles](#official-extensions)) ; `/help <command>` affiche l'usage d'une commande.", "Dies sind die integrierten Befehle der CLI. `/help` listet alles in Ihrer installierten Version auf, einschließlich der Befehle installierter Erweiterungen (siehe [Offizielle Erweiterungen](#official-extensions)); `/help <command>` zeigt die Verwendung eines Befehls."),
        blocks: [
          { t: 'h', id: 'basics', ...L('基础', 'Basics', "Conceptos básicos", "基本", "Bases", "Grundlagen") },
          {
            t: 'table', head: L(['命令', '说明'], ['Command', 'Description'], ["Comando","Descripción"], ["コマンド","説明"], ["Commande","Description"], ["Befehl","Beschreibung"]),
            rows: L([
              ['`/help [command]`', '命令帮助'],
              ['`/cwd`', '显示工作目录'],
              ['`/fg`', '回到用 `Ctrl+]` 转入后台的命令'],
              ['`/messages`', '阅读 Laintas 站内消息（别名 `/msg`）'],
              ['`/scan`', '列出 PATH 上面向用户的命令'],
              ['`/img <path> [question]`', '读取图片：提问或转写文字'],
            ], [
              ['`/help [command]`', 'Command help'],
              ['`/cwd`', 'Show the working directory'],
              ['`/fg`', 'Return to a command detached with `Ctrl+]`'],
              ['`/messages`', 'Read your Laintas inbox (alias `/msg`)'],
              ['`/scan`', 'List user-facing commands on PATH'],
              ['`/img <path> [question]`', 'Read an image: ask about it or transcribe it'],
            ], [["`/help [command]`","Ayuda de comandos"],["`/cwd`","Mostrar el directorio de trabajo"],["`/fg`","Volver a un comando desacoplado con `Ctrl+]`"],["`/messages`","Leer tu bandeja de entrada de Laintas (alias `/msg`)"],["`/scan`","Listar los comandos orientados al usuario en el PATH"],["`/img <path> [question]`","Leer una imagen: preguntar sobre ella o transcribirla"]], [["`/help [command]`","コマンドヘルプ"],["`/cwd`","作業ディレクトリを表示"],["`/fg`","`Ctrl+]` で切り離したコマンドに戻る"],["`/messages`","Laintas の受信箱を読む（エイリアス `/msg`）"],["`/scan`","PATH 上のユーザー向けコマンドを一覧"],["`/img <path> [question]`","画像を読みます：質問するか、文字起こしします"]], [["`/help [command]`","Aide des commandes"],["`/cwd`","Afficher le répertoire de travail"],["`/fg`","Revenir à une commande détachée avec `Ctrl+]`"],["`/messages`","Lire votre boîte de réception Laintas (alias `/msg`)"],["`/scan`","Lister les commandes destinées à l'utilisateur dans le PATH"],["`/img <path> [question]`","Lire une image : poser une question à son sujet ou la transcrire"]], [["`/help [command]`","Befehlshilfe"],["`/cwd`","Das Arbeitsverzeichnis anzeigen"],["`/fg`","Zu einem mit `Ctrl+]` abgelösten Befehl zurückkehren"],["`/messages`","Ihr Laintas-Postfach lesen (Alias `/msg`)"],["`/scan`","Benutzerbefehle im PATH auflisten"],["`/img <path> [question]`","Ein Bild lesen: dazu fragen oder es transkribieren"]]),
          },
          { t: 'h', id: 'account-session', ...L('账户与会话', 'Account and session', "Cuenta y sesión", "アカウントとセッション", "Compte et session", "Konto und Sitzung") },
          {
            t: 'table', head: L(['命令', '说明'], ['Command', 'Description'], ["Comando","Descripción"], ["コマンド","説明"], ["Commande","Description"], ["Befehl","Beschreibung"]),
            rows: L([
              ['`/login`', '重新登录'],
              ['`/usage`', 'AI 用量：本地 token 统计 + Laintas 账户用量；`buy` 购买积分加油包或存储'],
              ['`/resume`、`/fork`、`/new`', '切换、分支、新建会话'],
              ['`/quit`、`/exit`', '退出（保留登录）/ 退出登录并退出'],
              ['`/back`', '从子终端脱离'],
              ['`/v`', '版本与更新'],
              ['`/vault`', '本地加密密码库与云同步'],
              ['`/training`', '训练数据共享（云端）与本地采集的开关'],
              ['`/extensions`', '安装、管理和发布扩展'],
            ], [
              ['`/login`', 'Sign in again'],
              ['`/usage`', 'AI usage: local token stats plus your Laintas usage; `buy` buys calls or storage'],
              ['`/resume`, `/fork`, `/new`', 'Switch, branch or start sessions'],
              ['`/quit`, `/exit`', 'Exit keeping the session / sign out and exit'],
              ['`/back`', 'Detach from a sub-terminal'],
              ['`/v`', 'Version and updates'],
              ['`/vault`', 'Local encrypted vault & cloud sync'],
              ['`/training`', 'Training-data sharing (cloud) and local capture'],
              ['`/extensions`', 'Install, manage and publish extensions'],
            ], [["`/login`","Iniciar sesión de nuevo"],["`/usage`","Uso de AI: estadísticas locales de tokens más tu uso de Laintas; `buy` compra llamadas o almacenamiento"],["`/resume`, `/fork`, `/new`","Cambiar, ramificar o iniciar sesiones"],["`/quit`, `/exit`","Salir conservando la sesión / cerrar sesión y salir"],["`/back`","Desacoplarse de un subterminal"],["`/v`","Versión y actualizaciones"],["`/vault`","Bóveda cifrada local y sincronización en la nube"],["`/training`","Compartir datos de entrenamiento (nube) y captura local"],["`/extensions`","Instalar, gestionar y publicar extensiones"]], [["`/login`","再度サインイン"],["`/usage`","AI の使用量：ローカルのトークン統計と Laintas の使用量；`buy` で呼び出しまたはストレージを購入"],["`/resume`、`/fork`、`/new`","セッションの切り替え、分岐、開始"],["`/quit`、`/exit`","セッションを保持して終了 / サインアウトして終了"],["`/back`","サブターミナルから切り離す"],["`/v`","バージョンとアップデート"],["`/vault`","ローカル暗号化保管庫とクラウド同期"],["`/training`","学習データの共有（クラウド）とローカルキャプチャ"],["`/extensions`","拡張機能のインストール、管理、公開"]], [["`/login`","Se reconnecter"],["`/usage`","Utilisation AI : statistiques locales de tokens plus votre utilisation Laintas ; `buy` achète des appels ou du stockage"],["`/resume`, `/fork`, `/new`","Changer, ramifier ou démarrer des sessions"],["`/quit`, `/exit`","Quitter en gardant la session / se déconnecter et quitter"],["`/back`","Se détacher d'un sous-terminal"],["`/v`","Version et mises à jour"],["`/vault`","Coffre-fort local chiffré et synchronisation cloud"],["`/training`","Partage des données d'entraînement (cloud) et capture locale"],["`/extensions`","Installer, gérer et publier des extensions"]], [["`/login`","Erneut anmelden"],["`/usage`","AI-Nutzung: lokale Token-Statistiken plus Ihre Laintas-Nutzung; `buy` kauft Aufrufe oder Speicher"],["`/resume`, `/fork`, `/new`","Sitzungen wechseln, verzweigen oder starten"],["`/quit`, `/exit`","Beenden mit Sitzungserhalt / abmelden und beenden"],["`/back`","Von einem Sub-Terminal ablösen"],["`/v`","Version und Aktualisierungen"],["`/vault`","Lokaler verschlüsselter Tresor & Cloud-Sync"],["`/training`","Teilen von Trainingsdaten (Cloud) und lokale Erfassung"],["`/extensions`","Erweiterungen installieren, verwalten und veröffentlichen"]]),
          },
          { t: 'h', id: 'agents-terminals', ...L('Agent 与终端', 'Agents and terminals', "Agentes y terminales", "エージェントとターミナル", "Agents et terminaux", "Agenten und Terminals") },
          {
            t: 'table', head: L(['命令', '说明'], ['Command', 'Description'], ["Comando","Descripción"], ["コマンド","説明"], ["Commande","Description"], ["Befehl","Beschreibung"]),
            rows: L([
              ['`/name [new-name]`', '查看或设置当前 Agent 名称'],
              ['`/hire`、`/agent`、`/agents`', '雇佣、切换、总览 Agent'],
              ['`/spawn`、`/tell`、`/abort`', '派生子 Agent、发消息、中止'],
              ['`/station`', 'Agent 与终端管理器（别名 `/st`）'],
              ['`/term`、`/send`、`/terminate`', '终端的创建、输入、关闭（`/t` 打开终端浏览器）'],
              ['`/helpwo`、`/app`、`/shared`', 'Helpwow、托管应用、共享文件'],
              ['`/handoff`', '把工作以文件形式交接给下一个人'],
            ], [
              ['`/name [new-name]`', 'Show or set the current agent’s name'],
              ['`/hire`, `/agent`, `/agents`', 'Hire, switch to, and overview agents'],
              ['`/spawn`, `/tell`, `/abort`', 'Spawn a sub-agent, message one, abort one'],
              ['`/station`', 'Agent and terminal manager (alias `/st`)'],
              ['`/term`, `/send`, `/terminate`', 'Create, feed and close terminals (`/t` opens the terminal browser)'],
              ['`/helpwo`, `/app`, `/shared`', 'Helpwow, hosted applications, shared files'],
              ['`/handoff`', 'Hand work to the next person as a file'],
            ], [["`/name [new-name]`","Mostrar o establecer el nombre del agente actual"],["`/hire`, `/agent`, `/agents`","Contratar agentes, cambiar a ellos y ver su resumen"],["`/spawn`, `/tell`, `/abort`","Crear un subagente, enviarle un mensaje, abortar uno"],["`/station`","Gestor de agentes y terminales (alias `/st`)"],["`/term`, `/send`, `/terminate`","Crear, alimentar y cerrar terminales (`/t` abre el explorador de terminales)"],["`/helpwo`, `/app`, `/shared`","Helpwow, aplicaciones alojadas, archivos compartidos"],["`/handoff`","Entregar el trabajo a la siguiente persona como un archivo"]], [["`/name [new-name]`","現在のエージェントの名前を表示または設定"],["`/hire`、`/agent`、`/agents`","エージェントの雇用、切り替え、概要"],["`/spawn`、`/tell`、`/abort`","サブエージェントの生成、メッセージ送信、中止"],["`/station`","エージェントとターミナルのマネージャ（エイリアス `/st`）"],["`/term`、`/send`、`/terminate`","ターミナルの作成、入力、終了（`/t` はターミナルブラウザを開きます）"],["`/helpwo`、`/app`、`/shared`","Helpwow、ホスト型アプリケーション、共有ファイル"],["`/handoff`","作業をファイルとして次の担当者に引き継ぐ"]], [["`/name [new-name]`","Afficher ou définir le nom de l'agent actuel"],["`/hire`, `/agent`, `/agents`","Embaucher des agents, basculer vers eux, vue d'ensemble"],["`/spawn`, `/tell`, `/abort`","Créer un sous-agent, lui envoyer un message, en interrompre un"],["`/station`","Gestionnaire d'agents et de terminaux (alias `/st`)"],["`/term`, `/send`, `/terminate`","Créer, alimenter et fermer des terminaux (`/t` ouvre l'explorateur de terminaux)"],["`/helpwo`, `/app`, `/shared`","Helpwow, applications hébergées, fichiers partagés"],["`/handoff`","Transmettre le travail à la personne suivante sous forme de fichier"]], [["`/name [new-name]`","Den Namen des aktuellen Agenten anzeigen oder setzen"],["`/hire`, `/agent`, `/agents`","Agenten einstellen, zu ihnen wechseln, Übersicht"],["`/spawn`, `/tell`, `/abort`","Einen Sub-Agenten erzeugen, einem eine Nachricht senden, einen abbrechen"],["`/station`","Agenten- und Terminal-Manager (Alias `/st`)"],["`/term`, `/send`, `/terminate`","Terminals erstellen, füttern und schließen (`/t` öffnet den Terminal-Browser)"],["`/helpwo`, `/app`, `/shared`","Helpwow, gehostete Anwendungen, geteilte Dateien"],["`/handoff`","Arbeit als Datei an die nächste Person übergeben"]]),
          },
          { t: 'h', id: 'planning-tasks', ...L('计划与任务', 'Planning and tasks', "Planificación y tareas", "計画とタスク", "Planification et tâches", "Planung und Aufgaben") },
          {
            t: 'table', head: L(['命令', '说明'], ['Command', 'Description'], ["Comando","Descripción"], ["コマンド","説明"], ["Commande","Description"], ["Befehl","Beschreibung"]),
            rows: L([
              ['`/mode`、`/plan`', '模式、计划'],
              ['`/task`、`/retask`、`/work`', '任务清单、交给你的待办、工作图'],
              ['`/workflow`、`/hwo`、`/hwg`', '多阶段工作流、编排、图工作流'],
              ['`/prompt`', 'Prompt Lab：测试过的提示词覆盖层'],
              ['`/evolve`', '生成、测试、热加载项目扩展'],
            ], [
              ['`/mode`, `/plan`', 'Modes and plans'],
              ['`/task`, `/retask`, `/work`', 'Task list, work handed to you, work graph'],
              ['`/workflow`, `/hwo`, `/hwg`', 'Multi-phase workflows, orchestration, graph workflows'],
              ['`/prompt`', 'Prompt Lab: tested prompt overlays'],
              ['`/evolve`', 'Generate, test and hot-load project extensions'],
            ], [["`/mode`, `/plan`","Modos y planes"],["`/task`, `/retask`, `/work`","Lista de tareas, trabajo entregado a ti, grafo de trabajo"],["`/workflow`, `/hwo`, `/hwg`","Flujos de trabajo multifase, orquestación, flujos gráficos"],["`/prompt`","Prompt Lab: superposiciones de prompts probadas"],["`/evolve`","Generar, probar y cargar en caliente extensiones de proyecto"]], [["`/mode`、`/plan`","モードとプラン"],["`/task`、`/retask`、`/work`","タスクリスト、あなたに渡された作業、ワークグラフ"],["`/workflow`、`/hwo`、`/hwg`","多段階ワークフロー、オーケストレーション、グラフワークフロー"],["`/prompt`","Prompt Lab：テスト済みのプロンプトオーバーレイ"],["`/evolve`","プロジェクト拡張機能の生成、テスト、ホットロード"]], [["`/mode`, `/plan`","Modes et plans"],["`/task`, `/retask`, `/work`","Liste des tâches, travail qui vous a été confié, graphe de travail"],["`/workflow`, `/hwo`, `/hwg`","Flux de travail multiphases, orchestration, flux graphiques"],["`/prompt`","Prompt Lab : superpositions de prompts testées"],["`/evolve`","Générer, tester et charger à chaud des extensions de projet"]], [["`/mode`, `/plan`","Modi und Pläne"],["`/task`, `/retask`, `/work`","Aufgabenliste, an Sie übergebene Arbeit, Arbeitsgraph"],["`/workflow`, `/hwo`, `/hwg`","Mehrphasige Workflows, Orchestrierung, Graph-Workflows"],["`/prompt`","Prompt Lab: getestete Prompt-Overlays"],["`/evolve`","Projekterweiterungen erzeugen, testen und heiß laden"]]),
          },
          { t: 'h', id: 'config-tools', ...L('配置与工具', 'Configuration and tools', "Configuración y herramientas", "設定とツール", "Configuration et outils", "Konfiguration und Tools") },
          {
            t: 'table', head: L(['命令', '说明'], ['Command', 'Description'], ["Comando","Descripción"], ["コマンド","説明"], ["Commande","Description"], ["Befehl","Beschreibung"]),
            rows: L([
              ['`/model`、`/config`、`/theme`、`/stream`', '模型、配置、配色、流式预览'],
              ['`/policy`、`/trust`、`/hooks`、`/backend`', '安全策略、项目信任、钩子、后端'],
              ['`/web`', '联网搜索与抓取：引擎、代理、Cookie、诊断（别名 `/search`）'],
              ['`/identity`', 'Agent 可用于浏览的已保存登录身份'],
              ['`/tools`、`/tool <name>`', '列出工具、直接调用某个工具'],
              ['`/skill`、`/mcp`', '技能、MCP 服务器'],
              ['`/memory`、`/prop`', '记忆、查看完整上下文'],
              ['`/debug`、`/why`、`/detail`', '调试记录、解释失败、执行细节'],
              ['`/max`', '解除本进程的运行时上限'],
            ], [
              ['`/model`, `/config`, `/theme`, `/stream`', 'Model, settings, colours, streaming preview'],
              ['`/policy`, `/trust`, `/hooks`, `/backend`', 'Security policy, project trust, hooks, backends'],
              ['`/web`', 'Web search and fetch: engines, proxy, cookies, diagnostics (alias `/search`)'],
              ['`/identity`', 'Saved logins the agent may browse as'],
              ['`/tools`, `/tool <name>`', 'List tools, call one directly'],
              ['`/skill`, `/mcp`', 'Skills, MCP servers'],
              ['`/memory`, `/prop`', 'Memory, inspect the full context'],
              ['`/debug`, `/why`, `/detail`', 'Debug entries, explain a failure, execution detail'],
              ['`/max`', 'Lift runtime limits for this process'],
            ], [["`/model`, `/config`, `/theme`, `/stream`","Modelo, ajustes, colores, vista previa de streaming"],["`/policy`, `/trust`, `/hooks`, `/backend`","Política de seguridad, confianza del proyecto, hooks, backends"],["`/web`","Búsqueda y obtención web: motores, proxy, cookies, diagnósticos (alias `/search`)"],["`/identity`","Inicios de sesión guardados con los que el agente puede navegar"],["`/tools`, `/tool <name>`","Listar herramientas, llamar a una directamente"],["`/skill`, `/mcp`","Habilidades, servidores MCP"],["`/memory`, `/prop`","Memoria, inspeccionar el contexto completo"],["`/debug`, `/why`, `/detail`","Entradas de depuración, explicar un fallo, detalle de ejecución"],["`/max`","Levantar los límites de ejecución para este proceso"]], [["`/model`、`/config`、`/theme`、`/stream`","モデル、設定、色、ストリーミングプレビュー"],["`/policy`、`/trust`、`/hooks`、`/backend`","セキュリティポリシー、プロジェクトの信頼、フック、バックエンド"],["`/web`","ウェブ検索と取得：エンジン、プロキシ、Cookie、診断（エイリアス `/search`）"],["`/identity`","エージェントがその資格で閲覧できる保存済みログイン"],["`/tools`、`/tool <name>`","ツールを一覧、1 つを直接呼び出す"],["`/skill`、`/mcp`","スキル、MCP サーバー"],["`/memory`、`/prop`","メモリ、完全なコンテキストの確認"],["`/debug`、`/why`、`/detail`","デバッグエントリ、失敗の説明、実行詳細"],["`/max`","このプロセスのランタイム制限を解除"]], [["`/model`, `/config`, `/theme`, `/stream`","Modèle, réglages, couleurs, aperçu en streaming"],["`/policy`, `/trust`, `/hooks`, `/backend`","Politique de sécurité, confiance du projet, hooks, backends"],["`/web`","Recherche et récupération web : moteurs, proxy, cookies, diagnostics (alias `/search`)"],["`/identity`","Identifiants enregistrés sous lesquels l'agent peut naviguer"],["`/tools`, `/tool <name>`","Lister les outils, en appeler un directement"],["`/skill`, `/mcp`","Compétences, serveurs MCP"],["`/memory`, `/prop`","Mémoire, inspecter le contexte complet"],["`/debug`, `/why`, `/detail`","Entrées de débogage, expliquer un échec, détail d'exécution"],["`/max`","Lever les limites d'exécution pour ce processus"]], [["`/model`, `/config`, `/theme`, `/stream`","Modell, Einstellungen, Farben, Streaming-Vorschau"],["`/policy`, `/trust`, `/hooks`, `/backend`","Sicherheitsrichtlinie, Projektvertrauen, Hooks, Backends"],["`/web`","Websuche und -abruf: Engines, Proxy, Cookies, Diagnosen (Alias `/search`)"],["`/identity`","Gespeicherte Logins, als die der Agent browsen darf"],["`/tools`, `/tool <name>`","Tools auflisten, eines direkt aufrufen"],["`/skill`, `/mcp`","Skills, MCP-Server"],["`/memory`, `/prop`","Speicher, den vollständigen Kontext prüfen"],["`/debug`, `/why`, `/detail`","Debug-Einträge, einen Fehler erklären, Ausführungsdetails"],["`/max`","Laufzeitlimits für diesen Prozess aufheben"]]),
          },
          { t: 'h', id: 'history', ...L('历史', 'History', "Historial", "履歴", "Historique", "Verlauf") },
          {
            t: 'table', head: L(['命令', '说明'], ['Command', 'Description'], ["Comando","Descripción"], ["コマンド","説明"], ["Commande","Description"], ["Befehl","Beschreibung"]),
            rows: L([
              ['`/snapshot`、`/snapshots`、`/undo`', 'Git 检查点'],
              ['`/compact`、`/continue`、`/told`', '压缩上下文、继续、回放'],
              ['`/reload`', '重新加载默认文件并重启'],
            ], [
              ['`/snapshot`, `/snapshots`, `/undo`', 'Git checkpoints'],
              ['`/compact`, `/continue`, `/told`', 'Compact, continue, replay'],
              ['`/reload`', 'Reload default files and restart'],
            ], [["`/snapshot`, `/snapshots`, `/undo`","Puntos de control de Git"],["`/compact`, `/continue`, `/told`","Compactar, continuar, reproducir"],["`/reload`","Recargar los archivos predeterminados y reiniciar"]], [["`/snapshot`、`/snapshots`、`/undo`","Git チェックポイント"],["`/compact`、`/continue`、`/told`","圧縮、続行、再生"],["`/reload`","デフォルトファイルを再読み込みして再起動"]], [["`/snapshot`, `/snapshots`, `/undo`","Points de contrôle Git"],["`/compact`, `/continue`, `/told`","Compacter, continuer, rejouer"],["`/reload`","Recharger les fichiers par défaut et redémarrer"]], [["`/snapshot`, `/snapshots`, `/undo`","Git-Prüfpunkte"],["`/compact`, `/continue`, `/told`","Komprimieren, fortfahren, wiedergeben"],["`/reload`","Standarddateien neu laden und neu starten"]]),
          },
        ],
      },
      {
        id: 'troubleshooting',
        title: L('常见问题', 'Troubleshooting', "Solución de problemas", "トラブルシューティング", "Dépannage", "Fehlerbehebung"),
        blocks: [
          { t: 'h', ...L('调用被拒绝，提示余额或额度', 'A call is refused over balance or allowance', "Una llamada se rechaza por saldo o asignación", "残高または割り当てのために呼び出しが拒否される", "Un appel est refusé pour solde ou allocation", "Ein Aufruf wird wegen Guthabens oder Kontingents abgelehnt") },
          {
            t: 'p', ...L(`这类拒绝都没有扣费。错误码的含义和处理方法见 [账户与计费文档：计费相关的拒绝](${PLATFORM}#errors)。用 \`/usage\` 查看当前额度。`,
              `Nothing is charged for these refusals. The codes and what to do about each are in the [account and billing documentation](${PLATFORM}#errors). Check your allowance with \`/usage\`.`, "No se cobra nada por estos rechazos. Los códigos y qué hacer con cada uno están en la [documentación de cuenta y facturación](https://laintas.com/docs#errors). Comprueba tu asignación con /usage.", "これらの拒否に対して請求されることはありません。コードとそれぞれへの対処法は[アカウントと請求のドキュメント](https://laintas.com/docs#errors)にあります。割り当ては /usage で確認してください。", "Rien n'est facturé pour ces refus. Les codes et la marche à suivre pour chacun se trouvent dans la [documentation sur le compte et la facturation](https://laintas.com/docs#errors). Vérifiez votre allocation avec /usage.", "Für diese Ablehnungen wird nichts berechnet. Die Codes und was bei jedem zu tun ist, stehen in der [Dokumentation zu Konto und Abrechnung](https://laintas.com/docs#errors). Prüfen Sie Ihr Kontingent mit /usage."),
          },
          { t: 'h', ...L('看起来卡住了', 'It looks stuck', "Parece bloqueado", "止まっているように見える", "Ça semble bloqué", "Es wirkt festgefahren") },
          {
            t: 'list', ...L([
              '先看是否在等待审批：`auto` 模式下审批有限时窗口，其他模式会一直等你回答。',
              '可能是命令本身在长时间运行（例如大目录上的 `find`）。按 `Esc` 打断，再给出更具体的范围。',
              '上下文接近上限时会先压缩；`/compact status` 可以看到压缩是否在进行。',
            ], [
              'Check whether it is waiting for an approval: in `auto` mode approvals have a timed window; other modes wait for your answer.',
              'The command itself may be long-running — a `find` over a large tree, say. Press `Esc` and give a narrower scope.',
              'Near the context limit it compacts first; `/compact status` shows whether that is running.',
            ], ["Comprueba si está esperando una aprobación: en el modo `auto` las aprobaciones tienen una ventana con tiempo límite; otros modos esperan tu respuesta.","El comando en sí puede ser de larga duración, por ejemplo un `find` sobre un árbol grande. Pulsa `Esc` y da un alcance más estrecho.","Cerca del límite de contexto, primero compacta; `/compact status` muestra si eso se está ejecutando."], ["承認を待っているかどうかを確認してください：`auto` モードでは承認に時間制限付きのウィンドウがあり、他のモードではあなたの回答を待ちます。","コマンド自体が長時間実行されている場合があります — 例えば大きなツリーに対する `find` です。`Esc` を押して、より狭い範囲を指定してください。","コンテキストの上限に近い場合、まず圧縮します；`/compact status` でそれが実行中かどうかが分かります。"], ["Vérifiez s'il attend une approbation : en mode `auto`, les approbations ont une fenêtre limitée dans le temps ; les autres modes attendent votre réponse.","La commande elle-même peut être longue — un `find` sur une grande arborescence, par exemple. Appuyez sur `Échap` et donnez un périmètre plus étroit.","Près de la limite de contexte, il compacte d'abord ; `/compact status` indique si c'est en cours."], ["Prüfen Sie, ob es auf eine Genehmigung wartet: Im `auto`-Modus haben Genehmigungen ein zeitlich begrenztes Fenster; andere Modi warten auf Ihre Antwort.","Der Befehl selbst kann lang laufen — etwa ein `find` über einen großen Baum. Drücken Sie `Esc` und geben Sie einen engeren Bereich an.","Nahe der Kontextgrenze komprimiert es zuerst; `/compact status` zeigt, ob das läuft."]),
          },
          { t: 'h', ...L('报告问题', 'Reporting a problem', "Informar de un problema", "問題の報告", "Signaler un problème", "Ein Problem melden") },
          {
            t: 'p', ...L('在 [GitHub](https://github.com/lin7c/Laintas_cli) 提交问题时，附上 `/v` 的版本号、操作系统，以及 `/why` 或 `/debug` 的相关输出（注意先删去其中的敏感信息）。账户与账单问题请通过 [Laintas 联系页](https://laintas.com/contact)。',
              'When filing an issue on [GitHub](https://github.com/lin7c/Laintas_cli), include the version from `/v`, your operating system and the relevant `/why` or `/debug` output — with anything sensitive removed. Account and billing questions go to the [Laintas contact page](https://laintas.com/contact).', "Al presentar un problema en [GitHub](https://github.com/lin7c/Laintas_cli), incluye la versión de `/v`, tu sistema operativo y la salida relevante de `/why` o `/debug`, con todo lo sensible eliminado. Las preguntas sobre cuenta y facturación van a la [página de contacto de Laintas](https://laintas.com/contact).", "[GitHub](https://github.com/lin7c/Laintas_cli) で問題を報告する際は、`/v` のバージョン、オペレーティングシステム、関連する `/why` または `/debug` の出力を含めてください — 機密情報は取り除いてください。アカウントと請求に関する質問は [Laintas のお問い合わせページ](https://laintas.com/contact) へ。", "Lorsque vous signalez un problème sur [GitHub](https://github.com/lin7c/Laintas_cli), incluez la version de `/v`, votre système d'exploitation et la sortie pertinente de `/why` ou `/debug` — avec tout élément sensible retiré. Les questions de compte et de facturation vont à la [page de contact Laintas](https://laintas.com/contact).", "Wenn Sie ein Problem auf [GitHub](https://github.com/lin7c/Laintas_cli) melden, geben Sie die Version aus `/v`, Ihr Betriebssystem und die relevante Ausgabe von `/why` oder `/debug` an — mit allen sensiblen Inhalten entfernt. Fragen zu Konto und Abrechnung gehen an die [Laintas-Kontaktseite](https://laintas.com/contact)."),
          },
        ],
      },
    ],
  },
];
