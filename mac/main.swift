// Unscripted.app: a see-through Mac window for your talking points, with your webcam beside them and a Record button.
// It shows the page from the local listener (listener.py on 127.0.0.1:4492) and starts the listener if it isn't running.
// It calls no AI service and nothing leaves the Mac. Build it with mac/build.sh.
import Cocoa
import WebKit
import AVFoundation

let PORT = 4492
// the Unscripted folder: written into Info.plist by build.sh; UNSCRIPTED_HOME overrides it
let HOME_DIR: String = ProcessInfo.processInfo.environment["UNSCRIPTED_HOME"]
    ?? (Bundle.main.object(forInfoDictionaryKey: "UnscriptedHome") as? String)
    ?? (NSHomeDirectory() + "/unscripted")

final class AppDelegate: NSObject, NSApplicationDelegate, WKUIDelegate, WKNavigationDelegate, WKScriptMessageHandler, AVCaptureFileOutputRecordingDelegate {
    var window: NSWindow!
    var web: WKWebView!
    var blur: NSVisualEffectView!
    var talk = "example"
    let prefs = UserDefaults.standard
    // camera and recording
    let session = AVCaptureSession()
    let output = AVCaptureMovieFileOutput()
    var preview: NSView!
    var previewLayer: AVCaptureVideoPreviewLayer!
    var cameraReady = false
    var startedAt = Date()
    var quitting = false

    func applicationDidFinishLaunching(_ n: Notification) {
        let args = CommandLine.arguments.dropFirst().filter { !$0.hasPrefix("-") }
        if let t = args.first, t.range(of: "^[a-z0-9-]{1,40}$", options: .regularExpression) != nil { talk = t }
        buildMenu()
        buildWindow()
        startListener { [weak self] in self?.load() }
    }
    func applicationShouldTerminateAfterLastWindowClosed(_ app: NSApplication) -> Bool { true }

