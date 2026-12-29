import SwiftUI
import AppKit
import UserNotifications
import ServiceManagement
import AuthenticationServices
import NaturalLanguage
import EventKit
#if canImport(Translation)
import Translation
#endif

// MARK: - Modelos

struct Course: Decodable, Identifiable {
    let id: Int; let name: String; let semester: String?; let custom: Bool?
    var selected: Bool; let dir: String; let files: Int?; let category: String?; let mb: Double?
    var teachers: [String]? = nil
    var state: String? = nil  // "ongoing" | "finished", pelo calendario ou marcado a mao
    var marked: Bool? = nil; var aside: Bool? = nil  // marcada a mao; vai para Finalizadas
    var hidden: Bool? = nil  // fora da lista, por escolha do aluno

    // cada palavra pode estar no nome, no codigo ou no professor, em qualquer ordem e sem acento
    func matches(_ query: String) -> Bool {
        let text = ([name, Cross.text(name)] + (teachers ?? [])).joined(separator: " ")
        return Cross.match(query, in: text)
    }
}
struct FileItem: Decodable, Identifiable {
    let id: String; let name: String; let courseId: Int; let course: String; let author: String; let path: String; let at: String

    func matches(_ query: String) -> Bool {
        let text = [name, course, Cross.text(course), author].joined(separator: " ")
        return Cross.match(query, in: text)
    }
}
struct Found: Decodable, Identifiable {
    let id: Int; let name: String; let category: String; let teachers: [String]; let summary: String
    var enrol: String; var reason: String; let url: String
    var canJoin: Bool { enrol == "open" || enrol == "key" }

    func matches(_ query: String) -> Bool {
        let text = ([name, Cross.text(name), category] + teachers).joined(separator: " ")
        return Cross.match(query, in: text)
    }
}
struct AgendaEvent: Decodable, Identifiable {
    let title: String; let subject: String; let start: String; let end: String; let location: String; let course: Int?; let exam: Bool
    var id: String { start + title }
    var startDate: Date { agendaDate(start) }
    var endDate: Date { agendaDate(end) }
    var session: String { title.hasPrefix(subject + " - ") ? String(title.dropFirst(subject.count + 3)) : title }
}
struct Agenda: Decodable {
    struct Unknown: Decodable, Identifiable { let name: String; let key: String; let count: Int; let start: String; var id: String { key } }
    struct Choice: Decodable, Identifiable { let id: Int; let name: String }
    let classes: [AgendaEvent]; let exams: [AgendaEvent]; let unknown: [Unknown]; let courses: [Choice]
    let source: String; let at: String; let count: Int; let hasLink: Bool; let zone: String
}
func agendaDate(_ text: String) -> Date { ISO8601DateFormatter().date(from: text) ?? .distantPast }

// Calendario do Mac: a reserva quando o link nao responde. So le.
enum MacCalendar {
    static let store = EKEventStore()
    static var allowed: Bool { EKEventStore.authorizationStatus(for: .event) == .fullAccess }
    static func request(_ done: @escaping (Bool) -> Void) {
        store.requestFullAccessToEvents { ok, _ in DispatchQueue.main.async { store.reset(); done(ok) } }
    }
    static var names: [String] { allowed ? Array(Set(store.calendars(for: .event).map(\.title))).sorted() : [] }
    static func events(_ name: String) -> [[String: String]] {
        let chosen = store.calendars(for: .event).filter { $0.title == name }
        guard allowed, !chosen.isEmpty else { return [] }
        let f = ISO8601DateFormatter()
        let range = store.predicateForEvents(withStart: Date().addingTimeInterval(-400 * 86400), end: Date().addingTimeInterval(400 * 86400), calendars: chosen)
        return store.events(matching: range).map {
            ["title": $0.title ?? "", "start": f.string(from: $0.startDate), "end": f.string(from: $0.endDate),
             "location": $0.location ?? "", "zone": $0.timeZone?.identifier ?? ""]
        }
    }
}
struct News: Decodable, Identifiable {
    let id: Int; let kind: String; let course: String; let title: String; let path: String; let at: String
}
struct Status: Decodable {
    var termStart: String? = nil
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
    case home, agenda, mine, others, enroll, files, news, settings, help
    var id: String { rawValue }
    var icon: String {
        switch self {
        case .home: return "house"
        case .mine: return "graduationcap"
        case .others: return "globe.europe.africa"
        case .news: return "bell"
        case .files: return "doc.on.doc"
        case .enroll: return "person.badge.plus"
        case .agenda: return "calendar"
        case .settings: return "gearshape"
        case .help: return "questionmark.circle"
        }
    }
}

// icones que vao dentro do app
let imageCache = NSCache<NSString, NSImage>()
func iconImage(_ name: String) -> NSImage? {
    if let done = imageCache.object(forKey: name as NSString) { return done }
    guard let image = ["png", "jpg"].lazy.compactMap({ Bundle.main.url(forResource: name, withExtension: $0) }).first.flatMap({ NSImage(contentsOf: $0) }) else { return nil }
    imageCache.setObject(image, forKey: name as NSString)
    return image
}

final class AuthAnchor: NSObject, ASWebAuthenticationPresentationContextProviding {
    func presentationAnchor(for session: ASWebAuthenticationSession) -> ASPresentationAnchor {
        NSApp.keyWindow ?? NSApp.windows.first ?? ASPresentationAnchor()
    }
}

// MARK: - Estado do app

// Busca cruzada: cada nome de disciplina ganha versoes em portugues, ingles e frances,
// feitas pelo tradutor do proprio macOS (nada sai do Mac). A tela continua com o nome oficial.
enum Cross {
    static let file = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask)[0].appendingPathComponent("Keel/traducoes.json")
    // so na thread principal
    static var saved: [String: [String]] = (try? JSONDecoder().decode([String: [String]].self, from: Data(contentsOf: file))) ?? [:]

    // o tradutor da uma versao so; estas sao as outras formas que alguem digitaria
    static let synonyms = [
        ["inteligência artificial", "artificial intelligence", "intelligence artificielle", "IA", "AI"],
        ["aprendizado de máquina", "aprendizagem automática", "machine learning", "apprentissage automatique", "ML"],
        ["banco de dados", "base de dados", "bases de dados", "database", "base de données", "bases de données", "BD", "DB"],
        ["visão computacional", "visão por computador", "computer vision", "vision par ordinateur", "vision informatique"],
        ["processamento de sinais", "processamento de sinal", "tratamento do sinal", "signal processing", "traitement du signal"],
        ["engenharia de software", "software engineering", "génie logiciel", "ingénierie logicielle"],
        ["sistemas operacionais", "sistemas operativos", "operating system", "systèmes d'exploitation", "SO", "OS"],
    ]

    // cada palavra da busca precisa aparecer; sigla curta so vale como palavra inteira ("IA" nao e "engenharia")
    static func match(_ query: String, in text: String) -> Bool {
        let fold: (String) -> String = { $0.folding(options: [.caseInsensitive, .diacriticInsensitive], locale: nil) }
        let words = Set(fold(text).split { !$0.isLetter && !$0.isNumber }.map(String.init))
        let skip: Set = ["de", "da", "do", "du", "of", "la", "le"]
        return query.split(whereSeparator: \.isWhitespace).map(String.init).allSatisfy { q in
            let f = fold(q)
            if f.count > 2 { return text.localizedStandardContains(q) }
            return skip.contains(f) || words.contains(f)
        }
    }

    // so na thread principal; montar a cada tecla travava listas longas
    static var cached: [String: String] = [:]
    static func text(_ name: String) -> String {
        if let done = cached[name] { return done }
        let title = splitName(name).0
        var all = saved[title] ?? []
        let base = ([title] + all).joined(separator: " | ").replacingOccurrences(of: "’", with: "'")
        for group in synonyms where group.contains(where: { $0.count > 4 && base.localizedStandardContains($0) }) { all += group }
        let result = all.joined(separator: " | ")
        cached[name] = result
        return result
    }

    static func store(_ new: [String: [String]]) {
        saved.merge(new) { $1 }
        cached = [:]
        try? FileManager.default.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
        try? JSONEncoder().encode(saved).write(to: file, options: .atomic)
    }

    static func language(_ title: String) -> String {
        let r = NLLanguageRecognizer()
        r.languageConstraints = [.english, .french, .portuguese]
        r.processString(title)
        return r.dominantLanguage?.rawValue ?? "en"
    }

    // devolve o que conseguiu traduzir e se falta baixar algum idioma no macOS
    static func translate(_ titles: [String]) async -> ([String: [String]], Bool) {
        var out: [String: [String]] = [:], missing = false
        #if compiler(>=6.2) && canImport(Translation)
        if #available(macOS 26.0, *) {
            let codes = ["pt": "pt-BR", "en": "en", "fr": "fr"]
            var failed: Set<String> = []
            for (source, names) in Dictionary(grouping: titles, by: language) {
                for target in ["pt", "en", "fr"] where target != source {
                    guard let from = codes[source], let to = codes[target] else { continue }
                    let a = Locale.Language(identifier: from), b = Locale.Language(identifier: to)
                    guard await LanguageAvailability().status(from: a, to: b) == .installed else { missing = true; failed.formUnion(names); continue }
                    do {
                        let session = TranslationSession(installedSource: a, target: b)
                        let done = try await session.translations(from: names.map { .init(sourceText: $0) })
                        for r in done { out[r.sourceText, default: []].append(r.targetText) }
                    } catch { failed.formUnion(names) }
                }
            }
            failed.forEach { out[$0] = nil }  // incompleto: tenta de novo na proxima abertura
        }
        #endif
        return (out, missing)
    }
}

