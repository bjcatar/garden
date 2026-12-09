// Date math for the Garden heatmap. Qt-free so QML just paints.
var MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
var WEEKDAY_LABELS = ["", "Mon", "", "Wed", "", "Fri", ""]

function pad2(n) {
  return (n < 10 ? "0" : "") + n
}

function isoLocal(d) {
  return d.getFullYear() + "-" + pad2(d.getMonth() + 1) + "-" + pad2(d.getDate())
}

function parseIso(iso) {
  var p = String(iso || "").split("-")
  if (p.length < 3) return new Date()
  return new Date(Number(p[0]), Number(p[1]) - 1, Number(p[2]))
}

function prettyDate(iso) {
  var d = parseIso(iso)
  var days = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]
  return days[d.getDay()] + ", " + MONTHS[d.getMonth()] + " " + d.getDate() + ", " + d.getFullYear()
}

function cellFor(days, iso) {
  if (!days || !days[iso]) return { slots: 0, commits: 0, files: 0, agents: 0, repos: [], coverage: "empty" }
  return days[iso]
}

function dayLevel(slots) {
  var n = slots || 0
  if (n <= 0) return 0
  if (n <= 1) return 1
  if (n <= 3) return 2
  if (n <= 7) return 3
  return 4
}

function hoursActive(slots) {
  return (slots || 0) * 0.5
}

// buildWeeks puts one week in each column and one weekday in each row.
// Sunday is the top row. The next row is the next calendar day.
var YEAR_COLUMN_DAYS = 7
var YEAR_ROW_DAYS = 1

function yearMoveDelta(dx, dy) {
  return dx * YEAR_COLUMN_DAYS + dy * YEAR_ROW_DAYS
}

function utcDayNumber(iso) {
  var d = parseIso(iso)
  return Date.UTC(d.getFullYear(), d.getMonth(), d.getDate()) / 86400000
}

function addDays(iso, delta) {
  var d = parseIso(iso)
  d.setDate(d.getDate() + delta)
  return isoLocal(d)
}

function yearStep(iso, dx, dy, firstIso, lastIso) {
  var next = addDays(iso, yearMoveDelta(dx, dy))
  if (firstIso && next < firstIso) return iso
  if (lastIso && next > lastIso) return iso
  return next
}

function yearOrigin(rangeStart) {
  var d = parseIso(rangeStart)
  d.setDate(d.getDate() - d.getDay())
  return isoLocal(d)
}

function yearCell(iso, rangeStart) {
  var diff = utcDayNumber(iso) - utcDayNumber(yearOrigin(rangeStart))
  var column = Math.floor(diff / YEAR_COLUMN_DAYS)
  return { column: column, row: diff - column * YEAR_COLUMN_DAYS }
}

// PanelKeyCatcher reports a horizontal step as dx and a vertical step as dy.
// h/l are the horizontal letters. k/j are the vertical letters.
function keyStep(key) {
  if (key === "Left" || key === "h" || key === "H") return { dx: -1, dy: 0 }
  if (key === "Right" || key === "l" || key === "L") return { dx: 1, dy: 0 }
  if (key === "Up" || key === "k" || key === "K") return { dx: 0, dy: -1 }
  if (key === "Down" || key === "j" || key === "J") return { dx: 0, dy: 1 }
  return null
}

function relativeAge(unixSeconds, nowMs) {
  if (typeof unixSeconds !== "number" || !isFinite(unixSeconds) || unixSeconds <= 0) return ""
  var seconds = Math.floor(nowMs / 1000 - unixSeconds)
  if (seconds < 0) return ""
  if (seconds < 60) return "0m ago"
  if (seconds < 3600) return Math.floor(seconds / 60) + "m ago"
  if (seconds < 86400) return Math.floor(seconds / 3600) + "h ago"
  return Math.floor(seconds / 86400) + "d ago"
}

function buildWeeks(startIso, endIso, days) {
  var start = parseIso(startIso)
  var end = parseIso(endIso)
  var cursor = new Date(start.getFullYear(), start.getMonth(), start.getDate())
  cursor.setDate(cursor.getDate() - cursor.getDay())
  var weeks = []
  var guard = 0
  while (guard++ < 54) {
    var week = []
    for (var i = 0; i < 7; i++) {
      var iso = isoLocal(cursor)
      var inRange = cursor >= start && cursor <= end
      var cell = inRange ? cellFor(days, iso) : null
      week.push({
        date: iso,
        inRange: inRange,
        slots: cell ? (cell.slots || 0) : 0,
        commits: cell ? (cell.commits || 0) : 0,
        files: cell ? (cell.files || 0) : 0,
        coverage: cell ? (cell.coverage || "empty") : "empty",
        observedSlots: cell && cell.observedSlots != null ? cell.observedSlots : (cell ? (cell.slots || 0) : 0),
        repos: cell && cell.repos ? cell.repos : [],
        paint: cell && cell.paint ? cell.paint : "",
        label: cell && cell.label ? cell.label : "",
        headline: cell && cell.headline ? cell.headline : "",
        hover: cell && cell.hover ? cell.hover : "not monitored yet",
        agentSlots: cell && cell.agentSlots ? cell.agentSlots : []
      })
      cursor.setDate(cursor.getDate() + 1)
    }
    weeks.push(week)
    if (cursor > end) break
  }
  return weeks
}

function monthLabels(weeks) {
  var labels = []
  var last = -1
  for (var i = 0; i < weeks.length; i++) {
    var week = weeks[i]
    var first = null
    for (var d = 0; d < week.length; d++) {
      if (week[d].inRange) { first = week[d]; break }
    }
    if (!first) continue
    var month = parseIso(first.date).getMonth()
    if (month !== last) {
      labels.push({ index: i, month: month, label: MONTHS[month] })
      last = month
    }
  }
  return labels
}

function mondayOnOrBefore(iso) {
  var d = parseIso(iso)
  d.setDate(d.getDate() - ((d.getDay() + 6) % 7))
  return isoLocal(d)
}

function shiftWeek(viewedStart, currentStart, delta, earliestStart) {
  var current = mondayOnOrBefore(currentStart)
  var viewed = viewedStart ? mondayOnOrBefore(viewedStart) : current
  if (viewed > current) viewed = current
  if (!delta) return viewed
  var d = parseIso(viewed)
  d.setDate(d.getDate() + (delta * 7))
  var next = isoLocal(d)
  if (next > current) return current
  if (earliestStart) {
    var earliest = mondayOnOrBefore(earliestStart)
    if (next < earliest) return viewed
  }
  return next
}

function todayView(scannedDate, localDate, headline, rangeEnd) {
  if (scannedDate && localDate && scannedDate !== localDate) {
    return { date: localDate, headline: "Last scan " + scannedDate, current: false }
  }
  return {
    date: scannedDate || rangeEnd || localDate || "",
    headline: headline || "",
    current: true
  }
}

function lastNDays(endIso, n, days) {
  var end = parseIso(endIso)
  var out = []
  for (var i = n - 1; i >= 0; i--) {
    var d = new Date(end.getFullYear(), end.getMonth(), end.getDate() - i)
    var iso = isoLocal(d)
    var cell = cellFor(days, iso)
    out.push({
      date: iso,
      slots: cell.slots || 0,
      coverage: cell.coverage || "empty"
    })
  }
  return out
}