    func buildWindow() {
        let cfg = WKWebViewConfiguration()
        cfg.mediaTypesRequiringUserActionForPlayback = []
        cfg.userContentController.add(self, name: "app")
        web = WKWebView(frame: .zero, configuration: cfg)
        web.setValue(false, forKey: "drawsBackground")
        web.uiDelegate = self
        web.navigationDelegate = self
        web.autoresizingMask = [.width, .height]

        let screen = NSScreen.main?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1440, height: 900)
        let w = min(1280, screen.width * 0.85), h = min(860, screen.height * 0.9)
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: w, height: h),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
                          backing: .buffered, defer: false)
        window.title = "Unscripted"
        window.titlebarAppearsTransparent = true
        window.titleVisibility = .hidden
        window.isOpaque = false
        window.backgroundColor = .clear
        window.hasShadow = true
        window.minSize = NSSize(width: 380, height: 300)

        blur = NSVisualEffectView()
        blur.blendingMode = .behindWindow
        blur.material = .underWindowBackground
        blur.state = .active
        blur.autoresizingMask = [.width, .height]
        let root = NSView()
        root.wantsLayer = true
        root.layer?.backgroundColor = NSColor.clear.cgColor
        window.contentView = root
        blur.frame = root.bounds
        web.frame = root.bounds
        root.addSubview(blur)
        root.addSubview(web)
        preview = NSView(frame: .zero)
        preview.wantsLayer = true
        preview.layer?.cornerRadius = 16
        preview.layer?.masksToBounds = true
        preview.layer?.backgroundColor = NSColor.black.cgColor
        preview.isHidden = true
        previewLayer = AVCaptureVideoPreviewLayer(session: session)
        previewLayer.videoGravity = .resizeAspectFill
        previewLayer.autoresizingMask = [.layerWidthSizable, .layerHeightSizable]
        preview.layer?.addSublayer(previewLayer)
        root.addSubview(preview)
        blur.isHidden = !prefs.bool(forKey: "blur", default: true)
        window.level = prefs.bool(forKey: "onTop", default: false) ? .floating : .normal

        window.center()
        window.setFrameAutosaveName("UnscriptedWindow")
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        web.loadHTMLString("<html><body style='margin:0;height:100vh;display:grid;place-items:center;font:15px -apple-system;color:#555;background:rgba(255,255,255,.3)'>Starting the listener (about 10 seconds)…</body></html>", baseURL: nil)
    }

    // ---------- messages from the page ----------
    func userContentController(_ c: WKUserContentController, didReceive m: WKScriptMessage) {
        guard let d = m.body as? [String: Any], let type = d["type"] as? String else { return }
        switch type {
        case "ready": startCamera()
        case "camera": place(d["rect"] as? [String: Any])
        case "record": record((d["talk"] as? String) ?? talk)
        case "stop": if output.isRecording { output.stopRecording() }
        case "take": saveTake(d)
        default: break
        }
    }
    func js(_ d: [String: Any]) {
        guard let j = try? JSONSerialization.data(withJSONObject: d), let t = String(data: j, encoding: .utf8) else { return }
        web.evaluateJavaScript("window.__recording && window.__recording(\(t))")
    }

    // the page keeps an empty slot for the camera and tells us where it is
    func place(_ r: [String: Any]?) {
        guard let r = r, cameraReady, let x = r["x"] as? Double, let y = r["y"] as? Double, let w = r["w"] as? Double, let h = r["h"] as? Double, w > 10 else {
            preview.isHidden = true; return
        }
        let height = window.contentView!.bounds.height
        CATransaction.begin(); CATransaction.setDisableActions(true)
        preview.frame = NSRect(x: x, y: height - y - h, width: w, height: h)
        previewLayer.frame = preview.bounds
        CATransaction.commit()
        preview.isHidden = false
    }

    // the Mac's own camera (not an iPhone's) and the microphone macOS uses by default
    func macCamera() -> AVCaptureDevice? {
        let all = AVCaptureDevice.DiscoverySession(deviceTypes: [.builtInWideAngleCamera, .external], mediaType: .video, position: .unspecified).devices
        return all.first { $0.localizedName.lowercased().contains("macbook") || $0.localizedName.lowercased().contains("facetime") }
            ?? all.first { $0.deviceType == .builtInWideAngleCamera } ?? AVCaptureDevice.default(for: .video)
    }
    func startCamera() {
        if cameraReady { js(["state": "camera", "ok": true]); return }
        AVCaptureDevice.requestAccess(for: .video) { okVideo in
            AVCaptureDevice.requestAccess(for: .audio) { okAudio in
                DispatchQueue.main.async {
                    guard okVideo else { self.js(["state": "camera", "ok": false, "text": "Camera access is off: System Settings > Privacy & Security > Camera > Unscripted"]); return }
                    self.configure(audio: okAudio)
                }
            }
        }
    }
    func configure(audio: Bool) {
        guard let cam = macCamera(), let input = try? AVCaptureDeviceInput(device: cam) else {
            js(["state": "camera", "ok": false, "text": "No camera found"]); return
        }
        session.beginConfiguration()
        if session.canSetSessionPreset(.hd1920x1080) { session.sessionPreset = .hd1920x1080 } else { session.sessionPreset = .high }
        if session.canAddInput(input) { session.addInput(input) }
        if audio, let mic = AVCaptureDevice.default(for: .audio), let micInput = try? AVCaptureDeviceInput(device: mic), session.canAddInput(micInput) { session.addInput(micInput) }
        if session.canAddOutput(output) { session.addOutput(output) }
        session.commitConfiguration()
        if let con = previewLayer.connection, con.isVideoMirroringSupported { con.automaticallyAdjustsVideoMirroring = false; con.isVideoMirrored = true }
        DispatchQueue.global(qos: .userInitiated).async {
            self.session.startRunning()
            DispatchQueue.main.async {
                self.cameraReady = true
                self.js(["state": "camera", "ok": true, "camera": cam.localizedName, "audio": audio])
            }
        }
    }

    // takes go to ~/Movies/Unscripted/<talk>/
    func folder(_ talk: String) -> URL {
        let dir = URL(fileURLWithPath: NSHomeDirectory() + "/Movies/Unscripted").appendingPathComponent(talk)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir
    }
    func record(_ talk: String) {
        guard cameraReady else { js(["state": "error", "text": "The camera isn't on yet."]); return }
        if output.isRecording { return }
        let safe = talk.range(of: "^[a-z0-9-]{1,40}$", options: .regularExpression) != nil ? talk : "takes"
        let dir = folder(safe)
        let free = ((try? dir.resourceValues(forKeys: [.volumeAvailableCapacityForImportantUsageKey]))?.volumeAvailableCapacityForImportantUsage ?? 0) / 1_000_000_000
        if free < 5 { js(["state": "error", "text": "Only \(free) GB free. Free some space before recording."]); return }
        let f = DateFormatter(); f.dateFormat = "yyyyMMdd-HHmmss"
        let file = dir.appendingPathComponent("take-\(f.string(from: Date())).mov")
        // the preview is mirrored like a mirror; the file is not, so text behind you reads the right way
        if let con = output.connection(with: .video), con.isVideoMirroringSupported { con.automaticallyAdjustsVideoMirroring = false; con.isVideoMirrored = false }
        startedAt = Date()
        output.startRecording(to: file, recordingDelegate: self)
        js(["state": "recording", "file": file.path, "folder": "Movies/Unscripted/" + safe, "free_gb": free])
    }
    func fileOutput(_ o: AVCaptureFileOutput, didFinishRecordingTo url: URL, from c: [AVCaptureConnection], error: Error?) {
        let bytes = ((try? FileManager.default.attributesOfItem(atPath: url.path))?[.size] as? NSNumber)?.int64Value ?? 0
        let ok = bytes > 0 && (error == nil || ((error! as NSError).userInfo[AVErrorRecordingSuccessfullyFinishedKey] as? Bool ?? false))
        DispatchQueue.main.async {
            if ok {
                self.js(["state": "saved", "file": url.path, "name": url.lastPathComponent,
                         "folder": "Movies/Unscripted/" + url.deletingLastPathComponent().lastPathComponent,
                         "seconds": Date().timeIntervalSince(self.startedAt), "mb": Int(bytes / 1_000_000)])
            } else {
                self.js(["state": "error", "text": "The recording failed: \(error?.localizedDescription ?? "empty file")"])
            }
            if self.quitting { NSApp.reply(toApplicationShouldTerminate: true) }
        }
    }
    // the page sends the transcript and the points of that take: they go beside the .mov
    func saveTake(_ d: [String: Any]) {
        guard let path = d["file"] as? String else { return }
        let url = URL(fileURLWithPath: path).standardizedFileURL
        guard url.path.hasPrefix(NSHomeDirectory() + "/Movies/Unscripted/"), url.pathExtension == "mov" else { return }
        let base = url.deletingPathExtension()
        try? (d["txt"] as? String ?? "").write(to: base.appendingPathExtension("txt"), atomically: true, encoding: .utf8)
        try? (d["json"] as? String ?? "").write(to: base.appendingPathExtension("json"), atomically: true, encoding: .utf8)
    }
    // quitting mid-take: the .mov finishes writing before the app closes
    func applicationShouldTerminate(_ s: NSApplication) -> NSApplication.TerminateReply {
        if output.isRecording { quitting = true; output.stopRecording(); return .terminateLater }
        return .terminateNow
    }

    // ---------- the listener ----------
    func pageURL() -> URL { URL(string: "http://127.0.0.1:\(PORT)/?talk=\(talk)&native=1")! }
    func load() { web.load(URLRequest(url: pageURL())) }

    func ping(_ done: @escaping ([String: Any]?) -> Void) {
        var r = URLRequest(url: URL(string: "http://127.0.0.1:\(PORT)/api/ping")!)
        r.timeoutInterval = 1
        URLSession.shared.dataTask(with: r) { d, _, _ in
            let j = d.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }
            DispatchQueue.main.async { done(j) }
        }.resume()
    }
    // a listener started before listener.py changed gets replaced, but only while it isn't listening
    func isStale(_ j: [String: Any]) -> Bool {
        let mtime = ((try? FileManager.default.attributesOfItem(atPath: HOME_DIR + "/listener.py"))?[.modificationDate] as? Date)?.timeIntervalSince1970 ?? 0
        let version = (j["version"] as? NSNumber)?.doubleValue ?? 0
        return Int(version) != Int(mtime) && (j["listening"] as? Bool) != true
    }
    func stopListener() {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/bin/sh")
        p.arguments = ["-c", "kill $(/usr/sbin/lsof -ti tcp:\(PORT) -sTCP:LISTEN) 2>/dev/null; sleep 1"]
        try? p.run(); p.waitUntilExit()
    }
    func startListener(_ then: @escaping () -> Void) {
        ping { j in
            if let j = j, self.isStale(j) { self.stopListener() }
            else if j != nil { then(); return }
            let fm = FileManager.default
            guard fm.fileExists(atPath: HOME_DIR + "/listener.py") else {
                self.web.loadHTMLString("<html><body style='margin:0;height:100vh;display:grid;place-items:center;font:15px -apple-system;color:#555'>Can't find listener.py in \(HOME_DIR). Rebuild the app with mac/build.sh from the Unscripted folder.</body></html>", baseURL: nil)
                return
            }
            let python = [HOME_DIR + "/.venv/bin/python3", "/opt/homebrew/bin/python3", "/usr/local/bin/python3", "/usr/bin/python3"]
                .first { fm.isExecutableFile(atPath: $0) } ?? "/usr/bin/python3"
            let p = Process()
            p.executableURL = URL(fileURLWithPath: python)
            p.arguments = [HOME_DIR + "/listener.py", "--port", String(PORT)]
            var env = ProcessInfo.processInfo.environment
            env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:" + (env["PATH"] ?? "/usr/bin:/bin")
            env["PYTHONUNBUFFERED"] = "1"
            p.environment = env
            let log = NSHomeDirectory() + "/Library/Logs/unscripted-listener.log"
            if !fm.fileExists(atPath: log) { fm.createFile(atPath: log, contents: nil) }
            if let h = FileHandle(forWritingAtPath: log) { h.seekToEndOfFile(); p.standardOutput = h; p.standardError = h }
            try? p.run()   // the listener turns itself off after 20 minutes with no page open
            var tries = 0
            func wait() {
                self.ping { j in
                    tries += 1
                    if j != nil || tries > 150 { then() } else { DispatchQueue.main.asyncAfter(deadline: .now() + 0.2, execute: wait) }
                }
            }
            wait()
        }
    }

    // the camera preview in the mic sheet: allowed for the local page only
    @available(macOS 12.0, *)
    func webView(_ webView: WKWebView, requestMediaCapturePermissionFor origin: WKSecurityOrigin, initiatedByFrame frame: WKFrameInfo,
                 type: WKMediaCaptureType, decisionHandler: @escaping (WKPermissionDecision) -> Void) {
        decisionHandler(origin.host == "127.0.0.1" && origin.port == PORT ? .grant : .deny)
    }

    // ---------- menu ----------
    func buildMenu() {
        let bar = NSMenu()
        let appItem = NSMenuItem(); bar.addItem(appItem)
        let appMenu = NSMenu(); appItem.submenu = appMenu
        appMenu.addItem(withTitle: "Quit Unscripted", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")

        let editItem = NSMenuItem(); bar.addItem(editItem)
        let edit = NSMenu(title: "Edit"); editItem.submenu = edit
        edit.addItem(withTitle: "Undo", action: Selector(("undo:")), keyEquivalent: "z")
        edit.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        edit.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")

        let windowItem = NSMenuItem(); bar.addItem(windowItem)
        let win = NSMenu(title: "Window"); windowItem.submenu = win
        win.addItem(withTitle: "More see-through", action: #selector(clearer), keyEquivalent: "[")
        win.addItem(withTitle: "Less see-through", action: #selector(solider), keyEquivalent: "]")
        win.addItem(withTitle: "Blur behind", action: #selector(toggleBlur(_:)), keyEquivalent: "b")
        let top = win.addItem(withTitle: "Always on top", action: #selector(toggleOnTop(_:)), keyEquivalent: "t")
        top.keyEquivalentModifierMask = [.command, .shift]
        win.addItem(.separator())
        win.addItem(withTitle: "Reload points", action: #selector(reload), keyEquivalent: "r")
        win.addItem(withTitle: "Minimize", action: #selector(NSWindow.miniaturize(_:)), keyEquivalent: "m")
        win.addItem(withTitle: "Close", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        NSApp.mainMenu = bar
        DispatchQueue.main.async { self.markMenu() }
    }
    func markMenu() {
        guard let m = NSApp.mainMenu?.items.last?.submenu else { return }
        m.item(withTitle: "Blur behind")?.state = blur.isHidden ? .off : .on
        m.item(withTitle: "Always on top")?.state = window.level == .floating ? .on : .off
    }
    @objc func clearer() { web.evaluateJavaScript("window.__veil && window.__veil(-0.06)") }
    @objc func solider() { web.evaluateJavaScript("window.__veil && window.__veil(0.06)") }
    @objc func toggleBlur(_ s: Any?) { blur.isHidden.toggle(); prefs.set(!blur.isHidden, forKey: "blur"); markMenu() }
    @objc func toggleOnTop(_ s: Any?) {
        window.level = window.level == .floating ? .normal : .floating
        prefs.set(window.level == .floating, forKey: "onTop"); markMenu()
    }
    @objc func reload() { startListener { [weak self] in self?.load() } }
}

extension UserDefaults {
    func bool(forKey k: String, default d: Bool) -> Bool { object(forKey: k) == nil ? d : bool(forKey: k) }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()
