import QtQuick
import Quickshell
import qs.Ui
import "./garden" as Garden
ShellRoot {
  PluginBarApi {
    id: api
    pluginId: "bjcatar.garden"
    moduleName: "bjcatar.garden"
    foreground: "white"
    fontFamily: "monospace"
  }
  PluginBarApi {
    id: apiB
    pluginId: "bjcatar.garden.b"
    moduleName: "bjcatar.garden.b"
    foreground: "white"
    fontFamily: "monospace"
  }
  Garden.Panel {
    id: garden
    bar: api
    firstScanDone: true
  }
  Garden.Panel {
    id: other
    bar: apiB
    firstScanDone: true
  }
  Timer {
    interval: 100
    running: true
    onTriggered: {
      // Keep every layer surface unmapped while exercising the real component.
      function unmap(panel) {
        var window = null
        for (var i = 0; i < panel.data.length; i++) {
          var node = panel.data[i]
          if ("focusPrimed" in node) {
            node.open = false
            window = node
          }
        }
        if (!window) throw new Error("Cannot isolate panel window")
        return window
      }
      var child = unmap(garden)
      var otherWindow = unmap(other)
      function check(value, message) {
        if (!value) throw new Error(message)
      }

      // Omarchy 4.6 dropped the hover-suppress properties. Stub whichever
      // hooks this PluginBarApi actually declares; never declare them here.
      var tracksHover = "_setCenterHoverRevealSuppressed" in api
      var tracksPopout = typeof api.requestPopout === "function" && "_requestPopout" in api
      var held = { a: false, b: false }
      var owners = { a: null, b: null }

      function installBar(apiObj, id) {
        if ("_setCenterHoverRevealSuppressed" in apiObj) {
          apiObj._setCenterHoverRevealSuppressed = function(value) {
            apiObj._centerHoverRevealSuppressed = value
            held[id] = !!value
          }
        }
        if ("_requestPopout" in apiObj && typeof apiObj.requestPopout === "function") {
          apiObj._requestPopout = function(owner) {
            owners[id] = owner
            held[id] = true
            if ("activePopout" in apiObj) apiObj.activePopout = owner
          }
          apiObj._releasePopout = function(owner) {
            owners[id] = owner
            held[id] = false
            if ("activePopout" in apiObj && apiObj.activePopout === owner)
              apiObj.activePopout = null
          }
        }
      }
      function injectBar(apiObj, mode) {
        if ("_setCenterHoverRevealSuppressed" in apiObj) {
          apiObj._setCenterHoverRevealSuppressed = function(value) {
            if (mode === "order" && value) return
            if (mode === "order") check(!garden.opened, "Cleanup ran before hide")
            throw new Error(mode === "order" ? "injected cleanup failure" : "injected setter failure")
          }
        }
        if ("_requestPopout" in apiObj && typeof apiObj.requestPopout === "function") {
          apiObj._requestPopout = function(owner) {
            if (mode === "order") return
            throw new Error("injected setter failure")
          }
          apiObj._releasePopout = function(owner) {
            if (mode === "order") check(!garden.opened, "Cleanup ran before hide")
            throw new Error(mode === "order" ? "injected cleanup failure" : "injected setter failure")
          }
        }
      }
      function barHeld(id, apiObj) {
        if ("centerHoverRevealSuppressed" in apiObj)
          return !!apiObj.centerHoverRevealSuppressed
        return held[id] === true
      }
      // 4.6 wraps card content in a Loader, so contentItem[0] is not the
      // key catcher. Walk until closeRequested is actually a function.
      function findCloseRequested(rootNode) {
        var seen = []
        function walk(node, depth) {
          if (!node || depth > 16) return null
          for (var s = 0; s < seen.length; s++) if (seen[s] === node) return null
          seen.push(node)
          if (typeof node.closeRequested === "function") return node
          if (node.item) {
            var loaded = walk(node.item, depth + 1)
            if (loaded) return loaded
          }
          var groups = []
          if (node.contentItem) groups.push(node.contentItem)
          if (node.children) groups.push(node.children)
          for (var g = 0; g < groups.length; g++) {
            var list = groups[g]
            if (!list) continue
            if (list.length === undefined) {
              var one = walk(list, depth + 1)
              if (one) return one
              continue
            }
            for (var i = 0; i < list.length; i++) {
              var found = walk(list[i], depth + 1)
              if (found) return found
            }
          }
          return null
        }
        return walk(rootNode, 0)
      }
      function requestKeyClose(window) {
        var catcher = findCloseRequested(window)
        check(catcher, "Key catcher was not in the panel tree")
        catcher.closeRequested()
      }
      installBar(api, "a")
      installBar(apiB, "b")

      try {
        garden.open()
        check(garden.opened, "Did not open")
        if (tracksHover || tracksPopout)
          check(barHeld("a", api), "Public setter was not used")
        if (tracksPopout)
          check(owners.a === garden, "Open did not request this panel popout")
        garden.close()
        check(!garden.opened, "Did not close")
        if (tracksHover || tracksPopout)
          check(!barHeld("a", api), "Bar state was not cleared")

        garden.toggle()
        check(garden.opened, "Toggle did not open")
        garden.toggle()
        check(!garden.opened, "Toggle did not close")

        garden.open()
        child = null
        for (var i = 0; i < garden.data.length; i++) {
          if ("focusPrimed" in garden.data[i]) child = garden.data[i]
        }
        requestKeyClose(child)
        check(!garden.opened, "Key catcher dismissal did not close")

        garden.open()
        child.close()
        check(!garden.opened, "Outside-click close route did not close")

        injectBar(api, "order")
        garden.open()
        garden.close()
        check(!garden.opened, "Cleanup failure prevented closing")

        injectBar(api, "throw")
        garden.open()
        check(garden.opened, "Setter failure prevented opening")
        garden.close()
        check(!garden.opened, "Setter failure prevented closing")

        installBar(api, "a")
        installBar(apiB, "b")
        garden.open()
        other.open()
        check(garden.opened && other.opened, "Both monitors should open")
        garden.close()
        check(!garden.opened, "First monitor stayed open")
        check(other.opened, "Closing one monitor closed the other")
        if (tracksHover || tracksPopout) {
          check(!barHeld("a", api), "Closed monitor left hover suppressed")
          check(barHeld("b", apiB), "Closing one monitor cleared the other bar")
        }
        other.close()
        check(!other.opened, "Other monitor stayed open before the burst")
        for (var n = 0; n < 6; n++) {
          garden.toggle()
          other.toggle()
        }
        check(!garden.opened, "Rapid reopen left the panel open")
        check(!other.opened, "Rapid reopen left the other monitor open")
        if (tracksHover || tracksPopout) {
          check(!barHeld("a", api), "Rapid close left hover suppressed")
          check(!barHeld("b", apiB), "Rapid close left the other bar suppressed")
        }

        garden.open()
        requestKeyClose(child)
        check(!garden.opened, "Escape route failed after reopen")
        garden.open()
        child.close()
        check(!garden.opened, "Outside-click close failed after reopen")
        other.open()
        other.toggle()
        check(!other.opened, "Sprout toggle failed after reopen")

        garden.open()
        if (tracksHover || tracksPopout)
          check(barHeld("a", api), "Open did not suppress hover before popout switch")
        garden.closeForPopoutSwitch()
        check(!garden.opened, "Popout switch did not close")
        if (tracksHover || tracksPopout)
          check(!barHeld("a", api), "Popout switch left hover suppressed")
        check(!garden.popoutSwitchClosing, "Popout switch flag stayed set")

        garden.clockMs = Date.now()
        garden.snapshot = {
          lastAttemptAt: Math.floor(garden.clockMs / 1000) - 180,
          timerEnabled: true,
          scanStatus: "Last scan test. Timer enabled.",
          scanWarning: ""
        }
        check(garden.scanAgeText() === "3m ago", "Relative age was " + garden.scanAgeText())
        check(garden.scanStatusLine().indexOf("3m ago") >= 0, "Last scan line omitted the age")
        garden.snapshot = { lastAttemptAt: Math.floor(garden.clockMs / 1000) + 60, scanWarning: "", timerEnabled: true }
        check(garden.scanAgeText() === "", "A future stamp was shown as an age")
        garden.snapshot = { timerEnabled: false, scanWarning: "Timer off." }
        check(garden.headerWarning() === "Timer off.", "Header warning was " + garden.headerWarning())
        garden.panelView = "year"
        garden.settingsOpen = false
        check(garden.keyHintLine().indexOf("Esc close") >= 0, "Esc hint missing")
        check(garden.keyHintLine().indexOf("c copy week") < 0, "Year hints listed the week copy key")
        garden.panelView = "week"
        check(garden.keyHintLine().indexOf("c copy week") >= 0, "Week hints omitted copy")
        check(garden.previewMode === false, "Preview mode was on without GARDEN_PREVIEW")

        function findYearFlick(rootNode) {
          var seen = []
          function walk(node, depth) {
            if (!node || depth > 20) return null
            for (var s = 0; s < seen.length; s++) if (seen[s] === node) return null
            seen.push(node)
            if (typeof node.scrollToToday === "function") return node
            if (node.item) {
              var loaded = walk(node.item, depth + 1)
              if (loaded) return loaded
            }
            var groups = []
            if (node.contentItem) groups.push(node.contentItem)
            if (node.children) groups.push(node.children)
            if (node.data) groups.push(node.data)
            for (var g = 0; g < groups.length; g++) {
              var list = groups[g]
              if (!list) continue
              if (list.length === undefined) {
                var one = walk(list, depth + 1)
                if (one) return one
                continue
              }
              for (var i = 0; i < list.length; i++) {
                var found = walk(list[i], depth + 1)
                if (found) return found
              }
            }
            return null
          }
          return walk(rootNode, 0)
        }
        garden.open()
        var yearFlick = findYearFlick(garden)
        check(yearFlick, "Year flickable was not in the tree")
        yearFlick.width = 180
        yearFlick.contentWidth = 900
        garden.revealYear()
        yearFlick.scrollToToday()
        check(Math.abs(yearFlick.contentX - 720) < 2, "Today was not at the right edge: " + yearFlick.contentX)
        yearFlick.holdToday = false
        yearFlick.contentX = 12
        yearFlick.scrollToToday()
        check(Math.abs(yearFlick.contentX - 12) < 1, "Scroll fought the user")
        garden.panelView = "week"
        garden.panelView = "year"
        check(yearFlick.holdToday === true, "Returning to Year did not re-arm today")
        check(garden.selectedDate === garden.todayIso, "Selected day was not today")
        yearFlick.scrollToToday()
        check(Math.abs(yearFlick.contentX - 720) < 2, "Return to Year left today clipped: " + yearFlick.contentX)
        garden.panelView = "week"
        garden.selectYearDay("2026-06-15")
        check(garden.panelView === "year", "Day click did not open Year")
        check(garden.selectedDate === "2026-06-15", "Day click was replaced with today")
        check(yearFlick.holdToday === false, "Day click pinned the grid on today")
        check(garden.pinToday === false, "A rescan would replace the picked day")
        garden.close()

        child.open = Qt.binding(function() { return garden.opened })
        otherWindow.open = Qt.binding(function() { return other.opened })
        check(!child.open, "KeyboardPanel stayed open after dismiss")
        check(!otherWindow.open, "Other KeyboardPanel stayed open after dismiss")
        check(!child.focusPrimed, "Exclusive prime stayed latched")
        check(!otherWindow.focusPrimed, "Other Exclusive prime stayed latched")
        check(garden.shiftWeek("2026-10-19", "2026-10-19", 1, "2026-09-07") === "2026-10-19", "Next moved past the current week")
        check(garden.shiftWeek("2026-10-19", "2026-10-19", -1, "2026-09-07") === "2026-10-12", "Previous week did not move back")
        check(garden.shiftWeek("2026-10-12", "2026-10-19", 1, "2026-09-07") === "2026-10-19", "Next did not return to the current week")
        check(garden.shiftWeek("2026-09-07", "2026-10-19", -1, "2026-09-07") === "2026-09-07", "Previous moved before the earliest week")
        console.log("GARDEN_TEST_PASS")
      } catch (e) {
        console.error("GARDEN_TEST_FAIL", e)
      }
      Qt.quit()
    }
  }
}
