"""超级祈祷模式配置与实时状态面板。"""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ui.virtual_keyboard import VirtualKeyboardDialog
from utils.super_prayer_smart_walk import (
    DEFAULT_SUPER_PRAYER_SMART_WALK_INTERVAL,
    normalize_super_prayer_interval_range,
)
from workers.super_prayer_worker import SuperPrayerWorker


class SuperPrayerPanel(QWidget):
    changed = pyqtSignal()
    test_recognition_requested = pyqtSignal()
    mark_smart_walk_requested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.genesis_key = ""
        self.super_prayer_key = ""
        self.cherry_pie_key = ""
        self.smart_walk_anchor_pos = None
        self.smart_walk_minimap_region = None
        self.smart_walk_boundary_tolerance = 6.0
        self.smart_walk_jump_key = "Alt"
        self._session_completed_cycles = 0
        self._session_completed_cherry_pies = 0
        self._current_round_cherry_pies = 0

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        status_card = QFrame()
        status_card.setObjectName("card")
        status_layout = QVBoxLayout(status_card)
        status_layout.setContentsMargins(16, 12, 16, 12)
        status_layout.setSpacing(6)

        status_header = QHBoxLayout()
        status_header.setSpacing(8)
        status_title = QLabel("实时状态")
        status_title.setStyleSheet("font-size:13px;font-weight:700;color:#172033;")
        status_header.addWidget(status_title)
        status_header.addStretch(1)
        self.test_recognition_button = QPushButton("测试识别")
        self.test_recognition_button.setToolTip(
            "截取游戏画面固定小区域并识别一次当前层数与 HP/MP，同时保存调试裁剪图。"
        )
        self.test_recognition_button.setStyleSheet(
            "QPushButton{padding:3px 10px;font-size:11px;min-height:22px;border-radius:8px;}"
        )
        self.test_recognition_button.clicked.connect(
            self.test_recognition_requested.emit
        )
        status_header.addWidget(self.test_recognition_button)
        status_layout.addLayout(status_header)

        metrics_row = QHBoxLayout()
        self.stack_label = QLabel("当前层数：-- / 300")
        self.stack_label.setStyleSheet(
            "font-size:13px;font-weight:600;color:#1675F8;"
        )
        self.countdown_label = QLabel("下次超级祈祷：--")
        self.countdown_label.setStyleSheet(
            "color:#19A866;background:#EAF8F1;border-radius:8px;"
            "padding:2px 8px;font-family:Consolas,'Microsoft YaHei UI';"
            "font-size:12px;font-weight:700;"
        )
        metrics_row.addWidget(self.stack_label)
        metrics_row.addSpacing(14)
        metrics_row.addWidget(self.countdown_label)
        metrics_row.addStretch(1)
        status_layout.addLayout(metrics_row)

        vitals_row = QHBoxLayout()
        self.hp_label = QLabel("HP：-- / --")
        self.hp_label.setStyleSheet(
            "font-size:12px;font-weight:600;color:#D9414B;"
        )
        self.mp_label = QLabel("MP：-- / --")
        self.mp_label.setStyleSheet(
            "font-size:12px;font-weight:600;color:#2563EB;"
        )
        vitals_row.addWidget(self.hp_label)
        vitals_row.addSpacing(20)
        vitals_row.addWidget(self.mp_label)
        vitals_row.addStretch(1)
        status_layout.addLayout(vitals_row)

        self.cherry_pie_stats_label = QLabel("樱桃派：本轮 0 次 · 平均每300层 --")
        self.cherry_pie_stats_label.setStyleSheet(
            "font-size:12px;font-weight:600;color:#7C3AED;"
        )
        status_layout.addWidget(self.cherry_pie_stats_label)

        self.status_label = QLabel("状态：待机")
        self.status_label.setWordWrap(True)
        self.status_label.setStyleSheet("font-size:12px;color:#4F596B;")
        status_layout.addWidget(self.status_label)

        root.addWidget(status_card)

        card = QFrame()
        card.setObjectName("card")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(16, 12, 16, 12)
        card_layout.setSpacing(10)

        title = QLabel("超级祈祷模式 · 天怒叠层与定时祈祷")
        title.setStyleSheet("font-size:14px;font-weight:700;color:#172033;")
        card_layout.addWidget(title)

        key_row = QHBoxLayout()
        key_row.setSpacing(8)
        key_row.addWidget(QLabel("天怒按键"))
        self.genesis_button = QPushButton("未设置")
        self.genesis_button.setMinimumWidth(84)
        self.genesis_button.clicked.connect(self._select_genesis_key)
        key_row.addWidget(self.genesis_button)
        key_row.addSpacing(12)
        key_row.addWidget(QLabel("超级祈祷按键"))
        self.super_prayer_button = QPushButton("未设置")
        self.super_prayer_button.setMinimumWidth(84)
        self.super_prayer_button.clicked.connect(self._select_super_prayer_key)
        key_row.addWidget(self.super_prayer_button)
        key_row.addStretch(1)
        card_layout.addLayout(key_row)

        potion_row = QHBoxLayout()
        potion_row.setSpacing(8)
        potion_row.addWidget(QLabel("樱桃派按键"))
        self.cherry_pie_button = QPushButton("未设置")
        self.cherry_pie_button.setMinimumWidth(84)
        self.cherry_pie_button.setToolTip(
            "总蓝量减去当前蓝量超过 3000 时，拟人短暂连按吃樱桃派（每个+2000HP/MP），吃到差额 3000 以内停止"
        )
        self.cherry_pie_button.clicked.connect(self._select_cherry_pie_key)
        potion_row.addWidget(self.cherry_pie_button)
        potion_hint = QLabel("缺蓝 > 3000 自动连吃至 3000 内")
        potion_hint.setStyleSheet("color:#747D8D;font-size:11px;")
        potion_row.addWidget(potion_hint)
        potion_row.addStretch(1)
        card_layout.addLayout(potion_row)

        root.addWidget(card)

        smart_card = QFrame()
        smart_card.setObjectName("card")
        smart_card_layout = QVBoxLayout(smart_card)
        smart_card_layout.setContentsMargins(16, 12, 16, 12)
        smart_card_layout.setSpacing(8)

        smart_title = QLabel("智能走设置（必选 · 炸天怒每 10 秒防卡移动）")
        smart_title.setStyleSheet("font-size:13px;font-weight:700;color:#172033;")
        smart_card_layout.addWidget(smart_title)

        self.smart_walk_options_widget = QWidget()
        smart_layout = QVBoxLayout(self.smart_walk_options_widget)
        smart_layout.setContentsMargins(0, 0, 0, 0)
        smart_layout.setSpacing(6)

        area_row = QHBoxLayout()
        area_row.setSpacing(6)
        area_row.addWidget(QLabel("智能走区域"))
        self.smart_walk_anchor_label = QLabel("未标记")
        self.smart_walk_anchor_label.setStyleSheet("color:#747D8D;font-size:11px;")
        area_row.addWidget(self.smart_walk_anchor_label)
        self.smart_walk_mark_button = QPushButton("识别并标记")
        self.smart_walk_mark_button.setToolTip("识别小地图并选择智能走中心点和左右允许宽度")
        self.smart_walk_mark_button.clicked.connect(self.mark_smart_walk_requested.emit)
        area_row.addWidget(self.smart_walk_mark_button)
        area_row.addStretch(1)
        smart_layout.addLayout(area_row)

        interval_row = QHBoxLayout()
        interval_row.setSpacing(6)
        interval_row.addWidget(QLabel("触发间隔"))
        self.smart_walk_min_input = QSpinBox()
        self.smart_walk_min_input.setRange(1, 1440)
        self.smart_walk_min_input.setSuffix(" 分钟")
        self.smart_walk_min_input.setFixedWidth(92)
        self.smart_walk_min_input.setValue(DEFAULT_SUPER_PRAYER_SMART_WALK_INTERVAL[0])
        self.smart_walk_min_input.valueChanged.connect(self._on_smart_walk_interval_changed)
        interval_row.addWidget(self.smart_walk_min_input)
        interval_row.addWidget(QLabel("至"))
        self.smart_walk_max_input = QSpinBox()
        self.smart_walk_max_input.setRange(1, 1440)
        self.smart_walk_max_input.setSuffix(" 分钟")
        self.smart_walk_max_input.setFixedWidth(92)
        self.smart_walk_max_input.setValue(DEFAULT_SUPER_PRAYER_SMART_WALK_INTERVAL[1])
        self.smart_walk_max_input.valueChanged.connect(self._on_smart_walk_interval_changed)
        interval_row.addWidget(self.smart_walk_max_input)
        interval_row.addStretch(1)
        smart_layout.addLayout(interval_row)

        smart_card_layout.addWidget(self.smart_walk_options_widget)
        root.addWidget(smart_card)

        verify_card = QFrame()
        verify_card.setObjectName("card")
        verify_layout = QVBoxLayout(verify_card)
        verify_layout.setContentsMargins(16, 12, 16, 12)
        verify_layout.setSpacing(6)
        self.verification_checkbox = QCheckBox("测谎检测并喊话（默认关闭）")
        self.verification_checkbox.setStyleSheet(
            "font-size:13px;font-weight:700;color:#172033;"
        )
        self.verification_checkbox.setToolTip(
            "检测鼠标跟随／寻找透明图形（包括开始前的暗色玩法说明框）、紫色符文诅咒横幅、蓝色输入答案面板三种提示。"
            "勾选即开启独立低频检测，无需启动超级祈祷；后台截图不依赖游戏焦点。"
            "一旦疑似就立即停止超级祈祷模式并松开全部按键，不会自动恢复；"
            "确认后激活游戏窗口并按回车 → 随机 1–9 → 回车喊话两次，同时向监控服务器推送 Bark 通知，同一提示不再重复喊话。"
            "低配电脑可保持关闭，不进行额外测谎截图和识别。"
        )
        self.verification_checkbox.toggled.connect(lambda _: self.changed.emit())
        verify_layout.addWidget(self.verification_checkbox)
        self.verification_status = QLabel("测谎检测：未开启")
        self.verification_status.setWordWrap(True)
        self.verification_status.setStyleSheet("font-size:12px;color:#5F6878;")
        verify_layout.addWidget(self.verification_status)
        root.addWidget(verify_card)

    def settings(self) -> dict:
        return {
            "super_prayer_genesis_key": self.genesis_key,
            "super_prayer_skill_key": self.super_prayer_key,
            "super_prayer_cherry_pie_key": self.cherry_pie_key,
            "super_prayer_smart_walk_enabled": True,
            "super_prayer_smart_walk_anchor_pos": self.smart_walk_anchor_pos,
            "super_prayer_smart_walk_minimap_region": self.smart_walk_minimap_region,
            "super_prayer_smart_walk_boundary_tolerance": self.smart_walk_boundary_tolerance,
            "super_prayer_smart_walk_min_minutes": self.smart_walk_min_input.value(),
            "super_prayer_smart_walk_max_minutes": self.smart_walk_max_input.value(),
            "super_prayer_smart_walk_jump_key": self.smart_walk_jump_key,
            "super_prayer_verification_enabled": self.verification_checkbox.isChecked(),
        }

    def worker_options(self) -> dict:
        return {
            "cherry_pie_key": self.cherry_pie_key,
            "smart_walk_enabled": True,
            "smart_walk_anchor_pos": self.smart_walk_anchor_pos,
            "smart_walk_minimap_region": self.smart_walk_minimap_region,
            "smart_walk_boundary_tolerance": self.smart_walk_boundary_tolerance,
            "smart_walk_min_minutes": self.smart_walk_min_input.value(),
            "smart_walk_max_minutes": self.smart_walk_max_input.value(),
            "smart_walk_jump_key": self.smart_walk_jump_key,
        }

    def restore_settings(self, settings: dict):
        self.genesis_key = str(settings.get("super_prayer_genesis_key") or "").strip()
        self.super_prayer_key = str(
            settings.get("super_prayer_skill_key") or ""
        ).strip()
        self.cherry_pie_key = str(
            settings.get("super_prayer_cherry_pie_key") or ""
        ).strip()
        self.genesis_button.setText(self.genesis_key or "未设置")
        self.super_prayer_button.setText(self.super_prayer_key or "未设置")
        self.cherry_pie_button.setText(self.cherry_pie_key or "未设置")

        self.smart_walk_anchor_pos = settings.get("super_prayer_smart_walk_anchor_pos")
        self.smart_walk_minimap_region = settings.get(
            "super_prayer_smart_walk_minimap_region"
        )
        self.smart_walk_boundary_tolerance = max(
            1.0,
            min(
                50.0,
                float(settings.get("super_prayer_smart_walk_boundary_tolerance", 6.0)),
            ),
        )
        min_m, max_m = normalize_super_prayer_interval_range(
            settings.get(
                "super_prayer_smart_walk_min_minutes",
                DEFAULT_SUPER_PRAYER_SMART_WALK_INTERVAL[0],
            ),
            settings.get(
                "super_prayer_smart_walk_max_minutes",
                DEFAULT_SUPER_PRAYER_SMART_WALK_INTERVAL[1],
            ),
        )
        self.smart_walk_jump_key = (
            str(settings.get("super_prayer_smart_walk_jump_key") or "Alt").strip()
            or "Alt"
        )

        self.smart_walk_min_input.blockSignals(True)
        self.smart_walk_max_input.blockSignals(True)
        self.smart_walk_min_input.setValue(min_m)
        self.smart_walk_max_input.setValue(max_m)
        self.smart_walk_min_input.blockSignals(False)
        self.smart_walk_max_input.blockSignals(False)
        self._update_smart_walk_anchor_label()
        self.verification_checkbox.blockSignals(True)
        self.verification_checkbox.setChecked(
            bool(settings.get("super_prayer_verification_enabled", False))
        )
        self.verification_checkbox.blockSignals(False)

    def set_smart_walk_area(self, anchor_pos, minimap_region, boundary_tolerance):
        self.smart_walk_anchor_pos = anchor_pos
        self.smart_walk_minimap_region = minimap_region if anchor_pos else None
        self.smart_walk_boundary_tolerance = max(
            1.0, min(50.0, float(boundary_tolerance))
        )
        self._update_smart_walk_anchor_label()
        self.changed.emit()

    def _update_smart_walk_anchor_label(self):
        if self.smart_walk_anchor_pos:
            center_x, _ = self.smart_walk_anchor_pos
            self.smart_walk_anchor_label.setText(
                f"X={center_x} · ±{self.smart_walk_boundary_tolerance:g}"
            )
        else:
            self.smart_walk_anchor_label.setText("未标记")

    def _on_smart_walk_interval_changed(self, _value: int):
        if self.smart_walk_max_input.value() < self.smart_walk_min_input.value():
            self.smart_walk_max_input.blockSignals(True)
            self.smart_walk_max_input.setValue(self.smart_walk_min_input.value())
            self.smart_walk_max_input.blockSignals(False)
        self.changed.emit()

    def _select_smart_walk_jump_key(self):
        dialog = VirtualKeyboardDialog(self, self.smart_walk_jump_key)
        dialog.setWindowTitle("设置超级祈祷模式智能走跳跃键")
        if dialog.exec() == QDialog.DialogCode.Accepted:
            value = dialog.get_selected_key()
            try:
                resolved = SuperPrayerWorker.resolve_key(value, "智能走跳跃")
                if self.genesis_key:
                    if resolved == SuperPrayerWorker.resolve_key(self.genesis_key, "天怒"):
                        raise ValueError("智能走跳跃键不能与天怒按键相同")
                if self.super_prayer_key:
                    if resolved == SuperPrayerWorker.resolve_key(
                        self.super_prayer_key, "超级祈祷"
                    ):
                        raise ValueError("智能走跳跃键不能与超级祈祷按键相同")
            except ValueError as error:
                self.status_label.setText(f"状态：{error}")
                return
            self.smart_walk_jump_key = value
            self.smart_walk_jump_button.setText(value)
            self.changed.emit()

    def _select_genesis_key(self):
        dialog = VirtualKeyboardDialog(self, self.genesis_key)
        dialog.setWindowTitle("设置天怒按键")
        if dialog.exec() == QDialog.DialogCode.Accepted:
            value = dialog.get_selected_key()
            try:
                resolved = SuperPrayerWorker.resolve_key(value, "天怒")
                if self.super_prayer_key:
                    other = SuperPrayerWorker.resolve_key(
                        self.super_prayer_key, "超级祈祷"
                    )
                    if resolved == other:
                        raise ValueError("天怒按键与超级祈祷按键不能相同")
            except ValueError as error:
                self.status_label.setText(f"状态：{error}")
                return
            self.genesis_key = value
            self.genesis_button.setText(value)
            self.status_label.setText(f"状态：天怒按键已设置为 {value}")
            self.changed.emit()

    def _select_super_prayer_key(self):
        dialog = VirtualKeyboardDialog(self, self.super_prayer_key)
        dialog.setWindowTitle("设置超级祈祷按键")
        if dialog.exec() == QDialog.DialogCode.Accepted:
            value = dialog.get_selected_key()
            try:
                resolved = SuperPrayerWorker.resolve_key(value, "超级祈祷")
                if self.genesis_key:
                    other = SuperPrayerWorker.resolve_key(self.genesis_key, "天怒")
                    if resolved == other:
                        raise ValueError("天怒按键与超级祈祷按键不能相同")
            except ValueError as error:
                self.status_label.setText(f"状态：{error}")
                return
            self.super_prayer_key = value
            self.super_prayer_button.setText(value)
            self.status_label.setText(f"状态：超级祈祷按键已设置为 {value}")
            self.changed.emit()

    def _select_cherry_pie_key(self):
        dialog = VirtualKeyboardDialog(self, self.cherry_pie_key)
        dialog.setWindowTitle("设置樱桃派按键")
        if dialog.exec() == QDialog.DialogCode.Accepted:
            value = dialog.get_selected_key()
            try:
                resolved = SuperPrayerWorker.resolve_key(value, "樱桃派")
                for label, other_name in (
                    ("天怒", self.genesis_key),
                    ("超级祈祷", self.super_prayer_key),
                    ("智能走跳跃", self.smart_walk_jump_key),
                ):
                    if other_name and resolved == SuperPrayerWorker.resolve_key(
                        other_name, label
                    ):
                        raise ValueError(f"樱桃派按键不能与{label}按键相同")
            except ValueError as error:
                self.status_label.setText(f"状态：{error}")
                return
            self.cherry_pie_key = value
            self.cherry_pie_button.setText(value)
            self.status_label.setText(f"状态：樱桃派按键已设置为 {value}")
            self.changed.emit()

    def set_running(self, running: bool):
        for control in (
            self.genesis_button,
            self.super_prayer_button,
            self.cherry_pie_button,
            self.test_recognition_button,
            self.smart_walk_mark_button,
            self.smart_walk_min_input,
            self.smart_walk_max_input,
        ):
            control.setEnabled(not running)
        if running:
            self._current_round_cherry_pies = 0
            self._refresh_cherry_pie_stats_label()
            self.status_label.setText("状态：正在初始化层数与 HP/MP 识别…")
        else:
            self.stack_label.setText("当前层数：-- / 300")
            self.countdown_label.setText("下次超级祈祷：--")
            self.countdown_label.setStyleSheet(
                "color:#747D8D;background:#F1F5FA;border-radius:8px;"
                "padding:2px 8px;font-family:Consolas,'Microsoft YaHei UI';"
                "font-size:12px;font-weight:700;"
            )
            self.hp_label.setText("HP：-- / --")
            self.mp_label.setText("MP：-- / --")
            self.status_label.setText("状态：待机")

    def _refresh_cherry_pie_stats_label(self):
        if self._session_completed_cycles > 0:
            avg = (
                self._session_completed_cherry_pies
                / float(self._session_completed_cycles)
            )
            avg_text = f"{avg:.1f} 次"
        else:
            avg_text = "--"
        self.cherry_pie_stats_label.setText(
            f"樱桃派：本轮 {self._current_round_cherry_pies} 次 · 平均每300层 {avg_text}"
        )

    def update_cherry_pie_stats(self, round_count: int, cycle_completed: bool):
        self._current_round_cherry_pies = max(0, int(round_count))
        if cycle_completed:
            self._session_completed_cycles += 1
            self._session_completed_cherry_pies += self._current_round_cherry_pies
        self._refresh_cherry_pie_stats_label()

    def update_vitals(self, vitals):
        if vitals is None:
            return
        if vitals.hp_current is not None and vitals.hp_max:
            pct = int(round(vitals.hp_current * 100.0 / vitals.hp_max))
            self.hp_label.setText(f"HP：{vitals.hp_current} / {vitals.hp_max} ({pct}%)")
        if vitals.mp_current is not None and vitals.mp_max:
            pct = int(round(vitals.mp_current * 100.0 / vitals.mp_max))
            self.mp_label.setText(f"MP：{vitals.mp_current} / {vitals.mp_max} ({pct}%)")

    def update_runtime_state(self, stacks, phase_text: str, remaining_seconds):
        stack_display = "无（已清空）" if stacks is None else f"{stacks} / 300"
        self.stack_label.setText(f"当前层数：{stack_display}")
        if remaining_seconds is None:
            self.countdown_label.setText("下次超级祈祷：满300层立即释放")
            self.countdown_label.setStyleSheet(
                "color:#1675F8;background:#EAF3FF;border-radius:8px;"
                "padding:2px 8px;font-family:Consolas,'Microsoft YaHei UI';"
                "font-size:12px;font-weight:700;"
            )
        else:
            sec = max(0, int(remaining_seconds))
            if sec <= 5:
                color, background = "#E9404A", "#FDECEE"
            elif sec <= 30:
                color, background = "#E78A15", "#FFF4E4"
            else:
                color, background = "#19A866", "#EAF8F1"
            self.countdown_label.setText(f"下次超级祈祷：{sec}s")
            self.countdown_label.setStyleSheet(
                f"color:{color};background:{background};border-radius:8px;"
                "padding:2px 8px;font-family:Consolas,'Microsoft YaHei UI';"
                "font-size:12px;font-weight:700;"
            )
        self.status_label.setText(f"状态：{phase_text}")
