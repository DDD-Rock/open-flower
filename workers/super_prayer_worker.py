"""超级祈祷模式后台线程：原地拟人释放天怒叠满 300 层，停手等待并每 280 秒释放超级祈祷。"""

from __future__ import annotations

import math
import random
import threading
import time
from typing import Callable, Optional, Tuple

from PyQt6.QtCore import QThread, pyqtSignal
from pynput.keyboard import Controller, Key

from detection.super_prayer_stack_recognizer import (
    StackRecognitionResult,
    SuperPrayerStackRecognizer,
    VitalsRecognitionResult,
)
from models.buff_config import BuffConfig
from utils.background_window_capture import BackgroundWindowCapture
from utils.countdown import next_release_time, remaining_seconds
from utils.super_prayer_smart_walk import (
    SuperPrayerSmartWalkController,
    normalize_super_prayer_interval_range,
)

try:
    import win32gui
except ImportError:
    win32gui = None


class SuperPrayerWorker(QThread):
    """第一阶段超级祈祷模式：
    1. 固定小区域 ROI 识别当前层数（无数字视为已清空）。
    2. 未满 300 层时，原地拟人化按压天怒键叠层（按压时长和间隔均随机拟人）。
    3. 叠满 300 层后立即停手：
       - 若尚未释放过超级祈祷或距离上次已满 280 秒，立即释放超级祈祷并开始 280 秒倒计时；
       - 否则等待倒计时归零再释放超级祈祷。
    4. 释放超级祈祷后检测到层数消失（或低于 300），尽快重新释放天怒叠回 300 层。
    """

    log_update = pyqtSignal(str)
    error_signal = pyqtSignal(str)
    state_update = pyqtSignal(object, str, object)  # (stacks, phase_text, remaining_sec)
    vitals_update = pyqtSignal(object)  # VitalsRecognitionResult
    countdown_update = pyqtSignal(dict)
    cherry_pie_stats_update = pyqtSignal(int, bool)  # (round_count, cycle_completed)

    TARGET_STACKS = 300
    SUPER_PRAYER_INTERVAL_SECONDS = 280.0
    HP_MP_POLL_INTERVAL = 1.0
    GENESIS_RECOVERY_WAIT_SECONDS = 2.0
    GENESIS_ANTI_LOCK_INTERVAL_SECONDS = 10.0

    # 樱桃派补蓝参数：每次 +2000 HP/MP，缺蓝 > 3000 触发，吃到缺蓝 <= 3000 停止
    CHERRY_PIE_MP_RESTORE = 2000
    CHERRY_PIE_MP_DEFICIT_THRESHOLD = 3000
    CHERRY_PIE_MAX_BURST = 6
    CHERRY_PIE_HOLD_RANGE: Tuple[float, float] = (0.045, 0.105)
    CHERRY_PIE_GAP_RANGE: Tuple[float, float] = (0.085, 0.195)

    # 拟人化按键按压与间隔范围（秒），不写死固定值
    GENESIS_HOLD_RANGE: Tuple[float, float] = (0.065, 0.145)
    GENESIS_INTERVAL_RANGE: Tuple[float, float] = (0.85, 1.45)
    SUPER_PRAYER_HOLD_RANGE: Tuple[float, float] = (0.075, 0.155)
    POST_SUPER_PRAYER_DELAY_RANGE: Tuple[float, float] = (0.45, 0.75)
    RESUME_STACKING_DELAY_RANGE: Tuple[float, float] = (0.15, 0.35)
    RETRY_SUPER_PRAYER_AFTER = 3.0

    STACKING_POLL_INTERVAL = 0.35
    WAITING_CLEAR_POLL_INTERVAL = 0.35
    WAITING_TIMER_POLL_INTERVAL = 1.0
    LOOP_TICK_SECONDS = 0.05

    PHASE_STACKING = "stacking"
    PHASE_WAITING_CLEAR = "waiting_clear"
    PHASE_WAITING_TIMER = "waiting_timer"

    def __init__(
        self,
        hwnd: int,
        genesis_key: str,
        super_prayer_key: str,
        window_selector=None,
        parent=None,
        *,
        capture_factory: Optional[Callable[[int], object]] = None,
        recognizer: Optional[SuperPrayerStackRecognizer] = None,
        keyboard=None,
        clock: Optional[Callable[[], float]] = None,
        sleep_fn: Optional[Callable[[float], None]] = None,
        focus_checker: Optional[Callable[[], bool]] = None,
        rng: Optional[random.Random] = None,
        super_prayer_interval: float = SUPER_PRAYER_INTERVAL_SECONDS,
        smart_walk_enabled: bool = True,
        smart_walk_anchor_pos: Optional[Tuple[int, int]] = None,
        smart_walk_minimap_region: Optional[Tuple[int, int, int, int]] = None,
        smart_walk_boundary_tolerance: float = 6.0,
        smart_walk_min_minutes: int = 15,
        smart_walk_max_minutes: int = 30,
        smart_walk_jump_key: str = "Alt",
        smart_walk_controller: Optional[SuperPrayerSmartWalkController] = None,
        buffs=None,
        verification_watch=None,
        cherry_pie_key: str = "",
    ):
        super().__init__(parent)
        self.hwnd = hwnd
        self.genesis_key_name = str(genesis_key or "").strip()
        self.super_prayer_key_name = str(super_prayer_key or "").strip()
        self.genesis_key, self.super_prayer_key = self.validate_keys(
            self.genesis_key_name, self.super_prayer_key_name
        )
        self.window_selector = window_selector
        self._capture_factory = capture_factory or BackgroundWindowCapture
        self._recognizer = recognizer
        self._owns_recognizer = recognizer is None
        self.keyboard = keyboard if keyboard is not None else Controller()
        self._clock = clock or time.monotonic
        self._sleep_fn = sleep_fn
        self._focus_checker = focus_checker
        self._rng = rng or random.Random()
        self.super_prayer_interval = max(1.0, float(super_prayer_interval))

        self.smart_walk_enabled = bool(smart_walk_enabled)
        self.smart_walk_anchor_pos = smart_walk_anchor_pos
        self.smart_walk_minimap_region = smart_walk_minimap_region
        self.smart_walk_boundary_tolerance = max(
            1.0, min(50.0, float(smart_walk_boundary_tolerance))
        )
        self.smart_walk_min_minutes, self.smart_walk_max_minutes = (
            normalize_super_prayer_interval_range(
                smart_walk_min_minutes, smart_walk_max_minutes
            )
        )
        self.smart_walk_jump_key_name = ""
        self.smart_walk_jump_key = None
        if self.smart_walk_enabled:
            if not self.smart_walk_anchor_pos or not self.smart_walk_minimap_region:
                raise ValueError("启用智能走时请先识别并标记智能走区域")
            if not (1.0 <= float(smart_walk_boundary_tolerance) <= 50.0):
                raise ValueError("智能走左右允许宽度需在 1 到 50 像素之间")
            if int(smart_walk_max_minutes) < int(smart_walk_min_minutes):
                raise ValueError("智能走最大触发间隔不能小于最小触发间隔")

        self.cherry_pie_key_name = str(cherry_pie_key or "").strip()
        self.cherry_pie_key = None
        if self.cherry_pie_key_name:
            self.cherry_pie_key = self.resolve_key(self.cherry_pie_key_name, "樱桃派")
            if self.cherry_pie_key in (self.genesis_key, self.super_prayer_key):
                raise ValueError("樱桃派按键不能与天怒按键或超级祈祷按键相同")
            if (
                self.smart_walk_jump_key is not None
                and self.cherry_pie_key == self.smart_walk_jump_key
            ):
                raise ValueError("樱桃派按键不能与智能走跳跃键相同")

        self._stop_event = threading.Event()
        self._input_lock = threading.RLock()
        self._held_key = None

        self.buffs = []
        self._buff_keys = {}
        used_keys = {self.genesis_key, self.super_prayer_key}
        if self.smart_walk_jump_key is not None:
            used_keys.add(self.smart_walk_jump_key)
        if self.cherry_pie_key is not None:
            used_keys.add(self.cherry_pie_key)
        for index, buff in enumerate(buffs or []):
            if not getattr(buff, "enabled", False):
                continue
            key = self.resolve_key(buff.key, f"BUFF {index + 1}")
            try:
                duration = float(buff.duration)
            except (TypeError, ValueError):
                raise ValueError(f"BUFF {index + 1} 的持续时间必须大于 0") from None
            if not math.isfinite(duration) or duration <= 0:
                raise ValueError(f"BUFF {index + 1} 的持续时间必须大于 0")
            if key in used_keys:
                raise ValueError(
                    "BUFF 按键不能重复，也不能与天怒、超级祈祷或跳跃键相同"
                )
            used_keys.add(key)
            self.buffs.append(BuffConfig(True, buff.key, duration))
            self._buff_keys[buff.key] = key
        self.buff_next_cast = {}
        self._last_buff_countdown = None
        self._last_genesis_cast_at: Optional[float] = None
        self._next_genesis_anti_lock_walk_at: Optional[float] = None
        self._round_cherry_pies: int = 0
        self._verification_watch = verification_watch

        self._smart_walk_controller = smart_walk_controller
        if self.smart_walk_enabled and self._smart_walk_controller is None:
            self._smart_walk_controller = SuperPrayerSmartWalkController(
                hwnd=self.hwnd,
                anchor_pos=self.smart_walk_anchor_pos,
                minimap_region=self.smart_walk_minimap_region,
                boundary_tolerance=self.smart_walk_boundary_tolerance,
                min_minutes=self.smart_walk_min_minutes,
                max_minutes=self.smart_walk_max_minutes,
                jump_key=self.smart_walk_jump_key,
                focus_checker=self._is_game_focused,
                is_running=lambda: not self._stop_event.is_set()
                and not self.isInterruptionRequested(),
                log_callback=self.log_update.emit,
                clock=self._clock,
                sleep_fn=self._sleep,
                rng=self._rng,
            )

        self._phase = self.PHASE_STACKING
        self._current_stacks: Optional[int] = None
        self._next_super_prayer_at: Optional[float] = None
        self._last_super_prayer_cast_at: Optional[float] = None
        self._next_genesis_at: float = 0.0
        self._next_poll_at: float = 0.0
        self._next_vitals_poll_at: float = 0.0
        self._last_vitals: Optional[VitalsRecognitionResult] = None
        self._last_emitted_vitals = None
        self._full_stack_streak: int = 0
        self._drop_stack_streak: int = 0
        self._focus_paused: bool = False
        self._last_capture_error: str = ""
        self._last_emitted_state = None

    @classmethod
    def resolve_key(cls, value: str, label: str):
        name = str(value or "").strip().lower()
        if not name:
            raise ValueError(f"请设置{label}按键")
        aliases = {
            "capslock": "caps_lock",
            "pageup": "page_up",
            "pagedown": "page_down",
        }
        name = aliases.get(name, name)
        if name in {"left", "right", "up", "down", "esc"}:
            raise ValueError(f"{label}按键不能使用方向键或 Esc")
        if len(name) == 1:
            return name
        key = getattr(Key, name, None)
        if key is None:
            raise ValueError(f"请选择有效的{label}按键")
        return key

    @classmethod
    def validate_keys(cls, genesis_key: str, super_prayer_key: str):
        g_key = cls.resolve_key(genesis_key, "天怒")
        p_key = cls.resolve_key(super_prayer_key, "超级祈祷")
        if g_key == p_key:
            raise ValueError("天怒按键与超级祈祷按键不能相同")
        return g_key, p_key

    def sample_human_seconds(self, range_sec: Tuple[float, float]) -> float:
        """使用截断正态分布生成拟人化时长（秒），避免固定常数。"""
        low, high = range_sec
        if high <= low:
            return low
        mean = (low + high) / 2.0
        std = (high - low) / 4.0
        value = self._rng.gauss(mean, std)
        # 叠加微小均匀扰动，进一步避免离散聚集
        value += self._rng.uniform(-0.006, 0.006)
        return max(low, min(high, value))

    def stop(self):
        self._stop_event.set()
        self.requestInterruption()
        self._release_held_key()
        if self._smart_walk_controller is not None:
            self._smart_walk_controller.stop()
        if self.isRunning() and QThread.currentThread() is not self:
            self.wait(3000)

    def set_verification_watch(self, watch):
        with self._input_lock:
            self._verification_watch = watch

    def stop_for_verification(self):
        already_stopped = self._stop_event.is_set()
        self._stop_event.set()
        self.requestInterruption()
        self._release_held_key()
        if self._smart_walk_controller is not None:
            self._smart_walk_controller.stop()
        if not already_stopped:
            self.log_update.emit(
                "发现疑似测谎，已停止超级祈祷模式并松开全部动作按键；需手动重新启动"
            )

    def _handle_verification(self) -> bool:
        with self._input_lock:
            watch = self._verification_watch
        if watch is None:
            return False
        state = watch.snapshot()
        if state.candidate or state.present or watch.is_notifying():
            self.stop_for_verification()
            return True
        return False

    def _sleep(self, seconds: float):
        if seconds <= 0 or self._stop_event.is_set():
            return
        if self._sleep_fn is not None:
            self._sleep_fn(seconds)
            return
        self._stop_event.wait(seconds)

    def _is_game_focused(self) -> bool:
        if self._focus_checker is not None:
            return bool(self._focus_checker())
        if win32gui is None or not self.hwnd:
            return True
        try:
            return win32gui.GetForegroundWindow() == self.hwnd
        except Exception:
            return False

    def _press_key_humanized(self, key, hold_range: Tuple[float, float]) -> bool:
        if self._stop_event.is_set():
            return False
        hold_seconds = self.sample_human_seconds(hold_range)
        with self._input_lock:
            if self._stop_event.is_set():
                return False
            self.keyboard.press(key)
            self._held_key = key
        try:
            self._sleep(hold_seconds)
        finally:
            self._release_held_key()
        return not self._stop_event.is_set()

    def _release_held_key(self):
        with self._input_lock:
            key = self._held_key
            self._held_key = None
            if key is not None:
                try:
                    self.keyboard.release(key)
                except Exception:
                    pass

    def _remaining_prayer_seconds(self, now: float) -> Optional[int]:
        if self._next_super_prayer_at is None:
            return None
        return max(0, int(round(self._next_super_prayer_at - now)))

    def _phase_display_text(self) -> str:
        if self._focus_paused:
            return "游戏未获焦点，已暂停按键"
        if self._phase == self.PHASE_STACKING:
            return "原地天怒叠层中"
        if self._phase == self.PHASE_WAITING_CLEAR:
            return "已释放超级祈祷，等待层数清空"
        return "已满 300 层，停手等待超级祈祷倒计时"

    def _emit_state(self, now: float, force: bool = False):
        remaining = self._remaining_prayer_seconds(now)
        phase_text = self._phase_display_text()
        state = (self._current_stacks, phase_text, remaining)
        if force or state != self._last_emitted_state:
            self._last_emitted_state = state
            self.state_update.emit(self._current_stacks, phase_text, remaining)

    def _is_full_stack(self, result: StackRecognitionResult) -> bool:
        if result.stacks is not None and result.stacks >= self.TARGET_STACKS:
            self._full_stack_streak += 1
            if result.confidence >= 0.85 or self._full_stack_streak >= 2:
                return True
            return False
        self._full_stack_streak = 0
        return False

    def _cast_super_prayer(self, now: float):
        if not self._is_game_focused():
            self._handle_focus_state(False, now)
            return
        self._handle_focus_state(True, now)
        # 若刚放完天怒，先等天怒后摇结束，避免超级祈祷被动作吞键
        if self._last_genesis_cast_at is not None:
            elapsed_since_genesis = now - self._last_genesis_cast_at
            if 0.0 <= elapsed_since_genesis < self.GENESIS_RECOVERY_WAIT_SECONDS:
                wait_sec = self.GENESIS_RECOVERY_WAIT_SECONDS - elapsed_since_genesis
                self.log_update.emit(
                    f"已满 {self.TARGET_STACKS} 层，等待天怒后摇 {wait_sec:.1f} 秒后释放超级祈祷"
                )
                self._sleep(wait_sec)
                if self._stop_event.is_set() or self.isInterruptionRequested():
                    return
                if not self._is_game_focused():
                    self._handle_focus_state(False, self._clock())
                    return
        self.log_update.emit(
            f"层数已满 {self.TARGET_STACKS}，释放超级祈祷（{self.super_prayer_key_name}）"
        )
        if not self._press_key_humanized(
            self.super_prayer_key, self.SUPER_PRAYER_HOLD_RANGE
        ):
            return
        cast_time = self._clock()
        self._last_super_prayer_cast_at = cast_time
        self._next_super_prayer_at = cast_time + self.super_prayer_interval
        self._phase = self.PHASE_WAITING_CLEAR
        self._full_stack_streak = 0
        self._drop_stack_streak = 0
        post_delay = self.sample_human_seconds(self.POST_SUPER_PRAYER_DELAY_RANGE)
        self._next_poll_at = cast_time + post_delay
        self._emit_state(cast_time, force=True)

    def _handle_focus_state(self, focused: bool, now: float):
        if focused == (not self._focus_paused):
            return
        self._focus_paused = not focused
        if self._focus_paused:
            self._release_held_key()
            self.log_update.emit("游戏窗口未获焦点，暂停按键，回到游戏后自动继续")
        else:
            self.log_update.emit("游戏窗口已恢复焦点，继续执行超级祈祷模式")
        self._emit_state(now, force=True)

    def _update_buff_countdown(self, now: Optional[float] = None):
        if not self.buffs:
            return
        current = self._clock() if now is None else now
        countdown = {
            buff.key: remaining_seconds(self.buff_next_cast.get(buff.key, current), current)
            for buff in self.buffs
        }
        if countdown != self._last_buff_countdown:
            self._last_buff_countdown = countdown
            self.countdown_update.emit(countdown)

    def _cast_due_buffs(self) -> bool:
        if not self.buffs:
            return False
        now = self._clock()
        self._update_buff_countdown(now)
        ready = [
            buff for buff in self.buffs if self.buff_next_cast.get(buff.key, 0.0) <= now
        ]
        if not ready:
            return False
        if not self._is_game_focused():
            self._handle_focus_state(False, now)
            return False
        self._handle_focus_state(True, now)

        # 若正在天怒叠层且刚放过天怒，先暂停天怒并等满 2 秒让后摇彻底完成；
        # 若已满 300 层未在放天怒，则按正常倒计时逻辑直接释放。
        if self._phase == self.PHASE_STACKING and self._last_genesis_cast_at is not None:
            self.log_update.emit(
                f"准备释放 {len(ready)} 个 BUFF，已暂停天怒，等待 {self.GENESIS_RECOVERY_WAIT_SECONDS:.0f} 秒后摇完成"
            )
            self._sleep(self.GENESIS_RECOVERY_WAIT_SECONDS)
            if self._stop_event.is_set() or self.isInterruptionRequested():
                return True
        else:
            self.log_update.emit(f"准备释放 {len(ready)} 个 BUFF")

        for index, buff in enumerate(ready):
            if self._stop_event.is_set() or self.isInterruptionRequested():
                return True
            if not self._is_game_focused():
                self._handle_focus_state(False, self._clock())
                return True
            self.log_update.emit(f"释放 BUFF: {buff.key}")
            key = self._buff_keys[buff.key]
            # 与活花/挑衅模式一致，随机短按两次降低吞键概率
            for press_index in range(2):
                if self._stop_event.is_set() or self.isInterruptionRequested():
                    return True
                if not self._press_key_humanized(key, (0.05, 0.15)):
                    return True
                if press_index == 1:
                    pressed_at = self._clock()
                    self.buff_next_cast[buff.key] = next_release_time(
                        pressed_at, buff.duration
                    )
                    self._update_buff_countdown(pressed_at)
                else:
                    self._sleep(self._rng.uniform(0.10, 0.30))
            if index < len(ready) - 1:
                self._sleep(self._rng.uniform(1.0, 2.0))

        after = self._clock()
        if self._phase == self.PHASE_STACKING:
            self._next_genesis_at = after + self.sample_human_seconds(
                self.RESUME_STACKING_DELAY_RANGE
            )
            self.log_update.emit("BUFF 释放完成，恢复天怒叠层")
        else:
            self.log_update.emit("BUFF 释放完成")
        return True

    def _emit_vitals(self, vitals: VitalsRecognitionResult):
        self._last_vitals = vitals
        key = (vitals.hp_current, vitals.hp_max, vitals.mp_current, vitals.mp_max)
        if key != self._last_emitted_vitals:
            self._last_emitted_vitals = key
            self.vitals_update.emit(vitals)

    @classmethod
    def cherry_pie_count_needed(
        cls, mp_current: Optional[int], mp_max: Optional[int]
    ) -> int:
        """计算需要连吃几个樱桃派才能把缺蓝压回 3000 以内。"""
        if mp_current is None or mp_max is None or mp_max <= 0:
            return 0
        deficit = mp_max - mp_current
        if deficit <= cls.CHERRY_PIE_MP_DEFICIT_THRESHOLD:
            return 0
        excess = deficit - cls.CHERRY_PIE_MP_DEFICIT_THRESHOLD
        needed = math.ceil(excess / float(cls.CHERRY_PIE_MP_RESTORE))
        return max(1, min(cls.CHERRY_PIE_MAX_BURST, needed))

    def _consume_cherry_pies_if_needed(self, vitals: VitalsRecognitionResult) -> int:
        """若缺蓝 > 3000，拟人短暂连按樱桃派直到差额回到 3000 以内（不与技能冲突）。"""
        if self.cherry_pie_key is None or vitals is None:
            return 0
        needed = self.cherry_pie_count_needed(vitals.mp_current, vitals.mp_max)
        if needed <= 0:
            return 0
        if not self._is_game_focused():
            self._handle_focus_state(False, self._clock())
            return 0
        self._handle_focus_state(True, self._clock())
        deficit = vitals.mp_max - vitals.mp_current
        self.log_update.emit(
            f"当前缺蓝 {deficit}（> {self.CHERRY_PIE_MP_DEFICIT_THRESHOLD}），"
            f"拟人连按 {needed} 次樱桃派（{self.cherry_pie_key_name}）"
        )
        eaten = 0
        for index in range(needed):
            if (
                self._stop_event.is_set()
                or self.isInterruptionRequested()
                or self._handle_verification()
            ):
                break
            if not self._is_game_focused():
                self._handle_focus_state(False, self._clock())
                break
            if not self._press_key_humanized(
                self.cherry_pie_key, self.CHERRY_PIE_HOLD_RANGE
            ):
                break
            eaten += 1
            self._round_cherry_pies += 1
            self.cherry_pie_stats_update.emit(self._round_cherry_pies, False)
            if index < needed - 1:
                self._sleep(self.sample_human_seconds(self.CHERRY_PIE_GAP_RANGE))
        return eaten

    def _poll_vitals_if_due(self, frame, recognizer, now: float):
        if now < self._next_vitals_poll_at:
            return
        self._next_vitals_poll_at = now + self.HP_MP_POLL_INTERVAL
        if not hasattr(recognizer, "recognize_hp_mp"):
            return
        vitals = recognizer.recognize_hp_mp(frame)
        if vitals is not None and (
            vitals.hp_current is not None or vitals.mp_current is not None
        ):
            self._emit_vitals(vitals)
            self._consume_cherry_pies_if_needed(vitals)

    def step(self, capture, recognizer: SuperPrayerStackRecognizer):
        """执行单次调度步进（便于单元测试直接驱动）。"""
        if self._handle_verification():
            return
        now = self._clock()
        poll_due = now >= self._next_poll_at
        vitals_due = now >= self._next_vitals_poll_at

        if poll_due or vitals_due:
            try:
                frame = capture.capture()
                if self._last_capture_error:
                    self._last_capture_error = ""
                    self.log_update.emit("游戏画面已恢复正常")
            except Exception as exc:
                message = str(exc)
                if message != self._last_capture_error:
                    self._last_capture_error = message
                    self.log_update.emit(f"截图等待中：{message}")
                self._next_poll_at = now + 0.5
                self._next_vitals_poll_at = now + self.HP_MP_POLL_INTERVAL
                return

            if vitals_due:
                self._poll_vitals_if_due(frame, recognizer, now)
                now = self._clock()

            if poll_due:
                result = recognizer.recognize(frame)
                self._current_stacks = result.stacks
                now = self._clock()

                if self._phase == self.PHASE_STACKING:
                    self._next_poll_at = now + self.STACKING_POLL_INTERVAL
                    if self._is_full_stack(result):
                        self.log_update.emit(
                            f"本轮攒满 {self.TARGET_STACKS} 层共使用樱桃派 {self._round_cherry_pies} 次"
                        )
                        self.cherry_pie_stats_update.emit(
                            self._round_cherry_pies, True
                        )
                        if (
                            self._next_super_prayer_at is None
                            or now >= self._next_super_prayer_at
                        ):
                            self._cast_super_prayer(now)
                            return
                        self._phase = self.PHASE_WAITING_TIMER
                        self._drop_stack_streak = 0
                        self.log_update.emit(
                            f"已叠满 {self.TARGET_STACKS} 层，停手等待超级祈祷倒计时（剩余 {self._remaining_prayer_seconds(now)} 秒）"
                        )
                        self._emit_state(now, force=True)
                        return

                elif self._phase == self.PHASE_WAITING_CLEAR:
                    self._next_poll_at = now + self.WAITING_CLEAR_POLL_INTERVAL
                    if result.stacks is None or result.stacks < self.TARGET_STACKS:
                        self._phase = self.PHASE_STACKING
                        self._full_stack_streak = 0
                        self._next_genesis_anti_lock_walk_at = None
                        self._round_cherry_pies = 0
                        self.cherry_pie_stats_update.emit(0, False)
                        self._next_genesis_at = now + self.sample_human_seconds(
                            self.RESUME_STACKING_DELAY_RANGE
                        )
                        self.log_update.emit("超级祈祷层数已清空，立即重新释放天怒叠层")
                        self._emit_state(now, force=True)
                        return
                    if (
                        self._last_super_prayer_cast_at is not None
                        and now - self._last_super_prayer_cast_at >= self.RETRY_SUPER_PRAYER_AFTER
                    ):
                        self.log_update.emit("检测到层数仍为 300，重试释放超级祈祷")
                        self._cast_super_prayer(now)
                        return

                elif self._phase == self.PHASE_WAITING_TIMER:
                    self._next_poll_at = now + self.WAITING_TIMER_POLL_INTERVAL
                    if result.stacks is None or result.stacks < self.TARGET_STACKS:
                        self._drop_stack_streak += 1
                        if self._drop_stack_streak >= 2:
                            self._phase = self.PHASE_STACKING
                            self._full_stack_streak = 0
                            self._drop_stack_streak = 0
                            self._next_genesis_at = now + self.sample_human_seconds(
                                self.RESUME_STACKING_DELAY_RANGE
                            )
                            self.log_update.emit("检测到层数不足 300，恢复天怒叠层")
                            self._emit_state(now, force=True)
                            return
                    else:
                        self._drop_stack_streak = 0

        # 非轮询时间点也检查是否到达 BUFF、智能走或技能释放时机
        now = self._clock()
        if self._phase in (self.PHASE_STACKING, self.PHASE_WAITING_TIMER):
            if self._cast_due_buffs():
                self._emit_state(self._clock())
                return
            self._update_buff_countdown(now)

        if self._phase == self.PHASE_WAITING_TIMER:
            if (
                self.smart_walk_enabled
                and self._smart_walk_controller is not None
                and self._smart_walk_controller.is_due(now)
            ):
                self._smart_walk_controller.perform()
                self._smart_walk_controller.schedule_next(self._clock())
                now = self._clock()
            if (
                self._next_super_prayer_at is not None
                and now >= self._next_super_prayer_at
            ):
                self._cast_super_prayer(now)
                return
            self._emit_state(now)
            return

        if self._phase == self.PHASE_STACKING:
            if (
                self.smart_walk_enabled
                and self._smart_walk_controller is not None
                and self._next_genesis_anti_lock_walk_at is not None
                and now >= self._next_genesis_anti_lock_walk_at
                and now >= self._next_genesis_at
            ):
                self.log_update.emit("天怒已连续释放 10 秒，按智能走规则移动防卡技能")
                self._smart_walk_controller.perform()
                after = self._clock()
                self._next_genesis_anti_lock_walk_at = (
                    after + self.GENESIS_ANTI_LOCK_INTERVAL_SECONDS
                )
                self._next_genesis_at = after + self.sample_human_seconds(
                    self.RESUME_STACKING_DELAY_RANGE
                )
                self._emit_state(after)
                return
            if now >= self._next_genesis_at:
                focused = self._is_game_focused()
                self._handle_focus_state(focused, now)
                if focused:
                    if self._press_key_humanized(
                        self.genesis_key, self.GENESIS_HOLD_RANGE
                    ):
                        after = self._clock()
                        self._last_genesis_cast_at = after
                        if self._next_genesis_anti_lock_walk_at is None:
                            self._next_genesis_anti_lock_walk_at = (
                                after + self.GENESIS_ANTI_LOCK_INTERVAL_SECONDS
                            )
                        self._next_genesis_at = after + self.sample_human_seconds(
                            self.GENESIS_INTERVAL_RANGE
                        )
                else:
                    self._next_genesis_at = now + 0.3
            self._emit_state(now)
            return

        self._emit_state(now)

    def run(self):
        recognizer = self._recognizer or SuperPrayerStackRecognizer()
        try:
            if not recognizer.is_available:
                self.error_signal.emit("未找到 RapidOCR 引擎或模型文件，无法识别层数")
                return
            if self.window_selector and not self._stop_event.is_set():
                try:
                    self.window_selector.bring_window_to_front(self.hwnd)
                except Exception:
                    pass
            capture = self._capture_factory(self.hwnd)
            self.log_update.emit(
                f"超级祈祷模式已启动（天怒：{self.genesis_key_name}，超级祈祷：{self.super_prayer_key_name}，周期：{int(self.super_prayer_interval)}秒）"
            )
            now = self._clock()
            self._next_poll_at = now
            self._next_genesis_at = now + self.sample_human_seconds(
                self.RESUME_STACKING_DELAY_RANGE
            )
            if self.smart_walk_enabled and self._smart_walk_controller is not None:
                self._smart_walk_controller.schedule_next(now)
            self._emit_state(now, force=True)

            while not self._stop_event.is_set() and not self.isInterruptionRequested():
                self.step(capture, recognizer)
                self._sleep(self.LOOP_TICK_SECONDS)
        except Exception as exc:
            self.error_signal.emit(f"超级祈祷模式异常停止：{exc}")
        finally:
            self._release_held_key()
            if self._smart_walk_controller is not None:
                self._smart_walk_controller.stop()
            if self._owns_recognizer:
                recognizer.close()
            self.log_update.emit("超级祈祷模式已停止")
