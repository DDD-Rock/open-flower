"""
设置管理器 - 使用 INI 文件保存和加载 UI 配置
"""

import os
import configparser
import json
import re
import sys
from typing import Optional, Tuple

from config import DEFAULT_BUFF_SLOT_COUNT, MAX_BUFF_SLOT_COUNT
from utils.taunt_settings import (
    DEFAULT_TAUNT_HOLD_MS, DEFAULT_TAUNT_INTERVAL_MS, TAUNT_TIMING_VERSION,
    load_taunt_timing_ranges, normalize_taunt_range,
)

DEFAULT_PORTAL_WIDTH_THRESHOLD = 2.5


class SettingsManager:
    """设置管理器，负责保存和加载用户配置"""
    
    DEFAULT_CONFIG_PATH = "settings.ini"
    
    def __init__(self, config_path: Optional[str] = None):
        default_path = self.DEFAULT_CONFIG_PATH
        if os.name == "nt" and config_path is None:
            app_data = os.environ.get("APPDATA") or os.path.expanduser("~")
            settings_dir = os.path.join(app_data, "YzY-Auto-Buff")
            os.makedirs(settings_dir, exist_ok=True)
            default_path = os.path.join(settings_dir, self.DEFAULT_CONFIG_PATH)
        self.config_path = (
            config_path
            or os.environ.get("AUTOBUFF_SETTINGS_PATH")
            or default_path
        )
        self.legacy_config_path = os.path.join(
            os.path.dirname(os.path.abspath(sys.argv[0])),
            self.DEFAULT_CONFIG_PATH,
        )
        self.config = configparser.ConfigParser()
    
    def save_settings(self, 
                      buffs: list,
                      mode: str = None,
                      return_to_market: bool = False,
                      jump_key: str = "Alt",
                      heal_skill_key: str = "",
                      teleport_skill_key: str = "",
                      follow_heal_anchor_pos: Optional[Tuple[int, int]] = None,
                      follow_heal_minimap_region: Optional[Tuple[int, int, int, int]] = None,
                      follow_heal_boundary_tolerance: float = 6.0,
                      follow_heal_return_strategy: str = "walk",
                      sit_chair_enabled: bool = False,
                      chair_key: str = "=",
                      random_behavior_enabled: bool = True,
                      random_behavior_value: int = 20,
                      movement_mode: str = "none",
                      smart_walk_anchor_pos: Optional[Tuple[int, int]] = None,
                      smart_walk_minimap_region: Optional[Tuple[int, int, int, int]] = None,
                      smart_walk_boundary_tolerance: float = 6.0,
                      smart_walk_min_minutes: int = 15,
                      smart_walk_max_minutes: int = 30,
                      pre_skill_move_mode: str = "right_only",
                      auto_accept_party_invite: bool = False,
                      temple_function: str = "rope_party",
                      lounge_move_min_minutes: int = 15,
                      lounge_move_max_minutes: int = 30,
                      character_name: str = "",
                      rope_party_team_id: int = 0,
                      rope_party_is_leader: bool = False,
                      rope_party_invite_role_names: Optional[list] = None,
                      manual_portal_pos: Optional[Tuple[int, int]] = None,
                      portal_width_threshold: float = DEFAULT_PORTAL_WIDTH_THRESHOLD,
                      monitor_display_mode: str = "minimap_with_annotations",
                      monitor_safe_zone: Optional[dict] = None,
                      taunt_map_name: str = "",
                      taunt_platform_id: str = "",
                      taunt_jump_key: str = "Alt",
                      taunt_skill_key: str = "",
                      taunt_interval_min_ms: int = DEFAULT_TAUNT_INTERVAL_MS[0],
                      taunt_interval_max_ms: int = DEFAULT_TAUNT_INTERVAL_MS[1],
                      taunt_hold_min_ms: int = DEFAULT_TAUNT_HOLD_MS[0],
                      taunt_hold_max_ms: int = DEFAULT_TAUNT_HOLD_MS[1],
                      taunt_verification_enabled: bool = False,
                      super_prayer_genesis_key: str = "",
                      super_prayer_skill_key: str = "",
                      super_prayer_cherry_pie_key: str = "",
                      super_prayer_smart_walk_enabled: bool = False,
                      super_prayer_smart_walk_anchor_pos: Optional[Tuple[int, int]] = None,
                      super_prayer_smart_walk_minimap_region: Optional[Tuple[int, int, int, int]] = None,
                      super_prayer_smart_walk_boundary_tolerance: float = 6.0,
                      super_prayer_smart_walk_min_minutes: int = 15,
                      super_prayer_smart_walk_max_minutes: int = 30,
                      super_prayer_smart_walk_jump_key: str = "Alt",
                      super_prayer_verification_enabled: bool = False,
                      bark_server_url: str = "",
                      bark_device_key: str = ""):
        """
        保存设置到 INI 文件
        
        Args:
            buffs: BuffConfig 列表，包含 enabled, key, duration 属性
            mode: 运行模式，dead/live/follow_heal/monitor
            return_to_market: 是否释放后回到市场
            jump_key: 跳跃键
            heal_skill_key: 跟补模式加血技能键
            teleport_skill_key: 跟补模式瞬移技能键
            follow_heal_anchor_pos: 跟补基准点小地图坐标
            follow_heal_minimap_region: 标记基准点时保存的小地图区域
            follow_heal_boundary_tolerance: 跟补基准点左右允许范围
            sit_chair_enabled: 是否空闲时坐椅子
            chair_key: 椅子按键
            random_behavior_enabled: 是否启用随机提前释放
            random_behavior_value: 随机提前释放秒数
            movement_mode: 移动模式 - "none"(原地不动), "right"(向右走开buff), "left"(向左走开buff)
            pre_skill_move_mode: 死花出市场后移动模式
            manual_portal_pos: 手动传送门小地图坐标，None 表示自动识别
            portal_width_threshold: 传送门左右导航容差，单位为小地图像素
        """
        # 清空旧配置
        self.config.clear()
        taunt_interval_min_ms, taunt_interval_max_ms = normalize_taunt_range(
            taunt_interval_min_ms, taunt_interval_max_ms, DEFAULT_TAUNT_INTERVAL_MS)
        taunt_hold_min_ms, taunt_hold_max_ms = normalize_taunt_range(
            taunt_hold_min_ms, taunt_hold_max_ms, DEFAULT_TAUNT_HOLD_MS)
        
        # 保存通用设置
        if mode is None:
            mode = "dead" if return_to_market else "live"
        anchor_x = "" if follow_heal_anchor_pos is None else str(follow_heal_anchor_pos[0])
        anchor_y = "" if follow_heal_anchor_pos is None else str(follow_heal_anchor_pos[1])
        if follow_heal_minimap_region is None:
            region_x = region_y = region_w = region_h = ""
        else:
            region_x = str(follow_heal_minimap_region[0])
            region_y = str(follow_heal_minimap_region[1])
            region_w = str(follow_heal_minimap_region[2])
            region_h = str(follow_heal_minimap_region[3])
        smart_anchor_x = "" if smart_walk_anchor_pos is None else str(smart_walk_anchor_pos[0])
        smart_anchor_y = "" if smart_walk_anchor_pos is None else str(smart_walk_anchor_pos[1])
        if smart_walk_minimap_region is None:
            smart_region_x = smart_region_y = smart_region_w = smart_region_h = ""
        else:
            smart_region_x = str(smart_walk_minimap_region[0])
            smart_region_y = str(smart_walk_minimap_region[1])
            smart_region_w = str(smart_walk_minimap_region[2])
            smart_region_h = str(smart_walk_minimap_region[3])
        self.config["General"] = {
            "mode": mode,
            "return_to_market": str(return_to_market),
            "jump_key": jump_key,
            "taunt_map_name": taunt_map_name,
            "taunt_platform_id": taunt_platform_id,
            "taunt_jump_key": taunt_jump_key,
            "taunt_skill_key": taunt_skill_key,
            "taunt_timing_version": str(TAUNT_TIMING_VERSION),
            "taunt_interval_min_ms": str(taunt_interval_min_ms),
            "taunt_interval_max_ms": str(taunt_interval_max_ms),
            "taunt_hold_min_ms": str(taunt_hold_min_ms),
            "taunt_hold_max_ms": str(taunt_hold_max_ms),
            "taunt_verification_enabled": str(bool(taunt_verification_enabled)),
            "super_prayer_genesis_key": str(super_prayer_genesis_key or "").strip(),
            "super_prayer_skill_key": str(super_prayer_skill_key or "").strip(),
            "super_prayer_cherry_pie_key": str(super_prayer_cherry_pie_key or "").strip(),
            "super_prayer_smart_walk_enabled": str(bool(super_prayer_smart_walk_enabled)),
            "super_prayer_smart_walk_anchor_x": (
                "" if super_prayer_smart_walk_anchor_pos is None else str(super_prayer_smart_walk_anchor_pos[0])
            ),
            "super_prayer_smart_walk_anchor_y": (
                "" if super_prayer_smart_walk_anchor_pos is None else str(super_prayer_smart_walk_anchor_pos[1])
            ),
            "super_prayer_smart_walk_minimap_x": (
                "" if super_prayer_smart_walk_minimap_region is None else str(super_prayer_smart_walk_minimap_region[0])
            ),
            "super_prayer_smart_walk_minimap_y": (
                "" if super_prayer_smart_walk_minimap_region is None else str(super_prayer_smart_walk_minimap_region[1])
            ),
            "super_prayer_smart_walk_minimap_width": (
                "" if super_prayer_smart_walk_minimap_region is None else str(super_prayer_smart_walk_minimap_region[2])
            ),
            "super_prayer_smart_walk_minimap_height": (
                "" if super_prayer_smart_walk_minimap_region is None else str(super_prayer_smart_walk_minimap_region[3])
            ),
            "super_prayer_smart_walk_boundary_tolerance": str(
                max(1.0, min(50.0, float(super_prayer_smart_walk_boundary_tolerance)))
            ),
            "super_prayer_smart_walk_min_minutes": str(
                max(1, min(1440, int(super_prayer_smart_walk_min_minutes)))
            ),
            "super_prayer_smart_walk_max_minutes": str(
                max(
                    max(1, min(1440, int(super_prayer_smart_walk_min_minutes))),
                    min(1440, int(super_prayer_smart_walk_max_minutes)),
                )
            ),
            "super_prayer_smart_walk_jump_key": str(super_prayer_smart_walk_jump_key or "Alt").strip() or "Alt",
            "super_prayer_verification_enabled": str(bool(super_prayer_verification_enabled)),
            "bark_server_url": str(bark_server_url or "").strip(),
            "bark_device_key": str(bark_device_key or "").strip(),
            "heal_skill_key": heal_skill_key,
            "teleport_skill_key": teleport_skill_key,
            "follow_heal_anchor_x": anchor_x,
            "follow_heal_anchor_y": anchor_y,
            "follow_heal_minimap_x": region_x,
            "follow_heal_minimap_y": region_y,
            "follow_heal_minimap_width": region_w,
            "follow_heal_minimap_height": region_h,
            "follow_heal_boundary_tolerance": str(follow_heal_boundary_tolerance),
            "follow_heal_return_strategy": (
                follow_heal_return_strategy
                if follow_heal_return_strategy in {"walk", "teleport", "left_right"}
                else "walk"
            ),
            "sit_chair_enabled": str(sit_chair_enabled),
            "chair_key": chair_key,
            "random_behavior_enabled": str(random_behavior_enabled),
            "random_behavior_value": str(random_behavior_value),
            "movement_mode": movement_mode,
            "smart_walk_anchor_x": smart_anchor_x,
            "smart_walk_anchor_y": smart_anchor_y,
            "smart_walk_minimap_x": smart_region_x,
            "smart_walk_minimap_y": smart_region_y,
            "smart_walk_minimap_width": smart_region_w,
            "smart_walk_minimap_height": smart_region_h,
            "smart_walk_boundary_tolerance": str(
                max(1.0, min(50.0, float(smart_walk_boundary_tolerance)))
            ),
            "smart_walk_min_minutes": str(max(1, min(1440, int(smart_walk_min_minutes)))),
            "smart_walk_max_minutes": str(max(1, min(1440, int(smart_walk_max_minutes)))),
            "pre_skill_move_mode": pre_skill_move_mode,
            "auto_accept_party_invite": str(auto_accept_party_invite),
            "temple_function": temple_function,
            "lounge_move_min_minutes": str(lounge_move_min_minutes),
            "lounge_move_max_minutes": str(lounge_move_max_minutes),
            "character_name": character_name,
            "rope_party_team_id": str(rope_party_team_id),
            "rope_party_is_leader": str(rope_party_is_leader),
            "rope_party_invite_role_names": json.dumps(rope_party_invite_role_names or [], ensure_ascii=False),
            "manual_portal_x": "" if manual_portal_pos is None else str(manual_portal_pos[0]),
            "manual_portal_y": "" if manual_portal_pos is None else str(manual_portal_pos[1]),
            "portal_width_threshold": str(self._clamp_portal_width_threshold(portal_width_threshold)),
            "monitor_display_mode": monitor_display_mode,
            "monitor_safe_zone": (
                json.dumps(monitor_safe_zone, ensure_ascii=False)
                if monitor_safe_zone is not None
                else ""
            ),
        }
        
        # 保存每个 buff 配置
        for i, buff in enumerate(buffs):
            section = f"Buff{i+1}"
            self.config[section] = {
                "enabled": str(getattr(buff, 'enabled', False)),
                "key": str(getattr(buff, 'key', '')),
                "duration": str(getattr(buff, 'duration', 0))
            }
        
        # 写入文件
        try:
            parent = os.path.dirname(os.path.abspath(self.config_path))
            os.makedirs(parent, exist_ok=True)
            with open(self.config_path, 'w', encoding='utf-8') as f:
                self.config.write(f)
            print(f"✅ 设置已保存到 {self.config_path}")
            return True
        except Exception as e:
            print(f"❌ 保存设置失败: {e}")
            return False
    
    def load_settings(self) -> Optional[dict]:
        """
        从 INI 文件加载设置
        
        Returns:
            设置字典，如果文件不存在或读取失败返回 None
        """
        load_path = self.config_path
        if (
            not os.path.exists(load_path)
            and os.name == "nt"
            and os.path.exists(self.legacy_config_path)
        ):
            load_path = self.legacy_config_path
        if not os.path.exists(load_path):
            print(f"配置文件不存在: {self.config_path}")
            return None
        
        try:
            self.config.read(load_path, encoding='utf-8')
            
            return_to_market = self.config.getboolean("General", "return_to_market", fallback=True)
            mode = self.config.get(
                "General",
                "mode",
                fallback=("dead" if return_to_market else "live"),
            )
            if mode not in {"dead", "live", "follow_heal", "monitor", "temple", "taunt", "super_prayer"}:
                mode = "dead" if return_to_market else "live"
            settings = {
                "mode": mode,
                "return_to_market": mode == "dead",
                "jump_key": self.config.get("General", "jump_key", fallback="Alt"),
                "taunt_map_name": self.config.get("General", "taunt_map_name", fallback=""),
                "taunt_platform_id": self.config.get("General", "taunt_platform_id", fallback=""),
                "taunt_jump_key": self.config.get("General", "taunt_jump_key", fallback="Alt"),
                "taunt_skill_key": self.config.get("General", "taunt_skill_key", fallback=""),
                "taunt_verification_enabled": self.config.getboolean(
                    "General", "taunt_verification_enabled", fallback=False),
                "heal_skill_key": self.config.get("General", "heal_skill_key", fallback=""),
                "super_prayer_genesis_key": self.config.get("General", "super_prayer_genesis_key", fallback=""),
                "super_prayer_skill_key": self.config.get("General", "super_prayer_skill_key", fallback=""),
                "super_prayer_cherry_pie_key": self.config.get("General", "super_prayer_cherry_pie_key", fallback=""),
                "super_prayer_smart_walk_enabled": self.config.getboolean(
                    "General", "super_prayer_smart_walk_enabled", fallback=False
                ),
                "super_prayer_smart_walk_anchor_pos": self._load_optional_pair(
                    "super_prayer_smart_walk_anchor_x",
                    "super_prayer_smart_walk_anchor_y",
                ),
                "super_prayer_smart_walk_minimap_region": self._load_optional_rect(
                    "super_prayer_smart_walk_minimap_x",
                    "super_prayer_smart_walk_minimap_y",
                    "super_prayer_smart_walk_minimap_width",
                    "super_prayer_smart_walk_minimap_height",
                ),
                "super_prayer_smart_walk_boundary_tolerance": self._load_clamped_float(
                    "super_prayer_smart_walk_boundary_tolerance", 6.0, 1.0, 50.0
                ),
                "super_prayer_smart_walk_min_minutes": self._load_clamped_int(
                    "super_prayer_smart_walk_min_minutes", 15, 1, 1440
                ),
                "super_prayer_smart_walk_max_minutes": self._load_clamped_int(
                    "super_prayer_smart_walk_max_minutes", 30, 1, 1440
                ),
                "super_prayer_smart_walk_jump_key": self.config.get(
                    "General", "super_prayer_smart_walk_jump_key", fallback="Alt"
                ),
                "super_prayer_verification_enabled": self.config.getboolean(
                    "General", "super_prayer_verification_enabled", fallback=False
                ),
                "bark_server_url": self.config.get(
                    "General", "bark_server_url", fallback=""
                ),
                "bark_device_key": self.config.get(
                    "General", "bark_device_key", fallback=""
                ),
                "teleport_skill_key": self.config.get("General", "teleport_skill_key", fallback=""),
                "follow_heal_anchor_pos": self._load_optional_pair(
                    "follow_heal_anchor_x",
                    "follow_heal_anchor_y",
                ),
                "follow_heal_minimap_region": self._load_optional_rect(
                    "follow_heal_minimap_x",
                    "follow_heal_minimap_y",
                    "follow_heal_minimap_width",
                    "follow_heal_minimap_height",
                ),
                "follow_heal_boundary_tolerance": self._load_follow_heal_boundary_tolerance(),
                "follow_heal_return_strategy": self.config.get(
                    "General", "follow_heal_return_strategy", fallback="walk"
                ),
                "sit_chair_enabled": self.config.getboolean("General", "sit_chair_enabled", fallback=False),
                "chair_key": self.config.get("General", "chair_key", fallback="="),
                "random_behavior_enabled": self.config.getboolean("General", "random_behavior_enabled", fallback=True),
                "random_behavior_value": self.config.getint("General", "random_behavior_value", fallback=20),
                "movement_mode": self.config.get("General", "movement_mode", fallback="none"),
                "smart_walk_anchor_pos": self._load_optional_pair(
                    "smart_walk_anchor_x",
                    "smart_walk_anchor_y",
                ),
                "smart_walk_minimap_region": self._load_optional_rect(
                    "smart_walk_minimap_x",
                    "smart_walk_minimap_y",
                    "smart_walk_minimap_width",
                    "smart_walk_minimap_height",
                ),
                "smart_walk_boundary_tolerance": self._load_clamped_float(
                    "smart_walk_boundary_tolerance", 6.0, 1.0, 50.0
                ),
                "smart_walk_min_minutes": self._load_clamped_int(
                    "smart_walk_min_minutes", 15, 1, 1440
                ),
                "smart_walk_max_minutes": self._load_clamped_int(
                    "smart_walk_max_minutes", 30, 1, 1440
                ),
                "pre_skill_move_mode": self.config.get("General", "pre_skill_move_mode", fallback="right_only"),
                "auto_accept_party_invite": self.config.getboolean(
                    "General", "auto_accept_party_invite", fallback=False
                ),
                "temple_function": self.config.get("General", "temple_function", fallback="rope_party"),
                "lounge_move_min_minutes": self.config.getint("General", "lounge_move_min_minutes", fallback=15),
                "lounge_move_max_minutes": self.config.getint("General", "lounge_move_max_minutes", fallback=30),
                "character_name": self.config.get("General", "character_name", fallback=""),
                "rope_party_team_id": self.config.getint("General", "rope_party_team_id", fallback=0),
                "rope_party_is_leader": self.config.getboolean("General", "rope_party_is_leader", fallback=False),
                "rope_party_invite_role_names": self._load_json_list("rope_party_invite_role_names"),
                "manual_portal_pos": self._load_manual_portal_pos(),
                "portal_width_threshold": self._load_portal_width_threshold(),
                "monitor_display_mode": self.config.get(
                    "General",
                    "monitor_display_mode",
                    fallback="minimap_with_annotations",
                ),
                "monitor_safe_zone": self._load_monitor_safe_zone(),
                "buffs": []
            }
            
            timing_settings = self.config["General"] if self.config.has_section("General") else {}
            for prefix, (minimum, maximum) in load_taunt_timing_ranges(timing_settings).items():
                low_key, high_key = f"taunt_{prefix}_min_ms", f"taunt_{prefix}_max_ms"
                settings[low_key], settings[high_key] = minimum, maximum
            settings["taunt_timing_version"] = TAUNT_TIMING_VERSION

            sections = []
            for section in self.config.sections():
                match = re.fullmatch(r"Buff(\d+)", section, re.IGNORECASE)
                if match:
                    sections.append((int(match.group(1)), section))
            sections.sort()

            # 兼容旧版固定六槽配置：保留实际配置过的附加槽，
            # 但把尾部全空槽折叠回默认三个。
            slot_count = DEFAULT_BUFF_SLOT_COUNT
            for number, section in sections:
                if number > MAX_BUFF_SLOT_COUNT:
                    continue
                enabled = self.config.getboolean(section, "enabled", fallback=False)
                key = self.config.get(section, "key", fallback="").strip()
                duration = self.config.getfloat(section, "duration", fallback=0)
                if number <= DEFAULT_BUFF_SLOT_COUNT or enabled:
                    slot_count = max(slot_count, number)

            for i in range(slot_count):
                section = f"Buff{i + 1}"
                if self.config.has_section(section):
                    buff_config = {
                        "enabled": self.config.getboolean(section, "enabled", fallback=False),
                        "key": self.config.get(section, "key", fallback=""),
                        "duration": self.config.getfloat(section, "duration", fallback=0)
                    }
                    settings["buffs"].append(buff_config)
                else:
                    settings["buffs"].append({"enabled": False, "key": "", "duration": 0})
            
            print(f"✅ 设置已从 {load_path} 加载")
            return settings
            
        except Exception as e:
            print(f"❌ 加载设置失败: {e}")
            return None

    def _load_manual_portal_pos(self):
        return self._load_optional_pair("manual_portal_x", "manual_portal_y")

    def _load_monitor_safe_zone(self):
        raw = self.config.get("General", "monitor_safe_zone", fallback="").strip()
        if not raw:
            return None
        try:
            value = json.loads(raw)
            return value if isinstance(value, dict) else None
        except ValueError:
            return None

    def _load_json_list(self, key: str):
        raw = self.config.get("General", key, fallback="[]").strip()
        try:
            value = json.loads(raw)
            return [str(item) for item in value] if isinstance(value, list) else []
        except ValueError:
            return []

    def _load_follow_heal_boundary_tolerance(self):
        value = self.config.getfloat(
            "General",
            "follow_heal_boundary_tolerance",
            fallback=6.0,
        )
        return max(1.0, min(50.0, value))

    def _load_portal_width_threshold(self):
        try:
            value = self.config.getfloat(
                "General",
                "portal_width_threshold",
                fallback=DEFAULT_PORTAL_WIDTH_THRESHOLD,
            )
        except ValueError:
            value = DEFAULT_PORTAL_WIDTH_THRESHOLD
        return self._clamp_portal_width_threshold(value)

    def _load_clamped_float(
        self,
        key: str,
        fallback: float,
        minimum: float,
        maximum: float,
    ) -> float:
        try:
            value = self.config.getfloat("General", key, fallback=fallback)
        except ValueError:
            value = fallback
        return max(minimum, min(maximum, value))

    def _load_clamped_int(
        self,
        key: str,
        fallback: int,
        minimum: int,
        maximum: int,
    ) -> int:
        try:
            value = self.config.getint("General", key, fallback=fallback)
        except ValueError:
            value = fallback
        return max(minimum, min(maximum, value))

    @staticmethod
    def _clamp_portal_width_threshold(value: float) -> float:
        try:
            numeric = float(value)
        except (TypeError, ValueError):
            numeric = DEFAULT_PORTAL_WIDTH_THRESHOLD
        return max(0.5, min(20.0, numeric))

    def _load_optional_pair(self, x_key: str, y_key: str):
        x = self.config.get("General", x_key, fallback="").strip()
        y = self.config.get("General", y_key, fallback="").strip()
        if not x or not y:
            return None
        try:
            return (int(x), int(y))
        except ValueError:
            return None

    def _load_optional_rect(self, x_key: str, y_key: str, w_key: str, h_key: str):
        x = self.config.get("General", x_key, fallback="").strip()
        y = self.config.get("General", y_key, fallback="").strip()
        w = self.config.get("General", w_key, fallback="").strip()
        h = self.config.get("General", h_key, fallback="").strip()
        if not x or not y or not w or not h:
            return None
        try:
            rect = (int(x), int(y), int(w), int(h))
            if rect[2] <= 0 or rect[3] <= 0:
                return None
            return rect
        except ValueError:
            return None
