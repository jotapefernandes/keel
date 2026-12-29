import SwiftUI
import AppKit
import UserNotifications
import ServiceManagement
import AuthenticationServices

// MARK: - Modelos

struct Course: Decodable, Identifiable {
    let id: Int; let name: String; let semester: String?; let custom: Bool?
    var selected: Bool; let dir: String; let files: Int?; let category: String?; let mb: Double?
}
struct News: Decodable, Identifiable {
    let id: Int; let kind: String; let course: String; let title: String; let path: String; let at: String
}
struct Status: Decodable {
    var url = ""; var root = ""; var language = "pt"; var naming = "title"; var loggedIn = false; var othersEnabled: Bool? = false
    var courses: [Course] = []; var catalog: [Course] = []; var news: [News] = []
    var lastSync = ""; var errors: [String] = []; var bytes: Int64? = 0
}
struct Note: Decodable { let title: String; let body: String }
struct Reply: Decodable {
    var ok: Bool?; var code: String?; var error: String?; var url: String?
    var downloaded: Int?; var events: Int?; var errors: [String]?; var notifications: [Note]?
    var progress: String?; var i: Int?; var n: Int?
    var moves: [[String: String]]?
    var planning: Bool?; var done: Int64?; var total: Int64?; var eta: Int?
}

enum Page: String, CaseIterable, Identifiable {
    case home, mine, others, news, settings
    var id: String { rawValue }
    var icon: String {
        switch self {
        case .home: return "house"
        case .mine: return "graduationcap"
        case .others: return "globe.europe.africa"
        case .news: return "bell"
        case .settings: return "gearshape"
        }
    }
}

// icones que vao dentro do app
func iconImage(_ name: String) -> NSImage? {
    Bundle.main.url(forResource: name, withExtension: "png").flatMap { NSImage(contentsOf: $0) }
}

final class AuthAnchor: NSObject, ASWebAuthenticationPresentationContextProviding {
    func presentationAnchor(for session: ASWebAuthenticationSession) -> ASPresentationAnchor {
        NSApp.keyWindow ?? NSApp.windows.first ?? ASPresentationAnchor()
    }
}

// MARK: - Estado do app

final class Model: ObservableObject {
    static let shared = Model()
    @Published var status = Status()
    @Published var page: Page? = .home { didSet { if oldValue != page { search = "" } } }
    @Published var busy = false
    @Published var busyText = ""
    @Published var progress: Double? = nil
    @Published var message = ""
    @Published var offline = false
    @Published var unseen = UserDefaults.standard.integer(forKey: "unseen") {
        didSet {
            UserDefaults.standard.set(unseen, forKey: "unseen")
            NSApp?.dockTile.badgeLabel = unseen > 0 ? String(unseen) : nil
        }
    }
    @Published var search = ""
    @Published var renumberCourse: Course? = nil
    @Published var renumberMoves: [[String: String]] = []
    @Published var loaded = false
    @Published var language = UserDefaults.standard.string(forKey: "language") ?? "pt"
    @Published var interval = UserDefaults.standard.object(forKey: "interval") as? Int ?? 60
    // o MenuBarExtra regrava o valor a cada desenho: so avisa quando muda de fato (senao vira laco)
    var showMenuBar = UserDefaults.standard.object(forKey: "showMenuBar") as? Bool ?? true {
        willSet { if newValue != showMenuBar { objectWillChange.send() } }
        didSet { if oldValue != showMenuBar { UserDefaults.standard.set(showMenuBar, forKey: "showMenuBar") } }
    }
    @Published var frame = 1
    @Published var cancellable = false
    private var timer: Timer?
    private var spinner: Timer?
    private var running: Process?
    private let settingsQueue = DispatchQueue(label: "keel.settings")
    private var pendingSettings = 0
    private var browserLoginAt: Date?
    @Published var notificationsOff = false

    func t(_ pt: String, _ en: String) -> String { language == "en" ? en : pt }

    // Executa o motor Python que vai dentro do app.
    private func engine(_ command: String, _ input: [String: Any] = [:],
                        progress: ((Reply) -> Void)? = nil, done: @escaping (Data, Reply) -> Void) {
        let queue = command == "settings" ? settingsQueue : DispatchQueue.global(qos: .userInitiated)
        queue.async {
            let task = Process()
            task.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
            // -E e -s: ignora variaveis PYTHON* e pacotes do usuario, que poderiam injetar codigo
            task.arguments = ["-B", "-E", "-s", "-m", "moodlesync.app_api", command]
            task.currentDirectoryURL = Bundle.main.resourceURL!.appendingPathComponent("engine")
            var env = ProcessInfo.processInfo.environment
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            task.environment = env
            let out = Pipe(), inp = Pipe()
            task.standardOutput = out; task.standardInput = inp; task.standardError = FileHandle.nullDevice
            var last = Data(), buffer = Data()
            if progress != nil { DispatchQueue.main.async { self.running = task; self.cancellable = true } }
            do {
                try task.run()
                inp.fileHandleForWriting.write((try? JSONSerialization.data(withJSONObject: input)) ?? Data())
                try inp.fileHandleForWriting.close()
                while true {
                    let chunk = out.fileHandleForReading.availableData
                    if chunk.isEmpty { break }
                    buffer.append(chunk)
                    while let cut = buffer.firstIndex(of: 10) {
                        last = buffer.subdata(in: buffer.startIndex..<cut)
                        buffer.removeSubrange(buffer.startIndex...cut)
                        if let r = try? JSONDecoder().decode(Reply.self, from: last), r.progress != nil {
                            DispatchQueue.main.async { progress?(r) }
                        }
                    }
                }
                task.waitUntilExit()
            } catch { }
            let reply = (try? JSONDecoder().decode(Reply.self, from: last))
                ?? Reply(ok: false, code: "internal", error: "Python: /usr/bin/python3")
            DispatchQueue.main.async {
                if self.running === task { self.running = nil; self.cancellable = false }
                done(last, task.terminationReason == .uncaughtSignal
                     ? Reply(ok: false, code: "cancelled", error: self.t("Cancelado. O que já baixou fica.", "Cancelled. What was downloaded stays.")) : reply)
            }
        }
    }