final class Model: ObservableObject, @unchecked Sendable {  // so muda na thread principal
    static let shared = Model()
    @Published var needsLanguages = false
    @Published var agenda: Agenda? = nil
    @Published var agendaBusy = false
    @Published var agendaNote = ""
    @Published var agendaCalendar = UserDefaults.standard.string(forKey: "agendaCalendar") ?? "" {
        didSet { UserDefaults.standard.set(agendaCalendar, forKey: "agendaCalendar") }
    }
    var agendaOn: Bool { !agendaCalendar.isEmpty || agenda?.hasLink == true }
    func loadAgenda(then: (() -> Void)? = nil) {
        engine("agenda") { data, r in
            if r.ok == true, let a = try? JSONDecoder().decode(Agenda.self, from: data) { self.agenda = a }
            else {  // nunca falhar calado: a tela ficaria vazia como se nada tivesse sido escolhido
                self.agendaNote = self.t("Não consegui mostrar o calendário: \(r.error ?? "resposta inesperada")", "Could not show the calendar: \(r.error ?? "unexpected reply")")
            }
            then?()
        }
    }
    // o motor tenta o link; os eventos do Mac vao junto como reserva
    func refreshAgenda(then: (() -> Void)? = nil) {
        guard agendaOn else { then?(); return }
        // ja lendo: repete ao terminar, para uma fonte escolhida agora nao ser ignorada
        guard !agendaBusy else { agendaAgain.append(then); return }
        agendaBusy = true
        let calendar = agendaCalendar
        DispatchQueue.global(qos: .userInitiated).async {
            let events = calendar.isEmpty ? [] : MacCalendar.events(calendar)
            DispatchQueue.main.async { self.sendAgenda(events, then: then) }
        }
    }
    private func sendAgenda(_ events: [[String: String]], then: (() -> Void)?) {
        engine("agenda-refresh", ["events": events]) { data, r in
            struct Out: Decodable { let source: String; let count: Int; let linkError: String }
            let out = try? JSONDecoder().decode(Out.self, from: data)
            if r.ok != true { self.agendaNote = r.error ?? "?" }
            else if let out, out.count == 0 {
                self.agendaNote = out.linkError.isEmpty ? self.t("Nenhum evento encontrado. Ficou o que já havia.", "No events found. Kept what was there.") : out.linkError
            } else if let out, !out.linkError.isEmpty {
                self.agendaNote = self.t("\(out.linkError). Usando o Calendário do Mac.", "\(out.linkError). Using the Mac calendar.")
            } else { self.agendaNote = "" }
            self.loadAgenda {
                self.agendaBusy = false; self.reload(); then?()
                if !self.agendaAgain.isEmpty {
                    let waiting = self.agendaAgain; self.agendaAgain = []
                    self.refreshAgenda { waiting.forEach { $0?() } }
                }
            }
        }
    }
    private var agendaAgain: [(() -> Void)?] = []
    func startAgenda() { loadAgenda { self.refreshAgenda() } }
    func useCalendar(_ name: String) { agendaCalendar = name; refreshAgenda() }
    func setCalendarLink(_ url: String) {
        engine("agenda-link", ["url": url]) { _, r in
            guard r.ok == true else { self.agendaNote = r.error ?? "?"; return }
            self.loadAgenda { self.refreshAgenda() }
        }
    }
    func mapSubject(_ name: String, _ course: Int) {
        engine("agenda-map", ["name": name, "course": course]) { _, _ in self.loadAgenda { self.reload() } }
    }
    @Published var translating = false
    private var triedTitles: Set<String> = []
    // traduz aos poucos o que ainda nao tem traducao, sem travar a tela
    func translateNames() {
        guard !translating else { return }
        let names = (status.courses + status.catalog).map(\.name) + (found ?? []).map(\.name) + (files ?? []).map(\.course)
        var batch: [String] = []
        for name in names {
            let title = splitName(name).0
            if Cross.saved[title] == nil && !triedTitles.contains(title) { triedTitles.insert(title); batch.append(title) }
            if batch.count == 40 { break }
        }
        guard !batch.isEmpty else { return }
        translating = true
        Task.detached {
            let (done, missing) = await Cross.translate(batch)
            DispatchQueue.main.async {
                Cross.store(done)
                if missing { self.needsLanguages = true }
                self.translating = false  // publica: as buscas na tela se refazem
                self.translateNames()
            }
        }
    }
    @Published var status = Status()
    @Published var page: Page? = .home { didSet { if oldValue != page { search = "" } } }
    @Published var busy = false
    @Published var busyText = ""
    @Published var progress: Double? = nil
    @Published var message = "" {
        didSet {
            dismissal?.cancel()
            guard !message.isEmpty, !offline else { return }
            let work = DispatchWorkItem { [weak self] in self?.message = "" }
            dismissal = work
            DispatchQueue.main.asyncAfter(deadline: .now() + 8, execute: work)
        }
    }
    private var dismissal: DispatchWorkItem?
    @Published var offline = false
    @Published var unseen = UserDefaults.standard.integer(forKey: "unseen") {
        didSet {
            UserDefaults.standard.set(unseen, forKey: "unseen")
            NSApp?.dockTile.badgeLabel = unseen > 0 ? String(unseen) : nil
        }
    }
    @Published var search = ""
    @Published var files: [FileItem]? = nil
    @Published var fileTeacher: String? = nil
    @Published var fileCourse: Int? = nil
    @Published var enrollQuery = ""
    @Published var found: [Found]? = nil
    @Published var foundAt = ""
    @Published var searching = false
    @Published var onlyJoinable = false
    @Published var byTeacher = false
    @Published var enrollTeacher: String? = nil
    var statusQueue: [Int] = [], statusBusy = false, listNumber = 0
    @Published var pendingEnrol: Set<Int> = []
    @Published var searchError = ""
    @Published var renumberCourse: Course? = nil
    @Published var renumberMoves: [[String: String]] = []
    @Published var loaded = false
    @Published var tourStep: Int? = nil
    @Published var confirmLogout = false
    @Published var confirmForgetLink = false
    @Published var language = savedLanguage()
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
            env["MOODLESYNC_LANG"] = savedLanguage()
            task.environment = env
            let out = Pipe(), inp = Pipe()
            task.standardOutput = out; task.standardInput = inp; task.standardError = FileHandle.nullDevice
            var last = Data(), buffer = Data()
            if progress != nil { DispatchQueue.main.async { self.running = task; self.cancellable = true } }
            var launched = false
            do {
                try task.run()
                launched = true  // sem isto, perguntar como terminou um motor que nem abriu derrubava o app
                try inp.fileHandleForWriting.write(contentsOf: (try? JSONSerialization.data(withJSONObject: input)) ?? Data())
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
                done(last, launched && !task.isRunning && task.terminationReason == .uncaughtSignal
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
        updater = Timer.scheduledTimer(withTimeInterval: 6 * 3600, repeats: true) { _ in self.checkUpdate(); self.refreshAgenda() }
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

    // a lista toda fica guardada; so volta ao Moodle na primeira vez ou em "Atualizar"
    func loadCourses(refresh: Bool = false) {
        guard !searching else { return }
        searching = true; searchError = ""; listNumber += 1
        let number = listNumber
        engine("browse", ["refresh": refresh]) { data, r in
            guard number == self.listNumber else { return }
            self.searching = false
            struct Out: Decodable { let courses: [Found]; let at: String }
            if r.ok == true, let out = try? JSONDecoder().decode(Out.self, from: data) {
                self.found = out.courses; self.foundAt = out.at; self.statusQueue = []
                self.translateNames()
                self.offline = false; self.message = ""
            } else { self.searchError = r.error ?? "?"; self.fail(r) }
        }
    }
    func forgetCourses() { listNumber += 1; searching = false; found = nil; searchError = ""; enrollTeacher = nil; statusQueue = []; pendingEnrol = [] }
    // confere so o que aparece na tela, em lotes, para nao bombardear o Moodle
    func needStatus(_ course: Found) {
        guard course.enrol.hasPrefix("check"), !statusQueue.contains(course.id) else { return }
        statusQueue.append(course.id)
        if !statusBusy { statusBusy = true; DispatchQueue.main.asyncAfter(deadline: .now() + 0.3) { self.nextStatus() } }
    }
    private func nextStatus() {
        let batch = Array(statusQueue.suffix(8))  // o que apareceu por ultimo e o que esta sendo visto
        guard !batch.isEmpty else { statusBusy = false; return }
        let number = listNumber
        engine("enrol-status", ["courses": batch]) { data, r in
            struct State: Decodable { let id: Int; let enrol: String; let reason: String }
            struct Out: Decodable { let states: [State] }
            self.statusQueue.removeAll { batch.contains($0) }
            guard number == self.listNumber, r.ok == true, let out = try? JSONDecoder().decode(Out.self, from: data) else {
                self.statusQueue = []; self.statusBusy = false
                if number == self.listNumber && r.ok != true { self.fail(r) }
                return
            }
            var list = self.found ?? []
            for s in out.states {
                if let i = list.firstIndex(where: { $0.id == s.id }) { list[i].enrol = s.enrol; list[i].reason = s.reason }
            }
            self.found = list
            self.nextStatus()
        }
    }
    // a matricula e feita na pagina do proprio Moodle: o Keel so le
    func openEnrol(_ course: Found) {
        guard let url = URL(string: course.url), ["https", "http"].contains(url.scheme?.lowercased() ?? "") else { return }
        if course.enrol != "enrolled" { pendingEnrol.insert(course.id) }
        NSWorkspace.shared.open(url)
    }
    func recheckEnrol(asked: Int? = nil) {
        for id in pendingEnrol where asked == nil || asked == id {
            engine("enrol-check", ["course": id]) { data, r in
                struct Out: Decodable { let enrolled: Bool }
                guard r.ok == true, (try? JSONDecoder().decode(Out.self, from: data))?.enrolled == true else {
                    if asked != nil {
                        if r.ok == true { self.message = self.t("O Moodle ainda não mostra você nessa disciplina.", "Moodle does not show you in that course yet.") }
                        else { self.fail(r) }
                    }
                    return
                }
                guard self.pendingEnrol.remove(id) != nil else { return }
                if let i = self.found?.firstIndex(where: { $0.id == id }) { self.found?[i].enrol = "enrolled" }
                self.message = self.t("Matrícula confirmada. Para baixar, marque a disciplina em Minhas disciplinas.",
                                      "Enrolment confirmed. To download it, tick the course in My courses.")
                if !self.busy { self.refreshCourses() }
            }
        }
    }
    func loadFiles() {
        engine("files") { data, r in
            struct Out: Decodable { let files: [FileItem] }
            if r.ok == true, let out = try? JSONDecoder().decode(Out.self, from: data) {
                self.files = out.files
                self.translateNames()
                if !out.files.contains(where: { $0.author == self.fileTeacher }) { self.fileTeacher = nil }
                if !out.files.contains(where: { $0.courseId == self.fileCourse }) { self.fileCourse = nil }
            } else { self.files = self.files ?? []; self.fail(r) }
        }
    }
    func showFiles(course: Int) { page = .files; fileTeacher = nil; fileCourse = course }

    func reload(then: (() -> Void)? = nil) {
        if files != nil { loadFiles() }
        engine("status") { data, r in
            self.loaded = true
            if r.ok == true, let s = try? JSONDecoder().decode(Status.self, from: data) {
                self.status = s
                self.translateNames()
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
        // calendario primeiro: ele decide o que vai para "Finalizadas"
        guard agendaOn && !busy else { syncNow(others: others, restore: restore); return }
        busy = true; busyText = t("Lendo o calendário", "Reading the calendar"); progress = nil
        refreshAgenda { self.busy = false; self.syncNow(others: others, restore: restore) }
    }
    private func syncNow(others: Bool, restore: Bool) {
        job(t("Sincronizando", "Syncing"), "sync", ["others": others, "restore": restore]) { r in
            let errors = r.errors?.count ?? 0
            self.message = self.t("Pronto: \(r.downloaded ?? 0) arquivo(s) baixado(s).", "Done: \(r.downloaded ?? 0) file(s) downloaded.")
                + (errors > 0 ? self.t(" \(errors) problema(s), veja Início.", " \(errors) issue(s), see Home.") : "")
            if !(self.page == .news && NSApp.isActive) { self.unseen += r.events ?? 0 }
            for n in r.notifications ?? [] { self.notify(n.title, n.body) }
        }
    }

    // listas gravadas por versoes anteriores nao tem professores: busca uma vez por abertura do app
    private var askedTeachers = false
    func fetchTeachersOnce() {
        guard !askedTeachers, !busy, status.loggedIn, status.courses.contains(where: { $0.teachers == nil }) else { return }
        askedTeachers = true
        refreshCourses()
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
        // decide pelo destino real: um atalho "aula.pdf" pode apontar para um programa
        let url = URL(fileURLWithPath: path).resolvingSymlinksInPath()
        let index = URL(fileURLWithPath: status.root + "/_INDEX.html").resolvingSymlinksInPath()
        let kind = url.pathExtension.lowercased()
        let safe: Set<String> = ["pdf", "txt", "md", "csv", "tsv", "rtf", "doc", "docx", "ppt", "pptx", "xls", "xlsx",
                                 "odt", "odp", "ods", "pages", "key", "numbers", "png", "jpg", "jpeg", "gif", "heic",
                                 "webp", "tif", "tiff", "bmp", "mp3", "m4a", "wav", "mp4", "mov", "m4v", "srt", "vtt",
                                 "epub", "ipynb"]
        if folder.boolValue && !NSWorkspace.shared.isFilePackage(atPath: url.path) || safe.contains(kind)
            || url.path == index.path {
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

private func tone(_ light: (Double, Double, Double), _ dark: (Double, Double, Double)) -> Color {
    Color(nsColor: NSColor(name: nil) { a in
        let c = a.bestMatch(from: [.aqua, .darkAqua]) == .darkAqua ? dark : light
        return NSColor(srgbRed: c.0, green: c.1, blue: c.2, alpha: 1)
    })
}

// cobre: mais escuro no modo claro (contraste), mais claro no escuro
let copper = tone((0.706, 0.294, 0.153), (0.902, 0.510, 0.349))
let canvas = tone((0.975, 0.962, 0.950), (0.105, 0.098, 0.110))
let surface = tone((1.0, 1.0, 1.0), (0.150, 0.141, 0.157))
let teal = tone((0.055, 0.455, 0.455), (0.353, 0.753, 0.733))
let indigo = tone((0.310, 0.310, 0.690), (0.604, 0.604, 0.941))
let gold = tone((0.620, 0.420, 0.020), (0.929, 0.737, 0.333))
let rose = tone((0.690, 0.220, 0.380), (0.929, 0.502, 0.639))
let leaf = tone((0.200, 0.480, 0.220), (0.510, 0.780, 0.480))
let tileColors = [copper, teal, indigo, gold, rose, leaf]

// ilustracoes que vao dentro do app: calm, offline, done
struct Art: View {
    let name: String; var size: CGFloat = 180
    var body: some View {
        if let image = iconImage(name) {
            Image(nsImage: image).resizable().interpolation(.high).scaledToFit()
                .frame(width: size, height: size * 0.85).accessibilityHidden(true)
        }
    }
}

// MARK: - Componentes

struct CardStyle: ViewModifier {
    var padding: CGFloat = 16
    func body(content: Content) -> some View {
        content.padding(padding).frame(maxWidth: .infinity, alignment: .leading)
            .background(surface, in: RoundedRectangle(cornerRadius: 16, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: 16, style: .continuous).strokeBorder(Color.primary.opacity(0.07)))
            .shadow(color: .black.opacity(0.06), radius: 8, y: 3)
    }
}
extension View {
    func card(padding: CGFloat = 16) -> some View { modifier(CardStyle(padding: padding)) }
}

struct IconTile: View {
    let symbol: String; let color: Color; var size: CGFloat = 36
    var body: some View {
        Image(systemName: symbol).font(.system(size: size * 0.45, weight: .semibold)).foregroundStyle(color)
            .frame(width: size, height: size)
            .background(color.opacity(0.15), in: RoundedRectangle(cornerRadius: size * 0.3, style: .continuous))
            .accessibilityHidden(true)
    }
}

struct LanguagesHint: View {
    @ObservedObject var m: Model
    var body: some View {
        if m.needsLanguages {
            Text(m.t("Para buscar em português, inglês e francês, baixe os três em Ajustes do Sistema → Geral → Idioma e Região → Idiomas de Tradução.",
                     "To search in Portuguese, English and French, download all three in System Settings → General → Language & Region → Translation Languages."))
                .font(.caption).foregroundStyle(.secondary)
        }
    }
}

struct PageHeader: View {
    let title: String; let subtitle: String
    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(title).font(.system(size: 26, weight: .bold))
            Text(subtitle).font(.callout).foregroundStyle(.secondary).lineLimit(3)
        }
    }
}

struct SearchField: View {
    let prompt: String; @Binding var text: String
    @FocusState private var focused: Bool
    var body: some View {
        HStack(spacing: 6) {
            Image(systemName: "magnifyingglass").foregroundStyle(.secondary)
            TextField(prompt, text: $text).textFieldStyle(.plain).onExitCommand { text = "" }.focused($focused)
            if !text.isEmpty { Button { text = "" } label: { Image(systemName: "xmark.circle.fill") }.buttonStyle(.plain).foregroundStyle(.secondary).accessibilityLabel(savedLanguage() == "en" ? "Clear search" : "Limpar busca") }
        }
        .padding(.horizontal, 10).padding(.vertical, 6)
        .background(surface, in: Capsule()).overlay(Capsule().strokeBorder(Color.primary.opacity(0.1)))
        .background(Button("") { focused = true }.keyboardShortcut("f").opacity(0).accessibilityHidden(true))
    }
}

struct Empty: View {
    let art: String; let title: String; let text: String
    var body: some View {
        VStack(spacing: 8) {
            Art(name: art, size: 190)
            Text(title).font(.title3.weight(.semibold))
            Text(text).foregroundStyle(.secondary).multilineTextAlignment(.center).frame(maxWidth: 340)
        }.frame(maxWidth: .infinity, maxHeight: .infinity)
    }
}

func bytesText(_ value: Int64) -> String { ByteCountFormatter.string(fromByteCount: value, countStyle: .file) }

// O idioma escolhido no app; antes disso, o do Mac (portugues ou, para qualquer outro, ingles).
func savedLanguage() -> String {
    UserDefaults.standard.string(forKey: "language")
        ?? ((Locale.preferredLanguages.first ?? "").hasPrefix("pt") ? "pt" : "en")
}

func appLocale() -> Locale { Locale(identifier: savedLanguage() == "en" ? "en_GB" : "pt_BR") }
func parseDate(_ iso: String) -> Date? { ISO8601DateFormatter().date(from: iso) }

func localDate(_ iso: String) -> String {
    guard let d = parseDate(iso) else { return iso }
    return d.formatted(.dateTime.day().month(.abbreviated).year().hour().minute().locale(appLocale()))
}

func relativeDate(_ iso: String) -> String {
    guard let d = parseDate(iso) else { return iso }
    if abs(d.timeIntervalSinceNow) < 60 { return savedLanguage() == "en" ? "just now" : "agora há pouco" }
    let f = RelativeDateTimeFormatter(); f.locale = appLocale(); f.unitsStyle = .full
    return f.localizedString(for: d, relativeTo: Date())
}

// "Nome da disciplina (M1-IT-005-R)" -> nome e codigo separados
func splitName(_ name: String) -> (String, String) {
    guard name.hasSuffix(")"), let open = name.lastIndex(of: "(") else { return (name, "") }
    let title = String(name[..<open]).trimmingCharacters(in: .whitespaces)
    let code = String(name[name.index(after: open)..<name.index(before: name.endIndex)])
    return title.isEmpty ? (name, "") : (title, code)
}

struct Monogram: View {
    let id: Int; let name: String
    var body: some View {
        let words = name.split { !$0.isLetter && !$0.isNumber }.filter { $0.count > 2 }
        let letters = words.prefix(2).compactMap { $0.first }.map { String($0) }.joined().uppercased()
        let color = tileColors[abs(id) % tileColors.count]
        Text(letters.isEmpty ? "?" : letters).font(.system(size: 14, weight: .bold)).foregroundStyle(color)
            .frame(width: 40, height: 40)
            .background(color.opacity(0.15), in: RoundedRectangle(cornerRadius: 12, style: .continuous))
            .accessibilityHidden(true)
    }
}

func newsSymbol(_ n: News) -> String {
    if n.kind == "announcement" { return "megaphone.fill" }
    if n.kind == "removed" { return "trash.fill" }
    if n.kind == "failed" { return "exclamationmark.triangle.fill" }
    switch URL(fileURLWithPath: n.path).pathExtension.lowercased() {
    case "pdf": return "doc.richtext.fill"
    case "ppt", "pptx", "key", "odp": return "rectangle.on.rectangle.angled"
    case "xls", "xlsx", "csv", "ods": return "tablecells.fill"
    case "zip", "gz", "tar", "rar", "7z": return "doc.zipper"
    case "mp4", "mov", "m4v": return "play.rectangle.fill"
    case "png", "jpg", "jpeg": return "photo.fill"
    case "webloc": return "link"
    case "py", "java", "c", "cpp", "m", "ipynb": return "chevron.left.forwardslash.chevron.right"
    default: return "doc.fill"
    }
}

struct NewsRow: View {
    @ObservedObject var m: Model
    let item: News
    var body: some View {
        Button { m.open(item.path) } label: {
            HStack(spacing: 12) {
                IconTile(symbol: newsSymbol(item), color: item.kind == "updated" ? rose : item.kind == "failed" ? gold : copper)
                VStack(alignment: .leading, spacing: 2) {
                    Text(item.title).fontWeight(.medium).lineLimit(1).truncationMode(.middle)
                    Text(splitName(item.course).0 + " · " + relativeDate(item.at)).font(.caption).foregroundStyle(.secondary).lineLimit(1)
                }
                Spacer(minLength: 8)
                if item.kind == "updated" {
                    Text(m.t("VERSÃO NOVA", "NEW VERSION")).font(.system(size: 9, weight: .bold)).foregroundStyle(rose)
                        .padding(.horizontal, 7).padding(.vertical, 3).background(rose.opacity(0.14), in: Capsule())
                }
                if !item.path.isEmpty { Image(systemName: "arrow.up.right").font(.caption).foregroundStyle(.tertiary) }
            }.contentShape(Rectangle())
        }
        .buttonStyle(.plain).disabled(item.path.isEmpty)
        .help(localDate(item.at))
        .onDrag { item.path.isEmpty ? NSItemProvider() : NSItemProvider(contentsOf: URL(fileURLWithPath: item.path)) ?? NSItemProvider() }
        .contextMenu {
            if !item.path.isEmpty { Button(m.t("Mostrar no Finder", "Show in Finder")) { m.reveal(item.path) } }
        }
    }
}

// MARK: - Inicio

struct ConnectView: View {
    @ObservedObject var m: Model
    @AppStorage("address") private var address = ""
    @Environment(\.colorScheme) private var scheme
    var title: some View {
        Text(m.t("Oi! Vamos conectar seu Moodle", "Hi! Let's connect your Moodle")).font(.system(size: 26, weight: .bold))
    }
    var subtitle: some View {
        Text(m.t("Dois passos, e os arquivos das suas disciplinas passam a chegar sozinhos.", "Two steps, and your course files start arriving on their own.")).foregroundStyle(.secondary)
    }
    // Abertura com o no a direita e o texto na metade livre; sem a imagem, volta ao desenho antigo.
    @ViewBuilder var header: some View {
        // Sem a versao clara, a escura serve nos dois temas e o texto fica claro por cima dela.
        let light = scheme == .dark ? nil : iconImage("welcome-light")
        if let image = light ?? iconImage("welcome-dark") {
            Color.clear.frame(height: 270)
                .overlay { Image(nsImage: image).resizable().interpolation(.high).scaledToFill().accessibilityHidden(true) }
                .clipped()
                .overlay(alignment: .leading) {
                    GeometryReader { g in
                        VStack(alignment: .leading, spacing: 8) { title; subtitle }
                            .padding(.leading, 24)
                            .frame(width: g.size.width * 0.54, height: g.size.height, alignment: .leading)
                            .environment(\.colorScheme, light == nil ? .dark : .light)
                    }
                }
                .clipShape(RoundedRectangle(cornerRadius: 20, style: .continuous))
                .overlay(RoundedRectangle(cornerRadius: 20, style: .continuous).strokeBorder(Color.primary.opacity(0.07)))
                .frame(maxWidth: 640)
        } else {
            Art(name: "done", size: 170)
            VStack(spacing: 6) { title; subtitle }.multilineTextAlignment(.center)
        }
    }
    var body: some View {
        VStack(spacing: 18) {
            header
            VStack(alignment: .leading, spacing: 14) {
                HStack(spacing: 10) {
                    IconTile(symbol: "1.circle.fill", color: copper)
                    TextField(m.t("Endereço do Moodle (ex.: moodle.escola.edu)", "Moodle address (e.g. moodle.school.edu)"), text: $address)
                        .textFieldStyle(.roundedBorder).onSubmit { m.set(["url": address]) }
                    Button(m.t("Salvar", "Save")) { m.set(["url": address]) }.disabled(address.isEmpty || m.busy)
                }
                HStack(spacing: 10) {
                    IconTile(symbol: "2.circle.fill", color: teal)
                    VStack(alignment: .leading, spacing: 2) {
                        Text(m.t("Entre com sua conta", "Sign in with your account"))
                        Text(m.t("O app não vê sua senha. O acesso fica no Keychain do Mac.", "The app never sees your password. Access is kept in the Mac Keychain.")).font(.caption).foregroundStyle(.secondary)
                    }
                    Spacer()
                    Button(m.t("Entrar no Moodle", "Sign in to Moodle")) { m.login() }.buttonStyle(.borderedProminent).controlSize(.large).disabled(m.status.url.isEmpty)
                }
                DisclosureGroup(m.t("A janela não funcionou?", "Window not working?")) {
                    VStack(alignment: .leading, spacing: 6) {
                        HStack {
                            Button(m.t("1. Entrar no navegador", "1. Sign in in the browser")) {
                                if let u = URL(string: m.status.url + "/login/index.php") { NSWorkspace.shared.open(u) }
                            }
                            Button(m.t("2. Conectar o app", "2. Connect the app")) { m.loginInBrowser() }
                        }.disabled(m.status.url.isEmpty)
                        Text(m.t("Menos seguro: outro app instalado poderia interceptar o retorno.", "Less safe: another installed app could intercept the reply.")).font(.caption).foregroundStyle(.secondary)
                    }.padding(.top, 6)
                }.font(.callout)
            }.card(padding: 20).frame(maxWidth: 520)
        }
        .frame(maxWidth: .infinity).padding(.top, 8)
        .onAppear { address = m.status.url }
    }
}

struct Stat: View {
    let symbol: String; let color: Color; let value: String; let label: String
    var body: some View {
        HStack(spacing: 10) {
            IconTile(symbol: symbol, color: color)
            VStack(alignment: .leading, spacing: 1) {
                Text(value).font(.system(size: 18, weight: .bold)).lineLimit(1).minimumScaleFactor(0.6)
                Text(label).font(.caption).foregroundStyle(.secondary).lineLimit(1)
            }
            Spacer(minLength: 0)
        }.card(padding: 12)
    }
}

struct HomeView: View {
    @ObservedObject var m: Model
    var greeting: String {
        let h = Calendar.current.component(.hour, from: Date())
        return h >= 5 && h < 12 ? m.t("Bom dia!", "Good morning!") : h >= 12 && h < 18 ? m.t("Boa tarde!", "Good afternoon!") : m.t("Boa noite!", "Good evening!")
    }
    var headline: String {
        if m.busy { return m.t("Trabalhando nisso…", "Working on it…") }
        if m.offline { return m.t("Não consegui falar com o Moodle. A VPN está ligada?", "I couldn't reach Moodle. Is the VPN on?") }
        if !m.status.errors.isEmpty { return m.t("Quase tudo certo. Veja os avisos abaixo.", "Almost there. See the notes below.") }
        if !m.status.courses.contains(where: { $0.selected }) { return m.t("Nenhuma disciplina marcada. Escolha em Minhas disciplinas.", "No course checked. Pick them in My courses.") }
        if m.unseen > 0 { return m.unseen == 1 ? m.t("Chegou 1 novidade para você.", "1 new item for you.") : m.t("Chegaram \(m.unseen) novidades para você.", "\(m.unseen) new items for you.") }
        return m.status.lastSync.isEmpty ? m.t("Pronto para a primeira sincronização.", "Ready for the first sync.") : m.t("Suas disciplinas estão em dia.", "Your courses are up to date.")
    }
    var body: some View {
        TimelineView(.periodic(from: .now, by: 60)) { _ in page }
    }
    var page: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                if !m.loaded {
                    HStack { ProgressView().controlSize(.small); Text(m.t("Carregando…", "Loading…")).foregroundStyle(.secondary) }.padding(.top, 40).frame(maxWidth: .infinity)
                } else if !m.status.loggedIn {
                    ConnectView(m: m)
                } else {
                    hero
                    HStack(spacing: 12) {
                        Stat(symbol: "graduationcap.fill", color: indigo, value: "\(m.status.courses.filter { $0.selected }.count)", label: m.t("disciplinas", "courses"))
                        Stat(symbol: "internaldrive.fill", color: teal, value: bytesText(m.status.bytes ?? 0), label: m.t("no seu Mac", "on your Mac"))
                        Stat(symbol: "clock.fill", color: gold, value: m.status.lastSync.isEmpty ? "—" : relativeDate(m.status.lastSync), label: m.t("última sincronização", "last sync"))
                    }
                    if !m.status.errors.isEmpty { issues }
                    if !m.status.news.isEmpty { recent }
                }
            }.padding(24)
        }
    }
    var hero: some View {
        HStack(spacing: 12) {
            VStack(alignment: .leading, spacing: 10) {
                Text(greeting).font(.system(size: 30, weight: .heavy))
                Text(headline).font(.title3).opacity(0.92).fixedSize(horizontal: false, vertical: true)
                HStack(spacing: 8) {
                    Button { m.sync() } label: {
                        Label(m.offline ? m.t("Tentar de novo", "Try again") : m.t("Sincronizar agora", "Sync now"), systemImage: "arrow.clockwise")
                            .fontWeight(.semibold).padding(.horizontal, 16).padding(.vertical, 9)
                            .foregroundStyle(Color(red: 0.55, green: 0.20, blue: 0.10)).background(.white, in: Capsule())
                    }.buttonStyle(.plain).disabled(m.busy).opacity(m.busy ? 0.6 : 1)
                    if !m.status.courses.contains(where: { $0.selected }) { ghost(m.t("Escolher", "Choose"), "graduationcap.fill") { m.page = .mine } }
                    ghost(m.t("Pasta", "Folder"), "folder.fill") { m.open(m.status.root) }.help(m.status.root)
                    ghost(m.t("Linha do tempo", "Timeline"), "list.number") { m.open(m.status.root + "/_INDEX.html") }
                        .help(m.t("Tudo numerado na ordem de estudo", "Everything numbered in study order"))
                }.padding(.top, 4)
            }
            Spacer(minLength: 0)
            Art(name: m.offline ? "offline" : "done", size: 130)
        }
        .foregroundStyle(.white).padding(22)
        .background(LinearGradient(colors: [Color(red: 0.66, green: 0.26, blue: 0.14), Color(red: 0.36, green: 0.14, blue: 0.20), Color(red: 0.17, green: 0.13, blue: 0.27)],
                                   startPoint: .topLeading, endPoint: .bottomTrailing), in: RoundedRectangle(cornerRadius: 22, style: .continuous))
        .shadow(color: .black.opacity(0.18), radius: 12, y: 6)
    }
    func ghost(_ text: String, _ symbol: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Label(text, systemImage: symbol).padding(.horizontal, 13).padding(.vertical, 9)
                .background(.white.opacity(0.16), in: Capsule())
        }.buttonStyle(.plain)
    }
    var issues: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Label(m.t("Avisos da última vez", "Notes from last time"), systemImage: "exclamationmark.triangle.fill").font(.headline).foregroundStyle(gold)
                Spacer()
                Button(m.t("Copiar", "Copy")) { NSPasteboard.general.clearContents(); NSPasteboard.general.setString(m.status.errors.joined(separator: "\n"), forType: .string) }
            }
            ForEach(Array(m.status.errors.prefix(6).enumerated()), id: \.offset) { Text("• " + $0.element).font(.callout).textSelection(.enabled) }
            if m.status.errors.count > 6 { Text(m.t("e mais \(m.status.errors.count - 6). Use Copiar para ver todos.", "and \(m.status.errors.count - 6) more. Use Copy to see all.")).font(.callout) }
            Text(m.t("O app tenta de novo na próxima sincronização.", "The app retries on the next sync.")).font(.caption).foregroundStyle(.secondary)
        }.card()
    }
    var recent: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Text(m.t("Chegou por último", "Latest arrivals")).font(.headline)
                Spacer()
                Button(m.t("Ver tudo", "See all")) { m.page = .news }.buttonStyle(.plain).foregroundStyle(copper)
            }
            ForEach(Array(m.status.news.prefix(4))) { NewsRow(m: m, item: $0) }
        }.card()
    }
}

