"""软件通用设置页：配置 Bark 推送 Key（未来可扩展其他全局配置）。"""

from __future__ import annotations

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from utils.bark_notifier import DEFAULT_BARK_SERVER_URL, parse_bark_input


class AppSettingsPanel(QWidget):
    changed = pyqtSignal()
    simulate_bark_requested = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        bark_card = QFrame()
        bark_card.setObjectName("card")
        layout = QVBoxLayout(bark_card)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)

        title = QLabel("Bark 通知推送配置")
        title.setStyleSheet("font-size:14px;font-weight:700;color:#172033;")
        layout.addWidget(title)

        hint = QLabel(
            "挑衅模式与超级祈祷模式检测到测谎或紫色符文时，将直接推送到你的 Bark。"
            "Key 仅保存在本机，打包分发不携带任何 Key；留空则不推送。"
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("font-size:11px;color:#5F6878;")
        layout.addWidget(hint)

        server_row = QHBoxLayout()
        server_row.setSpacing(8)
        server_label = QLabel("服务器地址")
        server_label.setFixedWidth(72)
        server_row.addWidget(server_label)
        self.bark_server_input = QLineEdit(DEFAULT_BARK_SERVER_URL)
        self.bark_server_input.setPlaceholderText(
            f"默认 {DEFAULT_BARK_SERVER_URL}（也支持 https://api.day.app）"
        )
        self.bark_server_input.textChanged.connect(lambda _: self.changed.emit())
        server_row.addWidget(self.bark_server_input, 1)
        layout.addLayout(server_row)

        key_row = QHBoxLayout()
        key_row.setSpacing(8)
        key_label = QLabel("Bark Key")
        key_label.setFixedWidth(72)
        key_row.addWidget(key_label)
        self.bark_key_input = QLineEdit()
        self.bark_key_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.bark_key_input.setPlaceholderText("输入 DeviceKey，或直接粘贴完整 Bark 推送地址")
        self.bark_key_input.editingFinished.connect(self._normalize_pasted_url)
        self.bark_key_input.textChanged.connect(lambda _: self.changed.emit())
        key_row.addWidget(self.bark_key_input, 1)

        self.toggle_key_visibility_btn = QPushButton("显示")
        self.toggle_key_visibility_btn.setFixedWidth(52)
        self.toggle_key_visibility_btn.clicked.connect(self._toggle_key_visibility)
        key_row.addWidget(self.toggle_key_visibility_btn)
        layout.addLayout(key_row)

        sim_title = QLabel("测谎 Bark 模拟测试")
        sim_title.setStyleSheet("font-size:12px;font-weight:700;color:#172033;margin-top:4px;")
        layout.addWidget(sim_title)

        sim_row = QHBoxLayout()
        sim_row.setSpacing(6)
        self.sim_mouse_btn = QPushButton("模拟透明图形/鼠标跟随")
        self.sim_answer_btn = QPushButton("模拟输入答案")
        self.sim_rune_btn = QPushButton("模拟紫色符文")
        self.sim_mouse_btn.clicked.connect(
            lambda: self.simulate_bark_requested.emit("鼠标跟随／寻找透明图形")
        )
        self.sim_answer_btn.clicked.connect(
            lambda: self.simulate_bark_requested.emit("输入答案")
        )
        self.sim_rune_btn.clicked.connect(
            lambda: self.simulate_bark_requested.emit("符文诅咒")
        )
        sim_row.addWidget(self.sim_mouse_btn)
        sim_row.addWidget(self.sim_answer_btn)
        sim_row.addWidget(self.sim_rune_btn)
        layout.addLayout(sim_row)

        self.bark_status_label = QLabel("状态：未配置 Bark Key")
        self.bark_status_label.setWordWrap(True)
        self.bark_status_label.setStyleSheet("font-size:11px;color:#5F6878;")
        layout.addWidget(self.bark_status_label)

        root.addWidget(bark_card)

    def _toggle_key_visibility(self):
        hidden = self.bark_key_input.echoMode() == QLineEdit.EchoMode.Password
        self.bark_key_input.setEchoMode(
            QLineEdit.EchoMode.Normal if hidden else QLineEdit.EchoMode.Password
        )
        self.toggle_key_visibility_btn.setText("隐藏" if hidden else "显示")

    def _normalize_pasted_url(self):
        raw = self.bark_key_input.text().strip()
        if raw.startswith("http://") or raw.startswith("https://"):
            server, key = parse_bark_input(raw, self.bark_server_url())
            if key:
                self.bark_server_input.blockSignals(True)
                self.bark_key_input.blockSignals(True)
                self.bark_server_input.setText(server)
                self.bark_key_input.setText(key)
                self.bark_server_input.blockSignals(False)
                self.bark_key_input.blockSignals(False)
                self.changed.emit()

    def bark_server_url(self) -> str:
        return (
            self.bark_server_input.text().strip().rstrip("/")
            or DEFAULT_BARK_SERVER_URL
        )

    def bark_device_key(self) -> str:
        _server, key = parse_bark_input(
            self.bark_key_input.text().strip(), self.bark_server_url()
        )
        return key

    def settings(self) -> dict:
        return {
            "bark_server_url": self.bark_server_url(),
            "bark_device_key": self.bark_device_key(),
        }

    def restore_settings(self, settings: dict):
        server = str(
            settings.get("bark_server_url") or DEFAULT_BARK_SERVER_URL
        ).strip()
        key = str(settings.get("bark_device_key") or "").strip()
        self.bark_server_input.blockSignals(True)
        self.bark_key_input.blockSignals(True)
        self.bark_server_input.setText(server or DEFAULT_BARK_SERVER_URL)
        self.bark_key_input.setText(key)
        self.bark_server_input.blockSignals(False)
        self.bark_key_input.blockSignals(False)
        self.bark_status_label.setText(
            "状态：已配置 Bark Key，可点击上方按钮模拟测试"
            if key
            else "状态：未配置 Bark Key"
        )

    def set_bark_status(self, message: str):
        self.bark_status_label.setText(f"状态：{message}")