    func cancel() { running?.terminate() }

    @Published var autoUpdate = UserDefaults.standard.object(forKey: "autoUpdate") as? Bool ?? true {
        didSet { UserDefaults.standard.set(autoUpdate, forKey: "autoUpdate") }
    }
    private var updater: Timer?

    func startUpdates() {
        checkUpdate()
        updater = Timer.scheduledTimer(withTimeInterval: 6 * 3600, repeats: true) { _ in self.checkUpdate() }
    }

    var version: String { Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? "?" }

    // so atualiza parado; so vale para a copia instalada pelo install.sh
    func checkUpdate(manual: Bool = false) {
        guard manual || autoUpdate, !busy else { return }
        busy = true; busyText = t("Procurando atualização", "Checking for updates")
        engine("update") { data, r in
            self.busy = false
            struct Out: Decodable { var updated: String?; var managed: Bool? }
            let out = try? JSONDecoder().decode(Out.self, from: data)
            if manual && out?.updated == nil {
                if r.ok != true { self.fail(r) }
                else if out?.managed == false { self.message = self.t("Esta cópia não foi instalada pelo GitHub.", "This copy was not installed from GitHub.") }
                else { self.message = self.t("Você já tem a versão mais nova.", "You already have the latest version.") }
            }
            guard out?.updated != nil else { return }
            let relaunch = Process()
            relaunch.executableURL = URL(fileURLWithPath: "/bin/sh")
            relaunch.arguments = ["-c", "sleep 2; open \"$0\"", Bundle.main.bundlePath]
            try? relaunch.run()
            NSApp.terminate(nil)
        }
    }

    private func fail(_ r: Reply) {
        offline = r.code == "network"
        message = offline ? t("Sem acesso ao Moodle. A VPN está ligada?", "Can't reach Moodle. Is the VPN on?")
                          : (r.error ?? "?")
        if r.code == "auth" || r.code == "invalidtoken" { status.loggedIn = false; page = .home }
    }

    func reload(then: (() -> Void)? = nil) {
        engine("status") { data, r in
            self.loaded = true
            if r.ok == true, let s = try? JSONDecoder().decode(Status.self, from: data) {
                self.status = s
                if self.page == .others, s.othersEnabled != true { self.page = .home }
                self.language = s.language
                UserDefaults.standard.set(s.language, forKey: "language")
            } else { self.fail(r) }
            then?()
        }
    }

    private func job(_ text: String, _ command: String, _ input: [String: Any] = [:],
                     then: @escaping (Reply) -> Void) {
        guard !busy else { message = t("Espere a tarefa atual terminar.", "Wait for the current task."); return }
        busy = true; busyText = text; progress = nil; message = ""
        if iconImage("menubar-sync-1") != nil {
            spinner = Timer.scheduledTimer(withTimeInterval: 0.15, repeats: true) { _ in self.frame = self.frame % 8 + 1 }
        }
        engine(command, input, progress: { r in
            let where_ = "\(r.i ?? 0)/\(r.n ?? 0): \(r.progress ?? "")"
            if r.planning == true {
                self.busyText = self.t("Calculando o que falta", "Working out what is left") + " \(where_)"
                self.progress = Double(r.i ?? 0) / Double(max(r.n ?? 1, 1))
            } else if let done = r.done, let total = r.total, total > 0 {
                var line = "\(bytesText(done)) / \(bytesText(total))"
                if let eta = r.eta { line += " · " + (eta < 90 ? self.t("menos de 2 min", "under 2 min") : self.t("faltam ~\(eta / 60) min", "~\(eta / 60) min left")) }
                self.busyText = line + " · " + where_
                self.progress = min(Double(done) / Double(total), 1)
            } else {
                self.busyText = "\(text) \(where_)"
                self.progress = Double(r.i ?? 0) / Double(max(r.n ?? 1, 1))
            }
        }) { _, r in
            self.busy = false; self.spinner?.invalidate()
            if r.ok == true { self.offline = false; then(r) } else { self.fail(r) }
            self.reload()
        }
    }

    func sync(others: Bool = false, restore: Bool = false) {
        job(t("Sincronizando", "Syncing"), "sync", ["others": others, "restore": restore]) { r in
            let errors = r.errors?.count ?? 0
            self.message = self.t("Pronto: \(r.downloaded ?? 0) arquivo(s) baixado(s).", "Done: \(r.downloaded ?? 0) file(s) downloaded.")
                + (errors > 0 ? self.t(" \(errors) problema(s), veja Início.", " \(errors) issue(s), see Home.") : "")
            self.unseen += r.events ?? 0
            for n in r.notifications ?? [] { self.notify(n.title, n.body) }
        }
    }

    func refreshCourses() { job(t("Buscando suas disciplinas", "Fetching your courses"), "courses") { _ in } }
    func refreshCatalog() { job(t("Procurando disciplinas abertas", "Looking for open courses"), "catalog") { _ in } }

    func set(_ input: [String: Any]) {
        pendingSettings += 1
        engine("settings", input) { _, r in
            self.pendingSettings -= 1
            if r.ok != true { self.fail(r) }
            if self.pendingSettings == 0 { self.reload() }
        }
    }
    func select(_ course: Course, _ on: Bool, other: Bool) { select([course.id], on, other: other) }

