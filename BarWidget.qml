// Garden bar widget.
// - Property names cannot begin with an uppercase letter.
// - IpcHandler needs import Quickshell.Io.
// - Do not set BarIconButton.active (that is the urgent/orange color).
// - Panel must use manageIpc: false (IPC lives here).
// - Keep open, close, and opened on this root. shell toggle finds the panel through them.

import QtQuick
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Ui

BarWidget {
  id: root
  moduleName: "bjcatar.garden"

  readonly property var last7: panelLoader.item ? panelLoader.item.last7 : []
  readonly property int dataRev: panelLoader.item ? panelLoader.item.dataRev : 0
  readonly property int todaySlots: panelLoader.item ? panelLoader.item.todaySlots : 0
  readonly property string hoursLabel: {
    var item = panelLoader.item
    var headline = item ? item.todayHeadline : ""
    if (headline) return headline
    var slots = root.todaySlots
    if (slots <= 0) return "No file changes in the sampled window today"
    if (slots === 1) return "1 half-hour sampled on this machine today"
    return slots + " half-hours sampled on this machine today"
  }

  function injectPanel() {
    var target = panelLoader.item
    if (!target) return
    if ("bar" in target) target.bar = root.bar
    if ("settings" in target) target.settings = root.settings
    if ("anchorItem" in target) target.anchorItem = button
    if ("hostWidget" in target) target.hostWidget = root
  }

  function refresh() {
    if (panelLoader.item && panelLoader.item.refresh) panelLoader.item.refresh()
  }

  function weekText() {
    var item = panelLoader.item
    var markdown = item && item.weekReport ? item.weekReport.markdown : ""
    return typeof markdown === "string" ? markdown : ""
  }

  function resumeText() {
    var item = panelLoader.item
    var markdown = item && item.weekReport ? item.weekReport.resume : ""
    return typeof markdown === "string" ? markdown : ""
  }

  function togglePanel() {
    if (panelLoader.item && panelLoader.item.toggle) panelLoader.item.toggle()
  }

  readonly property bool opened: panelLoader.item ? panelLoader.item.opened === true : false
  function open() { if (panelLoader.item && panelLoader.item.open) panelLoader.item.open() }
  function close() { if (panelLoader.item && panelLoader.item.close) panelLoader.item.close() }
  readonly property bool popoutSwitchClosing: panelLoader.item ? panelLoader.item.popoutSwitchClosing === true : false
  function closeForPopoutSwitch() {
    var item = panelLoader.item
    if (item && item.closeForPopoutSwitch) item.closeForPopoutSwitch()
  }

  implicitWidth: button.implicitWidth
  implicitHeight: button.implicitHeight
  onBarChanged: injectPanel()
  onSettingsChanged: injectPanel()

  Loader {
    id: panelLoader
    active: true
    source: Qt.resolvedUrl("Panel.qml")
    visible: false
    onLoaded: {
      root.injectPanel()
      Qt.callLater(root.injectPanel)
    }
  }

  IpcHandler {
    target: "bjcatar.garden"
    function refresh(): void { root.refresh() }
    function open(): void { root.open() }
    function close(): void { root.close() }
    function show(): void { root.open() }
    function hide(): void { root.close() }
    function toggle(): void { root.togglePanel() }
    function call(): string { return root.weekText() }
    function resume(): string { return root.resumeText() }
  }

  // Same slot as Agents/Bluetooth: one Nerd Font mark, always readable.
  BarIconButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    text: "󰹢"
    tooltipText: root.hoursLabel

    onPressed: function(b) {
      if (b === Qt.MiddleButton) root.refresh()
      else root.togglePanel()
    }
  }
}
