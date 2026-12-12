import QtQuick
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "Heatmap.js" as Heatmap

Panel {
  id: root
  moduleName: "bjcatar.garden"
  ipcTarget: "bjcatar.garden"
  manageIpc: false

  property var anchorItem: null
  property var hostWidget: null
  readonly property var barIdentity: hostWidget || root
  readonly property color contentForeground: {
    var value = (bar && bar.foreground !== undefined) ? bar.foreground : Commons.Color.foreground
    return (value === undefined || value === null) ? "#cacccc" : value
  }
  readonly property color dim: Qt.darker(contentForeground, 1.55)
  readonly property string contentFontFamily: bar ? bar.fontFamily : Style.font.family
  readonly property color accent: {
    var value = Commons.Color.accent
    return (value === undefined || value === null) ? contentForeground : value
  }

  property var snapshot: ({})
  property bool settingsOpen: false
  property bool sheetReady: false
  property bool mutePicker: false
  property string settingsAction: ""
  property string rootToken: ""
  property string settingsStdout: ""
  property var sheet: ({
    version: "",
    roots: [],
    offers: [],
    mutes: [],
    openRepos: [],
    subject: ({ pattern: "", isDefault: true }),
    hardSkipNote: "",
    authorEmails: [],
    repoEmails: []
  })
  property string viewedWeek: ""
  property string emailRepo: ""
  property int dataRev: 0
  property var last7: []
  property var weeks: []
  property var monthLabels: []
  property string selectedDate: ""
  property string dayNoteDate: ""
  property string weekNoteKey: ""
  property string scanHint: ""
  property bool firstScanDone: false
  property double lastScanAt: 0

  property bool pinToday: false
  property double clockMs: 0
  readonly property bool previewMode: Quickshell.env("GARDEN_PREVIEW") === "1"
  property string panelView: "year"
  property bool weekCopied: false
  property bool resumeCopied: false
  property string copyKind: ""
  readonly property string updateCommand: "omarchy plugin update bjcatar.garden"
  property string selectedProject: ""
  property bool keepYearSelection: false
  property bool popoutSwitchClosing: false

  onPanelViewChanged: {
    weekCopied = false
    if (panelView === "year") root.revealYear()
    if (!root.settingsOpen) root.focusKeys()
  }

  readonly property var activityReport: {
    var _ = dataRev
    var report = snapshot && snapshot.activity
    return report && typeof report === "object" ? report : null
  }
  readonly property var weekReport: activityReport && activityReport.week ? activityReport.week : null
  readonly property var shownWeek: {
    var _ = dataRev
    var current = weekReport
    if (!current) return null
    if (!viewedWeek || viewedWeek === current.start) return current
    var earlier = activityReport ? activityReport.earlier : null
    if (earlier && earlier[viewedWeek]) return earlier[viewedWeek]
    return current
  }
  readonly property bool weekAtCurrent: !viewedWeek || !weekReport || viewedWeek === weekReport.start
  readonly property var projectRows: activityReport && activityReport.projects ? activityReport.projects : []

  function stepView(delta) {
    var order = ["year", "week", "projects"]
    var index = order.indexOf(panelView)
    if (index < 0) index = 0
    var next = index + delta
    if (next < 0) next = order.length - 1
    if (next >= order.length) next = 0
    panelView = order[next]
    selectedProject = ""
  }

  function shiftWeek(viewedStart, currentStart, delta, earliestStart) {
    return Heatmap.shiftWeek(viewedStart, currentStart, delta, earliestStart)
  }

  function moveWeek(delta) {
    var current = root.weekReport
    if (!current || !current.start) return
    var earliest = (root.snapshot.range && root.snapshot.range.start) ? root.snapshot.range.start : current.start
    var next = root.shiftWeek(root.viewedWeek || current.start, current.start, delta, earliest)
    if (!next || next === current.start) {
      root.viewedWeek = ""
      return
    }
    var earlier = root.activityReport ? root.activityReport.earlier : null
    if (earlier && earlier[next]) root.viewedWeek = next
  }

  function weekCopyHint() {
    var week = root.shownWeek
    if (week && typeof week.copyHint === "string" && week.copyHint.length)
      return week.copyHint
    return "Copies a Markdown week note after a scan."
  }

  function gardenNotify(body) {
    Quickshell.execDetached(["omarchy-notification-send", "Garden", body, "-g", "󰹢"])
  }

  function pasteToClipboard(markdown, kind) {
    if (copyProc.running) return
    var omarchyPath = Quickshell.env("OMARCHY_PATH") || "/usr/share/omarchy"
    root.copyKind = kind
    copyProc.command = [omarchyPath + "/bin/omarchy-clipboard-paste-text", "--copy-only", markdown]
    copyProc.running = true
  }

  function copyWeek() {
    var markdown = root.shownWeek ? root.shownWeek.markdown : ""
    if (typeof markdown !== "string" || markdown.indexOf("# This week\n") !== 0) {
      weekCopied = false
      root.gardenNotify("This week fills in after a scan.")
      return
    }
    root.pasteToClipboard(markdown, "week")
  }

  function copyResume() {
    var markdown = root.shownWeek ? root.shownWeek.resume : ""
    if (typeof markdown !== "string" || markdown.indexOf("# Resume\n") !== 0) {
      resumeCopied = false
      root.gardenNotify("This week fills in after a scan.")
      return
    }
    root.pasteToClipboard(markdown, "resume")
  }

  function weekDayColor(day) {
    if (!day || day.future) return Qt.rgba(contentForeground.r, contentForeground.g, contentForeground.b, 0.08)
    var coverage = day.coverage || ""
    if (coverage === "unknown" || coverage === "gap")
      return colorForSlots(0, "unknown")
    if (coverage === "recovered") return colorForSlots(0, "recovered")
    if ((day.observedSlots || 0) > 0) return colorForSlots(day.observedSlots, "observed")
    if (coverage === "sampled") return colorForSlots(0, "blank")
    if ((day.commits || 0) > 0 || coverage === "git-history-only") return colorForSlots(1, "git-history-only")
    if (coverage && coverage !== "observed" && coverage !== "git-history-only" && coverage !== "empty")
      return colorForSlots(0, "unknown")
    return colorForSlots(0, "blank")
  }

  onOpenedChanged: {
    if (opened) {
      weekCopied = false
      resumeCopied = false
      settingsOpen = false
      panelView = "year"
      viewedWeek = ""
      selectedProject = ""
      root.keepYearSelection = false
      pinToday = true
      selectedDate = todayIso
      root.revealYear()
    } else {
      weekCopied = false
      resumeCopied = false
      settingsOpen = false
      root.releaseEditors()
      setCenterHoverRevealSuppressed(false)
    }
  }

  onViewedWeekChanged: syncNoteField()
  onSelectedDateChanged: syncDayNote()
  onDataRevChanged: {
    syncNoteField()
    syncDayNote()
  }

  onSettingsOpenChanged: {
    if (settingsOpen) {
      rootToken = ""
      mutePicker = false
      loadSheet()
    } else {
      mutePicker = false
      rootToken = ""
      if (rootField) rootField.focus = false
      if (root.panelView === "year") root.revealYear()
    }
  }

  function revealYear() {
    if (!root.opened || root.panelView !== "year" || root.settingsOpen) return
    if (root.keepYearSelection) {
      root.keepYearSelection = false
      if (yearFlick) yearFlick.holdToday = false
      var picked = root.selectedDate
      Qt.callLater(function() { if (yearFlick) root.scrollYearTo(picked) })
      return
    }
    root.selectedDate = root.todayIso
    if (!yearFlick) return
    yearFlick.holdToday = true
    Qt.callLater(function() {
      if (yearFlick) yearFlick.scrollToToday()
    })
  }

  function selectYearDay(iso) {
    if (!iso) return
    root.pinToday = false
    root.selectedDate = iso
    if (root.panelView === "year") {
      root.keepYearSelection = false
      if (yearFlick) yearFlick.holdToday = false
      root.scrollYearTo(iso)
      return
    }
    root.keepYearSelection = true
    root.panelView = "year"
  }

  function releaseEditors() {
    if (rootField) rootField.focus = false
    if (noteField) noteField.focus = false
    if (dayNoteField) dayNoteField.focus = false
    if (emailRepoField) emailRepoField.focus = false
    if (emailField) emailField.focus = false
    if (ignoreField) ignoreField.focus = false
  }

  function focusKeys() {
    root.releaseEditors()
    if (root.opened && keyCatcher) keyCatcher.forceActiveFocus()
  }

  function localTodayIso() {
    return Heatmap.isoLocal(new Date())
  }

  readonly property var todayView: {
    var _ = dataRev + root.clockMs
    var scanned = (snapshot.today && snapshot.today.date) ? snapshot.today.date : ""
    var headline = (snapshot.today && snapshot.today.headline) ? snapshot.today.headline : ""
    var rangeEnd = (snapshot.range && snapshot.range.end) ? snapshot.range.end : ""
    return Heatmap.todayView(scanned, localTodayIso(), headline, rangeEnd)
  }
  readonly property string todayIso: todayView.date || localTodayIso()
  readonly property int todaySlots: {
    var _ = dataRev
    if (!todayView.current) return 0
    var row = (snapshot.days && snapshot.days[todayIso]) || snapshot.today || {}
    if (row.observedSlots !== undefined) return row.observedSlots || 0
    if (row.coverage === "git-history-only") return 0
    return row.slots || 0
  }
  readonly property string todayHeadline: todayView.headline || ""
  readonly property int totalSlots: snapshot.totalSlots || 0
  readonly property int activeDays: snapshot.activeDays || 0
  readonly property string yearNote: {
    var _ = dataRev
    var note = snapshot ? snapshot.yearNote : undefined
    if (typeof note === "string") return note
    var days = snapshot && snapshot.days
    if (!days || Object.keys(days).length === 0)
      return "A filled square is a day with a file change on this machine. A pale square was sampled and had no file change. Dim days were not sampled."
    return ""
  }
  readonly property var selectedDay: (snapshot.days && selectedDate) ? snapshot.days[selectedDate] : null

  readonly property int cell: 11
  readonly property int gap: 3
  readonly property int labelW: 26
  readonly property int monthH: 14

  function dayOutline(day) {
    if (!day || !day.inRange) return false
    if (day.paint === "recovered" || day.coverage === "recovered") return true
    if (day.paint === "blank" || day.coverage === "sampled" || day.paint === "pale") return false
    return day.paint === "dim" || day.coverage === "unknown" || day.coverage === "gap"
  }

  function colorForSlots(slots, coverage) {
    if (coverage === "unknown" || coverage === "gap")
      return Qt.rgba(contentForeground.r, contentForeground.g, contentForeground.b, 0.08)
    if (coverage === "recovered")
      return Qt.rgba(contentForeground.r, contentForeground.g, contentForeground.b, 0.14)
    if (coverage === "blank")
      return Qt.rgba(contentForeground.r, contentForeground.g, contentForeground.b, 0.22)
    var level = Heatmap.dayLevel(slots)
    if (level <= 0)
      return Qt.rgba(contentForeground.r, contentForeground.g, contentForeground.b, 0.22)
    var mix = coverage === "git-history-only" ? [0, 0.18, 0.28, 0.4, 0.55][level] : [0, 0.28, 0.48, 0.72, 1][level]
    return Qt.rgba(accent.r, accent.g, accent.b, mix)
  }

  function applySnapshot(parsed) {
    var previousNote = root.shownWeek ? (root.shownWeek.markdown || "") : ""
    var previousResume = root.shownWeek ? (root.shownWeek.resume || "") : ""
    snapshot = parsed && typeof parsed === "object" ? parsed : {}
    var range = snapshot.range || {}
    var days = snapshot.days || {}
    var end = range.end || todayIso
    var start = range.start || end
    weeks = Heatmap.buildWeeks(start, end, days)
    monthLabels = Heatmap.monthLabels(weeks)
    last7 = Heatmap.lastNDays(end, 7, days)
    if (pinToday || !selectedDate) {
      selectedDate = end
      pinToday = false
    }
    dataRev++
    if (viewedWeek && weekReport && viewedWeek !== weekReport.start) {
      var earlierWeeks = activityReport ? activityReport.earlier : null
      if (!earlierWeeks || !earlierWeeks[viewedWeek]) viewedWeek = ""
    }
    var nextNote = root.shownWeek ? (root.shownWeek.markdown || "") : ""
    var nextResume = root.shownWeek ? (root.shownWeek.resume || "") : ""
    if (nextNote !== previousNote) weekCopied = false
    if (nextResume !== previousResume) resumeCopied = false
  }

  function scanBin() {
    var url = Qt.resolvedUrl("bin/garden-scan").toString()
    return decodeURIComponent(url.replace(/^file:\/\//, ""))
  }

  function refresh() {
    if (root.previewMode) return
    if (scanProc.running) return
    root.lastScanAt = Date.now()
    scanProc.running = true
  }

  function scanIfStale() {
    if (root.previewMode) return
    if (scanProc.running) return
    if (root.lastScanAt > 0 && (Date.now() - root.lastScanAt) < 30000) {
      if (dataFile) dataFile.reload()
      return
    }
    root.refresh()
  }

  function maybeFirstScan(empty) {
    if (root.previewMode) {
      root.firstScanDone = true
      return
    }
    if (root.firstScanDone) return
    root.firstScanDone = true
    if (empty) root.refresh()
  }

  function scanAgeText() {
    var at = root.snapshot.lastAttemptAt
    if (typeof at !== "number" || !isFinite(at) || at <= 0) return ""
    var now = root.clockMs > 0 ? root.clockMs : Date.now()
    return Heatmap.relativeAge(at, now)
  }

  function headerWarning() {
    if (root.scanHint) return root.scanHint
    var warning = root.snapshot.scanWarning
    if (typeof warning === "string") return warning
    if (root.snapshot.timerEnabled === false) return "Timer off."
    var fails = root.snapshot.fileFailures || []
    if (fails.length) return ["Files failed in", fails.join(", ")].join(" ") + "."
    return ""
  }

  function keyHintLine() {
    var bits = ["Esc close"]
    if (!root.settingsOpen && root.panelView === "year")
      bits.push("h/left and l/right change week, k/up and j/down change day")
    else if (!root.settingsOpen && root.panelView === "projects")
      bits.push("left and right change view, k/up and j/down change project")
    else if (!root.settingsOpen)
      bits.push("left and right change view")
    if (!root.settingsOpen && root.panelView === "week")
      bits.push("c copy week")
    if (!root.settingsOpen)
      bits.push("1 year, 2 this week, 3 projects")
    bits.push("r or Enter refresh")
    bits.push("Tab panels")
    return bits.join(" · ")
  }

  function agentSlotMarked(index) {
    if (root.snapshot.agentCounterLens !== true) return false
    var marks = (root.selectedDay && root.selectedDay.agentSlots) || []
    for (var i = 0; i < marks.length; i++) if (marks[i] === index) return true
    return false
  }

  function runSettings(action, args) {
    if (settingsProc.running) return
    root.settingsAction = action
    if (action === "read") root.sheetReady = false
    var cmd = ["python3", "-u", root.scanBin()]
    for (var i = 0; i < args.length; i++) cmd.push(args[i])
    settingsProc.command = cmd
    settingsProc.running = true
  }

  function loadSheet() {
    var args = ["--settings-sheet"]
    if (root.rootToken === "home") args.push("--offers")
    root.runSettings("read", args)
  }

  function addRoot() {
    var path = rootField ? rootField.text.trim() : ""
    if (!path) return
    root.runSettings("add", ["--add-root", path])
  }

  function addStored(stored) {
    if (!stored) return
    root.runSettings("add", ["--add-root", stored])
  }

  function removeRoot(stored) {
    root.runSettings("remove", ["--remove-root", stored])
  }

  function muteLabel(label) {
    root.runSettings("mute", ["--mute", label])
  }

  function unmuteStored(stored) {
    root.runSettings("unmute", ["--unmute", stored])
  }

  function syncNoteField() {
    if (noteField && noteField.activeFocus) return
    var week = root.shownWeek
    root.weekNoteKey = week && week.start ? week.start : ""
    if (noteField) noteField.text = week && typeof week.note === "string" ? week.note : ""
  }

  function syncDayNote() {
    if (dayNoteField && dayNoteField.activeFocus) return
    var notes = root.snapshot && root.snapshot.dayNotes
    var text = ""
    root.dayNoteDate = root.selectedDate
    if (notes && root.dayNoteDate && typeof notes[root.dayNoteDate] === "string")
      text = notes[root.dayNoteDate]
    if (dayNoteField) dayNoteField.text = text
  }

  function saveWeekNote() {
    if (!root.weekNoteKey || noteProc.running) return
    noteProc.command = ["python3", "-u", root.scanBin(), "--set-week-note", root.weekNoteKey, noteField ? noteField.text : ""]
    noteProc.running = true
  }

  function saveDayNote() {
    if (!root.dayNoteDate || noteProc.running) return
    noteProc.command = ["python3", "-u", root.scanBin(), "--set-day-note", root.dayNoteDate, dayNoteField ? dayNoteField.text : ""]
    noteProc.running = true
  }

  function saveRepoEmails() {
    var repo = emailRepoField ? emailRepoField.text.trim() : ""
    if (!repo) return
    root.runSettings("email", ["--set-repo-emails", repo, emailField ? emailField.text : ""])
  }

  function saveIgnore() {
    var pattern = ignoreField ? ignoreField.text.trim() : ""
    if (!pattern) return
    root.runSettings("ignore", ["--set-ignore", pattern])
  }

  function rootNote(token) {
    if (!token || token === "empty") return ""
    if (token === "home") return "Your home folder is too broad. Pick a folder inside it."
    if (token === "missing") return "That folder does not exist."
    if (token === "not-directory") return "That path is not a folder."
    if (token === "outside-home") return "Pick a folder inside your home."
    return "That folder was rejected (must be inside your home, not your home directory itself)."
  }

  function scanStatusLine() {
    var _ = root.clockMs
    var status = root.snapshot.scanStatus
    var line = ""
    if (status) line = status
    else if (root.snapshot.timerEnabled === true)
      line = "No successful scan yet. Timer enabled."
    else
      line = "No successful scan yet. Timer off."
    if (root.snapshot.limits && root.snapshot.limits.length > 0)
      line = line + " Some history was left out."
    var age = root.scanAgeText()
    return age ? line + " " + age : line
  }

  function finishSettingsCommand(code, captured) {
    var text = String(captured !== undefined ? captured : (root.settingsStdout || "")).trim()
    var parsed = null
    try {
      parsed = JSON.parse(text)
    } catch (e) {
      parsed = null
    }
    if (!parsed || typeof parsed !== "object" || parsed.result === undefined) {
      if (code === 2) root.rootToken = "home"
      else if (code === 1) root.rootToken = "reject"
      return
    }
    root.sheet = parsed
    root.sheetReady = true
    if (root.settingsAction === "read") return
    root.rootToken = parsed.token || ""
    if (parsed.result === "home" || parsed.result === "reject") return
    if (root.settingsAction === "add" && parsed.result === "ok") {
      if (rootField) rootField.text = ""
      root.rootToken = ""
      if (root.opened && keyCatcher) keyCatcher.forceActiveFocus()
      root.refresh()
      return
    }
    if (parsed.result === "ok") root.refresh()
  }

  function open() {
    pinToday = true
    setCenterHoverRevealSuppressed(true)
    root.controller.show()
  }

  function close() {
    root.releaseEditors()
    root.controller.hide()
    root.releaseEditors()
    setCenterHoverRevealSuppressed(false)
  }

  function closeForPopoutSwitch() {
    root.popoutSwitchClosing = true
    root.close()
    root.popoutSwitchClosing = false
  }

  function toggle() {
    if (root.opened) root.close()
    else root.open()
  }

  function switchPanel(direction) {
    if (root.bar && typeof root.bar.switchPanelFrom === "function")
      return root.bar.switchPanelFrom(root.barIdentity, direction)
    return false
  }

  function setCenterHoverRevealSuppressed(value) {
    // Older Omarchy: public hover setter. 4.6: requestPopout / releasePopout.
    // Either failure is cosmetic and must not block dismissal.
    try {
      if (root.bar && typeof root.bar.setCenterHoverRevealSuppressed === "function")
        root.bar.setCenterHoverRevealSuppressed(value)
    } catch (e) {
      console.warn("garden", "Could not update bar hover state:", e)
    }
    try {
      if (!root.bar) return
      if (value && typeof root.bar.requestPopout === "function")
        root.bar.requestPopout(root.barIdentity)
      else if (!value && typeof root.bar.releasePopout === "function")
        root.bar.releasePopout(root.barIdentity)
    } catch (e) {
      console.warn("garden", "Could not update bar popout:", e)
    }
  }

  function moveDay(delta) {
    var range = root.snapshot.range || {}
    var first = range.start
    var last = range.end || root.todayIso
    var iso = root.selectedDate || last
    if (!first || !iso || !delta) return
    var next = Heatmap.addDays(iso, delta)
    if (next < first || next > last) return
    if (root.snapshot.days && root.snapshot.days[next] === undefined) return
    root.pinToday = false
    root.selectedDate = next
    if (yearFlick) yearFlick.holdToday = false
    root.scrollYearTo(next)
  }

  function moveYear(dx, dy) {
    root.moveDay(Heatmap.yearMoveDelta(dx, dy))
  }

  function scrollYearTo(iso) {
    if (!yearFlick || yearFlick.width < 1 || !root.weeks.length) return
    var range = root.snapshot.range || {}
    if (!range.start) return
    var cell = Heatmap.yearCell(iso, range.start)
    var stride = root.cell + root.gap
    var x = cell.column * stride
    var left = yearFlick.contentX
    var right = left + yearFlick.width
    var edge = x + stride
    if (x < left)
      yearFlick.contentX = Math.max(0, x)
    else if (edge > right)
      yearFlick.contentX = Math.max(0, Math.min(yearFlick.contentWidth - yearFlick.width, edge - yearFlick.width))
  }

  function moveProject(dy) {
    var rows = root.projectRows || []
    if (!rows.length || !dy) return
    var names = []
    for (var i = 0; i < rows.length; i++) names.push(rows[i].name)
    var index = names.indexOf(root.selectedProject)
    if (index < 0) index = dy > 0 ? -1 : names.length
    var next = index + dy
    if (next < 0) next = 0
    if (next >= names.length) next = names.length - 1
    root.selectedProject = names[next]
  }

  FileView {
    id: dataFile
    path: Quickshell.env("HOME") + "/.local/state/omarchy/garden/heatmap.json"
    watchChanges: true
    printErrors: false
    onFileChanged: reload()
    onLoaded: {
      try { root.applySnapshot(JSON.parse(String(text() || "{}"))) }
      catch (e) { console.warn("garden", "bad heatmap.json", e) }
      var days = root.snapshot.days
      var empty = !days || Object.keys(days).length === 0
      root.maybeFirstScan(empty)
    }
  }

  Process {
    id: scanProc
    command: ["python3", root.scanBin()]
    onExited: function(code) {
      root.scanHint = code === 0 ? "" : "Scan failed (exit " + code + ")."
      dataFile.reload()
      if (root.settingsOpen) root.loadSheet()
    }
  }

  Process {
    id: settingsProc
    stdout: SplitParser {
      onRead: function(line) {
        root.settingsStdout += line
      }
    }
    onStarted: root.settingsStdout = ""
    onExited: function(code) {
      var status = code
      var captured = String(root.settingsStdout || "")
      Qt.callLater(function() { root.finishSettingsCommand(status, captured) })
    }
  }

  Timer {
    id: weekCopiedTimer
    interval: 1600
    onTriggered: root.weekCopied = false
  }

  Timer {
    id: resumeCopiedTimer
    interval: 1600
    onTriggered: root.resumeCopied = false
  }

  Timer {
    id: ageTimer
    interval: 15000
    repeat: true
    running: root.opened
    triggeredOnStart: true
    onTriggered: root.clockMs = Date.now()
  }

  Process {
    id: copyProc
    onExited: function(code) {
      var kind = root.copyKind
      root.copyKind = ""
      if (kind === "week") {
        if (code === 0) {
          root.gardenNotify("Week note copied. Paste into your notes.")
          root.weekCopied = true
          weekCopiedTimer.restart()
        } else {
          root.weekCopied = false
          root.gardenNotify("Could not copy the week note.")
        }
        return
      }
      if (kind === "resume") {
        if (code === 0) {
          root.gardenNotify("Resume copied. Paste it into an agent.")
          root.resumeCopied = true
          resumeCopiedTimer.restart()
        } else {
          root.resumeCopied = false
          root.gardenNotify("Could not copy the resume.")
        }
        return
      }
      if (kind === "update") {
        if (code === 0) root.gardenNotify("Update command copied.")
        else root.gardenNotify("Could not copy the update command.")
      }
    }
  }

  Process {
    id: noteProc
    onExited: function(code) {
      if (code !== 0) {
        root.scanHint = "Could not save the note."
        return
      }
      if (dataFile) dataFile.reload()
    }
  }

  Process {
    id: timerProc
    onExited: function(code) {
      if (code !== 0) {
        root.scanHint = "Could not enable background scan (exit " + code + ")."
        return
      }
      root.refresh()
    }
  }

  KeyboardPanel {
    id: panel
    anchorItem: root.anchorItem
    owner: root.barIdentity
    bar: root.bar
    open: root.opened
    focusTarget: keyCatcher
    onFocusPrimedChanged: {
      if (open && focusPrimed) root.scanIfStale()
    }
    contentWidth: panel.fittedContentWidth(Style.space(680))
    contentHeight: panel.fittedContentHeight(body.implicitHeight, Style.space(620))
    // contentItem only accepts Items. data is the window's object list.
    data: Shortcut {
      sequences: ["Escape"]
      enabled: root.opened
      context: Qt.WindowShortcut
      onActivated: root.close()
    }

    PanelKeyCatcher {
      id: keyCatcher
      anchors.fill: parent
      blocked: (rootField && rootField.activeFocus)
        || (noteField && noteField.activeFocus)
        || (dayNoteField && dayNoteField.activeFocus)
        || (emailRepoField && emailRepoField.activeFocus)
        || (emailField && emailField.activeFocus)
        || (ignoreField && ignoreField.activeFocus)
      onCloseRequested: root.close()
      onTabRequested: function(direction) { root.switchPanel(direction) }
      onActivateRequested: root.refresh()
      onMoveRequested: function(dx, dy) {
        if (root.settingsOpen) return
        if (root.panelView === "year") {
          if (dx !== 0 || dy !== 0) root.moveYear(dx, dy)
          return
        }
        if (root.panelView === "projects" && dy !== 0) root.moveProject(dy)
        if (dx < 0) root.stepView(-1)
        else if (dx > 0) root.stepView(1)
      }
      onTextKey: function(t) {
        if (t === "r" || t === "R") root.refresh()
        else if ((t === "c" || t === "C") && root.panelView === "week" && !root.settingsOpen) root.copyWeek()
        else if (!root.settingsOpen && t === "1") root.panelView = "year"
        else if (!root.settingsOpen && t === "2") root.panelView = "week"
        else if (!root.settingsOpen && t === "3") root.panelView = "projects"
      }

      Flickable {
        id: flick
        anchors.fill: parent
        contentWidth: width
        contentHeight: body.implicitHeight
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        flickableDirection: Flickable.VerticalFlick
        interactive: contentHeight > height

        Column {
          id: body
          width: flick.width
          spacing: Style.space(10)
          leftPadding: Style.space(16)
          rightPadding: Style.space(16)
          topPadding: Style.space(14)
          bottomPadding: Style.space(16)

          Row {
            width: parent.width - parent.leftPadding - parent.rightPadding
            spacing: Style.space(12)

            Text {
              width: parent.width - refreshBtn.implicitWidth - parent.spacing
              text: {
                if (scanProc.running) return "Scanning this machine…"
                if (root.todayHeadline) return root.todayHeadline
                var n = root.todaySlots
                if (n <= 0) return "No file changes in the sampled window today"
                if (n === 1) return "1 half-hour sampled on this machine today"
                return n + " half-hours sampled on this machine today"
              }
              color: root.contentForeground
              font.family: root.contentFontFamily
              font.pixelSize: Style.font.body
              font.bold: true
              wrapMode: Text.WordWrap
            }

            Text {
              id: refreshBtn
              text: scanProc.running ? "…" : "Refresh"
              color: scanProc.running ? root.dim : root.accent
              font.family: root.contentFontFamily
              font.pixelSize: Style.font.bodySmall
              font.bold: true
              anchors.verticalCenter: parent.verticalCenter
              MouseArea {
                anchors.fill: parent
                enabled: !scanProc.running
                cursorShape: Qt.PointingHandCursor
                onClicked: root.refresh()
              }
            }
          }

          Text {
            width: parent.width - parent.leftPadding - parent.rightPadding
            text: "A half-hour counts when a file changed here. Commits without a save do not add hours."
            color: root.dim
            font.family: root.contentFontFamily
            font.pixelSize: Style.font.caption
            wrapMode: Text.WordWrap
          }

          Text {
            visible: root.headerWarning() !== ""
            width: parent.width - parent.leftPadding - parent.rightPadding
            text: root.headerWarning()
            textFormat: Text.PlainText
            color: root.accent
            font.bold: true
            wrapMode: Text.WordWrap
            font.pixelSize: Style.font.caption
            font.family: root.contentFontFamily
          }

          Text {
            visible: root.panelView === "year" && !root.settingsOpen
            width: parent.width - parent.leftPadding - parent.rightPadding
            textFormat: Text.PlainText
            text: {
              var _ = root.clockMs
              return root.scanStatusLine()
            }
            color: root.dim
            wrapMode: Text.WordWrap
            font.pixelSize: Style.font.caption
            font.family: root.contentFontFamily
          }

          Text {
            visible: !root.settingsOpen && (root.snapshot.fileFailures || []).length > 0 && (root.panelView !== "year" || !root.snapshot.scanStatus)
            width: parent.width - parent.leftPadding - parent.rightPadding
            textFormat: Text.PlainText
            text: "Files failed in " + (root.snapshot.fileFailures || []).join(", ")
            color: root.dim
            wrapMode: Text.WordWrap
            font.pixelSize: Style.font.caption
            font.family: root.contentFontFamily
          }

          Row {
            spacing: Style.space(14)
            Text {
              text: "Year"
              color: root.panelView === "year" ? root.accent : root.dim
              font.bold: root.panelView === "year"
              font.family: root.contentFontFamily
              font.pixelSize: Style.font.bodySmall
              MouseArea {
                anchors.fill: parent
                cursorShape: Qt.PointingHandCursor
                onClicked: {
                  root.settingsOpen = false
                  root.panelView = "year"
                  root.selectedProject = ""
                }
              }
            }
            Text {
              text: "This week"
              color: root.panelView === "week" ? root.accent : root.dim
              font.bold: root.panelView === "week"
              font.family: root.contentFontFamily
              font.pixelSize: Style.font.bodySmall
              MouseArea {
                anchors.fill: parent
                cursorShape: Qt.PointingHandCursor
                onClicked: {
                  root.settingsOpen = false
                  root.panelView = "week"
                  root.selectedProject = ""
                }
              }
            }
            Text {
              text: "Projects"
              color: root.panelView === "projects" ? root.accent : root.dim
              font.bold: root.panelView === "projects"
              font.family: root.contentFontFamily
              font.pixelSize: Style.font.bodySmall
              MouseArea {
                anchors.fill: parent
                cursorShape: Qt.PointingHandCursor
                onClicked: {
                  root.settingsOpen = false
                  root.panelView = "projects"
                  root.selectedProject = ""
                }
              }
            }
            Text {
              text: "Settings"
              color: root.settingsOpen ? root.accent : root.dim
              font.bold: root.settingsOpen
              font.family: root.contentFontFamily
              font.pixelSize: Style.font.bodySmall
              MouseArea {
                anchors.fill: parent
                cursorShape: Qt.PointingHandCursor
                onClicked: root.settingsOpen = !root.settingsOpen
              }
            }
          }

          Text {
            visible: root.panelView !== "year" && !root.settingsOpen && text !== ""
            width: parent.width - parent.leftPadding - parent.rightPadding
            text: root.weekReport ? (root.weekReport.overlap || "") : ""
            color: root.dim
            font.family: root.contentFontFamily
            font.pixelSize: Style.font.caption
            wrapMode: Text.WordWrap
          }

          Rectangle {
            id: resumeCopyBox
            visible: (root.panelView === "week" || root.panelView === "projects") && !root.settingsOpen
            width: parent.width - parent.leftPadding - parent.rightPadding
            height: visible ? implicitHeight : 0
            radius: 4
            color: Qt.rgba(root.contentForeground.r, root.contentForeground.g, root.contentForeground.b, 0.08)
            implicitHeight: resumeCopyRow.y + resumeCopyRow.implicitHeight + Style.space(8)

            Row {
              id: resumeCopyRow
              x: Style.space(10)
              y: Style.space(8)
              width: parent.width - x - Style.space(10)
              spacing: Style.space(12)

              Text {
                width: parent.width - resumeCopy.implicitWidth - parent.spacing
                text: "Short handoff for an agent."
                color: root.dim
                font.family: root.contentFontFamily
                font.pixelSize: Style.font.caption
                wrapMode: Text.WordWrap
              }

              Text {
                id: resumeCopy
                text: root.resumeCopied ? "Copied" : "Copy resume for agent"
                color: root.accent
                font.family: root.contentFontFamily
                font.pixelSize: Style.font.bodySmall
                font.bold: true
              }
            }

            MouseArea {
              anchors.fill: parent
              cursorShape: Qt.PointingHandCursor
              onClicked: root.copyResume()
            }
          }

          Column {
            id: weekBlock
            visible: root.panelView === "week" && !root.settingsOpen
            height: visible ? implicitHeight : 0
            width: parent.width - parent.leftPadding - parent.rightPadding
            spacing: Style.space(8)

            Row {
              width: parent.width
              spacing: Style.space(12)
              Text {
                text: "Previous"
                color: root.accent
                font.family: root.contentFontFamily
                font.pixelSize: Style.font.bodySmall
                font.bold: true
                MouseArea {
                  anchors.fill: parent
                  cursorShape: Qt.PointingHandCursor
                  onClicked: root.moveWeek(-1)
                }
              }
              Text {
                text: {
                  var week = root.shownWeek
                  if (!week || !week.start) return ""
                  return week.start + " to " + (week.end || "")
                }
                color: root.dim
                font.family: root.contentFontFamily
                font.pixelSize: Style.font.caption
              }
              Text {
                text: "Next"
                color: root.weekAtCurrent ? root.dim : root.accent
                font.family: root.contentFontFamily
                font.pixelSize: Style.font.bodySmall
                font.bold: true
                MouseArea {
                  anchors.fill: parent
                  enabled: !root.weekAtCurrent
                  cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
                  onClicked: root.moveWeek(1)
                }
              }
            }

            Text {
              width: parent.width
              text: {
                var _ = root.dataRev
                return root.shownWeek ? (root.shownWeek.headline || "") : "This week fills in after a scan."
              }
              color: root.contentForeground
              font.family: root.contentFontFamily
              font.pixelSize: Style.font.bodySmall
              font.bold: true
              wrapMode: Text.WordWrap
            }

            Rectangle {
              id: weekCopyBox
              width: parent.width
              radius: 4
              color: Qt.rgba(root.contentForeground.r, root.contentForeground.g, root.contentForeground.b, 0.08)
              implicitHeight: copyRow.y + copyRow.implicitHeight + Style.space(8)
              height: implicitHeight

              Row {
                id: copyRow
                x: Style.space(10)
                y: Style.space(8)
                width: parent.width - x - Style.space(10)
                spacing: Style.space(12)

                Text {
                  id: weekCopyHint
                  width: parent.width - weekCopy.implicitWidth - parent.spacing
                  text: {
                    var _ = root.dataRev
                    return root.weekCopyHint()
                  }
                  color: root.dim
                  font.family: root.contentFontFamily
                  font.pixelSize: Style.font.caption
                  wrapMode: Text.WordWrap
                }

                Text {
                  id: weekCopy
                  text: root.weekCopied ? "Copied" : "Copy Markdown"
                  color: root.accent
                  font.family: root.contentFontFamily
                  font.pixelSize: Style.font.bodySmall
                  font.bold: true
                }
              }

              MouseArea {
                anchors.fill: parent
                cursorShape: Qt.PointingHandCursor
                onClicked: root.copyWeek()
              }
            }

            Row {
              spacing: 6
              visible: !!root.shownWeek
              Repeater {
                model: root.shownWeek ? root.shownWeek.days : []
                Column {
                  required property var modelData
                  spacing: 3
                  Rectangle {
                    width: 28
                    height: 18
                    radius: 2
                    color: root.weekDayColor(modelData)
                    border.width: (modelData.coverage === "unknown" || modelData.coverage === "gap") ? 1 : 0
                    border.color: root.dim
                    MouseArea {
                      anchors.fill: parent
                      enabled: !modelData.future
                      cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
                      onClicked: root.selectYearDay(modelData.date)
                    }
                  }
                  Text {
                    width: 28
                    horizontalAlignment: Text.AlignHCenter
                    text: modelData.weekday
                    color: root.dim
                    font.family: root.contentFontFamily
                    font.pixelSize: 9
                  }
                  Text {
                    width: 28
                    horizontalAlignment: Text.AlignHCenter
                    text: modelData.caption || ""
                    color: root.dim
                    font.family: root.contentFontFamily
                    font.pixelSize: 9
                  }
                }
              }
            }

            Repeater {
              model: root.shownWeek ? root.shownWeek.spans : []
              Text {
                required property var modelData
                width: weekBlock.width
                textFormat: Text.PlainText
                text: modelData.line || ""
                color: root.dim
                font.family: root.contentFontFamily
                font.pixelSize: Style.font.caption
                wrapMode: Text.WordWrap
              }
            }

            Text {
              visible: !!(root.shownWeek && root.shownWeek.recentCommits && root.shownWeek.recentCommits.length)
              text: "Recent commits"
              color: root.contentForeground
              font.family: root.contentFontFamily
              font.pixelSize: Style.font.bodySmall
              font.bold: true
            }

            Repeater {
              model: (root.shownWeek && root.shownWeek.recentCommits) ? root.shownWeek.recentCommits : []
              Text {
                required property var modelData
                width: weekBlock.width
                textFormat: Text.PlainText
                text: modelData.line || ""
                color: root.dim
                font.family: root.contentFontFamily
                font.pixelSize: Style.font.caption
                elide: Text.ElideRight
              }
            }

            Row {
              width: parent.width
              spacing: Style.space(8)
              TextField {
                id: noteField
                width: parent.width - Style.space(72)
                placeholderText: "Note for this week"
                foreground: root.contentForeground
                font.family: root.contentFontFamily
                font.pixelSize: Style.font.caption
                horizontalPadding: Style.spacing.controlGap
                verticalPadding: Style.spacing.controlPaddingY
                activeFocusOnTab: false
                onAccepted: root.saveWeekNote()
                Keys.onEscapePressed: root.close()
              }
              Text {
                text: "Save"
                color: root.accent
                font.family: root.contentFontFamily
                font.pixelSize: Style.font.bodySmall
                font.bold: true
                anchors.verticalCenter: parent.verticalCenter
                MouseArea {
                  anchors.fill: parent
                  cursorShape: Qt.PointingHandCursor
                  enabled: !noteProc.running
                  onClicked: root.saveWeekNote()
                }
              }
            }
          }

          Column {
            id: projectBlock
            visible: root.panelView === "projects" && !root.settingsOpen
            height: visible ? implicitHeight : 0
            width: parent.width - parent.leftPadding - parent.rightPadding
            spacing: Style.space(8)

            Text {
              visible: !root.activityReport
              width: parent.width
              text: "Projects fill in after a scan."
              color: root.contentForeground
              font.family: root.contentFontFamily
              font.pixelSize: Style.font.bodySmall
              wrapMode: Text.WordWrap
            }

            Text {
              visible: !!root.activityReport && root.projectRows.length === 0
              width: parent.width
              text: "No projects yet."
              color: root.dim
              font.family: root.contentFontFamily
              font.pixelSize: Style.font.caption
              wrapMode: Text.WordWrap
            }

            Repeater {
              model: root.projectRows
              Column {
                id: projectRow
                required property var modelData
                width: projectBlock.width
                spacing: 2
                Text {
                  width: parent.width
                  textFormat: Text.PlainText
                  text: projectRow.modelData.leftOff || projectRow.modelData.name
                  color: root.selectedProject === projectRow.modelData.name ? root.accent : root.contentForeground
                  font.family: root.contentFontFamily
                  font.pixelSize: Style.font.bodySmall
                  font.bold: true
                  elide: Text.ElideMiddle
                  MouseArea {
                    anchors.fill: parent
                    cursorShape: Qt.PointingHandCursor
                    onClicked: root.selectedProject = root.selectedProject === projectRow.modelData.name ? "" : projectRow.modelData.name
                  }
                }
                Text {
                  width: parent.width
                  textFormat: Text.PlainText
                  text: projectRow.modelData.touched || ""
                  color: root.dim
                  font.family: root.contentFontFamily
                  font.pixelSize: Style.font.caption
                  wrapMode: Text.WordWrap
                }
                Text {
                  visible: (projectRow.modelData.emailHint || "") !== ""
                  width: parent.width
                  textFormat: Text.PlainText
                  text: projectRow.modelData.emailHint || ""
                  color: root.dim
                  font.family: root.contentFontFamily
                  font.pixelSize: Style.font.caption
                  wrapMode: Text.WordWrap
                }
                Column {
                  width: parent.width
                  visible: root.selectedProject === projectRow.modelData.name
                  height: visible ? implicitHeight : 0
                  spacing: 2
                  Repeater {
                    model: projectRow.modelData.windows || []
                    Text {
                      required property var modelData
                      width: projectBlock.width
                      textFormat: Text.PlainText
                      text: modelData.line || ""
                      color: root.dim
                      font.family: root.contentFontFamily
                      font.pixelSize: Style.font.caption
                      wrapMode: Text.WordWrap
                    }
                  }
                  Repeater {
                    model: projectRow.modelData.recentCommits || []
                    Text {
                      required property var modelData
                      width: projectBlock.width
                      textFormat: Text.PlainText
                      text: modelData.line || ""
                      color: root.dim
                      font.family: root.contentFontFamily
                      font.pixelSize: Style.font.caption
                      elide: Text.ElideRight
                    }
                  }
                }
              }
            }
          }

          Text {
            visible: root.panelView === "year" && !root.settingsOpen && !!(root.snapshot.review && root.snapshot.review.sentence)
            width: parent.width - parent.leftPadding - parent.rightPadding
            text: (root.snapshot.review && root.snapshot.review.sentence) ? root.snapshot.review.sentence : ""
            color: root.dim
            font.family: root.contentFontFamily
            font.pixelSize: Style.font.caption
            wrapMode: Text.WordWrap
          }

          Column {
            visible: root.panelView === "year" && !root.settingsOpen
            height: visible ? implicitHeight : 0
            spacing: Style.space(4)
            width: parent.width - parent.leftPadding - parent.rightPadding

            Text {
              id: yearIntro
              width: parent.width
              visible: root.yearNote !== ""
              height: visible ? implicitHeight : 0
              text: root.yearNote
              color: root.dim
              font.family: root.contentFontFamily
              font.pixelSize: Style.font.caption
              wrapMode: Text.WordWrap
            }

            Row {
              spacing: 0
              width: parent.width

              Item {
                width: root.labelW
                height: root.monthH + 7 * (root.cell + root.gap)
                Column {
                  y: root.monthH
                  width: root.labelW
                  spacing: root.gap
                  Repeater {
                    model: Heatmap.WEEKDAY_LABELS
                    Text {
                      required property var modelData
                      width: root.labelW - 4
                      height: root.cell
                      text: modelData
                      color: root.dim
                      font.family: root.contentFontFamily
                      font.pixelSize: 9
                      horizontalAlignment: Text.AlignRight
                      verticalAlignment: Text.AlignVCenter
                    }
                  }
                }
              }

              Flickable {
                id: yearFlick
                width: parent.width - root.labelW
                height: root.monthH + 7 * (root.cell + root.gap)
                clip: true
                contentWidth: Math.max(width, root.weeks.length * (root.cell + root.gap))
                contentHeight: height
                flickableDirection: Flickable.HorizontalFlick
                boundsBehavior: Flickable.StopAtBounds
                // Stay on today until a drag or flick. A zero width is not a placement.
                property bool holdToday: false
                function scrollToToday() {
                  if (!holdToday || width < 1) return
                  contentX = Math.max(0, contentWidth - width)
                }
                onContentWidthChanged: Qt.callLater(scrollToToday)
                onWidthChanged: Qt.callLater(scrollToToday)
                onMovingChanged: if (moving) holdToday = false
                onDraggingChanged: if (dragging) holdToday = false
                onFlickingChanged: if (flicking) holdToday = false

                Column {
                  spacing: 0
                  Item {
                    width: root.weeks.length * (root.cell + root.gap)
                    height: root.monthH
                    Repeater {
                      model: root.monthLabels
                      Text {
                        required property var modelData
                        x: modelData.index * (root.cell + root.gap)
                        text: modelData.label
                        color: root.dim
                        font.family: root.contentFontFamily
                        font.pixelSize: 10
                      }
                    }
                  }
                  Row {
                    spacing: root.gap
                    Repeater {
                      model: root.weeks
                      Column {
                        id: weekCol
                        required property var modelData
                        spacing: root.gap
                        Repeater {
                          model: weekCol.modelData
                          Rectangle {
                            required property var modelData
                            width: root.cell
                            height: root.cell
                            radius: 2
                            color: {
                              if (!modelData.inRange) return "transparent"
                              if (modelData.paint === "pale" || modelData.coverage === "git-history-only")
                                return root.colorForSlots(modelData.slots || 0, "git-history-only")
                              if (modelData.paint === "recovered" || modelData.coverage === "recovered")
                                return root.colorForSlots(0, "recovered")
                              if (modelData.paint === "blank" || (modelData.coverage === "sampled" && !(modelData.observedSlots > 0)))
                                return root.colorForSlots(0, "blank")
                              if (modelData.paint === "dim" || modelData.coverage === "unknown" || modelData.coverage === "gap")
                                return root.colorForSlots(0, "unknown")
                              return root.colorForSlots(modelData.observedSlots || 0, "observed")
                            }
                            border.width: {
                              if (!modelData.inRange) return 0
                              if (modelData.date === root.todayIso) return 2
                              if (root.selectedDate === modelData.date) return 1
                              return root.dayOutline(modelData) ? 1 : 0
                            }
                            border.color: (root.dayOutline(modelData) && modelData.date !== root.todayIso && root.selectedDate !== modelData.date) ? root.dim : root.accent
                            opacity: modelData.inRange ? 1 : 0
                            Rectangle {
                              width: 3
                              height: 3
                              radius: 1
                              x: parent.width - width - 1
                              y: 1
                              color: root.accent
                              visible: root.snapshot.agentCounterLens === true && (modelData.agentSlots || []).length > 0
                            }
                            MouseArea {
                              anchors.fill: parent
                              enabled: modelData.inRange
                              hoverEnabled: true
                              cursorShape: Qt.PointingHandCursor
                              onClicked: root.selectYearDay(modelData.date)
                              PanelToolTip {
                                visible: parent.containsMouse && modelData.inRange
                                text: modelData.hover || "not monitored yet"
                                fontFamily: root.contentFontFamily
                                contentItem: Text {
                                  text: modelData.hover || "not monitored yet"
                                  textFormat: Text.PlainText
                                  font.family: root.contentFontFamily
                                  wrapMode: Text.WordWrap
                                }
                              }
                            }
                          }
                        }
                      }
                    }
                  }
                }
              }
            }

            Row {
              width: parent.width
              spacing: 8
              Text {
                text: yearFlick.contentX > 8 ? "← earlier" : "This year"
                color: root.dim
                font.pixelSize: 10
                font.family: root.contentFontFamily
              }
              Item { width: 8; height: 1 }
              Row {
                id: yearScale
                visible: root.yearNote === ""
                height: visible ? implicitHeight : 0
                spacing: 8
                Text { text: "Less"; color: root.dim; font.pixelSize: 10; font.family: root.contentFontFamily }
                Repeater {
                  model: 5
                  Rectangle {
                    required property int index
                    width: root.cell
                    height: root.cell
                    radius: 2
                    color: index === 0 ? root.colorForSlots(0, "blank") : root.colorForSlots(index === 1 ? 1 : (index === 2 ? 3 : (index === 3 ? 6 : 10)), "observed")
                  }
                }
                Text { text: "More"; color: root.dim; font.pixelSize: 10; font.family: root.contentFontFamily }
              }
              Text {
                text: "now →"
                color: root.dim
                font.pixelSize: 10
                font.family: root.contentFontFamily
              }
            }
          }

          Text {
            visible: root.panelView === "year" && !root.settingsOpen && root.selectedDate !== ""
            width: parent.width - parent.leftPadding - parent.rightPadding
            color: root.contentForeground
            font.family: root.contentFontFamily
            font.pixelSize: Style.font.bodySmall
            font.bold: true
            wrapMode: Text.WordWrap
            textFormat: Text.PlainText
            text: {
              if (!root.selectedDate) return ""
              var d = root.selectedDay || {}
              if (d.label) {
                var extra = []
                if (d.commits) extra.push(d.commits + " commits")
                if (d.files) extra.push(d.files + " files touched")
                if (d.repos && d.repos.length) extra.push(d.repos.join(" · "))
                return extra.length ? d.label + " · " + extra.join(" · ") : d.label
              }
              var bits = [Heatmap.prettyDate(root.selectedDate)]
              bits.push(Heatmap.hoursActive(d.observedSlots !== undefined ? d.observedSlots : (d.coverage === "git-history-only" ? 0 : (d.slots || 0))) + "h observed")
              if (d.commits) bits.push(d.commits + " commits")
              if (d.files) bits.push(d.files + " files touched")
              if (d.coverage === "git-history-only") bits.push("git history only — may not have happened on this PC")
              if (d.coverage === "unknown") bits.push("not monitored yet")
              if (d.repos && d.repos.length) bits.push(d.repos.join(" · "))
              return bits.join(" · ")
            }
          }

          Text {
            visible: root.panelView === "year" && !root.settingsOpen && root.selectedDate !== ""
            width: parent.width - parent.leftPadding - parent.rightPadding
            text: "This day, half-hour by half-hour"
            color: root.dim
            font.family: root.contentFontFamily
            font.pixelSize: 10
          }

          Row {
            visible: root.panelView === "year" && !root.settingsOpen && root.selectedDate !== ""
            height: visible ? implicitHeight : 0
            spacing: 1
            width: parent.width - parent.leftPadding - parent.rightPadding
            Repeater {
              model: 48
              Rectangle {
                required property int index
                width: Math.max(2, Math.floor((body.width - body.leftPadding - body.rightPadding - 47) / 48))
                height: 8
                radius: 1
                border.width: root.agentSlotMarked(index) ? 1 : 0
                border.color: root.accent
                color: {
                  var _ = root.dataRev
                  var d = root.selectedDay || {}
                  var hasObserved = d.observedSlotIndexes !== undefined && d.observedSlotIndexes !== null
                  var obs = hasObserved ? d.observedSlotIndexes : (d.slotIndexes || [])
                  var all = d.slotIndexes || []
                  var observed = false
                  for (var i = 0; i < obs.length; i++) if (obs[i] === index) observed = true
                  if (observed) return root.accent
                  var gitOnly = false
                  for (var j = 0; j < all.length; j++) if (all[j] === index) gitOnly = true
                  if (gitOnly) return root.colorForSlots(1, "git-history-only")
                  return Qt.rgba(root.contentForeground.r, root.contentForeground.g, root.contentForeground.b, 0.16)
                }
              }
            }
          }

          Text {
            visible: root.panelView === "year" && !root.settingsOpen && !!(root.selectedDate !== "" && root.selectedDay && root.selectedDay.bySlot)
            width: parent.width - parent.leftPadding - parent.rightPadding
            wrapMode: Text.WordWrap
            color: root.dim
            font.family: root.contentFontFamily
            font.pixelSize: 10
            textFormat: Text.PlainText
            text: {
              var d = root.selectedDay || {}
              var by = d.bySlot || {}
              var idxs = d.slotIndexes || []
              var lines = []
              for (var i = 0; i < idxs.length; i++) {
                var s = idxs[i]
                var info = by[String(s)] || {}
                var hh = Math.floor(s / 2)
                var mm = (s % 2) ? "30" : "00"
                var label = (hh < 10 ? "0" : "") + hh + ":" + mm
                var bits = [label]
                if (info.git) bits.push(info.git + " commit" + (info.git === 1 ? "" : "s"))
                if (info.file) bits.push(info.file + " file" + (info.file === 1 ? "" : "s"))
                if (info.move) bits.push(info.move)
                if (root.agentSlotMarked(s)) bits.push("agent counter moved")
                var repos = info.repos || []
                if (repos.length) bits.push(repos.join(", "))
                lines.push(bits.join(" · "))
              }
              return lines.join("\n")
            }
          }

          Row {
            visible: root.panelView === "year" && !root.settingsOpen && root.selectedDate !== ""
            width: parent.width - parent.leftPadding - parent.rightPadding
            spacing: Style.space(8)
            TextField {
              id: dayNoteField
              width: parent.width - Style.space(72)
              placeholderText: "Note for this day"
              foreground: root.contentForeground
              font.family: root.contentFontFamily
              font.pixelSize: Style.font.caption
              horizontalPadding: Style.spacing.controlGap
              verticalPadding: Style.spacing.controlPaddingY
              activeFocusOnTab: false
              onAccepted: root.saveDayNote()
              Keys.onEscapePressed: root.close()
            }
            Text {
              text: "Save"
              color: root.accent
              font.family: root.contentFontFamily
              font.pixelSize: Style.font.bodySmall
              font.bold: true
              anchors.verticalCenter: parent.verticalCenter
              MouseArea {
                anchors.fill: parent
                cursorShape: Qt.PointingHandCursor
                enabled: !noteProc.running
                onClicked: root.saveDayNote()
              }
            }
          }

          Column {
            id: settingsBlock
            visible: root.settingsOpen
            height: visible ? implicitHeight : 0
            width: parent.width - parent.leftPadding - parent.rightPadding
            spacing: Style.space(8)

            Text {
              visible: (root.sheet.version || "") !== ""
              text: "Garden " + root.sheet.version
              color: root.dim
              font.family: root.contentFontFamily
              font.pixelSize: Style.font.caption
            }

            Text {
              text: root.updateCommand
              textFormat: Text.PlainText
              color: root.accent
              font.family: root.contentFontFamily
              font.pixelSize: Style.font.caption
              font.bold: true
              MouseArea {
                anchors.fill: parent
                cursorShape: Qt.PointingHandCursor
                enabled: !copyProc.running
                onClicked: root.pasteToClipboard(root.updateCommand, "update")
              }
            }

            Text {
              width: parent.width
              text: "Works for an install added from git. A manual copy needs reinstalling."
              color: root.dim
              font.family: root.contentFontFamily
              font.pixelSize: Style.font.caption
              wrapMode: Text.WordWrap
            }

            Text {
              width: parent.width
              textFormat: Text.PlainText
              text: {
                var _ = root.dataRev + root.clockMs
                return root.scanStatusLine()
              }
              wrapMode: Text.WordWrap
              color: root.dim
              font.family: root.contentFontFamily
              font.pixelSize: Style.font.caption
            }

            Text {
              text: root.sheet.agentCounterLens === true ? "Hide agent counter" : "Show agent counter"
              color: root.accent
              font.family: root.contentFontFamily
              font.pixelSize: Style.font.bodySmall
              font.bold: true
              MouseArea {
                anchors.fill: parent
                cursorShape: Qt.PointingHandCursor
                enabled: !settingsProc.running
                onClicked: root.runSettings("lens", [
                  "--set-agent-counter-lens",
                  root.sheet.agentCounterLens === true ? "off" : "on"
                ])
              }
            }

            Text {
              width: parent.width
              text: root.sheet.agentsCollecting === true
                ? "Marks half-hours when an agent counter moved."
                : "Agent collection is off, so this stays empty. Set sources.agents to true in settings.json to record counters."
              color: root.dim
              font.family: root.contentFontFamily
              font.pixelSize: Style.font.caption
              wrapMode: Text.WordWrap
            }

            Text {
              visible: root.snapshot.timerEnabled !== true
              text: "Enable background scan"
              color: root.accent
              font.family: root.contentFontFamily
              font.pixelSize: Style.font.bodySmall
              font.bold: true
              MouseArea {
                anchors.fill: parent
                cursorShape: Qt.PointingHandCursor
                onClicked: {
                  timerProc.command = ["python3", root.scanBin(), "--install-timer"]
                  timerProc.running = true
                }
              }
            }

            Text {
              text: "Watching"
              color: root.contentForeground
              font.family: root.contentFontFamily
              font.pixelSize: Style.font.bodySmall
              font.bold: true
            }

            Text {
              visible: root.sheetReady && !(root.sheet.roots || []).length
              width: parent.width
              text: "Nothing is watched. Add a folder below."
              color: root.dim
              font.family: root.contentFontFamily
              font.pixelSize: Style.font.caption
              wrapMode: Text.WordWrap
            }

            Repeater {
              model: root.sheet.roots || []
              Column {
                required property var modelData
                width: settingsBlock.width
                spacing: 2
                Row {
                  width: parent.width
                  spacing: Style.space(8)
                  Text {
                    textFormat: Text.PlainText
                    text: modelData.display ? modelData.display : modelData.stored
                    color: modelData.ok ? root.dim : root.contentForeground
                    font.family: root.contentFontFamily
                    font.pixelSize: Style.font.caption
                    elide: Text.ElideMiddle
                    width: parent.width - Style.space(48)
                  }
                  Text {
                    text: "×"
                    color: root.contentForeground
                    font.pixelSize: Style.font.body
                    MouseArea {
                      anchors.fill: parent
                      cursorShape: Qt.PointingHandCursor
                      enabled: !settingsProc.running
                      onClicked: root.removeRoot(modelData.stored)
                    }
                  }
                }
                Text {
                  visible: root.rootNote(modelData.token || "") !== ""
                  width: parent.width
                  text: root.rootNote(modelData.token || "")
                  color: root.dim
                  font.family: root.contentFontFamily
                  font.pixelSize: Style.font.caption
                  wrapMode: Text.WordWrap
                }
              }
            }

            Row {
              spacing: Style.space(8)
              width: parent.width
              TextField {
                id: rootField
                width: parent.width - Style.space(72)
                anchors.verticalCenter: parent.verticalCenter
                placeholderText: "Folder to watch"
                foreground: root.contentForeground
                font.family: root.contentFontFamily
                font.pixelSize: Style.font.caption
                horizontalPadding: Style.spacing.controlGap
                verticalPadding: Style.spacing.controlPaddingY
                activeFocusOnTab: false
                onAccepted: root.addRoot()
                Keys.onEscapePressed: root.close()
              }
              Text {
                text: "Add"
                color: root.accent
                font.family: root.contentFontFamily
                font.pixelSize: Style.font.bodySmall
                font.bold: true
                anchors.verticalCenter: parent.verticalCenter
                MouseArea {
                  anchors.fill: parent
                  cursorShape: Qt.PointingHandCursor
                  enabled: !settingsProc.running
                  onClicked: root.addRoot()
                }
              }
            }

            Text {
              visible: root.rootNote(root.rootToken) !== ""
              width: parent.width
              text: root.rootNote(root.rootToken)
              color: root.dim
              wrapMode: Text.WordWrap
              font.family: root.contentFontFamily
              font.pixelSize: Style.font.caption
            }

            Column {
              visible: (root.sheet.offers || []).length > 0
              width: parent.width
              spacing: Style.space(4)
              height: visible ? implicitHeight : 0
              Text {
                text: "Folders in your home"
                color: root.contentForeground
                font.family: root.contentFontFamily
                font.pixelSize: Style.font.bodySmall
                font.bold: true
              }
              Repeater {
                model: root.sheet.offers || []
                Text {
                  required property var modelData
                  width: settingsBlock.width
                  textFormat: Text.PlainText
                  text: modelData.display ? modelData.display : modelData.stored
                  color: root.accent
                  font.family: root.contentFontFamily
                  font.pixelSize: Style.font.caption
                  elide: Text.ElideMiddle
                  MouseArea {
                    anchors.fill: parent
                    cursorShape: Qt.PointingHandCursor
                    enabled: !settingsProc.running
                    onClicked: root.addStored(modelData.stored)
                  }
                }
              }
            }

            Text {
              visible: (root.sheet.hardSkipNote || "") !== ""
              width: parent.width
              text: root.sheet.hardSkipNote || ""
              color: root.dim
              font.family: root.contentFontFamily
              font.pixelSize: Style.font.caption
              wrapMode: Text.WordWrap
            }

            Text {
              visible: (root.sheet.authorEmails || []).length > 0
              width: parent.width
              textFormat: Text.PlainText
              text: "Commit emails: " + (root.sheet.authorEmails || []).join(", ")
              color: root.dim
              font.family: root.contentFontFamily
              font.pixelSize: Style.font.caption
              wrapMode: Text.WordWrap
            }

            Text {
              visible: !!(root.sheet.subject && root.sheet.subject.pattern)
              width: parent.width
              textFormat: Text.PlainText
              text: "Ignored commit subjects: " + (root.sheet.subject ? root.sheet.subject.pattern : "")
              color: root.dim
              font.family: root.contentFontFamily
              font.pixelSize: Style.font.caption
              wrapMode: Text.WordWrap
            }

            Repeater {
              model: root.sheet.repoEmails || []
              Text {
                required property var modelData
                width: settingsBlock.width
                textFormat: Text.PlainText
                text: (modelData.repo || "") + " · " + (modelData.emails || []).join(", ")
                color: root.dim
                font.family: root.contentFontFamily
                font.pixelSize: Style.font.caption
                wrapMode: Text.WordWrap
                MouseArea {
                  anchors.fill: parent
                  cursorShape: Qt.PointingHandCursor
                  onClicked: {
                    if (emailRepoField) emailRepoField.text = modelData.repo || ""
                    if (emailField) emailField.text = (modelData.emails || []).join(", ")
                  }
                }
              }
            }

            Row {
              width: parent.width
              spacing: Style.space(8)
              TextField {
                id: emailRepoField
                width: Math.floor(parent.width * 0.42)
                placeholderText: "Project label"
                foreground: root.contentForeground
                font.family: root.contentFontFamily
                font.pixelSize: Style.font.caption
                horizontalPadding: Style.spacing.controlGap
                verticalPadding: Style.spacing.controlPaddingY
                activeFocusOnTab: false
                Keys.onEscapePressed: root.close()
              }
              TextField {
                id: emailField
                width: parent.width - emailRepoField.width - Style.space(88)
                placeholderText: "name@email"
                foreground: root.contentForeground
                font.family: root.contentFontFamily
                font.pixelSize: Style.font.caption
                horizontalPadding: Style.spacing.controlGap
                verticalPadding: Style.spacing.controlPaddingY
                activeFocusOnTab: false
                onAccepted: root.saveRepoEmails()
                Keys.onEscapePressed: root.close()
              }
              Text {
                text: "Save"
                color: root.accent
                font.family: root.contentFontFamily
                font.pixelSize: Style.font.bodySmall
                font.bold: true
                anchors.verticalCenter: parent.verticalCenter
                MouseArea {
                  anchors.fill: parent
                  cursorShape: Qt.PointingHandCursor
                  enabled: !settingsProc.running
                  onClicked: root.saveRepoEmails()
                }
              }
            }

            Row {
              width: parent.width
              spacing: Style.space(8)
              TextField {
                id: ignoreField
                width: parent.width - Style.space(72)
                placeholderText: "Ignored subject pattern"
                foreground: root.contentForeground
                font.family: root.contentFontFamily
                font.pixelSize: Style.font.caption
                horizontalPadding: Style.spacing.controlGap
                verticalPadding: Style.spacing.controlPaddingY
                activeFocusOnTab: false
                onAccepted: root.saveIgnore()
                Keys.onEscapePressed: root.close()
              }
              Text {
                text: "Save"
                color: root.accent
                font.family: root.contentFontFamily
                font.pixelSize: Style.font.bodySmall
                font.bold: true
                anchors.verticalCenter: parent.verticalCenter
                MouseArea {
                  anchors.fill: parent
                  cursorShape: Qt.PointingHandCursor
                  enabled: !settingsProc.running
                  onClicked: root.saveIgnore()
                }
              }
            }

            Repeater {
              model: root.sheet.mutes || []
              Row {
                required property var modelData
                width: settingsBlock.width
                spacing: Style.space(8)
                Text {
                  width: parent.width - Style.space(72)
                  textFormat: Text.PlainText
                  text: {
                    var hits = modelData.hits || []
                    var line = modelData.stored || ""
                    if (hits.length) line += " · " + hits.join(", ")
                    return line
                  }
                  color: root.dim
                  font.family: root.contentFontFamily
                  font.pixelSize: Style.font.caption
                  wrapMode: Text.WordWrap
                }
                Text {
                  text: "Unmute"
                  color: root.accent
                  font.family: root.contentFontFamily
                  font.pixelSize: Style.font.bodySmall
                  font.bold: true
                  MouseArea {
                    anchors.fill: parent
                    cursorShape: Qt.PointingHandCursor
                    enabled: !settingsProc.running
                    onClicked: root.unmuteStored(modelData.stored)
                  }
                }
              }
            }

            Text {
              visible: root.mutePicker || (root.sheet.openRepos || []).length > 0
              text: "Mute a project"
              color: root.mutePicker ? root.contentForeground : root.accent
              font.family: root.contentFontFamily
              font.pixelSize: Style.font.bodySmall
              font.bold: true
              MouseArea {
                anchors.fill: parent
                cursorShape: Qt.PointingHandCursor
                onClicked: root.mutePicker = !root.mutePicker
              }
            }

            Repeater {
              model: root.mutePicker ? (root.sheet.openRepos || []) : []
              Row {
                required property var modelData
                width: settingsBlock.width
                spacing: Style.space(8)
                Text {
                  width: parent.width - Style.space(48)
                  textFormat: Text.PlainText
                  text: modelData
                  color: root.dim
                  font.family: root.contentFontFamily
                  font.pixelSize: Style.font.caption
                  elide: Text.ElideMiddle
                }
                Text {
                  text: "Mute"
                  color: root.accent
                  font.family: root.contentFontFamily
                  font.pixelSize: Style.font.bodySmall
                  font.bold: true
                  MouseArea {
                    anchors.fill: parent
                    cursorShape: Qt.PointingHandCursor
                    enabled: !settingsProc.running
                    onClicked: root.muteLabel(modelData)
                  }
                }
              }
            }
          }

          Text {
            id: keyHints
            width: parent.width - parent.leftPadding - parent.rightPadding
            text: root.keyHintLine()
            color: root.dim
            font.family: root.contentFontFamily
            font.pixelSize: Style.font.caption
            wrapMode: Text.WordWrap
          }
        }
      }
    }
  }
}