    // M2: tambem serve para "marcar todas" do que esta na busca
    func select(_ ids: [Int], _ on: Bool, other: Bool) {
        var list = other ? status.catalog : status.courses
        let chosen = Set(ids)
        for i in list.indices where chosen.contains(list[i].id) { list[i].selected = on }
        if other { status.catalog = list } else { status.courses = list }
        set([other ? "extra" : "selected": list.filter { $0.selected }.map { $0.id }])
    }

    private var authSession: ASWebAuthenticationSession?
    private let anchor = AuthAnchor()

    // o sistema entrega o retorno direto a esta janela: outro app que registre moodlesync:// nao o recebe
    func login() {
        engine("login-url") { _, r in
            guard let s = r.url, let url = URL(string: s) else { self.fail(r); return }
            let session = ASWebAuthenticationSession(url: url, callbackURLScheme: "moodlesync") { back, _ in
                DispatchQueue.main.async {
                    self.authSession = nil
                    if let back { self.finishLogin(back) }
                }
            }
            session.prefersEphemeralWebBrowserSession = true
            session.presentationContextProvider = self.anchor
            self.authSession = session
            if !session.start() { self.message = self.t("Não abriu a janela. Use o navegador padrão.", "The window did not open. Use the default browser.") }
        }
    }

    // caminho antigo, pelo navegador padrao, caso a janela nao funcione
    func loginInBrowser() {
        engine("login-url") { _, r in
            if let s = r.url, let url = URL(string: s) {
                self.browserLoginAt = Date()
                NSWorkspace.shared.open(url)
                self.message = self.t("No navegador, confirme \"Abrir\". Se der erro de visitante, entre no Moodle primeiro.",
                                      "In the browser, confirm \"Open\". If it says guest, sign in to Moodle first.")
            } else { self.fail(r) }
        }
    }
    // um endereco moodlesync:// vindo de fora so vale se voce acabou de pedir o login pelo navegador
    func openedFromOutside(_ url: URL) {
        guard let at = browserLoginAt, Date().timeIntervalSince(at) < 15 * 60 else { return }
        browserLoginAt = nil
        finishLogin(url)
    }
    func finishLogin(_ url: URL) {
        engine("login-finish", ["url": url.absoluteString]) { _, r in
            if r.ok == true {
                self.message = self.t("Conectado.", "Signed in.")
                self.refreshCourses()
            } else { self.fail(r) }
            NSApp.activate(ignoringOtherApps: true)
            self.reload()
        }
    }
    func logout() { engine("logout") { _, _ in self.reload() } }

    func previewRenumber(_ course: Course) {
        engine("renumber", ["course": course.id]) { _, r in
            if r.ok == true { self.renumberMoves = r.moves ?? []; self.renumberCourse = course } else { self.fail(r) }
        }
    }
    func applyRenumber() {
        guard let c = renumberCourse else { return }
        renumberCourse = nil
        job(t("Renumerando", "Renumbering"), "renumber", ["course": c.id, "apply": true]) { _ in }
    }

    func chooseRoot() {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true; panel.canChooseFiles = false; panel.canCreateDirectories = true
        panel.prompt = t("Usar esta pasta", "Use this folder")
        panel.message = t("O que já foi baixado será movido para lá.", "Existing downloads will be moved there.")
        if panel.runModal() == .OK, let url = panel.url { set(["root": url.path]) }
    }

    func reveal(_ path: String) { NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: path)]) }

    // so abre direto o que e documento ou midia; o resto e apenas mostrado no Finder
    func open(_ path: String) {
        var folder: ObjCBool = false
        guard !path.isEmpty, FileManager.default.fileExists(atPath: path, isDirectory: &folder) else {
            message = t("Ainda não existe. Sincronize primeiro.", "Not there yet. Sync first."); return
        }
        let url = URL(fileURLWithPath: path)
        let kind = url.pathExtension.lowercased()
        let safe: Set<String> = ["pdf", "txt", "md", "csv", "tsv", "rtf", "doc", "docx", "ppt", "pptx", "xls", "xlsx",
                                 "odt", "odp", "ods", "pages", "key", "numbers", "png", "jpg", "jpeg", "gif", "heic",
                                 "webp", "tif", "tiff", "bmp", "mp3", "m4a", "wav", "mp4", "mov", "m4v", "srt", "vtt",
                                 "epub", "ipynb"]
        if folder.boolValue && !NSWorkspace.shared.isFilePackage(atPath: path) || safe.contains(kind)
            || url.lastPathComponent == "_INDEX.html" {
            NSWorkspace.shared.open(url)
        } else if kind == "webloc", let data = try? Data(contentsOf: url),
                  let plist = try? PropertyListSerialization.propertyList(from: data, format: nil) as? [String: Any],
                  let text = plist["URL"] as? String, let link = URL(string: text),
                  ["http", "https", "mailto"].contains(link.scheme?.lowercased() ?? "") {
            NSWorkspace.shared.open(link)
        } else {
            reveal(path)
        }
    }

    func notify(_ title: String, _ body: String) {
        let content = UNMutableNotificationContent()
        content.title = title; content.body = body; content.sound = .default
        UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: UUID().uuidString, content: content, trigger: nil))
    }

    func setInterval(_ minutes: Int) {
        interval = minutes
        UserDefaults.standard.set(minutes, forKey: "interval")
        schedule()
    }
    func schedule() {
        timer?.invalidate()
        guard interval > 0 else { return }
        timer = Timer.scheduledTimer(withTimeInterval: 60, repeats: true) { _ in self.tick() }
    }
    func tick() {
        let last = UserDefaults.standard.double(forKey: "lastAuto")
        if interval > 0, !busy, status.loggedIn, Date().timeIntervalSince1970 - last >= Double(interval * 60) {
            UserDefaults.standard.set(Date().timeIntervalSince1970, forKey: "lastAuto")
            sync()
        }
    }

    var menuIconName: String { busy ? "sync" : offline ? "offline" : !status.loggedIn ? "error" : unseen > 0 ? "new" : "idle" }
    var menuSymbol: String {
        ["sync": "arrow.triangle.2.circlepath", "offline": "wifi.slash", "error": "exclamationmark.triangle",
         "new": "book.and.wrench", "idle": "books.vertical"][menuIconName]!
    }
    var menuImage: NSImage {
        let animated = busy ? iconImage("menubar-sync-\(frame)") : nil
        let custom = animated ?? iconImage("menubar-\(menuIconName)")
        let image = custom ?? NSImage(systemSymbolName: menuIconName == "new" ? "book.circle.fill" : menuSymbol,
                                      accessibilityDescription: "Keel") ?? NSImage()
        if custom != nil { image.size = NSSize(width: 18, height: 18) }
        image.isTemplate = true
        return image
    }
}