// MARK: - Disciplinas

struct CourseRow: View {
    @ObservedObject var m: Model
    let course: Course; let other: Bool
    var body: some View {
        let (title, code) = splitName(course.name)
        let detail = other ? "\(course.files ?? 0) \(m.t("arquivos", "files")) · \(String(format: "%.1f", course.mb ?? 0)) MB"
                           : "\(course.files ?? 0) \(m.t("arquivos baixados", "files downloaded"))"
        HStack(spacing: 12) {
            Monogram(id: course.id, name: title).saturation(course.selected ? 1 : 0)
            VStack(alignment: .leading, spacing: 2) {
                Text(title).fontWeight(.semibold).lineLimit(2)
                let schedule = other ? "" : course.marked == true ? (course.state == "finished" ? m.t("encerrada (marcada por você)", "finished (marked by you)") : m.t("em andamento (marcada por você)", "in progress (marked by you)"))
                    : !m.agendaOn ? "" : course.state == "finished" ? m.t("aulas encerradas", "classes over") : (course.state ?? "").isEmpty ? m.t("fora do calendário", "not in calendar") : ""
                Text([code, detail, schedule].filter { !$0.isEmpty }.joined(separator: " · ")).font(.caption).foregroundStyle(.secondary)
                if let teachers = course.teachers, !teachers.isEmpty { teacherLine(teachers) }
            }.opacity(course.selected ? 1 : 0.65)
            Spacer(minLength: 8)
            Button { m.showFiles(course: course.id) } label: { Image(systemName: "doc.on.doc.fill") }
                .buttonStyle(.borderless).disabled(course.dir.isEmpty).accessibilityLabel(m.t("Ver arquivos", "Show files"))
                .help(m.t("Ver os arquivos desta disciplina", "Show this course's files"))
            Button { m.open(course.dir) } label: { Image(systemName: "folder.fill") }.accessibilityLabel(m.t("Abrir pasta", "Open folder"))
                .buttonStyle(.borderless).disabled(course.dir.isEmpty)
                .help(course.dir.isEmpty ? m.t("Sem arquivos baixados, por isso não há pasta", "No downloaded files, so there is no folder") : m.t("Abrir pasta", "Open folder"))
            if !other {
                Menu {
                    Menu(m.t("Semestre", "Semester")) {
                        ForEach(semesters(), id: \.self) { s in
                            Button { semester(s) } label: { if course.semester == s { Label(s, systemImage: "checkmark") } else { Text(s) } }
                        }
                        Divider()
                        Button(m.t("Automático", "Automatic")) { semester("") }
                    }
                    Menu(m.t("Situação", "Status")) {
                        Button { closed("yes") } label: { check(m.t("Encerrada", "Finished"), course.marked == true && course.state == "finished") }
                        Button { closed("no") } label: { check(m.t("Em andamento", "In progress"), course.marked == true && course.state == "ongoing") }
                        Divider()
                        Button { closed("") } label: { check(m.t("Automático (pelo calendário)", "Automatic (from the calendar)"), course.marked != true) }
                    }
                    Button(m.t("Renumerar arquivos…", "Renumber files…")) { m.previewRenumber(course) }
                    Divider()
                    Button(course.hidden == true ? m.t("Mostrar na lista", "Show in list") : m.t("Ocultar da lista", "Hide from list")) { hide(course.hidden != true) }
                } label: { Image(systemName: "ellipsis") }.accessibilityLabel(m.t("Mais opções", "More options")).menuStyle(.borderlessButton).menuIndicator(.hidden).frame(width: 24)
                    .help(m.t("Semestre, situação, numeração e ocultar", "Semester, status, numbering and hide"))
            }
            Toggle(course.name, isOn: Binding(get: { course.selected }, set: { m.select(course, $0, other: other) }))
                .toggleStyle(.switch).controlSize(.small).labelsHidden()
        }.card(padding: 12)
        .contextMenu {
            Button(m.t("Abrir no Moodle", "Open in Moodle")) {
                if let u = URL(string: "\(m.status.url)/course/view.php?id=\(course.id)"), ["https", "http"].contains(u.scheme ?? "") { NSWorkspace.shared.open(u) }
            }
            if !course.dir.isEmpty { Button(m.t("Abrir pasta", "Open folder")) { m.open(course.dir) } }
        }
    }
    // clicar num professor mostra so as disciplinas dele
    func teacherLine(_ names: [String]) -> some View {
        let words = m.search.split(whereSeparator: \.isWhitespace)
        let found = names.filter { n in words.contains { n.localizedStandardContains($0) } }
        // o que casou com a busca vem primeiro, para nao ficar escondido no "+2"
        let ordered = found + names.filter { !found.contains($0) }
        return HStack(spacing: 6) {
            Image(systemName: "person.fill").font(.system(size: 9)).foregroundStyle(.tertiary).accessibilityHidden(true)
            ForEach(ordered.prefix(3), id: \.self) { n in
                Button { m.search = m.search == n ? "" : n } label: {
                    Text(n).font(.caption.weight(found.contains(n) ? .bold : .medium)).lineLimit(1)
                        .foregroundStyle(found.contains(n) ? copper : Color.secondary)
                        .padding(.horizontal, 7).padding(.vertical, 2)
                        .background((found.contains(n) ? copper : Color.primary).opacity(found.contains(n) ? 0.15 : 0.06), in: Capsule())
                }
                .buttonStyle(.plain)
                .help(m.t("Ver as disciplinas de \(n)", "Show courses by \(n)"))
            }
            if ordered.count > 3 { Text("+\(ordered.count - 3)").font(.caption).foregroundStyle(.tertiary).help(ordered.dropFirst(3).joined(separator: ", ")) }
        }
    }
    @ViewBuilder func check(_ text: String, _ on: Bool) -> some View {
        if on { Label(text, systemImage: "checkmark") } else { Text(text) }
    }
    func closed(_ value: String) {
        m.set(["closed": [course.id, value] as [Any]])
        m.message = m.t("A pasta muda de lugar na próxima sincronização.", "The folder moves on the next sync.")
    }
    func hide(_ on: Bool) {
        if let i = m.status.courses.firstIndex(where: { $0.id == course.id }) { m.status.courses[i].hidden = on }
        m.set(["hide": [course.id, on] as [Any]])
    }
    func semester(_ s: String) {
        m.set(["semester": [course.id, s]])
        m.message = m.t("A pasta muda de lugar na próxima sincronização.", "The folder moves on the next sync.")
    }
    func semesters() -> [String] {
        if let start = m.status.termStart, !start.isEmpty {
            return (1...max(2, termNow(start) + 1)).map { m.t("\($0)º semestre", "Semester \($0)") }
        }
        var all = Set(m.status.courses.compactMap { $0.semester })
        if all.isEmpty || all.contains(where: { $0.hasPrefix("M") }) { ["M1 S1", "M1 S2", "M2 S1", "M2 S2"].forEach { all.insert($0) } }
        return all.sorted()
    }
}

