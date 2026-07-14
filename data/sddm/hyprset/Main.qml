// Hyprset greeter — deliberately dependency-light: hand-rolled fields
// instead of styled QtQuick.Controls, so it renders identically under
// sddm-greeter-qt6 with no style plugins installed. Colors and the
// background come from theme.conf(.user), which Hyprset's Login Screen
// page regenerates from the active desktop theme when sync is on.

import QtQuick 2.15

Rectangle {
    id: root
    color: config.primary || "#1A1B26"

    readonly property color surface: config.surface || "#24283B"
    readonly property color accent: config.accent || "#7AA2F7"
    readonly property color textCol: config.text || "#C0CAF5"
    readonly property color muted: config.muted || "#9AA5CE"

    property int sessionIndex: sessionModel.lastIndex

    Image {
        anchors.fill: parent
        source: config.background || ""
        fillMode: Image.PreserveAspectCrop
        visible: status === Image.Ready
    }

    // Scrim so the card and clock stay readable on any wallpaper
    Rectangle {
        anchors.fill: parent
        color: Qt.rgba(0, 0, 0, 0.35)
    }

    Column {
        id: clock
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.bottom: card.top
        anchors.bottomMargin: 48
        spacing: 4

        Text {
            id: timeText
            anchors.horizontalCenter: parent.horizontalCenter
            color: root.textCol
            font.pixelSize: 72
            font.bold: true
        }
        Text {
            id: dateText
            anchors.horizontalCenter: parent.horizontalCenter
            color: root.muted
            font.pixelSize: 20
        }
        Timer {
            interval: 1000; running: true; repeat: true
            triggeredOnStart: true
            onTriggered: {
                var now = new Date()
                timeText.text = Qt.formatTime(now, "HH:mm")
                dateText.text = Qt.formatDate(now, "dddd, MMMM d")
            }
        }
    }

    Rectangle {
        id: card
        anchors.centerIn: parent
        anchors.verticalCenterOffset: 60
        width: 340
        height: column.height + 48
        radius: 16
        color: Qt.rgba(root.surface.r, root.surface.g, root.surface.b, 0.92)
        border.color: Qt.rgba(root.accent.r, root.accent.g,
                              root.accent.b, 0.4)
        border.width: 1

        Column {
            id: column
            anchors.centerIn: parent
            width: parent.width - 48
            spacing: 14

            Text {
                anchors.horizontalCenter: parent.horizontalCenter
                text: userField.text || "Welcome"
                color: root.textCol
                font.pixelSize: 18
                font.bold: true
            }

            Rectangle {
                width: parent.width; height: 42; radius: 10
                color: root.color
                border.color: userField.activeFocus ? root.accent
                                                    : "transparent"
                TextInput {
                    id: userField
                    anchors.fill: parent
                    anchors.margins: 12
                    verticalAlignment: TextInput.AlignVCenter
                    color: root.textCol
                    font.pixelSize: 15
                    text: userModel.lastUser
                    onAccepted: passwordField.forceActiveFocus()
                    Text {
                        anchors.verticalCenter: parent.verticalCenter
                        visible: !userField.text
                        text: "Username"
                        color: root.muted
                        font.pixelSize: 15
                    }
                }
            }

            Rectangle {
                width: parent.width; height: 42; radius: 10
                color: root.color
                border.color: passwordField.activeFocus ? root.accent
                                                        : "transparent"
                TextInput {
                    id: passwordField
                    anchors.fill: parent
                    anchors.margins: 12
                    verticalAlignment: TextInput.AlignVCenter
                    color: root.textCol
                    font.pixelSize: 15
                    echoMode: TextInput.Password
                    passwordCharacter: "•"
                    focus: true
                    onAccepted: sddm.login(userField.text, text,
                                           root.sessionIndex)
                    Text {
                        anchors.verticalCenter: parent.verticalCenter
                        visible: !passwordField.text
                        text: "Password"
                        color: root.muted
                        font.pixelSize: 15
                    }
                }
            }

            Rectangle {
                width: parent.width; height: 42; radius: 10
                color: root.accent
                Text {
                    anchors.centerIn: parent
                    text: "Log In"
                    color: root.color
                    font.pixelSize: 15
                    font.bold: true
                }
                MouseArea {
                    anchors.fill: parent
                    cursorShape: Qt.PointingHandCursor
                    onClicked: sddm.login(userField.text,
                                          passwordField.text,
                                          root.sessionIndex)
                }
            }

            Text {
                id: message
                anchors.horizontalCenter: parent.horizontalCenter
                color: "#F7768E"
                font.pixelSize: 13
                text: ""
                visible: text !== ""
            }
        }
    }

    Connections {
        target: sddm
        function onLoginFailed() {
            message.text = "Login failed — try again"
            passwordField.text = ""
            passwordField.forceActiveFocus()
        }
    }

    // Session cycler, bottom-left: click to walk through the installed
    // sessions — no popup, nothing to style.
    Rectangle {
        anchors.left: parent.left
        anchors.bottom: parent.bottom
        anchors.margins: 24
        width: sessionText.width + 32; height: 36; radius: 10
        color: Qt.rgba(root.surface.r, root.surface.g, root.surface.b, 0.8)
        visible: sessionModel.rowCount() > 0
        Text {
            id: sessionText
            anchors.centerIn: parent
            color: root.muted
            font.pixelSize: 13
            text: {
                var idx = sessionModel.index(root.sessionIndex, 0)
                return "Session: " + (sessionModel.data(idx, Qt.UserRole + 4)
                                      || "default")
            }
        }
        MouseArea {
            anchors.fill: parent
            cursorShape: Qt.PointingHandCursor
            onClicked: root.sessionIndex =
                (root.sessionIndex + 1) % sessionModel.rowCount()
        }
    }

    // Power controls, bottom-right
    Row {
        anchors.right: parent.right
        anchors.bottom: parent.bottom
        anchors.margins: 24
        spacing: 10

        Rectangle {
            width: rebootText.width + 32; height: 36; radius: 10
            color: Qt.rgba(root.surface.r, root.surface.g,
                           root.surface.b, 0.8)
            visible: sddm.canReboot
            Text {
                id: rebootText
                anchors.centerIn: parent
                text: "Restart"; color: root.muted; font.pixelSize: 13
            }
            MouseArea {
                anchors.fill: parent
                cursorShape: Qt.PointingHandCursor
                onClicked: sddm.reboot()
            }
        }
        Rectangle {
            width: powerText.width + 32; height: 36; radius: 10
            color: Qt.rgba(root.surface.r, root.surface.g,
                           root.surface.b, 0.8)
            visible: sddm.canPowerOff
            Text {
                id: powerText
                anchors.centerIn: parent
                text: "Shut Down"; color: root.muted; font.pixelSize: 13
            }
            MouseArea {
                anchors.fill: parent
                cursorShape: Qt.PointingHandCursor
                onClicked: sddm.powerOff()
            }
        }
    }
}