// MARK: - Identidade Keel

// cobre: mais escuro no modo claro (contraste), mais claro no escuro
let copper = Color(nsColor: NSColor(name: nil) { a in
    a.bestMatch(from: [.aqua, .darkAqua]) == .darkAqua
        ? NSColor(srgbRed: 0.902, green: 0.510, blue: 0.349, alpha: 1)
        : NSColor(srgbRed: 0.706, green: 0.294, blue: 0.153, alpha: 1)
})

// ilustracoes que vao dentro do app: calm, offline, done
struct Art: View {
    let name: String; var size: CGFloat = 180
    var body: some View {
        if let url = Bundle.main.url(forResource: name, withExtension: "png"), let image = NSImage(contentsOf: url) {
            Image(nsImage: image).resizable().interpolation(.high).scaledToFit()
                .frame(width: size, height: size * 0.85).frame(maxWidth: .infinity).accessibilityHidden(true)
        }
    }
}

// MARK: - Componentes

final class Toggler: ObservableObject { @Published var on = false }

struct Info: View {
    let text: String
    @StateObject private var shown = Toggler()
    init(_ text: String) { self.text = text }
    var body: some View {
        Button { shown.on.toggle() } label: { Image(systemName: "info.circle").foregroundStyle(.secondary) }
            .buttonStyle(.plain).help(text)
            .popover(isPresented: $shown.on) { Text(text).padding(14).frame(width: 280).fixedSize(horizontal: false, vertical: true) }
    }
}

struct Title: View {
    let text: String; let info: String
    var body: some View { HStack { Text(text).font(.title2.bold()); Info(info) } }
}

struct HomeView: View {
    @ObservedObject var m: Model
    @AppStorage("address") private var address = ""
    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            Title(text: m.t("Início", "Home"), info: m.t("Resumo e atalhos. O app só baixa e nunca envia nada ao Moodle.", "Summary and shortcuts. The app only downloads and never uploads anything."))
            if !m.loaded {
                HStack { ProgressView().controlSize(.small); Text(m.t("Carregando…", "Loading…")).foregroundStyle(.secondary) }
            } else if !m.status.loggedIn {
                Art(name: "done", size: 150)
                GroupBox {
                    VStack(alignment: .leading, spacing: 10) {
                        Text(m.t("Conecte sua conta", "Connect your account")).font(.headline)
                        HStack {
                            TextField(m.t("Endereço do seu Moodle (ex.: moodle.escola.edu)", "Your Moodle address (e.g. moodle.school.edu)"), text: $address)
                                .textFieldStyle(.roundedBorder).frame(maxWidth: 360)
                                .onSubmit { m.set(["url": address]) }
                            Button(m.t("Salvar", "Save")) { m.set(["url": address]) }.disabled(address.isEmpty || m.busy)
                            Info(m.t("O endereço que aparece no navegador na página inicial do Moodle.", "The address your browser shows on Moodle's front page."))
                        }
                        .onAppear { address = m.status.url }
                        HStack {
                            Button(m.t("Entrar no Moodle", "Sign in to Moodle")) { m.login() }.buttonStyle(.borderedProminent).disabled(m.status.url.isEmpty)
                            Info(m.t("Abre uma janela de login do próprio sistema. O app não vê sua senha; o acesso fica no Keychain do Mac.", "Opens a system sign-in window. The app never sees your password; access is kept in the Mac Keychain."))
                        }
                        DisclosureGroup(m.t("A janela não funcionou?", "Window not working?")) {
                            HStack {
                                Button(m.t("1. Entrar no navegador", "1. Sign in in the browser")) {
                                    if let u = URL(string: m.status.url + "/login/index.php") { NSWorkspace.shared.open(u) }
                                }
                                Button(m.t("2. Conectar o app", "2. Connect the app")) { m.loginInBrowser() }
                                Info(m.t("Menos seguro: outro app instalado poderia interceptar o retorno.", "Less safe: another installed app could intercept the reply."))
                            }.disabled(m.status.url.isEmpty)
                        }
                    }.padding(8).frame(maxWidth: .infinity, alignment: .leading)
                }
            }
            if m.status.loggedIn {
            HStack(spacing: 12) {
                Button { m.sync() } label: { Label(m.t("Sincronizar agora", "Sync now"), systemImage: "arrow.clockwise") }
                    .buttonStyle(.borderedProminent).disabled(m.busy || !m.status.loggedIn)
                Info(m.t("Busca o que há de novo nas suas disciplinas marcadas.", "Fetches what is new in your checked courses."))
                Button { m.open(m.status.root) } label: { Label(m.t("Abrir pasta", "Open folder"), systemImage: "folder") }
                Button { m.open(m.status.root + "/_INDEX.html") } label: { Label(m.t("Linha do tempo", "Timeline"), systemImage: "list.number") }
                Info(m.t("Página com tudo numerado na ordem de estudo, com o que é novo destacado.", "Page with everything numbered in study order, new items highlighted."))
            }
            Grid(alignment: .leading, horizontalSpacing: 20, verticalSpacing: 6) {
                GridRow { Text(m.t("Pasta", "Folder")).foregroundStyle(.secondary); Text(m.status.root).textSelection(.enabled) }
                GridRow { Text(m.t("Espaço ocupado", "Disk space used")).foregroundStyle(.secondary); Text(bytesText(m.status.bytes ?? 0)) }
                GridRow { Text(m.t("Última sincronização", "Last sync")).foregroundStyle(.secondary); Text(m.status.lastSync.isEmpty ? "—" : localDate(m.status.lastSync)) }
                GridRow { Text(m.t("Minhas disciplinas", "My courses")).foregroundStyle(.secondary); Text("\(m.status.courses.filter { $0.selected }.count)") }
                if m.status.othersEnabled == true { GridRow { Text(m.t("Outras marcadas", "Other checked")).foregroundStyle(.secondary); Text("\(m.status.catalog.filter { $0.selected }.count)") } }
            }
            }
            if !m.status.errors.isEmpty {
                HStack { Text(m.t("Problemas na última vez", "Issues last time")).font(.headline); Info(m.t("O app tenta de novo na próxima sincronização.", "The app retries on the next sync."))
                    Button(m.t("Copiar", "Copy")) { NSPasteboard.general.clearContents(); NSPasteboard.general.setString(m.status.errors.joined(separator: "\n"), forType: .string) } }
                ScrollView { VStack(alignment: .leading) { ForEach(m.status.errors, id: \.self) { Text("• " + $0).font(.callout) } }.frame(maxWidth: .infinity, alignment: .leading) }
            }
            if m.loaded && m.status.loggedIn && m.status.errors.isEmpty && !m.busy {
                Spacer(minLength: 0)
                if m.offline {
                    Art(name: "offline", size: 160)
                    Text(m.t("Sem acesso ao Moodle. A VPN está ligada?", "Can't reach Moodle. Is the VPN on?")).foregroundStyle(.secondary).frame(maxWidth: .infinity)
                    Button(m.t("Tentar de novo", "Try again")) { m.sync() }.frame(maxWidth: .infinity)
                } else if !m.status.lastSync.isEmpty {
                    Art(name: "done", size: 160)
                }
            }
            Spacer()
        }
    }
}

