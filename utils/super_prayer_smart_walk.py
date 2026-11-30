"""超级祈祷模式专用智能走模块（独立拷贝，不与其他模式共用）。"""

from __future__ import annotations

import random
import time
from typing import Callable, Optional, Tuple

from automation.human_input import HumanInput
from detection.minimap_monitor import MinimapMonitor


DEFAULT_SUPER_PRAYER_SMART_WALK_INTERVAL = (15, 30)
SMART_WALK_MIN_MS = 300
SMART_WALK_MAX_MS = 600


def normalize_super_prayer_interval_range(
    minimum_minutes: int,
    maximum_minutes: int,
) -> Tuple[int, int]:
    """将智能走触发分钟区间限制在合法范围内并保持有序。"""
    minimum = max(1, min(1440, int(minimum_minutes)))
    maximum = max(1, min(1440, int(maximum_minutes)))
    if maximum < minimum:
        maximum = minimum
    return minimum, maximum


def next_super_prayer_smart_walk_deadline(
    now: float,
    minimum_minutes: int,
    maximum_minutes: int,
    choose: Callable[[float, float], float] = random.uniform,
) -> float:
    """按随机分钟范围计算下一次智能走触发的单调时间戳。"""
    minimum, maximum = normalize_super_prayer_interval_range(
        minimum_minutes,
        maximum_minutes,
    )
    return now + choose(float(minimum), float(maximum)) * 60.0


def super_prayer_smart_walk_direction(
    player_x: float,
    center_x: float,
) -> str:
    """根据当前小地图 X 相对中心点的位置选择本次短走方向。"""
    return "right" if float(player_x) < float(center_x) else "left"


def super_prayer_smart_walk_can_continue(
    direction: str,
    player_x: float,
    center_x: float,
    half_width: float,
) -> bool:
    """允许穿过中心点，仅在到达设定左右边界时停止。"""
    player = float(player_x)
    center = float(center_x)
    width = max(0.0, float(half_width))
    left = center - width
    right = center + width
    if direction == "right":
        return player < right
    if direction == "left":
        return player > left
    return False


class SuperPrayerSmartWalkController:
    """超级祈祷模式独立的智能走控制器。"""

    def __init__(
        self,
        hwnd: int,
        anchor_pos: Optional[Tuple[int, int]],
        minimap_region: Optional[Tuple[int, int, int, int]],
        boundary_tolerance: float = 6.0,
        min_minutes: int = 15,
        max_minutes: int = 30,
        jump_key=None,
        *,
        minimap_monitor=None,
        human_input=None,
        focus_checker: Optional[Callable[[], bool]] = None,
        is_running: Optional[Callable[[], bool]] = None,
        log_callback: Optional[Callable[[str], None]] = None,
        clock: Optional[Callable[[], float]] = None,
        sleep_fn: Optional[Callable[[float], None]] = None,
        rng: Optional[random.Random] = None,
    ):
        self.hwnd = hwnd
        self.anchor_pos = anchor_pos
        self.minimap_region = minimap_region
        self.boundary_tolerance = max(1.0, min(50.0, float(boundary_tolerance)))
        self.min_minutes, self.max_minutes = normalize_super_prayer_interval_range(
            min_minutes, max_minutes
        )
        self.jump_key = jump_key
        self._focus_checker = focus_checker or (lambda: True)
        self._is_running = is_running or (lambda: True)
        self._log = log_callback or (lambda _msg: None)
        self._clock = clock or time.monotonic
        self._sleep = sleep_fn or time.sleep
        self._rng = rng or random.Random()
        self.human_input = human_input if human_input is not None else HumanInput()
        if minimap_monitor is not None:
            self.monitor = minimap_monitor
        else:
            self.monitor = MinimapMonitor()
            if self.hwnd:
                self.monitor.set_window_handle(self.hwnd)
            if self.minimap_region:
                self.monitor.set_minimap_region(*self.minimap_region)
        self.next_walk_at: Optional[float] = None

    def schedule_next(self, now: Optional[float] = None) -> float:
        current = self._clock() if now is None else now
        self.next_walk_at = next_super_prayer_smart_walk_deadline(
            current,
            self.min_minutes,
            self.max_minutes,
            choose=self._rng.uniform,
        )
        delay_minutes = max(0.0, (self.next_walk_at - current) / 60.0)
        self._log(f"智能走将在约 {delay_minutes:.1f} 分钟后触发")
        return self.next_walk_at

    def is_due(self, now: Optional[float] = None) -> bool:
        if self.next_walk_at is None:
            return False
        current = self._clock() if now is None else now
        return current >= self.next_walk_at

    def stop(self):
        try:
            self.human_input.stop_move()
        except Exception:
            pass

    def _locate_player_without_jump(self, attempts: int = 3) -> Optional[Tuple[int, int]]:
        """仅原地重试识别小地图黄点，绝不跳跃，避免跳离当前平台。"""
        for attempt in range(attempts):
            if not self._is_running():
                return None
            pos = self.monitor.find_player_position_once()
            if pos is not None:
                return pos
            if attempt < attempts - 1:
                self._sleep(0.08)
        return None

    def perform(self):
        """定位黄点并执行一次受左右边界约束的纯左右短走（不跳跃）；黄点被遮挡时随机方向短走。"""
        if not self._is_running() or self.monitor is None:
            return
        if not self.anchor_pos or not self.minimap_region:
            self._log("智能走未设置中心点或小地图区域，跳过本轮")
            return
        if not self._focus_checker():
            self._log("游戏窗口未获焦点，跳过本轮智能走")
            return

        player_pos = self._locate_player_without_jump()
        if player_pos is None:
            direction = self._rng.choice(("left", "right"))
            direction_cn = "左" if direction == "left" else "右"
            self._log(f"智能走黄点被遮挡，随机向{direction_cn}短走防卡技能")
            self._walk_in_direction(direction)
            return

        center_x = float(self.anchor_pos[0])
        direction = super_prayer_smart_walk_direction(player_pos[0], center_x)
        direction_cn = "左" if direction == "left" else "右"
        self._log(f"智能走：当前 X={player_pos[0]:.1f}，向{direction_cn}朝中心短走")
        self._walk_in_direction(direction)

    def _walk_in_direction(self, direction: str) -> str:
        center_x = float(self.anchor_pos[0])
        duration = self._rng.randint(SMART_WALK_MIN_MS, SMART_WALK_MAX_MS) / 1000.0
        if not self._focus_checker():
            return "focus_failed"

        if direction == "left":
            self.human_input.move_left()
        else:
            self.human_input.move_right()

        started_at = self._clock()
        try:
            while self._is_running() and (self._clock() - started_at) < duration:
                self._sleep(0.04)
                if not self._is_running():
                    break
                latest = self.monitor.find_player_position_once()
                if latest is None:
                    continue
                if not super_prayer_smart_walk_can_continue(
                    direction,
                    latest[0],
                    center_x,
                    self.boundary_tolerance,
                ):
                    return "boundary"
            return "complete"
        finally:
            self.human_input.stop_move()