// semestres do aluno: 6 meses cada, a partir do mes escolhido
func termParts(_ start: String) -> (Int, Int)? {
    let p = start.split(separator: "-").compactMap { Int($0) }
    return p.count == 2 ? (p[0], p[1]) : nil
}
func termNow(_ start: String) -> Int {
    guard let (year, month) = termParts(start) else { return 1 }
    let now = Calendar(identifier: .gregorian).dateComponents([.year, .month], from: Date())
    return max(0, (now.year! - year) * 12 + now.month! - month) / 6 + 1
}
func monthText(_ month: Int, _ year: Int, _ language: String) -> String {
    let f = DateFormatter(); f.locale = Locale(identifier: language == "en" ? "en_US" : "pt_BR")
    return "\(f.shortStandaloneMonthSymbols[(month - 1) % 12].lowercased().replacingOccurrences(of: ".", with: "")) \(year)"
}
// "2º semestre" -> "fev 2027 – jul 2027"
func termPeriod(_ label: String, _ start: String, _ language: String) -> String {
    guard let (year, month) = termParts(start), let n = Int(label.filter { $0.isNumber }), label.lowercased().contains("semest"), n < 100 else { return "" }
    let first = year * 12 + month - 1 + (n - 1) * 6, last = first + 5
    return "\(monthText(first % 12 + 1, first / 12, language)) – \(monthText(last % 12 + 1, last / 12, language))"
}

struct TermMenu: View {
    @ObservedObject var m: Model
    var choices: [String] {  // inicios em fevereiro e agosto, do mais novo ao mais antigo
        let now = Calendar(identifier: .gregorian).dateComponents([.year, .month], from: Date())
        return (0..<6).flatMap { ["\(now.year! - $0)-08", "\(now.year! - $0)-02"] }
            .filter { termParts($0).map { $0.0 * 12 + $0.1 <= now.year! * 12 + now.month! } ?? false }
    }
    func name(_ value: String) -> String { termParts(value).map { monthText($0.1, $0.0, m.status.language) } ?? value }
    var body: some View {
        let current = m.status.termStart ?? ""
        Menu {
            Section(m.t("Meu 1º semestre começou em", "My 1st semester started in")) {
                ForEach(choices, id: \.self) { c in
                    Button { m.set(["term_start": c]) } label: { if c == current { Label(name(c), systemImage: "checkmark") } else { Text(name(c)) } }
                }
            }
            Button(m.t("Usar os nomes da faculdade", "Use the school's names")) { m.set(["term_start": ""]) }.disabled(current.isEmpty)
        } label: {
            Label(current.isEmpty ? m.t("Organizar por meus semestres", "Organize by my semesters") : m.t("1º semestre: \(name(current))", "1st semester: \(name(current))"), systemImage: "calendar")
        }.fixedSize()
    }
}

struct CoursesView: View {
    @ObservedObject var m: Model
    let other: Bool
    @AppStorage("showHidden") private var showHidden = false
    var found: [Course] {
        (other ? m.status.catalog : m.status.courses).filter { $0.matches(m.search) }
    }
    var list: [Course] { found.filter { $0.hidden != true } }
    var tucked: [Course] { found.filter { $0.hidden == true } }
    var groups: [(String, [Course])] {
        let all = Dictionary(grouping: list) { (other ? $0.category : $0.semester) ?? "—" }
        // com semestres proprios, o mais recente vem primeiro
        if !other && !(m.status.termStart ?? "").isEmpty { return all.sorted { $0.key.localizedStandardCompare($1.key) == .orderedDescending } }
        return all.sorted { $0.key < $1.key }
    }
    var summary: String {
        let all = other ? m.status.catalog : m.status.courses
        if !m.search.isEmpty { return m.t("\(found.count) de \(all.count) com “\(m.search)”", "\(found.count) of \(all.count) match “\(m.search)”") }
        let chosen = all.filter { $0.selected }
        let base = m.t("\(chosen.count) de \(all.count) sendo baixadas", "\(chosen.count) of \(all.count) being downloaded")
        return other ? base + " · \(Int(chosen.reduce(0) { $0 + ($1.mb ?? 0) })) MB" : base
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            VStack(alignment: .leading, spacing: 12) {
                PageHeader(title: other ? m.t("Outras disciplinas", "Other courses") : m.t("Minhas disciplinas", "My courses"),
                           subtitle: other ? m.t("Só as abertas a visitantes, sem senha e sem matrícula. Muitos pedidos saem da sua conta: confira as regras de TI da escola. ", "Only those open to guests, no password, no enrolment. Many requests come from your account: check the school IT rules. ") + summary : summary)
                HStack(spacing: 8) {
                    SearchField(prompt: m.t("Disciplina ou professor…", "Course or teacher…"), text: $m.search).frame(maxWidth: 260)
                    if !other { TermMenu(m: m) }
                    Spacer()
                    Menu {
                        Button(m.t("Marcar todas", "Check all")) { m.select(list.map { $0.id }, true, other: other) }
                        Button(m.t("Desmarcar todas", "Uncheck all")) { m.select(list.map { $0.id }, false, other: other) }
                        Divider()
                        Button(other ? m.t("Procurar de novo", "Search again") : m.t("Atualizar lista", "Refresh list")) { other ? m.refreshCatalog() : m.refreshCourses() }.disabled(m.busy)
                    } label: { Image(systemName: "ellipsis.circle") }.menuStyle(.borderlessButton).fixedSize()
                    .accessibilityLabel(m.t("Mais opções", "More options")).help(m.t("Marcar, desmarcar e atualizar", "Check, uncheck and refresh"))
                    Button { m.sync(others: other) } label: { Label(m.t("Baixar marcadas", "Download checked"), systemImage: "arrow.down.circle.fill") }
                        .buttonStyle(.borderedProminent).controlSize(.large).disabled(m.busy || !m.status.loggedIn || !(other ? m.status.catalog : m.status.courses).contains { $0.selected })
                }
                LanguagesHint(m: m)
                if other && m.status.catalog.contains(where: { $0.teachers == nil }) {
                    Text(m.t("Para buscar por professor aqui, use ⋯ → Procurar de novo.", "To search by teacher here, use ⋯ → Search again."))
                        .font(.caption).foregroundStyle(.secondary)
                }
            }.padding([.horizontal, .top], 24)
            .onAppear { if !other { m.fetchTeachersOnce() } }
            .onChange(of: m.status.courses.count) { if !other { m.fetchTeachersOnce() } }
            if found.isEmpty {
                VStack {
                    Empty(art: "calm", title: m.t("Nada por aqui", "Nothing here"),
                          text: !m.search.isEmpty ? m.t("Nenhuma disciplina ou professor com esse nome.", "No course or teacher with that name.")
                              : other ? m.t("Procure as disciplinas abertas da escola.", "Look for the school's open courses.") : m.t("Atualize a lista para buscar suas disciplinas.", "Refresh the list to fetch your courses."))
                    if m.search.isEmpty {
                        Button(other ? m.t("Procurar", "Search") : m.t("Atualizar lista", "Refresh list")) { other ? m.refreshCatalog() : m.refreshCourses() }.disabled(m.busy).padding(.bottom, 24)
                    }
                }
            } else {
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 8) {
                        ForEach(groups, id: \.0) { group in
                            let start = other ? "" : (m.status.termStart ?? "")
                            let period = termPeriod(group.0, start, m.status.language)
                            let now = !start.isEmpty && Int(group.0.filter { $0.isNumber }) == termNow(start)
                            HStack(spacing: 8) {
                                Text(group.0.uppercased()).font(.caption.weight(.bold)).foregroundStyle(.secondary)
                                if !period.isEmpty { Text(period).font(.caption).foregroundStyle(.tertiary) }
                                if now { Text(m.t("atual", "current")).font(.caption2.weight(.bold)).foregroundStyle(copper).padding(.horizontal, 7).padding(.vertical, 1).background(copper.opacity(0.14), in: Capsule()) }
                                Text("\(group.1.count)").font(.caption).foregroundStyle(.tertiary)
                            }.padding(.top, 10)
                            let done = group.1.filter { !other && $0.aside == true }
                            if !done.isEmpty {
                                if done.count < group.1.count { Text(m.t("Em andamento", "In progress")).font(.caption.weight(.semibold)).foregroundStyle(copper) }
                                ForEach(group.1.filter { $0.aside != true }) { CourseRow(m: m, course: $0, other: other) }
                                Text(m.t("Finalizadas", "Finished")).font(.caption.weight(.semibold)).foregroundStyle(.secondary).padding(.top, 6)
                                ForEach(done) { CourseRow(m: m, course: $0, other: other) }
                            } else {
                                ForEach(group.1) { CourseRow(m: m, course: $0, other: other) }
                            }
                        }
                        if !tucked.isEmpty {
                            let open = showHidden || !m.search.isEmpty  // a busca tambem acha o que esta oculto
                            Button { showHidden.toggle() } label: {
                                Label(m.t("Ocultas (\(tucked.count))", "Hidden (\(tucked.count))"), systemImage: open ? "chevron.down" : "chevron.right")
                                    .font(.caption.weight(.semibold)).foregroundStyle(.secondary)
                            }.buttonStyle(.plain).padding(.top, 14)
                            if open { ForEach(tucked) { CourseRow(m: m, course: $0, other: other) } }
                        }
                    }.padding([.horizontal, .bottom], 24)
                }
            }
        }
    }
}

// MARK: - Matrícula

struct FoundRow: View {
    @ObservedObject var m: Model
    let course: Found
    var badge: (String, String, Color) {
        switch course.enrol {
        case "enrolled": return ("checkmark.circle.fill", m.t("Você já está matriculado", "You are enrolled"), leaf)
        case "open": return ("lock.open.fill", m.t("Dá para se matricular sozinho", "You can enrol yourself"), leaf)
        case "key": return ("key.fill", m.t("Matrícula própria, com chave de inscrição", "Self-enrolment with an enrolment key"), gold)
        case "closed": return ("lock.fill", m.t("Matrícula própria fechada para você", "Self-enrolment is closed to you"), rose)
        case "guest": return ("eye.fill", m.t("Sem matrícula própria, mas aceita visitante", "No self-enrolment, but guests can view"), teal)
        case "check": return ("hourglass", m.t("Tem matrícula própria: conferindo…", "Has self-enrolment: checking…"), .secondary)
        case "checkguest": return ("hourglass", m.t("Conferindo…", "Checking…"), .secondary)
        case "no": return ("lock.fill", m.t("Sem matrícula própria: fale com o professor ou a secretaria", "No self-enrolment: ask the teacher or the registrar"), .secondary)
        default: return ("questionmark.circle", m.t("Não deu para verificar: veja na página", "Could not check: see the page"), .secondary)
        }
    }
    var waiting: Bool { m.pendingEnrol.contains(course.id) && course.enrol != "enrolled" }
    var body: some View {
        let (code, detail) = (splitName(course.name).1, course.category)
        let (symbol, text, color) = badge
        HStack(alignment: .top, spacing: 12) {
            Monogram(id: course.id, name: splitName(course.name).0)
            VStack(alignment: .leading, spacing: 4) {
                Text(splitName(course.name).0).font(.body.weight(.semibold))
                Text([code, detail].filter { !$0.isEmpty }.joined(separator: " · ")).font(.caption).foregroundStyle(.secondary).lineLimit(2)
                if !course.teachers.isEmpty {
                    HStack(spacing: 6) {
                        Image(systemName: "person.fill").font(.system(size: 9)).foregroundStyle(.tertiary).accessibilityHidden(true)
                        ForEach(course.teachers.prefix(3), id: \.self) { n in
                            Button { m.enrollTeacher = n; m.enrollQuery = "" } label: {
                                Text(n).font(.caption.weight(.medium)).lineLimit(1).foregroundStyle(m.enrollTeacher == n ? copper : Color.secondary)
                                    .padding(.horizontal, 7).padding(.vertical, 2).background(Color.primary.opacity(0.06), in: Capsule())
                            }.buttonStyle(.plain).help(m.t("Ver as disciplinas de \(n)", "Show courses by \(n)"))
                        }
                        if course.teachers.count > 3 { Text("+\(course.teachers.count - 3)").font(.caption).foregroundStyle(.tertiary).help(course.teachers.dropFirst(3).joined(separator: ", ")) }
                    }
                }
                if !course.summary.isEmpty { Text(course.summary).font(.caption).foregroundStyle(.secondary).lineLimit(2).help(course.summary) }
                Label(text, systemImage: symbol).font(.caption.weight(.semibold)).foregroundStyle(color)
                    .padding(.horizontal, 8).padding(.vertical, 3).background(color.opacity(0.13), in: Capsule())
                if !course.reason.isEmpty { Text(course.reason).font(.caption).foregroundStyle(.secondary) }
            }
            Spacer(minLength: 8)
            VStack(alignment: .trailing, spacing: 6) {
                if course.canJoin {
                    Button(m.t("Matricular…", "Enrol…")) { m.openEnrol(course) }.buttonStyle(.borderedProminent).tint(copper)
                        .help(m.t("Abre a página de matrícula no navegador", "Opens the enrolment page in your browser"))
                } else {
                    Button(m.t("Ver no Moodle", "View on Moodle")) { m.openEnrol(course) }.buttonStyle(.bordered)
                }
                if waiting && course.canJoin {
                    Button(m.t("Já me matriculei", "I have enrolled")) { m.recheckEnrol(asked: course.id) }.buttonStyle(.link).font(.caption)
                }
            }
        }.card(padding: 14)
    }
}

struct EnrollView: View {
    @ObservedObject var m: Model
    var all: [Found] { m.found ?? [] }
    var list: [Found] {
        all.filter { c in
            (m.enrollTeacher == nil || c.teachers.contains(m.enrollTeacher!))
                && (!m.onlyJoinable || c.canJoin || c.enrol == "check") && c.matches(m.enrollQuery)
        }
    }
    var teachers: [(String, Int)] {
        var count: [String: Int] = [:]
        for c in all where !m.onlyJoinable || c.canJoin || c.enrol == "check" { for n in c.teachers { count[n, default: 0] += 1 } }
        let words = m.enrollQuery.split(whereSeparator: \.isWhitespace)
        return count.filter { t in words.allSatisfy { t.key.localizedStandardContains($0) } }
            .map { ($0.key, $0.value) }.sorted { $0.0.localizedStandardCompare($1.0) == .orderedAscending }
    }
    var showTeachers: Bool { m.byTeacher && m.enrollTeacher == nil }
    var subtitle: String {
        if m.found == nil { return m.t("Todas as disciplinas do seu Moodle, para escolher", "Every course on your Moodle, ready to pick") }
        if showTeachers { return m.t("\(teachers.count) professores · escolha um", "\(teachers.count) teachers · pick one") }
        return m.t("\(list.count) de \(all.count) disciplinas · atualizado em \(localDate(m.foundAt))", "\(list.count) of \(all.count) courses · updated \(localDate(m.foundAt))")
    }
    func sitePage() {
        if let url = URL(string: m.status.url + "/course/index.php"), ["https", "http"].contains(url.scheme ?? "") { NSWorkspace.shared.open(url) }
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            VStack(alignment: .leading, spacing: 10) {
                HStack(alignment: .top) {
                    PageHeader(title: m.t("Matrícula", "Enrol"), subtitle: subtitle)
                    Spacer(minLength: 8)
                    if m.searching { ProgressView().controlSize(.small) }
                    Button { m.loadCourses(refresh: true) } label: { Label(m.t("Atualizar lista", "Refresh list"), systemImage: "arrow.clockwise") }.disabled(m.searching)
                }
                HStack(spacing: 8) {
                    Picker("", selection: Binding(get: { m.byTeacher }, set: { m.byTeacher = $0; m.enrollTeacher = nil; m.enrollQuery = "" })) {
                        Text(m.t("Disciplinas", "Courses")).tag(false)
                        Text(m.t("Por professor", "By teacher")).tag(true)
                    }.pickerStyle(.segmented).labelsHidden().fixedSize()
                    SearchField(prompt: showTeachers ? m.t("Filtrar professores…", "Filter teachers…") : m.t("Filtrar a lista…", "Filter the list…"), text: $m.enrollQuery).frame(maxWidth: 220)
                    Spacer(minLength: 0)
                    Toggle(m.t("Só as que dá para entrar", "Only ones I can join"), isOn: $m.onlyJoinable).toggleStyle(.checkbox)
                }
                LanguagesHint(m: m)
                if let teacher = m.enrollTeacher {
                    Button { m.enrollTeacher = nil; m.enrollQuery = "" } label: {
                        Label(teacher, systemImage: "xmark.circle.fill").font(.callout.weight(.semibold)).foregroundStyle(copper)
                            .padding(.horizontal, 10).padding(.vertical, 4).background(copper.opacity(0.14), in: Capsule())
                    }.buttonStyle(.plain).help(m.t("Tirar o filtro de professor", "Remove the teacher filter"))
                }
            }.padding([.horizontal, .top], 24)
            if m.found == nil {
                VStack(spacing: 10) {
                    Art(name: "calm", size: 170)
                    Text(m.searchError.isEmpty ? m.t("Buscando as disciplinas…", "Fetching the courses…") : m.t("Não deu para trazer a lista", "Could not get the list"))
                        .font(.title3.weight(.semibold))
                    Text(m.searchError.isEmpty ? m.t("Só na primeira vez. Depois a lista abre na hora.", "Only the first time. After that the list opens instantly.") : m.searchError)
                        .foregroundStyle(.secondary).multilineTextAlignment(.center).frame(maxWidth: 380)
                    if !m.searchError.isEmpty {
                        HStack {
                            Button(m.t("Tentar de novo", "Try again")) { m.loadCourses() }
                            Button(m.t("Abrir no site do Moodle", "Open on the Moodle website")) { sitePage() }
                        }
                    }
                }.frame(maxWidth: .infinity, maxHeight: .infinity).padding(24)
            } else {
                ScrollView {
                    LazyVStack(spacing: showTeachers ? 6 : 8) {
                        if showTeachers {
                            ForEach(teachers, id: \.0) { t in
                                Button { m.enrollTeacher = t.0; m.enrollQuery = "" } label: {
                                    HStack(spacing: 12) {
                                        IconTile(symbol: "person.fill", color: tileColors[abs(t.0.unicodeScalars.reduce(0) { $0 + Int($1.value) }) % tileColors.count], size: 32)
                                        Text(t.0).fontWeight(.medium).lineLimit(1)
                                        Spacer(minLength: 8)
                                        Text(t.1 == 1 ? m.t("1 disciplina", "1 course") : m.t("\(t.1) disciplinas", "\(t.1) courses")).font(.caption).foregroundStyle(.secondary)
                                        Image(systemName: "chevron.right").font(.caption).foregroundStyle(.tertiary)
                                    }.contentShape(Rectangle()).card(padding: 10)
                                }.buttonStyle(.plain)
                            }
                        } else {
                            ForEach(list) { c in FoundRow(m: m, course: c).onAppear { m.needStatus(c) } }
                        }
                        if showTeachers ? teachers.isEmpty : list.isEmpty {
                            Text(showTeachers ? m.t("Nenhum professor com esse nome. O Moodle pode não informar professores.", "No teacher with that name. Moodle may not list teachers.")
                                              : m.t("Nenhuma disciplina com esse filtro.", "No course with this filter."))
                                .foregroundStyle(.secondary).padding(.top, 30)
                        }
                    }.padding([.horizontal, .bottom], 24)
                }
            }
        }
        .onChange(of: m.status.url) { m.forgetCourses(); m.loadCourses() }
        .onChange(of: m.status.loggedIn) { if !m.status.loggedIn { m.forgetCourses() } }
        .onAppear { if m.found == nil && m.status.loggedIn { m.loadCourses() }; m.recheckEnrol() }
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in m.recheckEnrol() }
    }
}