func bytesText(_ value: Int64) -> String { ByteCountFormatter.string(fromByteCount: value, countStyle: .file) }

func localDate(_ iso: String) -> String {
    guard let d = ISO8601DateFormatter().date(from: iso) else { return iso }
    let english = UserDefaults.standard.string(forKey: "language") == "en"
    return d.formatted(.dateTime.day().month(.abbreviated).year().hour().minute().locale(Locale(identifier: english ? "en_GB" : "pt_BR")))
}

struct CourseRow: View {
    @ObservedObject var m: Model
    let course: Course; let other: Bool
    var body: some View {
        HStack {
            Toggle("", isOn: Binding(get: { course.selected }, set: { m.select(course, $0, other: other) })).labelsHidden()
            VStack(alignment: .leading) {
                Text(course.name)
                Text(other ? "\(course.files ?? 0) \(m.t("arquivos", "files")) · \(String(format: "%.1f", course.mb ?? 0)) MB"
                           : "\(course.files ?? 0) \(m.t("arquivos baixados", "files downloaded"))")
                    .font(.caption).foregroundStyle(.secondary)
            }
            Spacer()
            if !other {
                Menu {
                    ForEach(semesters(), id: \.self) { s in
                        Button { m.set(["semester": [course.id, s]]); m.message = m.t("A pasta muda de lugar na próxima sincronização.", "The folder moves on the next sync.") } label: {
                            if course.semester == s { Label(s, systemImage: "checkmark") } else { Text(s) }
                        }
                    }
                    Divider()
                    Button(m.t("Automático", "Automatic")) { m.set(["semester": [course.id, ""]]) }
                    Divider()
                    Button(m.t("Renumerar arquivos…", "Renumber files…")) { m.previewRenumber(course) }
                } label: { Image(systemName: "ellipsis.circle") }.menuStyle(.borderlessButton).fixedSize()
                    .help(m.t("Trocar semestre ou renumerar", "Change semester or renumber"))
            }
            Button { m.open(course.dir) } label: { Image(systemName: "folder") }.buttonStyle(.borderless).disabled(course.dir.isEmpty)
                .help(course.dir.isEmpty ? m.t("Sem arquivos baixados, por isso não há pasta", "No downloaded files, so there is no folder") : m.t("Abrir pasta", "Open folder"))
        }
    }
    func semesters() -> [String] {
        var all = Set(m.status.courses.compactMap { $0.semester })
        ["M1 S1", "M1 S2", "M2 S1", "M2 S2"].forEach { all.insert($0) }
        return all.sorted()
    }
}

