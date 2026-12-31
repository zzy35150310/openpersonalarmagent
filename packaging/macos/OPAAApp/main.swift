import AppKit
import WebKit

final class AppDelegate: NSObject, NSApplicationDelegate, WKNavigationDelegate {
    var window: NSWindow!
    var webView: WKWebView!
    var serverProcess: Process?
    var serverPort: Int = 8000
    var logURL: URL!
    var dataDir: URL!

    func applicationDidFinishLaunching(_ notification: Notification) {
        let fm = FileManager.default
        let home = fm.homeDirectoryForCurrentUser
        dataDir = home.appendingPathComponent("Library/Application Support/OPAA", isDirectory: true)
        let logsDir = home.appendingPathComponent("Library/Logs/OPAA", isDirectory: true)
        try? fm.createDirectory(at: dataDir, withIntermediateDirectories: true)
        try? fm.createDirectory(at: logsDir, withIntermediateDirectories: true)
        logURL = logsDir.appendingPathComponent("server.log")

        buildMenu()
        createWindow()
        prepareServer()
    }

    // MARK: - Menu

    func buildMenu() {
        let mainMenu = NSMenu()

        let appItem = NSMenuItem()
        mainMenu.addItem(appItem)
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "关于 Open Personal Agent", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "隐藏 Open Personal Agent", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        let hideOthers = appMenu.addItem(withTitle: "隐藏其他", action: #selector(NSApplication.hideOtherApplications(_:)), keyEquivalent: "h")
        hideOthers.keyEquivalentModifierMask = [.command, .option]
        appMenu.addItem(withTitle: "全部显示", action: #selector(NSApplication.unhideAllApplications(_:)), keyEquivalent: "")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "退出 Open Personal Agent", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appItem.submenu = appMenu

        let editItem = NSMenuItem()
        mainMenu.addItem(editItem)
        let editMenu = NSMenu(title: "编辑")
        editMenu.addItem(withTitle: "撤销", action: Selector(("undo:")), keyEquivalent: "z")
        let redo = editMenu.addItem(withTitle: "重做", action: Selector(("redo:")), keyEquivalent: "z")
        redo.keyEquivalentModifierMask = [.command, .shift]
        editMenu.addItem(.separator())
        editMenu.addItem(withTitle: "剪切", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        editMenu.addItem(withTitle: "拷贝", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        editMenu.addItem(withTitle: "粘贴", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        editMenu.addItem(withTitle: "全选", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editItem.submenu = editMenu

        let viewItem = NSMenuItem()
        mainMenu.addItem(viewItem)
        let viewMenu = NSMenu(title: "显示")
        viewMenu.addItem(withTitle: "重新载入工作台", action: #selector(reloadPage), keyEquivalent: "r")
        viewMenu.addItem(withTitle: "实际大小", action: #selector(zoomReset), keyEquivalent: "0")
        viewMenu.addItem(withTitle: "放大", action: #selector(zoomIn), keyEquivalent: "+")
        viewMenu.addItem(withTitle: "缩小", action: #selector(zoomOut), keyEquivalent: "-")
        viewMenu.addItem(.separator())
        viewMenu.addItem(withTitle: "进入全屏幕", action: #selector(NSWindow.toggleFullScreen(_:)), keyEquivalent: "f")
        viewItem.submenu = viewMenu

        let toolsItem = NSMenuItem()
        mainMenu.addItem(toolsItem)
        let toolsMenu = NSMenu(title: "工具")
        toolsMenu.addItem(withTitle: "在浏览器中打开工作台", action: #selector(openInBrowser), keyEquivalent: "b")
        toolsMenu.addItem(withTitle: "打开数据目录", action: #selector(openDataFolder), keyEquivalent: "")
        toolsMenu.addItem(withTitle: "打开服务日志", action: #selector(openLogFile), keyEquivalent: "")
        toolsMenu.addItem(.separator())
        toolsMenu.addItem(withTitle: "显示本地节点命令", action: #selector(showNodeHelp), keyEquivalent: "")
        toolsItem.submenu = toolsMenu

        let windowItem = NSMenuItem()
        mainMenu.addItem(windowItem)
        let windowMenu = NSMenu(title: "窗口")
        windowMenu.addItem(withTitle: "最小化", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        windowMenu.addItem(withTitle: "缩放", action: #selector(NSWindow.performZoom(_:)), keyEquivalent: "")
        windowItem.submenu = windowMenu
        NSApp.windowsMenu = windowMenu

        NSApp.mainMenu = mainMenu
    }

    // MARK: - Window

    func createWindow() {
        let rect = NSRect(x: 0, y: 0, width: 1320, height: 860)
        window = NSWindow(contentRect: rect, styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
        window.title = "Open Personal Agent · Open-Pagent"
        window.minSize = NSSize(width: 960, height: 640)
        window.center()
        window.setFrameAutosaveName("OPA.MainWindow")

        let configuration = WKWebViewConfiguration()
        configuration.websiteDataStore = .default()
        webView = WKWebView(frame: rect, configuration: configuration)
        webView.navigationDelegate = self
        webView.autoresizingMask = [.width, .height]
        window.contentView = webView
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        webView.loadHTMLString(splashHTML(title: "正在启动 Open-Pagent…", detail: "首次启动需要几秒钟。"), baseURL: nil)
    }

    // MARK: - Server process

    func serverBinaryURL() -> URL? {
        Bundle.main.resourceURL?.appendingPathComponent("server/opaa-server")
    }

    func prepareServer() {
        guard let executable = serverBinaryURL(), FileManager.default.isExecutableFile(atPath: executable.path) else {
            showFailure("找不到内置服务程序，请重新安装 Open-Pagent。")
            return
        }
        // 每个 App 只使用自己内嵌的服务，绝不复用 8000 端口上的旧版本。
        var port = 8000
        while port < 8030 && !isPortFree(port) { port += 1 }
        serverPort = port

        let process = Process()
        process.executableURL = executable
        var env = ProcessInfo.processInfo.environment
        env["OPAA_DATA_DIR"] = dataDir.path
        env["OPAA_HOST"] = "127.0.0.1"
        env["OPAA_PORT"] = String(port)
        env["OPAA_LOG_LEVEL"] = "info"
        env["PYTHONUNBUFFERED"] = "1"
        process.environment = env
        process.currentDirectoryURL = dataDir

        FileManager.default.createFile(atPath: logURL.path, contents: nil)
        if let handle = try? FileHandle(forWritingTo: logURL) {
            process.standardOutput = handle
            process.standardError = handle
        }
        do {
            try process.run()
            serverProcess = process
        } catch {
            showFailure("无法启动内置服务：\(error.localizedDescription)")
            return
        }
        pollUntilReady(attempt: 0)
    }

    func pollUntilReady(attempt: Int) {
        DispatchQueue.global(qos: .userInitiated).async {
            let ready = self.probeHealth(port: self.serverPort)
            DispatchQueue.main.async {
                if ready {
                    self.loadDashboard()
                } else if attempt >= 150 {
                    self.showFailure("Open-Pagent 服务启动超时，请查看日志：\(self.logURL.path)")
                } else if let process = self.serverProcess, !process.isRunning {
                    self.showFailure("Open-Pagent 服务意外退出，请查看日志：\(self.logURL.path)")
                } else {
                    DispatchQueue.main.asyncAfter(deadline: .now() + 0.2) {
                        self.pollUntilReady(attempt: attempt + 1)
                    }
                }
            }
        }
    }

    func loadDashboard() {
        guard let url = URL(string: "http://127.0.0.1:\(serverPort)/?ui=opa-2027.01.01-g") else { return }
        window.title = "Open Personal Agent · Open-Pagent"
        var request = URLRequest(url: url)
        request.cachePolicy = .reloadIgnoringLocalAndRemoteCacheData
        request.timeoutInterval = 30
        webView.load(request)
    }

    func isPortFree(_ port: Int) -> Bool {
        let fd = socket(AF_INET, SOCK_STREAM, 0)
        guard fd >= 0 else { return false }
        defer { close(fd) }
        var reuse: Int32 = 1
        setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &reuse, socklen_t(MemoryLayout<Int32>.size))
        var address = sockaddr_in()
        address.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        address.sin_family = sa_family_t(AF_INET)
        address.sin_port = in_port_t(UInt16(port)).bigEndian
        address.sin_addr = in_addr(s_addr: inet_addr("127.0.0.1"))
        let result = withUnsafePointer(to: &address) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                Darwin.bind(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size))
            }
        }
        return result == 0
    }

    func probeHealth(port: Int) -> Bool {
        guard let url = URL(string: "http://127.0.0.1:\(port)/health") else { return false }
        var request = URLRequest(url: url)
        request.timeoutInterval = 1.0
        let semaphore = DispatchSemaphore(value: 0)
        var healthy = false
        let task = URLSession.shared.dataTask(with: request) { data, _, _ in
            if let data = data, let body = String(data: data, encoding: .utf8), body.contains("opaa-control-plane") {
                healthy = true
            }
            semaphore.signal()
        }
        task.resume()
        _ = semaphore.wait(timeout: .now() + 1.2)
        return healthy
    }

    // MARK: - Actions

    @objc func reloadPage() {
        if let url = webView.url {
            var request = URLRequest(url: url)
            request.cachePolicy = .reloadIgnoringLocalAndRemoteCacheData
            webView.load(request)
        } else {
            loadDashboard()
        }
    }

    @objc func zoomIn() { webView.pageZoom = min(2.0, webView.pageZoom + 0.1) }
    @objc func zoomOut() { webView.pageZoom = max(0.5, webView.pageZoom - 0.1) }
    @objc func zoomReset() { webView.pageZoom = 1.0 }

    @objc func openInBrowser() {
        if let url = URL(string: "http://127.0.0.1:\(serverPort)/") {
            NSWorkspace.shared.open(url)
        }
    }

    @objc func openDataFolder() {
        let logs = logURL?.deletingLastPathComponent()
        NSWorkspace.shared.activateFileViewerSelecting([dataDir].compactMap { $0 } + [logs].compactMap { $0 })
    }

    @objc func openLogFile() {
        if let logURL = logURL { NSWorkspace.shared.open(logURL) }
    }

    @objc func showNodeHelp() {
        let binary = (Bundle.main.resourceURL?.appendingPathComponent("server/opaa-server").path) ?? "opaa-server"
        let text = """
        本机节点用于屏幕截图、桌面控制与 Docker 沙盒命令，可按需启用：

        1. 在左侧导航中打开「执行节点」，生成一次性配对码。
        2. 打开“终端”，执行：

        \(binary) node pair --server http://127.0.0.1:\(serverPort) --code '<配对码>' --node-type local --workspace '<工作区ID>=/绝对目录'

        \(binary) node run

        3. 配对完成后，在设置中为该 Agent 按需开启「查看本机屏幕」「控制本机界面」等权限。
        """
        let alert = NSAlert()
        alert.messageText = "本地节点命令"
        let scroll = NSTextView(frame: NSRect(x: 0, y: 0, width: 620, height: 190))
        scroll.string = text
        scroll.isEditable = false
        scroll.font = NSFont.monospacedSystemFont(ofSize: 12, weight: .regular)
        scroll.backgroundColor = NSColor.textBackgroundColor
        alert.accessoryView = scroll
        alert.addButton(withTitle: "好")
        alert.runModal()
    }

    // MARK: - Failure & fallback

    func splashHTML(title: String, detail: String) -> String {
        return """
        <!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><style>
        html,body{height:100%;margin:0;background:#fafaf9;color:#24262b;font:14px -apple-system,"PingFang SC",sans-serif;display:flex;align-items:center;justify-content:center}
        .box{text-align:center;max-width:560px;padding:40px}.spinner{width:30px;height:30px;border:2px solid #e3e3de;border-top-color:#6467f2;border-radius:50%;margin:0 auto 22px;animation:spin 1s linear infinite}
        @keyframes spin{to{transform:rotate(360deg)}}h1{font-size:20px;margin:0 0 10px;font-weight:600}p{color:#83847e;line-height:1.7;margin:0;word-break:break-all}
        </style></head><body><div class="box"><div class="spinner"></div><h1>\(title)</h1><p>\(detail)</p></div></body></html>
        """
    }

    func showFailure(_ message: String) {
        let escaped = message.replacingOccurrences(of: "<", with: "&lt;").replacingOccurrences(of: ">", with: "&gt;")
        let html = """
        <!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><style>
        html,body{height:100%;margin:0;background:#0d1015;color:#e7ebf2;font:14px -apple-system,"PingFang SC",sans-serif;display:flex;align-items:center;justify-content:center}
        .box{text-align:center;max-width:600px;padding:40px}h1{font-size:20px;margin:0 0 12px;color:#ff8c8c}p{color:#9aa7ba;line-height:1.7;margin:0;word-break:break-all}
        button{margin-top:22px;padding:8px 18px;border-radius:8px;border:1px solid #3a4658;background:#1c2432;color:#e7ebf2;font-size:13px;cursor:pointer}
        </style></head><body><div class="box"><h1>Open-Pagent 服务未能正常启动</h1><p>\(escaped)</p><button onclick="fetch('http://127.0.0.1:\(serverPort)/health').then(()=>location.href='http://127.0.0.1:\(serverPort)/').catch(()=>location.reload())">重试</button></div></body></html>
        """
        webView.loadHTMLString(html, baseURL: nil)
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        if (error as NSError).code == NSURLErrorCancelled { return }
        showFailure("无法加载工作台：\(error.localizedDescription)\n请稍后点击“重试”，或查看日志：\(logURL.path)")
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        if (error as NSError).code == NSURLErrorCancelled { return }
        showFailure("无法加载工作台：\(error.localizedDescription)")
    }

    func applicationWillTerminate(_ notification: Notification) {
        guard let process = serverProcess, process.isRunning else { return }
        process.terminate()
        let deadline = Date().addingTimeInterval(3.0)
        while process.isRunning && Date() < deadline {
            usleep(100_000)
        }
        if process.isRunning {
            kill(process.processIdentifier, SIGKILL)
        }
    }
}

let application = NSApplication.shared
let delegate = AppDelegate()
application.setActivationPolicy(.regular)
application.delegate = delegate
application.run()
