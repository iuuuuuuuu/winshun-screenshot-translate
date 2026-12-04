import QtQuick
import WinShun

TextEdit {
    id: content
    property string rawText: ""
    readonly property var presentation: backend.formatTranslation(rawText)
    readonly property bool rich: presentation.rich === true
    readonly property string plainText: presentation.plain || ""
    property string appliedText: ""
    property bool appliedRich: false
    property bool updatingText: false
    signal presentationAboutToChange()
    signal presentationUpdated()
    function refreshDocument() {
        backend.refreshTranslation(content)
    }
    function applyPresentation() {
        var next = presentation.text || "", nextRich = presentation.rich === true
        if (next === appliedText && nextRich === appliedRich) return
        updatingText = true
        presentationAboutToChange()
        if (!nextRich && !appliedRich && next.startsWith(appliedText)) {
            // Streaming plain text extends the existing document, keeping its
            // selection and cached layout instead of rebuilding every paragraph.
            content.insert(content.length, next.slice(appliedText.length))
        } else {
            content.textFormat = nextRich ? TextEdit.RichText : TextEdit.PlainText
            content.text = next
            if (appliedText) Qt.callLater(refreshDocument)
        }
        appliedText = next; appliedRich = nextRich
        presentationUpdated()
        updatingText = false
    }
    onPresentationChanged: Qt.callLater(applyPresentation)
    Component.onCompleted: applyPresentation()
    textFormat: TextEdit.PlainText
    readOnly: true
    selectByMouse: true
    selectByKeyboard: true
    persistentSelection: true
    wrapMode: TextEdit.Wrap
    color: Theme.text
    selectionColor: Theme.textSelection
    selectedTextColor: Theme.text
    font.pixelSize: 16
}