struct CoursesView: View {
    @ObservedObject var m: Model
    let other: Bool
    var list: [Course] {
        (other ? m.status.catalog : m.status.courses).filter { m.search.isEmpty || $0.name.localizedCaseInsensitiveContains(m.search) }
    }
    var groups: [(String, [Course])] {
        Dictionary(grouping: list) { (other ? $0.category : $0.semester) ?? "—" }.sorted { $0.key < $1.key }
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            if other {
                Title(text: m.t("Outras disciplinas", "Other courses"), info: m.t("Só disciplinas que a escola deixa abertas a visitantes, sem senha. O app não faz matrícula. Baixar muitas de uma vez gera muitos pedidos na sua conta: confira as regras de TI da escola.", "Only courses the school leaves open to guests, without password. The app never enrols you. Downloading many at once sends many requests from your account: check the school IT rules."))
            } else {
                Title(text: m.t("Minhas disciplinas", "My courses"), info: m.t("Marque o que quer baixar. O semestre vem da categoria do Moodle ou da data de início; se estiver errado, troque no botão ⋯.", "Check what to download. The semester comes from the Moodle category or start date; if wrong, change it with ⋯."))
            }
            HStack {
                TextField(m.t("Buscar…", "Search…"), text: $m.search).textFieldStyle(.roundedBorder).frame(maxWidth: 260)
                if !other { Text("\(m.status.courses.filter { $0.selected }.count)/\(m.status.courses.count)").font(.callout).foregroundStyle(.secondary).help(m.t("Marcadas / total", "Checked / total")) }
                Spacer()
                Button(other ? m.t("Procurar de novo", "Search again") : m.t("Atualizar lista", "Refresh list")) { other ? m.refreshCatalog() : m.refreshCourses() }.disabled(m.busy)
                Button(m.t("Marcar todas", "Check all")) { m.select(list.map { $0.id }, true, other: other) }
                Button(m.t("Nenhuma", "None")) { m.select(list.map { $0.id }, false, other: other) }
                Button(m.t("Baixar marcadas", "Download checked")) { m.sync(others: other) }.buttonStyle(.borderedProminent).disabled(m.busy || !m.status.loggedIn)
            }
            if other {
                let chosen = m.status.catalog.filter { $0.selected }
                Text("\(chosen.count) \(m.t("marcadas", "checked")) · \(Int(chosen.reduce(0) { $0 + ($1.mb ?? 0) })) MB").font(.callout).foregroundStyle(.secondary)
            }
            if list.isEmpty {
                Text(other ? m.t("Clique em \"Procurar de novo\" para montar o catálogo.", "Click \"Search again\" to build the catalogue.") : m.t("Nenhuma disciplina. Clique em \"Atualizar lista\".", "No courses. Click \"Refresh list\".")).foregroundStyle(.secondary)
                Spacer()
            } else {
                List {
                    ForEach(groups, id: \.0) { group in
                        Section(group.0) { ForEach(group.1) { CourseRow(m: m, course: $0, other: other) } }
                    }
                }
            }
        }
    }
}

struct NewsView: View {
    @ObservedObject var m: Model
    var body: some View {
        VStack(alignment: .leading) {
            Title(text: m.t("Novidades", "News"), info: m.t("Quando um arquivo muda, o antigo continua lá e o novo ganha \"VERSÃO NOVA\" no nome e uma etiqueta vermelha no Finder.", "When a file changes, the old one stays and the new one gets \"NEW VERSION\" in its name and a red Finder tag."))
            if m.status.news.isEmpty {
                Spacer()
                Art(name: "calm", size: 220)
                Text(m.t("Nada de novo por enquanto.", "Nothing new yet.")).foregroundStyle(.secondary).frame(maxWidth: .infinity)
                Spacer()
            }
            else {
                TextField(m.t("Buscar…", "Search…"), text: $m.search).textFieldStyle(.roundedBorder).frame(maxWidth: 260)
                List(m.status.news.filter { m.search.isEmpty || ($0.title + " " + $0.course).localizedCaseInsensitiveContains(m.search) }) { n in
                    HStack {
                        Image(systemName: n.kind == "updated" ? "doc.badge.arrow.up" : n.kind == "announcement" ? "megaphone" : n.kind == "removed" ? "trash" : n.kind == "failed" ? "exclamationmark.triangle" : "doc.badge.plus")
                            .foregroundStyle(n.kind == "updated" ? Color.red : copper)
                        VStack(alignment: .leading) {
                            Text(n.title + (n.kind == "updated" ? "  · " + m.t("VERSÃO NOVA", "NEW VERSION") : ""))
                            Text(n.course + " · " + localDate(n.at)).font(.caption).foregroundStyle(.secondary)
                        }
                        Spacer()
                        if !n.path.isEmpty { Button(m.t("Abrir", "Open")) { m.open(n.path) } }
                    }
                    .contextMenu {
                        if !n.path.isEmpty { Button(m.t("Mostrar no Finder", "Show in Finder")) { m.reveal(n.path) } }
                    }
                }
            }
        }.onAppear { m.unseen = 0 }
    }
}