// MARK: - Agenda

final class LinkDraft: ObservableObject { @Published var text = "" }

struct AgendaView: View {
    @ObservedObject var m: Model
    @StateObject private var link = LinkDraft()

    func clock(_ date: Date, zone: TimeZone = .current, _ template: String = "Hm") -> String {
        let f = DateFormatter(); f.locale = Locale(identifier: m.status.language == "en" ? "en_US" : "pt_BR")
        f.timeZone = zone; f.setLocalizedDateFormatFromTemplate(template)
        return f.string(from: date)
    }
    // a hora da escola aparece junto quando o Mac esta em outro fuso
    func schoolTime(_ date: Date) -> String {
        guard let zone = TimeZone(identifier: m.agenda?.zone ?? ""), zone.secondsFromGMT(for: date) != TimeZone.current.secondsFromGMT(for: date) else { return "" }
        return m.t("\(clock(date, zone: zone)) na escola", "\(clock(date, zone: zone)) at school")
    }
    func countdown(_ date: Date) -> String {
        let days = Calendar.current.dateComponents([.day], from: Calendar.current.startOfDay(for: Date()), to: Calendar.current.startOfDay(for: date)).day ?? 0
        return days <= 0 ? m.t("hoje", "today") : days == 1 ? m.t("amanhã", "tomorrow") : m.t("em \(days) dias", "in \(days) days")
    }
    // a mesma prova vem em varios blocos no calendario: uma linha por materia e por dia
    var exams: [AgendaEvent] {
        var seen: Set<String> = []
        return (m.agenda?.exams ?? []).filter { seen.insert($0.subject + clock($0.startDate, "yMd")).inserted }.prefix(6).map { $0 }
    }
    var days: [(Date, [AgendaEvent])] {
        Dictionary(grouping: m.agenda?.classes ?? []) { Calendar.current.startOfDay(for: $0.startDate) }.sorted { $0.key < $1.key }.map { ($0.key, $0.value) }
    }
    var subtitle: String {
        guard let a = m.agenda, a.count > 0 else { return m.t("Aulas, salas e provas do calendário da escola", "Classes, rooms and exams from the school calendar") }
        let source = a.source == "link" ? m.t("pelo link", "from the link") : m.t("pelo Calendário do Mac", "from the Mac calendar")
        return m.t("\(source) · atualizado \(relativeDate(a.at))", "\(source) · updated \(relativeDate(a.at))")
    }
    var sourceMenu: some View {
        Menu {
            Section(m.t("Calendário do Mac", "Mac calendar")) {
                if MacCalendar.allowed {
                    ForEach(MacCalendar.names, id: \.self) { n in
                        Button { m.useCalendar(n) } label: { if n == m.agendaCalendar { Label(n, systemImage: "checkmark") } else { Text(n) } }
                    }
                } else {
                    Button(m.t("Permitir acesso…", "Allow access…")) {
                        MacCalendar.request { ok in
                            m.agendaNote = ok ? m.t("Agora escolha o calendário em Fonte.", "Now pick the calendar under Source.")
                                              : m.t("Sem acesso. Libere em Ajustes do Sistema → Privacidade e Segurança → Calendários.", "No access. Allow it in System Settings → Privacy & Security → Calendars.")
                        }
                    }
                }
            }
            if m.agenda?.hasLink == true { Button(m.t("Esquecer o link…", "Forget the link…")) { m.confirmForgetLink = true } }
        } label: { Label(m.t("Fonte", "Source"), systemImage: "calendar.badge.clock") }.fixedSize()
    }
    var linkField: some View {
        HStack(spacing: 8) {
            SecureField(m.t("Cole o link do calendário (fica no Keychain)", "Paste the calendar link (kept in the Keychain)"), text: $link.text).textFieldStyle(.roundedBorder)
            Button(m.t("Usar link", "Use link")) { m.setCalendarLink(link.text); link.text = "" }.disabled(link.text.isEmpty)
        }.frame(maxWidth: 460)
    }
    func title(_ text: String) -> some View { Text(text.uppercased()).font(.caption.weight(.bold)).foregroundStyle(.secondary).padding(.top, 10) }
    func files(_ course: Int?) -> some View {
        Group {
            if let course { Button { m.showFiles(course: course) } label: { Image(systemName: "doc.on.doc.fill") }.buttonStyle(.borderless).help(m.t("Arquivos da disciplina", "Course files")).accessibilityLabel(m.t("Arquivos", "Files")) }
        }
    }
    func examRow(_ e: AgendaEvent) -> some View {
        HStack(spacing: 12) {
            IconTile(symbol: "checklist", color: rose, size: 36)
            VStack(alignment: .leading, spacing: 2) {
                Text(e.subject).fontWeight(.semibold).lineLimit(2)
                Text([e.session, clock(e.startDate, "EEEdMMMHm"), schoolTime(e.startDate), e.location].filter { !$0.isEmpty }.joined(separator: " · ")).font(.caption).foregroundStyle(.secondary).lineLimit(2)
            }
            Spacer(minLength: 8)
            Text(countdown(e.startDate)).font(.caption.weight(.bold)).foregroundStyle(rose).padding(.horizontal, 8).padding(.vertical, 3).background(rose.opacity(0.13), in: Capsule())
            files(e.course)
        }.card(padding: 10)
    }
    func classRow(_ e: AgendaEvent) -> some View {
        HStack(spacing: 12) {
            VStack(alignment: .trailing, spacing: 1) {
                Text(clock(e.startDate)).font(.callout.weight(.semibold).monospacedDigit())
                Text(clock(e.endDate)).font(.caption.monospacedDigit()).foregroundStyle(.secondary)
            }.frame(width: 52, alignment: .trailing)
            RoundedRectangle(cornerRadius: 2).fill(e.exam ? rose : copper).frame(width: 3, height: 34)
            VStack(alignment: .leading, spacing: 2) {
                Text(e.subject).fontWeight(.medium).lineLimit(1)
                Text([e.session, e.location, schoolTime(e.startDate)].filter { !$0.isEmpty }.joined(separator: " · ")).font(.caption).foregroundStyle(.secondary).lineLimit(2)
            }
            Spacer(minLength: 8)
            files(e.course)
        }.card(padding: 10)
    }
    func unknownRow(_ u: Agenda.Unknown) -> some View {
        HStack(spacing: 10) {
            IconTile(symbol: "questionmark", color: gold, size: 32)
            VStack(alignment: .leading, spacing: 2) {
                Text(u.name).fontWeight(.medium).lineLimit(2)
                Text(m.t("\(u.count) aulas a partir de \(clock(agendaDate(u.start), "dMMM"))", "\(u.count) classes from \(clock(agendaDate(u.start), "dMMM"))")).font(.caption).foregroundStyle(.secondary)
            }
            Spacer(minLength: 8)
            Button(m.t("Procurar na Matrícula", "Find in Enrol")) { m.byTeacher = false; m.enrollTeacher = nil; m.enrollQuery = u.name; m.page = .enroll }
            Menu(m.t("É…", "It is…")) {
                ForEach(m.agenda?.courses ?? []) { c in Button(splitName(c.name).0) { m.mapSubject(u.key, c.id) } }
                Divider()
                Button(m.t("Ignorar", "Ignore")) { m.mapSubject(u.key, 0) }
            }.fixedSize()
        }.card(padding: 10)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            VStack(alignment: .leading, spacing: 8) {
                HStack(alignment: .top) {
                    PageHeader(title: m.t("Agenda", "Schedule"), subtitle: subtitle)
                    Spacer(minLength: 8)
                    if m.agendaBusy { ProgressView().controlSize(.small) }
                    sourceMenu
                    if m.agendaOn { Button { m.refreshAgenda() } label: { Image(systemName: "arrow.clockwise") }.disabled(m.agendaBusy).accessibilityLabel(m.t("Atualizar", "Refresh")) }
                }
                if !m.agendaNote.isEmpty { Text(m.agendaNote).font(.caption).foregroundStyle(.secondary) }
            }.padding([.horizontal, .top], 24)
            if (m.agenda?.count ?? 0) == 0 {
                VStack(spacing: 10) {
                    Art(name: "calm", size: 150)
                    Text(m.t("Ligue o calendário da escola", "Connect the school calendar")).font(.title3.weight(.semibold))
                    Text(m.t("Cole o link de inscrição ou, em Fonte, escolha o calendário que já está no seu Mac. Pode usar os dois: o do Mac fica de reserva.",
                             "Paste the subscription link or, under Source, pick the calendar already on your Mac. You can use both: the Mac one is the backup."))
                        .foregroundStyle(.secondary).multilineTextAlignment(.center).frame(maxWidth: 420)
                    linkField
                }.frame(maxWidth: .infinity, maxHeight: .infinity).padding(24)
            } else {
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 6) {
                        if !exams.isEmpty { title(m.t("Próximas provas", "Upcoming exams")); ForEach(exams) { examRow($0) } }
                        if let unknown = m.agenda?.unknown, !unknown.isEmpty {
                            title(m.t("No calendário, mas não no seu Moodle", "In the calendar, not on your Moodle"))
                            ForEach(unknown) { unknownRow($0) }
                        }
                        ForEach(days, id: \.0) { day in
                            title(clock(day.0, "EEEEdMMMM") + " · " + countdown(day.0))
                            ForEach(day.1) { classRow($0) }
                        }
                        if days.isEmpty { Text(m.t("Sem aulas nos próximos 14 dias.", "No classes in the next 14 days.")).foregroundStyle(.secondary).padding(.top, 12) }
                        if m.agenda?.hasLink != true { linkField.padding(.top, 16) }
                    }.padding([.horizontal, .bottom], 24)
                }
            }
        }.onAppear { m.loadAgenda() }
        .confirmationDialog(m.t("Esquecer o link do calendário?", "Forget the calendar link?"), isPresented: $m.confirmForgetLink) {
            Button(m.t("Esquecer", "Forget"), role: .destructive) { m.setCalendarLink("") }
            Button(m.t("Cancelar", "Cancel"), role: .cancel) {}
        } message: { Text(m.t("Para ligar de novo você vai precisar colar o link outra vez.", "To reconnect you'll have to paste the link again.")) }
    }
}

// MARK: - Arquivos

struct FileRow: View {
    @ObservedObject var m: Model
    let item: FileItem
    var body: some View {
        HStack(spacing: 12) {
            Button { m.open(item.path) } label: {
                HStack(spacing: 12) {
                    IconTile(symbol: newsSymbol(News(id: 0, kind: "new", course: "", title: "", path: item.path, at: "")), color: copper, size: 32)
                    VStack(alignment: .leading, spacing: 2) {
                        Text(item.name).fontWeight(.medium).lineLimit(1).truncationMode(.middle)
                        Text(splitName(item.course).0 + " · " + localDate(item.at)).font(.caption).foregroundStyle(.secondary).lineLimit(1)
                    }
                    Spacer(minLength: 8)
                }.contentShape(Rectangle())
            }.buttonStyle(.plain)
            if !item.author.isEmpty {
                Button { m.fileTeacher = m.fileTeacher == item.author ? nil : item.author } label: {
                    Label(item.author, systemImage: "person.fill").font(.caption.weight(.medium)).lineLimit(1)
                        .padding(.horizontal, 8).padding(.vertical, 3)
                        .foregroundStyle(m.fileTeacher == item.author ? copper : Color.secondary)
                        .background((m.fileTeacher == item.author ? copper : Color.primary).opacity(m.fileTeacher == item.author ? 0.15 : 0.06), in: Capsule())
                }.buttonStyle(.plain).help(m.t("Só os enviados por \(item.author)", "Only files sent by \(item.author)"))
            }
        }
        .card(padding: 10)
        .onDrag { NSItemProvider(contentsOf: URL(fileURLWithPath: item.path)) ?? NSItemProvider() }
        .contextMenu { Button(m.t("Mostrar no Finder", "Show in Finder")) { m.reveal(item.path) } }
    }
}