struct SettingsView: View {
    @ObservedObject var m: Model
    var body: some View {
        VStack(alignment: .leading) {
            Title(text: m.t("Ajustes", "Settings"), info: m.t("Tudo é salvo na hora.", "Changes are saved immediately."))
                .onAppear {
                    UNUserNotificationCenter.current().getNotificationSettings { s in
                        DispatchQueue.main.async { m.notificationsOff = s.authorizationStatus == .denied }
                    }
                }
            Form {
                HStack {
                    Picker("Idioma / Language", selection: Binding(get: { m.language }, set: { m.language = $0; m.set(["language": $0]) })) {
                        Text("Português").tag("pt"); Text("English").tag("en")
                    }
                    Info(m.t("Muda o app e os arquivos gerados. Pastas já criadas passam para o novo idioma na próxima sincronização.", "Changes the app and generated files. Existing folders switch language on the next sync."))
                }
                HStack {
                    LabeledContent(m.t("Pasta dos downloads", "Download folder")) {
                        Text(m.status.root).lineLimit(1).truncationMode(.middle)
                        Button(m.t("Escolher…", "Choose…")) { m.chooseRoot() }.disabled(m.busy)
                    }
                    Info(m.t("O que já foi baixado é movido junto. Nada é sobrescrito.", "Existing downloads move along. Nothing is overwritten."))
                }
                HStack {
                    Toggle(m.t("Outras disciplinas (sem matrícula)", "Other courses (not enrolled)"), isOn: Binding(get: { m.status.othersEnabled == true }, set: { m.set(["others_enabled": $0]) }))
                    Info(m.t("Opcional. Mostra a página para baixar disciplinas abertas a visitantes. Desligar não apaga o que já foi baixado.", "Optional. Shows the page for downloading courses open to guests. Turning it off keeps what was already downloaded."))
                }
                HStack {
                    Picker(m.t("Nome dos arquivos", "File names"), selection: Binding(get: { m.status.naming }, set: { m.set(["naming": $0]) })) {
                        Text(m.t("Título no Moodle (Exercises.pdf)", "Moodle title (Exercises.pdf)")).tag("title")
                        Text(m.t("Original do professor (01-expressions.pdf)", "Teacher's original (01-expressions.pdf)")).tag("original")
                    }
                    Info(m.t("Vale para arquivos baixados daqui para frente.", "Applies to files downloaded from now on."))
                }
                HStack {
                    Picker(m.t("Sincronizar sozinho", "Auto sync"), selection: Binding(get: { m.interval }, set: { m.setInterval($0) })) {
                        Text(m.t("Nunca", "Never")).tag(0); Text(m.t("A cada hora", "Hourly")).tag(60)
                        Text(m.t("A cada 6 horas", "Every 6 hours")).tag(360); Text(m.t("Uma vez por dia", "Daily")).tag(1440)
                    }
                    Info(m.t("Só com o app aberto (ele fica na barra de menus). Fora da escola, precisa da VPN. Vale só para as suas disciplinas.", "Only while the app is open (it stays in the menu bar). Off campus you need the VPN. Only your own courses."))
                }
                HStack {
                    Toggle(m.t("Ícone na barra de menus", "Menu bar icon"), isOn: $m.showMenuBar)
                    Info(m.t("Desligado, o app fica só no Dock e continua sincronizando enquanto estiver aberto.", "When off, the app stays in the Dock only and keeps syncing while open."))
                }
                HStack {
                    Toggle(m.t("Abrir ao ligar o Mac", "Open at login"), isOn: Binding(get: { SMAppService.mainApp.status == .enabled }, set: { on in
                        do { if on { try SMAppService.mainApp.register() } else { try SMAppService.mainApp.unregister() } }
                        catch { m.message = error.localizedDescription }
                        m.objectWillChange.send()
                    }))
                    Info(m.t("Recomendado para a sincronização automática.", "Recommended for auto sync."))
                }
                HStack {
                    Toggle(m.t("Atualizar o app sozinho", "Update the app automatically"), isOn: $m.autoUpdate)
                    Info(m.t("Vale para quem instalou pelo GitHub. Baixa a versão nova, compila no seu Mac e reabre.", "For installs made from GitHub. Fetches the new version, builds it on your Mac and reopens."))
                }
                LabeledContent(m.t("Moodle", "Moodle"), value: m.status.url)
                HStack {
                    LabeledContent(m.t("Versão", "Version")) {
                        Text(m.version)
                        Button(m.t("Procurar atualização", "Check for update")) { m.checkUpdate(manual: true) }.disabled(m.busy)
                    }
                }
                if m.notificationsOff {
                    HStack {
                        Text(m.t("As notificações do Keel estão desligadas no macOS.", "Keel notifications are off in macOS.")).foregroundStyle(.secondary)
                        Button(m.t("Abrir Ajustes do Sistema", "Open System Settings")) {
                            if let u = URL(string: "x-apple.systempreferences:com.apple.preference.notifications") { NSWorkspace.shared.open(u) }
                        }
                    }
                }
                HStack {
                    Button(m.t("Baixar de novo o que apaguei", "Restore deleted files")) { m.sync(restore: true) }.disabled(m.busy)
                    Info(m.t("Normalmente, o que você apaga não volta. Este botão traz de volta.", "Deleted files normally stay deleted. This brings them back."))
                }
                HStack {
                    Button(m.t("Sair da conta", "Sign out"), role: .destructive) { m.logout() }.disabled(!m.status.loggedIn)
                    Info(m.t("Remove o acesso do Keychain. Os arquivos ficam.", "Removes access from the Keychain. Files stay."))
                }
            }
            Spacer()
        }
    }
}

struct MainView: View {
    @ObservedObject var m: Model
    func name(_ p: Page) -> String {
        switch p {
        case .home: return m.t("Início", "Home")
        case .mine: return m.t("Minhas disciplinas", "My courses")
        case .others: return m.t("Outras disciplinas", "Other courses")
        case .news: return m.t("Novidades", "News")
        case .settings: return m.t("Ajustes", "Settings")
        }
    }
    var body: some View {
        NavigationSplitView {
            List(Page.allCases.filter { $0 != .others || m.status.othersEnabled == true }, selection: $m.page) { p in
                Label { Text(name(p)) } icon: { Image(systemName: p.icon).foregroundStyle(m.page == p ? Color.white : copper) }
                    .badge(p == .news ? m.unseen : 0).tag(p)
            }.navigationSplitViewColumnWidth(200)
        } detail: {
            VStack(alignment: .leading, spacing: 0) {
                Group {
                    switch m.page ?? .home {
                    case .home: HomeView(m: m)
                    case .mine: CoursesView(m: m, other: false)
                    case .others: CoursesView(m: m, other: true)
                    case .news: NewsView(m: m)
                    case .settings: SettingsView(m: m)
                    }
                }.padding(20).frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
                if m.busy || !m.message.isEmpty {
                    Divider()
                    HStack {
                        if m.busy {
                            if let p = m.progress { ProgressView(value: p).frame(width: 120) } else { ProgressView().controlSize(.small) }
                            Text(m.busyText).lineLimit(1).truncationMode(.middle)
                            Spacer()
                            if m.cancellable { Button(m.t("Cancelar", "Cancel")) { m.cancel() } }
                        } else {
                            Text(m.message).lineLimit(2)
                            Spacer()
                            Button { m.message = "" } label: { Image(systemName: "xmark") }.buttonStyle(.plain)
                        }
                    }.padding(10)
                }
            }
        }
        .frame(minWidth: 820, minHeight: 540)
        .tint(copper)
        .sheet(item: $m.renumberCourse) { c in
            VStack(alignment: .leading, spacing: 12) {
                Text(m.t("Renumerar", "Renumber") + ": " + c.name).font(.headline)
                if m.renumberMoves.isEmpty { Text(m.t("Os números já seguem a ordem do Moodle.", "Numbers already follow Moodle's order.")) }
                else {
                    Text(m.t("Estes nomes vão mudar (o conteúdo não):", "These names will change (not the content):"))
                    List(m.renumberMoves.indices, id: \.self) { i in
                        Text("\(URL(fileURLWithPath: m.renumberMoves[i]["from"] ?? "").lastPathComponent)  →  \(URL(fileURLWithPath: m.renumberMoves[i]["to"] ?? "").lastPathComponent)")
                    }
                }
                HStack {
                    Spacer()
                    Button(m.t("Cancelar", "Cancel")) { m.renumberCourse = nil }
                    if !m.renumberMoves.isEmpty { Button(m.t("Renumerar", "Renumber")) { m.applyRenumber() }.buttonStyle(.borderedProminent) }
                }
            }.padding(20).frame(width: 560, height: m.renumberMoves.isEmpty ? 150 : 420)
        }
    }
}