struct FilesView: View {
    @ObservedObject var m: Model
    var all: [FileItem] { m.files ?? [] }
    var list: [FileItem] {
        all.filter { (m.fileCourse == nil || $0.courseId == m.fileCourse) && (m.fileTeacher == nil || $0.author == m.fileTeacher) && $0.matches(m.search) }
    }
    // cada filtro so oferece o que existe dentro do outro
    var teachers: [(String, Int)] {
        let inside = all.filter { !$0.author.isEmpty && (m.fileCourse == nil || $0.courseId == m.fileCourse) }
        return Dictionary(grouping: inside, by: { $0.author }).map { ($0.key, $0.value.count) }.sorted { $0.0.localizedStandardCompare($1.0) == .orderedAscending }
    }
    var courses: [(Int, String)] {
        let inside = all.filter { m.fileTeacher == nil || $0.author == m.fileTeacher }
        return Dictionary(grouping: inside, by: { $0.courseId }).map { ($0.key, splitName($0.value[0].course).0) }.sorted { $0.1.localizedStandardCompare($1.1) == .orderedAscending }
    }
    var groups: [(Int, [FileItem])] {
        var order: [Int] = []
        var found: [Int: [FileItem]] = [:]
        for f in list { if found[f.courseId] == nil { order.append(f.courseId) }; found[f.courseId, default: []].append(f) }
        return order.map { ($0, found[$0] ?? []) }
    }
    var filtered: Bool { m.fileCourse != nil || m.fileTeacher != nil || !m.search.isEmpty }
    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            VStack(alignment: .leading, spacing: 12) {
                PageHeader(title: m.t("Arquivos", "Files"),
                           subtitle: filtered ? m.t("\(list.count) de \(all.count) arquivos", "\(list.count) of \(all.count) files") : all.count == 1 ? m.t("1 arquivo no seu Mac", "1 file on your Mac") : m.t("\(all.count) arquivos no seu Mac", "\(all.count) files on your Mac"))
                HStack(spacing: 8) {
                    SearchField(prompt: m.t("Buscar arquivos…", "Search files…"), text: $m.search).frame(maxWidth: 240)
                    Picker(m.t("Professor", "Teacher"), selection: $m.fileTeacher) {
                        Text(m.t("Todos os professores", "All teachers")).tag(String?.none)
                        ForEach(teachers, id: \.0) { Text("\($0.0) (\($0.1))").tag(String?.some($0.0)) }
                    }.labelsHidden().frame(maxWidth: 200).disabled(teachers.isEmpty)
                    Picker(m.t("Disciplina", "Course"), selection: $m.fileCourse) {
                        Text(m.t("Todas as disciplinas", "All courses")).tag(Int?.none)
                        ForEach(courses, id: \.0) { Text($0.1).tag(Int?.some($0.0)) }
                    }.labelsHidden().frame(maxWidth: 200)
                    Spacer(minLength: 0)
                    if filtered { Button(m.t("Limpar", "Clear")) { m.search = ""; m.fileTeacher = nil; m.fileCourse = nil } }
                }
                LanguagesHint(m: m)
                if !all.isEmpty && !all.contains(where: { !$0.author.isEmpty }) {
                    Text(m.t("Sincronize uma vez para ver quem enviou cada arquivo. Se continuar vazio, o Moodle não informa.",
                             "Sync once to see who sent each file. If it stays empty, Moodle does not say."))
                        .font(.caption).foregroundStyle(.secondary)
                }
            }.padding([.horizontal, .top], 24)
            if m.files == nil {
                ProgressView().frame(maxWidth: .infinity, maxHeight: .infinity)
            } else if list.isEmpty {
                VStack {
                    Empty(art: "calm", title: m.t("Nada por aqui", "Nothing here"),
                          text: all.isEmpty ? m.t("Sincronize para baixar os arquivos.", "Sync to download the files.") : m.t("Nenhum arquivo com esses filtros.", "No file with these filters."))
                    if all.isEmpty { Button(m.t("Sincronizar agora", "Sync now")) { m.sync() }.disabled(m.busy || !m.status.loggedIn).padding(.bottom, 24) }
                }
            } else {
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 6) {
                        ForEach(groups, id: \.0) { group in
                            Text(splitName(group.1[0].course).0.uppercased() + " · \(group.1.count)").font(.caption.weight(.bold)).foregroundStyle(.secondary).padding(.top, 10)
                            ForEach(group.1) { FileRow(m: m, item: $0) }
                        }
                    }.padding([.horizontal, .bottom], 24)
                }
            }
        }.onAppear { m.loadFiles() }
    }
}

// MARK: - Novidades

struct NewsView: View {
    @ObservedObject var m: Model
    var list: [News] { m.status.news.filter { m.search.isEmpty || ($0.title + " " + $0.course).localizedCaseInsensitiveContains(m.search) } }
    var days: [(Date, [News])] {
        Dictionary(grouping: list) { Calendar.current.startOfDay(for: parseDate($0.at) ?? .distantPast) }.sorted { $0.key > $1.key }
    }
    func dayName(_ d: Date) -> String {
        if Calendar.current.isDateInToday(d) { return m.t("HOJE", "TODAY") }
        if Calendar.current.isDateInYesterday(d) { return m.t("ONTEM", "YESTERDAY") }
        return d.formatted(.dateTime.weekday(.wide).day().month(.wide).locale(appLocale())).uppercased()
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            VStack(alignment: .leading, spacing: 12) {
                PageHeader(title: m.t("Novidades", "News"), subtitle: m.t("Quando um arquivo muda, o antigo fica e o novo ganha \"VERSÃO NOVA\".", "When a file changes, the old one stays and the new one gets \"NEW VERSION\"."))
                if !m.status.news.isEmpty { SearchField(prompt: m.t("Buscar nas novidades…", "Search news…"), text: $m.search).frame(maxWidth: 260) }
            }.padding([.horizontal, .top], 24)
            if list.isEmpty {
                Empty(art: "calm", title: m.t("Tudo calmo", "All quiet"),
                      text: m.search.isEmpty ? m.t("Quando um professor publicar algo, aparece aqui.", "When a teacher posts something, it shows up here.") : m.t("Nada com esse texto.", "Nothing with that text."))
            } else {
                TimelineView(.periodic(from: .now, by: 60)) { _ in
                    ScrollView {
                        LazyVStack(alignment: .leading, spacing: 8) {
                            ForEach(days, id: \.0) { day in
                                Text(dayName(day.0)).font(.caption.weight(.bold)).foregroundStyle(.secondary).padding(.top, 10)
                                ForEach(day.1) { NewsRow(m: m, item: $0).card(padding: 12) }
                            }
                        }.padding([.horizontal, .bottom], 24)
                    }
                }
            }
        }.onAppear { m.unseen = 0 }
    }
}

// MARK: - Ajustes

struct SettingLabel: View {
    let title: String; let help: String; let symbol: String; let color: Color
    var body: some View {
        HStack(spacing: 10) {
            IconTile(symbol: symbol, color: color, size: 28)
            VStack(alignment: .leading, spacing: 1) {
                Text(title)
                if !help.isEmpty { Text(help).font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true) }
            }
        }
    }
}

struct SettingsView: View {
    @ObservedObject var m: Model
    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            PageHeader(title: m.t("Ajustes", "Settings"), subtitle: m.t("Tudo é salvo na hora.", "Changes are saved immediately."))
                .padding([.horizontal, .top], 24)
                .onAppear {
                    UNUserNotificationCenter.current().getNotificationSettings { s in
                        DispatchQueue.main.async { m.notificationsOff = s.authorizationStatus == .denied }
                    }
                }
            Form {
                Section(m.t("Aparência e sistema", "Look and system")) {
                    Picker(selection: Binding(get: { m.language }, set: { m.language = $0; m.set(["language": $0]) })) {
                        Text("Português").tag("pt"); Text("English").tag("en")
                    } label: { SettingLabel(title: "Idioma / Language", help: m.t("Pastas já criadas mudam na próxima sincronização.", "Existing folders switch on the next sync."), symbol: "globe", color: indigo) }
                    Toggle(isOn: $m.showMenuBar) { SettingLabel(title: m.t("Ícone na barra de menus", "Menu bar icon"), help: m.t("Desligado, o app fica só no Dock.", "When off, the app stays in the Dock only."), symbol: "menubar.rectangle", color: teal) }
                    Toggle(isOn: Binding(get: { SMAppService.mainApp.status == .enabled }, set: { on in
                        do { if on { try SMAppService.mainApp.register() } else { try SMAppService.mainApp.unregister() } }
                        catch { m.message = error.localizedDescription }
                        m.objectWillChange.send()
                    })) { SettingLabel(title: m.t("Abrir ao ligar o Mac", "Open at login"), help: m.t("Recomendado para sincronizar sozinho.", "Recommended for auto sync."), symbol: "power", color: leaf) }
                    if m.notificationsOff {
                        LabeledContent {
                            Button(m.t("Abrir Ajustes do Sistema", "Open System Settings")) {
                                if let u = URL(string: "x-apple.systempreferences:com.apple.preference.notifications") { NSWorkspace.shared.open(u) }
                            }
                        } label: { SettingLabel(title: m.t("Notificações desligadas", "Notifications are off"), help: m.t("O macOS está bloqueando os avisos do Keel.", "macOS is blocking Keel alerts."), symbol: "bell.slash.fill", color: gold) }
                    }
                }
                Section(m.t("Downloads e sincronização", "Downloads and sync")) {
                    LabeledContent {
                        Button(m.t("Escolher…", "Choose…")) { m.chooseRoot() }.disabled(m.busy)
                    } label: { SettingLabel(title: m.t("Pasta dos downloads", "Download folder"), help: m.status.root, symbol: "folder.fill", color: copper) }
                    Picker(selection: Binding(get: { m.interval }, set: { m.setInterval($0) })) {
                        Text(m.t("Nunca", "Never")).tag(0); Text(m.t("A cada hora", "Hourly")).tag(60)
                        Text(m.t("A cada 6 horas", "Every 6 hours")).tag(360); Text(m.t("Uma vez por dia", "Daily")).tag(1440)
                    } label: { SettingLabel(title: m.t("Sincronizar sozinho", "Auto sync"), help: m.t("Só com o app aberto. Fora da escola, precisa da VPN.", "Only while the app is open. Off campus you need the VPN."), symbol: "arrow.triangle.2.circlepath", color: teal) }
                    Picker(selection: Binding(get: { m.status.naming }, set: { m.set(["naming": $0]) })) {
                        Text(m.t("Título no Moodle", "Moodle title")).tag("title")
                        Text(m.t("Original do professor", "Teacher's original")).tag("original")
                    } label: { SettingLabel(title: m.t("Nome dos arquivos", "File names"), help: m.t("Vale para os próximos downloads.", "Applies to future downloads."), symbol: "character.cursor.ibeam", color: indigo) }
                    Toggle(isOn: Binding(get: { m.status.othersEnabled == true }, set: { m.set(["others_enabled": $0]) })) {
                        SettingLabel(title: m.t("Outras disciplinas (sem matrícula)", "Other courses (not enrolled)"), help: m.t("Mostra a página das abertas a visitantes. Desligar não apaga nada.", "Shows the page of guest courses. Turning it off deletes nothing."), symbol: "globe.europe.africa.fill", color: rose)
                    }
                    LabeledContent {
                        Button(m.t("Restaurar", "Restore")) { m.sync(restore: true) }.disabled(m.busy)
                    } label: { SettingLabel(title: m.t("Baixar de novo o que apaguei", "Restore deleted files"), help: m.t("O que você apaga não volta sozinho.", "Deleted files don't come back on their own."), symbol: "arrow.uturn.backward", color: gold) }
                }
                Section(m.t("Conta e app", "Account and app")) {
                    LabeledContent {
                        Button(m.t("Sair da conta", "Sign out"), role: .destructive) { m.confirmLogout = true }.disabled(!m.status.loggedIn)
                            .confirmationDialog(m.t("Sair da conta do Moodle?", "Sign out of Moodle?"), isPresented: $m.confirmLogout) {
                                Button(m.t("Sair", "Sign out"), role: .destructive) { m.logout() }
                                Button(m.t("Cancelar", "Cancel"), role: .cancel) {}
                            } message: { Text(m.t("Os arquivos baixados ficam. Para voltar a sincronizar será preciso entrar de novo.", "Downloaded files stay. You'll need to sign in again to sync.")) }
                    } label: { SettingLabel(title: "Moodle", help: m.status.url, symbol: "person.fill", color: copper) }
                    Toggle(isOn: $m.autoUpdate) { SettingLabel(title: m.t("Atualizar o app sozinho", "Update the app automatically"), help: m.t("Para instalações feitas pelo GitHub.", "For installs made from GitHub."), symbol: "sparkles", color: leaf) }
                    LabeledContent {
                        Button(m.t("Procurar atualização", "Check for update")) { m.checkUpdate(manual: true) }.disabled(m.busy)
                    } label: { SettingLabel(title: m.t("Versão", "Version") + " " + m.version, help: "", symbol: "shippingbox.fill", color: indigo) }
                }
            }.formStyle(.grouped).scrollContentBackground(.hidden).padding(.horizontal, 8)
        }
    }
}

// MARK: - Manual

struct HelpStep: Identifiable {
    let id: Int; let title: String; let done: Bool; let button: String; let act: () -> Void
}

struct HelpTopic: Identifiable {
    let id: String; let symbol: String; let title: String; let lines: [String]; var page: Page? = nil
}

// Os textos do manual. Cada topico pode levar a tela de que fala.
func helpTopics(_ t: (String, String) -> String) -> [HelpTopic] {
    [
        HelpTopic(id: "start", symbol: "sparkles", title: t("O que o Keel faz", "What Keel does"), lines: [
            t("Copia os materiais do Moodle para pastas no seu Mac, numeradas na ordem de estudo e separadas por semestre.", "Copies your Moodle materials into folders on your Mac, numbered in study order and split by semester."),
            t("Só lê o Moodle: não envia trabalhos, não faz matrícula e não muda nada no site.", "It only reads Moodle: it submits nothing, enrols you in nothing and changes nothing on the site."),
            t("Fora da escola o Moodle pode exigir a VPN ligada.", "Off campus, Moodle may require the VPN."),
        ], page: .home),
        HelpTopic(id: "login", symbol: "person.badge.key", title: t("Entrar na sua conta", "Signing in"), lines: [
            t("Na tela Início, abra o Moodle e entre normalmente no navegador.", "On Home, open Moodle and sign in as usual in your browser."),
            t("Volte ao Keel, clique em Conectar o app e confirme no navegador.", "Come back to Keel, click Connect the app and confirm in the browser."),
            t("O Keel não vê sua senha. A chave de acesso fica no Keychain do macOS. Para sair: Ajustes → Sair da conta.", "Keel never sees your password. The access key stays in the macOS Keychain. To leave: Settings → Sign out."),
        ], page: .home),
        HelpTopic(id: "mine", symbol: "graduationcap", title: t("Escolher o que baixar", "Choosing what to download"), lines: [
            t("Em Minhas disciplinas, ligue a chave das disciplinas que quer no Mac. Desligar não apaga arquivos.", "In My courses, switch on the courses you want on your Mac. Switching off deletes nothing."),
            t("Os botões ao lado mostram os arquivos, abrem a pasta ou abrem a disciplina no Moodle.", "The buttons next to each course show its files, open the folder or open it on Moodle."),
            t("Clique no nome de um professor para ver só as disciplinas dele.", "Click a teacher's name to see only their courses."),
            t("No botão ⋯ você troca o semestre ou renumera os arquivos (mostra antes o que vai mudar).", "The ⋯ button changes the semester or renumbers files (it previews the changes first)."),
        ], page: .mine),
        HelpTopic(id: "others", symbol: "globe.europe.africa", title: t("Outras disciplinas (sem matrícula)", "Other courses (not enrolled)"), lines: [
            t("Ligue em Ajustes para ver uma página só com disciplinas abertas a visitantes, sem senha.", "Turn it on in Settings to see a page of courses open to guests, with no password."),
            t("Marque as que quiser e clique em Baixar marcadas. Elas não entram na sincronização automática.", "Check the ones you want and click Download checked. They are not part of auto sync."),
            t("Muitos pedidos saem da sua conta: confira as regras de TI da escola.", "Many requests come from your account: check your school's IT rules."),
        ], page: .settings),
        HelpTopic(id: "terms", symbol: "calendar.badge.clock", title: t("Semestres e disciplinas finalizadas", "Semesters and finished courses"), lines: [
            t("Em Minhas disciplinas, use Organizar por meus semestres e diga quando começou o seu 1º semestre. Cada um dura 6 meses.", "In My courses, use Organize by my semesters and pick when your 1st semester started. Each lasts 6 months."),
            t("Com o calendário ligado, o que já teve a última aula vai para a subpasta Finalizadas enquanto o semestre ainda tem aulas em outras. No fim do semestre, tudo volta a ficar junto.", "With the calendar connected, courses past their last class move to a Finished subfolder while others in that semester still have classes. When the semester ends, everything sits together again."),
            t("Para marcar à mão: ⋯ na disciplina → Situação → Encerrada ou Em andamento. Sua marcação vale mais que o calendário e a disciplina fica em Finalizadas até o semestre acabar pela data; Automático volta a seguir o calendário.", "To mark it yourself: ⋯ on the course → Status → Finished or In progress. Your mark overrides the calendar and the course stays under Finished until the semester ends by date; Automatic follows the calendar again."),
            t("Para limpar a lista: ⋯ → Ocultar da lista. Os arquivos ficam no Mac e a disciplina continua sendo baixada se estiver marcada; ela volta em Ocultas, no fim da página.", "To tidy the list: ⋯ → Hide from list. Files stay on your Mac and the course keeps downloading if it is switched on; find it again under Hidden, at the bottom of the page."),
            t("As pastas se movem na sincronização seguinte.", "Folders move on the next sync."),
        ], page: .mine),
        HelpTopic(id: "sync", symbol: "arrow.clockwise", title: t("Sincronizar", "Syncing"), lines: [
            t("Sincronizar agora (⌘R) busca o que há de novo. Dá para cancelar no aviso de baixo.", "Sync now (⌘R) fetches what's new. You can cancel from the notice at the bottom."),
            t("Em Ajustes você define se ele sincroniza sozinho e de quanto em quanto tempo. Só funciona com o app aberto.", "In Settings you choose whether and how often it syncs on its own. Only while the app is open."),
            t("Arquivo que você apaga não volta sozinho. Para trazer de volta: Ajustes → Restaurar.", "A file you delete does not come back by itself. To get it back: Settings → Restore."),
        ], page: .home),
        HelpTopic(id: "folders", symbol: "folder", title: t("Pastas e arquivos no Mac", "Folders and files on your Mac"), lines: [
            t("Tudo fica na pasta escolhida em Ajustes, em Minhas disciplinas / semestre / disciplina.", "Everything lives in the folder chosen in Settings, under My courses / semester / course."),
            t("Nada é sobrescrito: quando o professor troca um arquivo, o antigo fica e chega um novo marcado VERSÃO NOVA, com etiqueta vermelha no Finder.", "Nothing is overwritten: when a teacher replaces a file, the old one stays and a new one arrives marked NEW VERSION, with a red Finder tag."),
            t("Por segurança, imagens .svg e páginas .xhtml chegam com .txt no fim (poderiam rodar código), e páginas baixadas só exibem vídeos do YouTube, Vimeo e Dailymotion.", "For safety, .svg images and .xhtml pages arrive with .txt added (they could run code), and downloaded pages only show videos from YouTube, Vimeo and Dailymotion."),
            t("Linha do tempo (na tela Início) abre um índice com tudo na ordem de estudo. Cada disciplina tem também um resumo de novidades.", "Timeline (on Home) opens an index with everything in study order. Each course also has a news summary."),
        ], page: .settings),
        HelpTopic(id: "files", symbol: "doc.on.doc", title: t("Achar um arquivo", "Finding a file"), lines: [
            t("Em Arquivos (⌘4), busque pelo nome ou filtre por professor que enviou e por disciplina.", "In Files (⌘4), search by name or filter by the teacher who uploaded it and by course."),
            t("Clique com o botão direito num arquivo para mostrá-lo no Finder.", "Right-click a file to show it in Finder."),
            t("Se o filtro por professor estiver vazio, sincronize uma vez. Nem todo Moodle informa quem enviou.", "If the teacher filter is empty, sync once. Not every Moodle says who uploaded a file."),
        ], page: .files),
        HelpTopic(id: "enrol", symbol: "person.badge.plus", title: t("Procurar disciplinas para se matricular", "Finding courses to enrol in"), lines: [
            t("Em Matrícula (⌘5) a lista de todas as disciplinas já vem pronta. Veja por disciplina ou por professor.", "In Enrol (⌘5) the list of all courses comes ready. Browse by course or by teacher."),
            t("Cada uma diz se você pode se matricular sozinho, se pede chave, se aceita visitante ou se precisa falar com alguém.", "Each says whether you can self-enrol, need a key, can visit as guest or must ask someone."),
            t("Matricular abre a página no navegador: é você quem confirma, o Keel não se matricula por você.", "Enrol opens the page in your browser: you confirm it; Keel never enrols for you."),
            t("A busca entende português, inglês e francês, se o macOS tiver os três idiomas de tradução baixados.", "Search understands Portuguese, English and French if macOS has the three translation languages downloaded."),
        ], page: .enroll),
        HelpTopic(id: "agenda", symbol: "calendar", title: t("Agenda: aulas, salas e provas", "Schedule: classes, rooms and exams"), lines: [
            t("Em Agenda (⌘6), cole o link de inscrição do calendário da escola ou, em Fonte, escolha um calendário que já está no Mac.", "In Schedule (⌘6), paste your school's calendar subscription link or, under Source, pick a calendar already on your Mac."),
            t("O link é pessoal e funciona como uma senha: não mande para ninguém. Ele fica no Keychain.", "The link is personal and works like a password: don't share it. It stays in the Keychain."),
            t("Aparecem as próximas provas, as aulas dos próximos 14 dias e o que está no calendário mas não no seu Moodle. Em É… você liga um nome do calendário à disciplina certa.", "You get upcoming exams, the next 14 days of classes and what is on the calendar but not on your Moodle. Use It's… to link a calendar name to the right course."),
        ], page: .agenda),
        HelpTopic(id: "news", symbol: "bell", title: t("Novidades e avisos", "News and alerts"), lines: [
            t("Novidades lista o que chegou, mudou ou saiu do Moodle, e os avisos dos professores.", "News lists what arrived, changed or left Moodle, plus teachers' announcements."),
            t("Anexos de avisos do fórum não são baixados: você é avisado e abre no Moodle.", "Forum announcement attachments are not downloaded: you're notified and open them on Moodle."),
            t("Sem notificações? Libere o Keel em Ajustes do Sistema → Notificações.", "No notifications? Allow Keel in System Settings → Notifications."),
        ], page: .news),
        HelpTopic(id: "menubar", symbol: "menubar.rectangle", title: t("Barra de menus e atalhos", "Menu bar and shortcuts"), lines: [
            t("O ícone na barra de menus mostra a situação, sincroniza, abre a pasta e mostra a próxima aula. Desligue em Ajustes se não quiser.", "The menu bar icon shows status, syncs, opens the folder and shows your next class. Turn it off in Settings if you like."),
            t("⌘1 Início · ⌘2 Disciplinas · ⌘3 Novidades · ⌘4 Arquivos · ⌘5 Matrícula · ⌘6 Agenda · ⌘R Sincronizar · ⌘O Pasta · ⌘F Buscar · ⌘, Ajustes · ⌘? Manual", "⌘1 Home · ⌘2 Courses · ⌘3 News · ⌘4 Files · ⌘5 Enrol · ⌘6 Schedule · ⌘R Sync · ⌘O Folder · ⌘F Search · ⌘, Settings · ⌘? Guide"),
        ]),
        HelpTopic(id: "trouble", symbol: "wrench.and.screwdriver", title: t("Quando algo não funciona", "When something doesn't work"), lines: [
            t("\"Sem conexão\": ligue a VPN e tente de novo.", "\"Offline\": turn on the VPN and try again."),
            t("\"Faça login de novo\": a chave venceu. Conecte o app outra vez.", "\"Sign in again\": the key expired. Connect the app again."),
            t("Avisos na tela Início: clique em Copiar para guardar o texto do erro.", "Notes on Home: click Copy to keep the error text."),
            t("Agenda vazia: clique em Atualizar e confira em Ajustes do Sistema → Privacidade → Calendários se o Keel tem acesso total.", "Empty schedule: click Refresh and check in System Settings → Privacy → Calendars that Keel has full access."),
            t("Para atualizar o app: Ajustes → Procurar atualização.", "To update the app: Settings → Check for update."),
        ], page: .settings),
    ]
}

// O tour passa pelas telas, com um cartao no rodape explicando cada uma.
func tourStops(_ t: (String, String) -> String) -> [(Page, String)] {
    [
        (.home, t("Início: a situação atual, o botão Sincronizar agora e o que chegou por último.", "Home: current status, the Sync now button and the latest arrivals.")),
        (.mine, t("Minhas disciplinas: ligue a chave das que quer no Mac. Aqui também se organizam os semestres.", "My courses: switch on the ones you want on your Mac. Semesters are organized here too.")),
        (.files, t("Arquivos: busque e filtre por professor ou disciplina tudo o que já foi baixado.", "Files: search and filter by teacher or course everything downloaded.")),
        (.enroll, t("Matrícula: todas as disciplinas do seu Moodle, com a informação se dá para entrar sozinho.", "Enrol: every course on your Moodle, showing whether you can join on your own.")),
        (.agenda, t("Agenda: aulas, salas e provas, a partir do calendário da escola.", "Schedule: classes, rooms and exams from your school calendar.")),
        (.news, t("Novidades: tudo o que mudou, do mais recente para o mais antigo.", "News: everything that changed, newest first.")),
        (.settings, t("Ajustes: idioma, pasta, sincronização automática e atualização do app. O manual fica sempre na barra lateral.", "Settings: language, folder, auto sync and app updates. The guide is always in the sidebar.")),
    ]
}

final class HelpState: ObservableObject { @Published var query = ""; @Published var open: Set<String> = [] }

struct HelpView: View {
    @ObservedObject var m: Model
    @StateObject private var state = HelpState()
    var steps: [HelpStep] {
        let connected = m.status.loggedIn
        return [
            HelpStep(id: 1, title: m.t("Conectar sua conta do Moodle", "Connect your Moodle account"), done: connected, button: m.t("Ir ao Início", "Go to Home")) { m.page = .home },
            HelpStep(id: 2, title: m.t("Marcar as disciplinas que quer baixar", "Check the courses to download"), done: m.status.courses.contains { $0.selected }, button: m.t("Escolher", "Choose")) { m.page = .mine },
            HelpStep(id: 3, title: m.t("Fazer a primeira sincronização", "Run the first sync"), done: !m.status.lastSync.isEmpty, button: m.t("Sincronizar", "Sync")) { m.sync() },
            HelpStep(id: 4, title: m.t("Dizer quando começou seu 1º semestre", "Set when your 1st semester started"), done: !(m.status.termStart ?? "").isEmpty, button: m.t("Definir", "Set")) { m.page = .mine },
            HelpStep(id: 5, title: m.t("Ligar o calendário da escola", "Connect the school calendar"), done: (m.agenda?.count ?? 0) > 0, button: m.t("Abrir Agenda", "Open Schedule")) { m.page = .agenda },
        ]
    }
    var topics: [HelpTopic] {
        let all = helpTopics(m.t)
        let wanted = state.query.trimmingCharacters(in: .whitespaces)
        if wanted.isEmpty { return all }
        return all.filter { topic in ([topic.title] + topic.lines).contains { $0.range(of: wanted, options: [.caseInsensitive, .diacriticInsensitive]) != nil } }
    }
    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                HStack(alignment: .top) {
                    PageHeader(title: m.t("Manual", "Guide"), subtitle: m.t("Como usar o Keel, em poucas palavras.", "How to use Keel, in a few words."))
                    Spacer()
                    Button { m.startTour() } label: { Label(m.t("Fazer o tour", "Take the tour"), systemImage: "play.fill") }.buttonStyle(.borderedProminent)
                }
                SearchField(prompt: m.t("Procurar no manual…", "Search the guide…"), text: $state.query)
                if state.query.isEmpty { checklist }
                if topics.isEmpty { Text(m.t("Nada encontrado no manual.", "Nothing found in the guide.")).foregroundStyle(.secondary) }
                ForEach(topics) { row($0) }
            }.padding(24)
        }
    }
    var checklist: some View {
        let list = steps
        return VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text(m.t("Primeiros passos", "First steps")).font(.headline)
                Spacer()
                Text("\(list.filter { $0.done }.count)/\(list.count)").font(.callout.monospacedDigit()).foregroundStyle(.secondary)
            }
            ForEach(list) { step in
                HStack(spacing: 10) {
                    Image(systemName: step.done ? "checkmark.circle.fill" : "circle").foregroundStyle(step.done ? leaf : .secondary)
                        .accessibilityLabel(step.done ? m.t("Feito", "Done") : m.t("Pendente", "To do"))
                    Text(step.title).foregroundStyle(step.done ? .secondary : .primary)
                    Spacer(minLength: 8)
                    if !step.done { Button(step.button, action: step.act).disabled(m.busy || (step.id > 1 && !m.status.loggedIn)) }
                }
            }
        }.card()
    }
    func row(_ topic: HelpTopic) -> some View {
        let open = !state.query.isEmpty || state.open.contains(topic.id)
        return VStack(alignment: .leading, spacing: 10) {
            Button { if state.open.contains(topic.id) { state.open.remove(topic.id) } else { state.open.insert(topic.id) } } label: {
                HStack(spacing: 10) {
                    IconTile(symbol: topic.symbol, color: copper, size: 30)
                    Text(topic.title).font(.headline)
                    Spacer()
                    Image(systemName: open ? "chevron.down" : "chevron.right").foregroundStyle(.secondary).accessibilityHidden(true)
                }.contentShape(Rectangle())
            }.buttonStyle(.plain).accessibilityHint(open ? m.t("Fechar", "Collapse") : m.t("Abrir", "Expand"))
            if open {
                ForEach(Array(topic.lines.enumerated()), id: \.offset) { line in
                    HStack(alignment: .firstTextBaseline, spacing: 8) {
                        Text("•").foregroundStyle(copper).accessibilityHidden(true)
                        Text(line.element).textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
                    }
                }
                if let page = topic.page {
                    Button { m.page = page } label: { Label(m.t("Me leve lá", "Take me there"), systemImage: "arrow.right.circle") }
                }
            }
        }.card(padding: 14)
    }
}

struct TourCard: View {
    @ObservedObject var m: Model
    var body: some View {
        let stops = tourStops(m.t)
        let index = min(m.tourStep ?? 0, stops.count - 1)
        HStack(spacing: 12) {
            Image(systemName: "questionmark.circle.fill").font(.title2).foregroundStyle(copper).accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 2) {
                Text(stops[index].1).lineLimit(3)
                Text("\(index + 1) / \(stops.count)").font(.caption.monospacedDigit()).foregroundStyle(.secondary)
            }.frame(maxWidth: .infinity, alignment: .leading)
            Button(m.t("Sair", "Exit")) { m.tourStep = nil }.keyboardShortcut(.cancelAction)
            if index > 0 { Button(m.t("Voltar", "Back")) { m.tour(to: index - 1) } }
            Button(index == stops.count - 1 ? m.t("Concluir", "Finish") : m.t("Próximo", "Next")) { m.tour(to: index + 1) }.buttonStyle(.borderedProminent)
        }
        .padding(14)
        .frame(height: 92)
        .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 16, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 16, style: .continuous).strokeBorder(copper.opacity(0.5)))
        .shadow(color: .black.opacity(0.18), radius: 10, y: 4)
        .padding(.horizontal, 24).padding(.bottom, 14)
    }
}

extension Model {
    func startTour() { tour(to: 0) }
    func tour(to index: Int) {
        let stops = tourStops(t)
        guard stops.indices.contains(index) else { tourStep = nil; page = .help; return }
        tourStep = index; page = stops[index].0
    }
}

// MARK: - Janela