struct MenuView: View {
    @ObservedObject var m: Model
    @Environment(\.openWindow) private var openWindow
    var body: some View {
        Text(m.busy ? m.busyText : m.offline ? m.t("Sem acesso ao Moodle (VPN?)", "Can't reach Moodle (VPN?)")
             : !m.status.loggedIn ? m.t("Desconectado", "Signed out")
             : m.status.lastSync.isEmpty ? "Keel" : m.t("Atualizado: ", "Updated: ") + localDate(m.status.lastSync))
        Button(m.t("Sincronizar agora", "Sync now")) { m.sync() }.disabled(m.busy || !m.status.loggedIn)
        Button(m.t("Abrir pasta", "Open folder")) { m.open(m.status.root) }
        Button(m.t("Linha do tempo", "Timeline")) { m.open(m.status.root + "/_INDEX.html") }
        if !m.status.news.isEmpty {
            Divider()
            ForEach(m.status.news.prefix(5)) { n in Button(String(n.title.prefix(48))) { m.open(n.path) }.disabled(n.path.isEmpty) }
        }
        Divider()
        Button(m.t("Abrir o app", "Open app")) { openWindow(id: "main"); NSApp.activate(ignoringOtherApps: true) }
        Button(m.t("Ajustes…", "Settings…")) { m.page = .settings; openWindow(id: "main"); NSApp.activate(ignoringOtherApps: true) }
        Button(m.t("Encerrar", "Quit")) { NSApp.terminate(nil) }
    }
}

final class Delegate: NSObject, NSApplicationDelegate, UNUserNotificationCenterDelegate {
    func applicationWillTerminate(_ notification: Notification) { Model.shared.cancel() }
    func applicationDidFinishLaunching(_ notification: Notification) {
        signal(SIGPIPE, SIG_IGN)  // motor que sai antes de ler a entrada nao derruba o app
        NSApp.dockTile.badgeLabel = Model.shared.unseen > 0 ? String(Model.shared.unseen) : nil
        NSWorkspace.shared.notificationCenter.addObserver(forName: NSWorkspace.didWakeNotification, object: nil, queue: .main) { _ in
            DispatchQueue.main.asyncAfter(deadline: .now() + 30) { Model.shared.tick() }  // da tempo da rede voltar
        }
        let center = UNUserNotificationCenter.current()
        center.delegate = self
        center.requestAuthorization(options: [.alert, .sound]) { _, _ in }
        Model.shared.reload()
        Model.shared.schedule()
        Model.shared.startUpdates()
    }
    func application(_ application: NSApplication, open urls: [URL]) {
        for url in urls where url.scheme == "moodlesync" { Model.shared.openedFromOutside(url) }
    }
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }
    func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification,
                                withCompletionHandler done: @escaping (UNNotificationPresentationOptions) -> Void) {
        done([.banner, .sound])
    }
    func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse,
                                withCompletionHandler done: @escaping () -> Void) {
        DispatchQueue.main.async { Model.shared.page = .news; NSApp.activate(ignoringOtherApps: true) }
        done()
    }
}

@main
struct MoodleSyncApp: App {
    @NSApplicationDelegateAdaptor(Delegate.self) var delegate
    @ObservedObject var m = Model.shared
    var body: some Scene {
        Window("Keel", id: "main") { MainView(m: m) }
            .commands {
                CommandGroup(replacing: .appSettings) {
                    Button(m.t("Ajustes…", "Settings…")) { m.page = .settings }.keyboardShortcut(",")
                }
                CommandMenu(m.t("Disciplinas", "Courses")) {
                    Button(m.t("Sincronizar agora", "Sync now")) { m.sync() }.keyboardShortcut("r").disabled(m.busy || !m.status.loggedIn)
                    Button(m.t("Abrir pasta", "Open folder")) { m.open(m.status.root) }.keyboardShortcut("o")
                    Divider()
                    Button(m.t("Início", "Home")) { m.page = .home }.keyboardShortcut("1")
                    Button(m.t("Minhas disciplinas", "My courses")) { m.page = .mine }.keyboardShortcut("2")
                    Button(m.t("Novidades", "News")) { m.page = .news }.keyboardShortcut("3")
                }
            }
        MenuBarExtra(isInserted: $m.showMenuBar) { MenuView(m: m) } label: { Image(nsImage: m.menuImage) }
    }
}