struct MainView: View {
    @ObservedObject var m: Model
    func name(_ p: Page) -> String {
        switch p {
        case .home: return m.t("Início", "Home")
        case .mine: return m.t("Minhas disciplinas", "My courses")
        case .others: return m.t("Outras disciplinas", "Other courses")
        case .news: return m.t("Novidades", "News")
        case .files: return m.t("Arquivos", "Files")
        case .agenda: return m.t("Agenda", "Schedule")
        case .enroll: return m.t("Matrícula", "Enrol")
        case .settings: return m.t("Ajustes", "Settings")
        case .help: return m.t("Manual", "Guide")
        }
    }
    func color(_ p: Page) -> Color { [Page.home: copper, .mine: indigo, .others: teal, .files: leaf, .enroll: teal, .agenda: indigo, .news: rose, .settings: gold, .help: leaf][p] ?? copper }
    var connection: (String, Color) {
        if m.busy { return (m.t("Trabalhando…", "Working…"), teal) }
        if m.offline { return (m.t("Sem conexão", "Offline"), gold) }
        return m.status.loggedIn ? (m.t("Conectado", "Connected"), leaf) : (m.t("Desconectado", "Signed out"), .secondary)
    }
    var body: some View {
        NavigationSplitView {
            VStack(alignment: .leading, spacing: 0) {
                HStack(spacing: 8) {
                    Image(nsImage: NSApp.applicationIconImage).resizable().frame(width: 34, height: 34).accessibilityHidden(true)
                    Text("Keel").font(.system(size: 22, weight: .heavy))
                }.padding(.horizontal, 16).padding(.bottom, 10)
                VStack(spacing: 4) {
                    ForEach(Page.allCases.filter { $0 != .others || m.status.othersEnabled == true }) { p in
                        let on = (m.page ?? .home) == p
                        Button { m.page = p } label: {
                            HStack(spacing: 9) {
                                IconTile(symbol: p.icon, color: on ? .white : color(p), size: 26)
                                Text(name(p)).fontWeight(on ? .semibold : .regular)
                                Spacer(minLength: 0)
                                if p == .news && m.unseen > 0 {
                                    Text("\(m.unseen)").font(.caption.weight(.bold)).padding(.horizontal, 7).padding(.vertical, 2)
                                        .background((on ? Color.white : rose).opacity(0.22), in: Capsule())
                                }
                            }
                            .foregroundStyle(on ? Color.white : Color.primary)
                            .padding(.horizontal, 9).padding(.vertical, 6)
                            .background(on ? AnyShapeStyle(LinearGradient(colors: [Color(red: 0.74, green: 0.33, blue: 0.18), Color(red: 0.55, green: 0.21, blue: 0.20)], startPoint: .leading, endPoint: .trailing)) : AnyShapeStyle(Color.clear),
                                        in: RoundedRectangle(cornerRadius: 11, style: .continuous))
                            .contentShape(Rectangle())
                        }
                        .buttonStyle(.plain).accessibilityAddTraits(on ? .isSelected : [])
                    }
                }.padding(.horizontal, 10)
                Spacer(minLength: 0)
                if m.loaded {
                    HStack(spacing: 7) {
                        Circle().fill(connection.1).frame(width: 8, height: 8)
                        Text(connection.0).font(.caption).foregroundStyle(.secondary)
                    }.padding(16)
                }
            }.navigationSplitViewColumnWidth(215)
        } detail: {
            Group {
                switch m.page ?? .home {
                case .home: HomeView(m: m)
                case .mine: CoursesView(m: m, other: false)
                case .others: CoursesView(m: m, other: true)
                case .news: NewsView(m: m)
                case .files: FilesView(m: m)
                case .agenda: AgendaView(m: m)
                case .enroll: EnrollView(m: m)
                case .settings: SettingsView(m: m)
                case .help: HelpView(m: m)
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
            .safeAreaInset(edge: .bottom) {
                VStack(spacing: 8) {
                    if m.tourStep != nil { TourCard(m: m) }
                    if m.busy || !m.message.isEmpty { toast }
                }
            }
            .background(canvas)
        }
        .frame(minWidth: 860, minHeight: 580)
        .fontDesign(.rounded)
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
    var toast: some View {
        HStack(spacing: 12) {
            if m.busy {
                if let p = m.progress { ProgressView(value: p).frame(width: 120) } else { ProgressView().controlSize(.small) }
                Text(m.busyText).lineLimit(1).truncationMode(.middle)
                Spacer(minLength: 0)
                if m.cancellable { Button(m.t("Cancelar", "Cancel")) { m.cancel() } }
            } else {
                Image(systemName: m.offline ? "wifi.slash" : "info.circle.fill").foregroundStyle(copper)
                Text(m.message).lineLimit(2)
                Spacer(minLength: 0)
                Button { m.message = "" } label: { Image(systemName: "xmark") }.buttonStyle(.plain).accessibilityLabel(m.t("Fechar aviso", "Dismiss"))
            }
        }
        .padding(.horizontal, 16).padding(.vertical, 11)
        .background(.regularMaterial, in: Capsule()).overlay(Capsule().strokeBorder(Color.primary.opacity(0.1)))
        .shadow(color: .black.opacity(0.18), radius: 10, y: 4)
        .padding(.horizontal, 24).padding(.bottom, 14)
    }
}

// MARK: - Painel da barra de menus

// @State precisa de um plugin que as Command Line Tools nao trazem
final class Hover: ObservableObject { @Published var over = false }

struct MenuRow: View {
    @ObservedObject var m: Model
    let item: News
    var fresh = false
    @StateObject private var hover = Hover()
    var body: some View {
        Button { m.open(item.path) } label: {
            HStack(spacing: 10) {
                IconTile(symbol: newsSymbol(item), color: item.kind == "updated" ? rose : item.kind == "failed" ? gold : copper, size: 30)
                VStack(alignment: .leading, spacing: 1) {
                    Text(item.title).font(.system(size: 12.5, weight: .medium)).lineLimit(1).truncationMode(.middle)
                    Text(splitName(item.course).0 + " · " + relativeDate(item.at)).font(.system(size: 11)).foregroundStyle(.secondary).lineLimit(1)
                }
                Spacer(minLength: 4)
                if item.kind == "updated" {
                    Text(m.t("NOVA", "NEW")).font(.system(size: 8, weight: .heavy)).foregroundStyle(rose)
                        .padding(.horizontal, 5).padding(.vertical, 2).background(rose.opacity(0.15), in: Capsule()).fixedSize()
                }
            }
            .padding(.horizontal, 8).padding(.vertical, 5)
            .background(Color.primary.opacity(hover.over ? 0.07 : 0), in: RoundedRectangle(cornerRadius: 10, style: .continuous))
            .contentShape(Rectangle())
        }
        .overlay(alignment: .leading) { if fresh { Capsule().fill(copper).frame(width: 3, height: 22).offset(x: -1) } }
        .buttonStyle(.plain).disabled(item.path.isEmpty).onHover { hover.over = $0 }
    }
}

struct MenuTile: View {
    let title: String; let symbol: String; let color: Color; let action: () -> Void
    @StateObject private var hover = Hover()
    var body: some View {
        Button(action: action) {
            VStack(spacing: 5) {
                IconTile(symbol: symbol, color: color, size: 30)
                Text(title).font(.system(size: 10.5, weight: .medium)).lineLimit(1)
            }
            .frame(maxWidth: .infinity).padding(.vertical, 9)
            .background(hover.over ? color.opacity(0.16) : surface, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).strokeBorder(Color.primary.opacity(0.07)))
            .contentShape(Rectangle())
        }.buttonStyle(.plain).onHover { hover.over = $0 }
    }
}

struct MenuView: View {
    @ObservedObject var m: Model
    @Environment(\.openWindow) private var openWindow

    var headline: String {
        if m.busy { return m.t("Sincronizando…", "Syncing…") }
        if m.offline { return m.t("Sem conexão", "Offline") }
        if !m.status.loggedIn { return m.t("Conecte seu Moodle", "Connect your Moodle") }
        if m.unseen > 0 { return m.unseen == 1 ? m.t("1 novidade", "1 new item") : m.t("\(m.unseen) novidades", "\(m.unseen) new items") }
        return m.status.lastSync.isEmpty ? m.t("Pronto para começar", "Ready to start") : m.t("Tudo em dia", "All up to date")
    }
    var detail: String {
        if m.busy { return m.progress.map { "\(Int($0 * 100))%" } ?? m.t("um instante", "one moment") }
        if m.offline { return m.t("O Moodle não respondeu. A VPN está ligada?", "Moodle did not answer. Is the VPN on?") }
        if !m.status.loggedIn { return m.t("Os arquivos chegam sozinhos depois.", "Files then arrive on their own.") }
        if m.status.lastSync.isEmpty { return m.t("Faça a primeira sincronização.", "Run your first sync.") }
        return m.t("Atualizado ", "Updated ") + relativeDate(m.status.lastSync)
    }
    // ultima parte (a disciplina) numa linha, tamanho e tempo na outra
    var progressText: String {
        let parts = m.busyText.components(separatedBy: " · ")
        return parts.count < 2 ? m.busyText : parts.dropLast().joined(separator: " · ") + "\n" + parts.last!
    }
    func show(_ page: Page) { m.page = page; openWindow(id: "main"); NSApp.activate(ignoringOtherApps: true) }
    func nextWhen(_ e: AgendaEvent) -> String {
        if e.startDate <= Date() { return m.t("agora", "now") }
        let f = DateFormatter(); f.locale = Locale(identifier: m.status.language == "en" ? "en_US" : "pt_BR")
        f.doesRelativeDateFormatting = true; f.dateStyle = .medium; f.timeStyle = .short
        return f.string(from: e.startDate)
    }

    var body: some View {
        TimelineView(.periodic(from: .now, by: 60)) { _ in
            VStack(spacing: 0) {
                header
                VStack(spacing: 10) {
                    if !m.message.isEmpty && !m.busy { note("info.circle.fill", copper, m.message) }
                    if !m.status.errors.isEmpty && !m.busy {
                        Button { show(.home) } label: {
                            note("exclamationmark.triangle.fill", gold, m.status.errors.count == 1 ? m.t("1 aviso da última vez", "1 note from last time") : m.t("\(m.status.errors.count) avisos da última vez", "\(m.status.errors.count) notes from last time"))
                        }.buttonStyle(.plain)
                    }
                    if let next = m.agenda?.classes.first(where: { $0.endDate > Date() }) {
                        Button { show(.agenda) } label: {
                            HStack(spacing: 8) {
                                Image(systemName: next.exam ? "checklist" : "clock.fill").foregroundStyle(next.exam ? rose : indigo)
                                VStack(alignment: .leading, spacing: 1) {
                                    Text(next.subject).font(.system(size: 12, weight: .semibold)).lineLimit(1)
                                    Text([nextWhen(next), next.location].filter { !$0.isEmpty }.joined(separator: " · ")).font(.system(size: 11)).foregroundStyle(.secondary).lineLimit(1)
                                }
                                Spacer(minLength: 0)
                            }.padding(9).background(surface, in: RoundedRectangle(cornerRadius: 12, style: .continuous)).contentShape(Rectangle())
                        }.buttonStyle(.plain)
                    }
                    if m.status.loggedIn { latest } else { steps }
                    if m.status.loggedIn { HStack(spacing: 8) {
                        MenuTile(title: m.t("Pasta", "Folder"), symbol: "folder.fill", color: copper) { m.open(m.status.root) }
                        MenuTile(title: m.t("Linha do tempo", "Timeline"), symbol: "list.number", color: teal) { m.open(m.status.root + "/_INDEX.html") }
                        MenuTile(title: m.t("Disciplinas", "Courses"), symbol: "graduationcap.fill", color: indigo) { show(.mine) }
                    } }
                }.padding(12)
                Divider()
                footer
            }
        }
        .frame(width: 330)
        .background(canvas)
        .fontDesign(.rounded)
        .tint(copper)
    }

    var header: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 10) {
                VStack(alignment: .leading, spacing: 3) {
                    Text("KEEL").font(.system(size: 10, weight: .heavy)).tracking(2.5).opacity(0.7)
                    Text(headline).font(.system(size: 19, weight: .heavy)).fixedSize(horizontal: false, vertical: true)
                    Text(detail).font(.system(size: 11.5)).opacity(0.8).fixedSize(horizontal: false, vertical: true)
                }
                Spacer(minLength: 0)
                Art(name: m.offline ? "offline" : m.status.loggedIn && !m.busy && m.unseen == 0 ? "calm" : "done", size: 84)
                    .background(Circle().fill(RadialGradient(colors: [Color(red: 1, green: 0.72, blue: 0.5).opacity(0.35), .clear], center: .center, startRadius: 0, endRadius: 56)).frame(width: 112, height: 112))
            }
            if m.busy {
                VStack(alignment: .leading, spacing: 6) {
                    ProgressBar(value: m.progress)
                    HStack(alignment: .top) {
                        Text(progressText).font(.system(size: 11)).lineLimit(3).truncationMode(.middle).opacity(0.85)
                        Spacer(minLength: 4)
                        if m.cancellable { Button(m.t("Cancelar", "Cancel")) { m.cancel() }.buttonStyle(.plain).font(.system(size: 11, weight: .bold)) }
                    }
                }
            } else {
                Button { if m.status.loggedIn { m.sync() } else { show(.home) } } label: {
                    Label(!m.status.loggedIn ? m.t("Conectar", "Connect") : m.offline ? m.t("Tentar de novo", "Try again") : m.t("Sincronizar agora", "Sync now"),
                          systemImage: m.status.loggedIn ? "arrow.clockwise" : "person.crop.circle.badge.plus")
                        .font(.system(size: 13, weight: .semibold)).frame(maxWidth: .infinity).padding(.vertical, 8)
                        .foregroundStyle(Color(red: 0.55, green: 0.20, blue: 0.10)).background(.white, in: Capsule())
                        .contentShape(Capsule())
                }.buttonStyle(.plain)
            }
        }
        .foregroundStyle(.white).padding(16)
        .background(LinearGradient(colors: [Color(red: 0.66, green: 0.26, blue: 0.14), Color(red: 0.36, green: 0.14, blue: 0.20), Color(red: 0.17, green: 0.13, blue: 0.27)],
                                   startPoint: .topLeading, endPoint: .bottomTrailing)
            .overlay(alignment: .topTrailing) { Circle().strokeBorder(.white.opacity(0.08), lineWidth: 18).frame(width: 190, height: 190).offset(x: 60, y: -90) })
        .clipped()
    }

    func note(_ symbol: String, _ color: Color, _ text: String) -> some View {
        HStack(spacing: 8) {
            Image(systemName: symbol).foregroundStyle(color)
            Text(text).font(.system(size: 11.5)).lineLimit(2)
            Spacer(minLength: 0)
            if symbol.hasPrefix("exclamation") { Image(systemName: "chevron.right").font(.system(size: 9, weight: .bold)).foregroundStyle(.tertiary) }
        }.padding(9).background(color.opacity(0.13), in: RoundedRectangle(cornerRadius: 10, style: .continuous)).contentShape(Rectangle())
    }

    var steps: some View {
        VStack(alignment: .leading, spacing: 10) {
            ForEach(Array([m.t("Informe o endereço do Moodle", "Enter your Moodle address"), m.t("Entre com a sua conta", "Sign in with your account"), m.t("Marque as disciplinas", "Pick your courses")].enumerated()), id: \.offset) { i, text in
                HStack(spacing: 10) {
                    IconTile(symbol: "\(i + 1).circle.fill", color: [copper, teal, indigo][i], size: 28)
                    Text(text).font(.system(size: 12.5, weight: .medium))
                    Spacer(minLength: 0)
                }
            }
        }.card(padding: 12)
    }

    var latest: some View {
        VStack(alignment: .leading, spacing: 2) {
            HStack {
                Text(m.t("CHEGOU POR ÚLTIMO", "LATEST")).font(.system(size: 10, weight: .bold)).tracking(0.8).foregroundStyle(.secondary)
                Spacer()
                if !m.status.news.isEmpty {
                    Button(m.t("Ver tudo", "See all")) { show(.news) }.buttonStyle(.plain).font(.system(size: 11, weight: .semibold)).foregroundStyle(copper)
                }
            }.padding(.horizontal, 8).padding(.bottom, 3)
            if m.status.news.isEmpty {
                Text(m.t("Quando um professor publicar algo, aparece aqui.", "When a teacher posts something, it shows up here."))
                    .font(.system(size: 11.5)).foregroundStyle(.secondary).padding(.horizontal, 8).padding(.vertical, 6)
            } else {
                ForEach(Array(m.status.news.prefix(4).enumerated()), id: \.element.id) { MenuRow(m: m, item: $1, fresh: $0 < m.unseen) }
            }
        }
        .padding(.vertical, 8).padding(.horizontal, 4)
        .background(surface, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).strokeBorder(Color.primary.opacity(0.07)))
    }

    var summary: String {
        let n = m.status.courses.filter { $0.selected }.count
        return bytesText(m.status.bytes ?? 0) + " · " + "\(n) " + m.t("disc.", n == 1 ? "course" : "courses")
    }

    var footer: some View {
        HStack(spacing: 14) {
            Button { openWindow(id: "main"); NSApp.activate(ignoringOtherApps: true) } label: { Label(m.t("Abrir o Keel", "Open Keel"), systemImage: "macwindow") }
                .keyboardShortcut("o")
            Spacer()
            if m.status.loggedIn { Text(summary).font(.system(size: 10.5)).foregroundStyle(.tertiary).lineLimit(1) }
            Button { show(.settings) } label: { Image(systemName: "gearshape.fill") }
                .help(m.t("Ajustes", "Settings")).accessibilityLabel(m.t("Ajustes", "Settings")).keyboardShortcut(",")
            Button { NSApp.terminate(nil) } label: { Image(systemName: "power") }
                .help(m.t("Encerrar", "Quit")).accessibilityLabel(m.t("Encerrar", "Quit")).keyboardShortcut("q")
        }
        .buttonStyle(.plain).font(.system(size: 12, weight: .medium)).foregroundStyle(.secondary)
        .padding(.horizontal, 16).padding(.vertical, 10)
    }
}

struct ProgressBar: View {
    let value: Double?
    var body: some View {
        GeometryReader { g in
            ZStack(alignment: .leading) {
                Capsule().fill(.white.opacity(0.22))
                Capsule().fill(.white).frame(width: max(6, g.size.width * (value ?? 0.08)))
            }
        }.frame(height: 6)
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
        Model.shared.startAgenda()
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
                CommandGroup(replacing: .help) {
                    Button(m.t("Manual do Keel", "Keel Guide")) { m.page = .help }.keyboardShortcut("?")
                    Button(m.t("Fazer o tour", "Take the tour")) { m.startTour() }
                }
                CommandMenu(m.t("Disciplinas", "Courses")) {
                    Button(m.t("Sincronizar agora", "Sync now")) { m.sync() }.keyboardShortcut("r").disabled(m.busy || !m.status.loggedIn)
                    Button(m.t("Abrir pasta", "Open folder")) { m.open(m.status.root) }.keyboardShortcut("o")
                    Divider()
                    Button(m.t("Início", "Home")) { m.page = .home }.keyboardShortcut("1")
                    Button(m.t("Minhas disciplinas", "My courses")) { m.page = .mine }.keyboardShortcut("2")
                    Button(m.t("Novidades", "News")) { m.page = .news }.keyboardShortcut("3")
                    Button(m.t("Arquivos", "Files")) { m.page = .files }.keyboardShortcut("4")
                    Button(m.t("Matrícula", "Enrol")) { m.page = .enroll }.keyboardShortcut("5")
                    Button(m.t("Agenda", "Schedule")) { m.page = .agenda }.keyboardShortcut("6")
                }
            }
        MenuBarExtra(isInserted: $m.showMenuBar) { MenuView(m: m) } label: { Image(nsImage: m.menuImage) }
            .menuBarExtraStyle(.window)
    }
}
