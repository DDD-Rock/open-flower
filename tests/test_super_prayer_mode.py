"""超级祈祷模式单元测试：ROI 层数解析、状态机流转、拟人按键与设置持久化。"""

import os
import random
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from detection.super_prayer_stack_recognizer import (
    StackRecognitionResult,
    SuperPrayerStackRecognizer,
)
from ui.super_prayer_panel import SuperPrayerPanel
from utils.account_manager import AccountManager
from utils.settings_manager import SettingsManager
from workers.super_prayer_worker import SuperPrayerWorker


class FakeKeyboard:
    def __init__(self, clock):
        self.clock = clock
        self.events = []

    def press(self, key):
        self.events.append(("press", key, self.clock.now))

    def release(self, key):
        self.events.append(("release", key, self.clock.now))


class FakeClock:
    def __init__(self, start=1000.0):
        self.now = start

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class FakeCapture:
    def __init__(self):
        self.frames = 0

    def capture(self):
        self.frames += 1
        return f"frame-{self.frames}"


class SequenceRecognizer:
    is_available = True

    def __init__(self, sequence):
        self.sequence = list(sequence)
        self.calls = 0

    def recognize(self, _frame):
        index = min(self.calls, len(self.sequence) - 1)
        self.calls += 1
        stacks, confidence = self.sequence[index]
        return StackRecognitionResult(stacks=stacks, confidence=confidence)

    def close(self):
        pass


class SuperPrayerModeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_parse_ocr_payload_handles_digits_empty_and_out_of_range(self):
        self.assertEqual(
            SuperPrayerStackRecognizer.parse_ocr_payload(
                {"code": 100, "data": [{"text": "21", "score": 0.99}]}
            ),
            (21, 0.99, "21"),
        )
        self.assertEqual(
            SuperPrayerStackRecognizer.parse_ocr_payload(
                {"code": 100, "data": [{"text": "300", "score": 0.98}]}
            ),
            (300, 0.98, "300"),
        )
        self.assertEqual(
            SuperPrayerStackRecognizer.parse_ocr_payload(
                {"code": 101, "data": "No text found in image."}
            ),
            (None, 0.0, ""),
        )
        self.assertEqual(
            SuperPrayerStackRecognizer.parse_ocr_payload(
                {"code": 100, "data": [{"text": "999", "score": 0.99}]}
            ),
            (None, 0.0, ""),
        )
        self.assertEqual(
            SuperPrayerStackRecognizer.parse_ocr_payload(
                {"code": 100, "data": [{"text": "10", "score": 0.30}]}
            ),
            (None, 0.0, ""),
        )

    def test_key_validation_rejects_empty_same_or_arrow_keys(self):
        with self.assertRaises(ValueError):
            SuperPrayerWorker.validate_keys("", "f")
        with self.assertRaises(ValueError):
            SuperPrayerWorker.validate_keys("a", "")
        with self.assertRaises(ValueError):
            SuperPrayerWorker.validate_keys("a", "A")
        with self.assertRaises(ValueError):
            SuperPrayerWorker.validate_keys("left", "f")
        g_key, p_key = SuperPrayerWorker.validate_keys("q", "w")
        self.assertEqual((g_key, p_key), ("q", "w"))

    def test_humanized_timing_is_variable_and_within_bounds(self):
        worker = SuperPrayerWorker(
            hwnd=1,
            genesis_key="q",
            super_prayer_key="w",
            keyboard=FakeKeyboard(FakeClock()),
            rng=random.Random(42),
            smart_walk_enabled=False,
        )
        holds = [
            worker.sample_human_seconds(worker.GENESIS_HOLD_RANGE) for _ in range(20)
        ]
        intervals = [
            worker.sample_human_seconds(worker.GENESIS_INTERVAL_RANGE)
            for _ in range(20)
        ]
        self.assertGreater(len(set(round(x, 4) for x in holds)), 5)
        self.assertGreater(len(set(round(x, 4) for x in intervals)), 5)
        self.assertTrue(all(0.065 <= x <= 0.145 for x in holds))
        self.assertTrue(all(0.85 <= x <= 1.45 for x in intervals))

    def test_state_machine_stack_cast_clear_restack_and_wait_280s(self):
        clock = FakeClock(1000.0)
        keyboard = FakeKeyboard(clock)
        capture = FakeCapture()
        # Sequence:
        # 1. None (empty) -> casts genesis
        # 2. 300 (0.99) -> first time full -> immediately casts super prayer & starts 280s timer
        # 3. None (cleared!) -> immediately resumes stacking
        # 4. 150 -> casts genesis
        # 5. 300 (0.99) -> full again while timer still has ~275s -> stops genesis & waits
        # 6. 300 (0.99) at t+280 -> timer due -> casts super prayer again!
        recognizer = SequenceRecognizer(
            [
                (None, 0.0),
                (300, 0.99),
                (None, 0.0),
                (150, 0.99),
                (300, 0.99),
                (300, 0.99),
            ]
        )
        worker = SuperPrayerWorker(
            hwnd=1,
            genesis_key="q",
            super_prayer_key="w",
            capture_factory=lambda _hwnd: capture,
            recognizer=recognizer,
            keyboard=keyboard,
            clock=clock,
            sleep_fn=clock.advance,
            focus_checker=lambda: True,
            rng=random.Random(7),
            super_prayer_interval=280.0,
            smart_walk_enabled=False,
        )

        # Step 1: empty -> press genesis 'q'
        worker.step(capture, recognizer)
        pressed_keys = [ev[1] for ev in keyboard.events if ev[0] == "press"]
        self.assertEqual(pressed_keys, ["q"])
        self.assertEqual(worker._phase, worker.PHASE_STACKING)

        # Step 2: stacks reach 300 -> immediately cast super prayer 'w'
        clock.advance(0.5)
        worker.step(capture, recognizer)
        pressed_keys = [ev[1] for ev in keyboard.events if ev[0] == "press"]
        self.assertEqual(pressed_keys, ["q", "w"])
        self.assertEqual(worker._phase, worker.PHASE_WAITING_CLEAR)
        first_due = worker._next_super_prayer_at
        self.assertIsNotNone(first_due)

        # Step 3: stacks disappear (None) -> immediately transition back to stacking
        clock.advance(1.0)
        worker.step(capture, recognizer)
        self.assertEqual(worker._phase, worker.PHASE_STACKING)

        # Step 4: stacks=150 -> cast genesis 'q'
        clock.advance(0.5)
        worker.step(capture, recognizer)
        pressed_keys = [ev[1] for ev in keyboard.events if ev[0] == "press"]
        self.assertEqual(pressed_keys, ["q", "w", "q"])

        # Step 5: stacks=300 before 280s timer -> stop casting, enter waiting_timer
        clock.advance(0.5)
        worker.step(capture, recognizer)
        self.assertEqual(worker._phase, worker.PHASE_WAITING_TIMER)
        pressed_before_wait = list(keyboard.events)

        # Advance 100s (still < 280s) -> must NOT press genesis or super prayer
        clock.advance(100.0)
        worker.step(capture, recognizer)
        self.assertEqual(keyboard.events, pressed_before_wait)
        self.assertEqual(worker._phase, worker.PHASE_WAITING_TIMER)

        # Advance past 280s due time -> cast super prayer 'w'
        clock.now = first_due + 0.1
        worker.step(capture, recognizer)
        pressed_keys = [ev[1] for ev in keyboard.events if ev[0] == "press"]
        self.assertEqual(pressed_keys, ["q", "w", "q", "w"])
        self.assertEqual(worker._phase, worker.PHASE_WAITING_CLEAR)

    def test_settings_persistence_and_panel_restore(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = str(Path(temp_dir) / "settings.ini")
            manager = SettingsManager(config_path=path)
            ok = manager.save_settings(
                buffs=[],
                mode="super_prayer",
                super_prayer_genesis_key="Q",
                super_prayer_skill_key="W",
            )
            self.assertTrue(ok)
            loaded = manager.load_settings()
            self.assertEqual(loaded["mode"], "super_prayer")
            self.assertEqual(loaded["super_prayer_genesis_key"], "Q")
            self.assertEqual(loaded["super_prayer_skill_key"], "W")

            panel = SuperPrayerPanel()
            panel.restore_settings(loaded)
            self.assertEqual(panel.genesis_key, "Q")
            self.assertEqual(panel.super_prayer_key, "W")
            self.assertEqual(panel.genesis_button.text(), "Q")
            self.assertEqual(panel.super_prayer_button.text(), "W")

    def test_account_manager_registers_super_prayer_mode(self):
        self.assertIn("super_prayer", AccountManager.ALL_CLIENT_MODES)

    def test_roi_adapts_to_16_9_and_16_10_resolutions(self):
        from detection.super_prayer_stack_recognizer import (
            ROI_16_9_NORM,
            ROI_16_10_NORM,
        )

        self.assertEqual(
            SuperPrayerStackRecognizer.resolve_roi_norm(1920, 1080), ROI_16_9_NORM
        )
        self.assertEqual(
            SuperPrayerStackRecognizer.resolve_roi_norm(1280, 720), ROI_16_9_NORM
        )
        self.assertEqual(
            SuperPrayerStackRecognizer.resolve_roi_norm(1920, 1200), ROI_16_10_NORM
        )
        self.assertEqual(
            SuperPrayerStackRecognizer.resolve_roi_norm(1024, 636), ROI_16_10_NORM
        )

    def test_parse_hp_mp_payload_handles_order_and_validation(self):
        parsed = SuperPrayerStackRecognizer.parse_hp_mp_payload(
            {
                "code": 100,
                "data": [
                    {"text": "MP[10364/13485]", "score": 0.99, "box": [[300, 0]]},
                    {"text": "HP[2453/2638]", "score": 0.98, "box": [[20, 0]]},
                ],
            }
        )
        self.assertEqual((parsed.hp_current, parsed.hp_max), (2453, 2638))
        self.assertEqual((parsed.mp_current, parsed.mp_max), (10364, 13485))

        # Fallback by left X when HP/MP label prefix is missing
        fallback = SuperPrayerStackRecognizer.parse_hp_mp_payload(
            {
                "code": 100,
                "data": [
                    {"text": "[12024/13485]", "score": 0.95, "box": [[320, 0]]},
                    {"text": "[2473/2638]", "score": 0.96, "box": [[30, 0]]},
                ],
            }
        )
        self.assertEqual((fallback.hp_current, fallback.hp_max), (2473, 2638))
        self.assertEqual((fallback.mp_current, fallback.mp_max), (12024, 13485))

    def test_worker_polls_vitals_once_per_second(self):
        from detection.super_prayer_stack_recognizer import VitalsRecognitionResult

        clock = FakeClock(2000.0)
        keyboard = FakeKeyboard(clock)
        capture = FakeCapture()

        class VitalsRecognizer(SequenceRecognizer):
            def __init__(self):
                super().__init__([(10, 0.99)])
                self.vitals_calls = 0

            def recognize_hp_mp(self, _frame):
                self.vitals_calls += 1
                return VitalsRecognitionResult(
                    hp_current=2450, hp_max=2638, mp_current=10300, mp_max=13485
                )

        recognizer = VitalsRecognizer()
        worker = SuperPrayerWorker(
            hwnd=1,
            genesis_key="q",
            super_prayer_key="w",
            capture_factory=lambda _hwnd: capture,
            recognizer=recognizer,
            keyboard=keyboard,
            clock=clock,
            sleep_fn=clock.advance,
            focus_checker=lambda: True,
            rng=random.Random(1),
            smart_walk_enabled=False,
        )
        received = []
        worker.vitals_update.connect(received.append)

        worker.step(capture, recognizer)
        self.assertEqual(recognizer.vitals_calls, 1)
        self.assertEqual(len(received), 1)
        self.assertEqual((received[0].hp_current, received[0].hp_max), (2450, 2638))

        # 0.5s later: should NOT re-poll HP/MP yet
        clock.advance(0.5)
        worker.step(capture, recognizer)
        self.assertEqual(recognizer.vitals_calls, 1)

        # +0.6s later (total 1.1s): should poll HP/MP again
        clock.advance(0.6)
        worker.step(capture, recognizer)
        self.assertEqual(recognizer.vitals_calls, 2)

    def test_super_prayer_smart_walk_module_is_independent_and_respects_boundary(self):
        from utils.super_prayer_smart_walk import (
            SuperPrayerSmartWalkController,
            super_prayer_smart_walk_can_continue,
            super_prayer_smart_walk_direction,
        )

        source = (
            Path(__file__).resolve().parents[1]
            / "utils"
            / "super_prayer_smart_walk.py"
        ).read_text(encoding="utf-8")
        self.assertNotIn("utils.smart_walk", source)

        self.assertEqual(super_prayer_smart_walk_direction(40, 50), "right")
        self.assertEqual(super_prayer_smart_walk_direction(60, 50), "left")
        self.assertTrue(super_prayer_smart_walk_can_continue("right", 52, 50, 6))
        self.assertFalse(super_prayer_smart_walk_can_continue("right", 56, 50, 6))
        self.assertTrue(super_prayer_smart_walk_can_continue("left", 48, 50, 6))
        self.assertFalse(super_prayer_smart_walk_can_continue("left", 44, 50, 6))

        clock = FakeClock(3000.0)
        actions = []

        class FakeHumanInput:
            def __init__(self):
                self.keyboard = FakeKeyboard(clock)

            def move_left(self):
                actions.append("move_left")

            def move_right(self):
                actions.append("move_right")

            def stop_move(self):
                actions.append("stop_move")

        class FakeMinimap:
            def __init__(self):
                self.positions = [(45, 20), (50, 20), (56, 20)]
                self.idx = 0

            def find_player_position_once(self):
                pos = self.positions[min(self.idx, len(self.positions) - 1)]
                self.idx += 1
                return pos

        controller = SuperPrayerSmartWalkController(
            hwnd=1,
            anchor_pos=(50, 20),
            minimap_region=(0, 0, 100, 100),
            boundary_tolerance=6.0,
            min_minutes=10,
            max_minutes=10,
            jump_key="alt",
            minimap_monitor=FakeMinimap(),
            human_input=FakeHumanInput(),
            focus_checker=lambda: True,
            is_running=lambda: True,
            clock=clock,
            sleep_fn=clock.advance,
            rng=random.Random(1),
        )
        deadline = controller.schedule_next(clock())
        self.assertEqual(deadline, 3600.0)
        self.assertFalse(controller.is_due(3599.0))
        self.assertTrue(controller.is_due(3600.0))

        controller.perform()
        self.assertEqual(actions[0], "move_right")
        self.assertEqual(actions[-1], "stop_move")

        # When player dot is missing/occluded, must pick a random direction and complete walk without jumping
        class MissingMinimap:
            last_player_detection_summary = "occluded"

            def find_player_position_once(self):
                return None

        missing_actions = []

        class TrackingMissingInput:
            def __init__(self):
                self.keyboard = FakeKeyboard(clock)

            def move_left(self):
                missing_actions.append("move_left")

            def move_right(self):
                missing_actions.append("move_right")

            def stop_move(self):
                missing_actions.append("stop_move")

        missing_input = TrackingMissingInput()
        no_jump_controller = SuperPrayerSmartWalkController(
            hwnd=1,
            anchor_pos=(50, 20),
            minimap_region=(0, 0, 100, 100),
            boundary_tolerance=6.0,
            min_minutes=10,
            max_minutes=10,
            jump_key="alt",
            minimap_monitor=MissingMinimap(),
            human_input=missing_input,
            focus_checker=lambda: True,
            is_running=lambda: True,
            clock=clock,
            sleep_fn=clock.advance,
            rng=random.Random(1),
        )
        no_jump_controller.perform()
        self.assertEqual(missing_input.keyboard.events, [])
        self.assertIn(missing_actions[0], ("move_left", "move_right"))
        self.assertEqual(missing_actions[-1], "stop_move")

    def test_super_prayer_smart_walk_settings_are_isolated_from_live_flower(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = str(Path(temp_dir) / "settings.ini")
            manager = SettingsManager(config_path=path)
            manager.save_settings(
                buffs=[],
                mode="super_prayer",
                smart_walk_anchor_pos=(10, 20),
                smart_walk_minimap_region=(1, 2, 3, 4),
                smart_walk_min_minutes=5,
                smart_walk_max_minutes=10,
                super_prayer_genesis_key="Q",
                super_prayer_skill_key="W",
                super_prayer_smart_walk_enabled=True,
                super_prayer_smart_walk_anchor_pos=(88, 33),
                super_prayer_smart_walk_minimap_region=(10, 20, 120, 80),
                super_prayer_smart_walk_boundary_tolerance=8.5,
                super_prayer_smart_walk_min_minutes=12,
                super_prayer_smart_walk_max_minutes=25,
                super_prayer_smart_walk_jump_key="Space",
            )
            loaded = manager.load_settings()
            self.assertEqual(loaded["smart_walk_anchor_pos"], (10, 20))
            self.assertTrue(loaded["super_prayer_smart_walk_enabled"])
            self.assertEqual(loaded["super_prayer_smart_walk_anchor_pos"], (88, 33))
            self.assertEqual(
                loaded["super_prayer_smart_walk_minimap_region"], (10, 20, 120, 80)
            )
            self.assertEqual(loaded["super_prayer_smart_walk_boundary_tolerance"], 8.5)
            self.assertEqual(loaded["super_prayer_smart_walk_min_minutes"], 12)
            self.assertEqual(loaded["super_prayer_smart_walk_max_minutes"], 25)
            self.assertEqual(loaded["super_prayer_smart_walk_jump_key"], "Space")

            panel = SuperPrayerPanel()
            panel.restore_settings(loaded)
            opts = panel.worker_options()
            self.assertTrue(opts["smart_walk_enabled"])
            self.assertEqual(opts["smart_walk_anchor_pos"], (88, 33))
            self.assertEqual(opts["smart_walk_jump_key"], "Space")
            self.assertEqual(opts["smart_walk_min_minutes"], 12)
            self.assertEqual(opts["smart_walk_max_minutes"], 25)

            with self.assertRaises(ValueError):
                SuperPrayerWorker(
                    hwnd=1,
                    genesis_key="Q",
                    super_prayer_key="W",
                    smart_walk_enabled=True,
                    smart_walk_anchor_pos=None,
                    smart_walk_minimap_region=None,
                )

    def test_optional_buffs_wait_2s_during_genesis_and_cast_immediately_at_300(self):
        from models.buff_config import BuffConfig

        # Key conflict rejected
        with self.assertRaises(ValueError):
            SuperPrayerWorker(
                hwnd=1,
                genesis_key="q",
                super_prayer_key="w",
                buffs=[BuffConfig(True, "q", 60)],
            )

        # Case 1: during Genesis stacking -> wait 2.0s recovery before casting BUFF
        clock = FakeClock(4000.0)
        sleeps = []

        def record_sleep(seconds):
            sleeps.append(seconds)
            clock.advance(seconds)

        keyboard = FakeKeyboard(clock)
        capture = FakeCapture()
        recognizer = SequenceRecognizer([(50, 0.99), (50, 0.99)])
        worker = SuperPrayerWorker(
            hwnd=1,
            genesis_key="q",
            super_prayer_key="w",
            capture_factory=lambda _hwnd: capture,
            recognizer=recognizer,
            keyboard=keyboard,
            clock=clock,
            sleep_fn=record_sleep,
            focus_checker=lambda: True,
            rng=random.Random(3),
            buffs=[BuffConfig(True, "e", 120)],
            smart_walk_enabled=False,
        )
        # First schedule BUFF to be due slightly after first Genesis cast
        worker.buff_next_cast["e"] = 4000.5
        worker.step(capture, recognizer)  # casts Genesis 'q'
        self.assertEqual([ev[1] for ev in keyboard.events if ev[0] == "press"], ["q"])
        self.assertIsNotNone(worker._last_genesis_cast_at)

        # Advance to BUFF due time during PHASE_STACKING
        sleeps.clear()
        clock.now = 4000.6
        worker.step(capture, recognizer)
        self.assertIn(2.0, sleeps)
        pressed = [ev[1] for ev in keyboard.events if ev[0] == "press"]
        self.assertEqual(pressed, ["q", "e", "e"])
        self.assertGreater(worker.buff_next_cast["e"], 4100.0)

        # Case 2: at 300 stacks in PHASE_WAITING_TIMER -> NO 2.0s wait
        sleeps.clear()
        worker._phase = worker.PHASE_WAITING_TIMER
        worker._next_super_prayer_at = clock.now + 200.0
        worker.buff_next_cast["e"] = clock.now - 1.0
        worker.step(capture, recognizer)
        self.assertNotIn(2.0, sleeps)
        pressed = [ev[1] for ev in keyboard.events if ev[0] == "press"]
        self.assertEqual(pressed, ["q", "e", "e", "e", "e"])

    def test_verification_suspect_stops_super_prayer_worker_and_persists_flag(self):
        from workers.taunt_verification_watch import TauntVerificationState

        class SuspectedWatch:
            def snapshot(self):
                return TauntVerificationState(ready=True, candidate=True, kind="透明图形")

            def is_notifying(self):
                return False

        clock = FakeClock(5000.0)
        keyboard = FakeKeyboard(clock)
        capture = FakeCapture()
        recognizer = SequenceRecognizer([(20, 0.99)])
        logs = []
        worker = SuperPrayerWorker(
            hwnd=1,
            genesis_key="q",
            super_prayer_key="w",
            capture_factory=lambda _hwnd: capture,
            recognizer=recognizer,
            keyboard=keyboard,
            clock=clock,
            sleep_fn=clock.advance,
            focus_checker=lambda: True,
            verification_watch=SuspectedWatch(),
            smart_walk_enabled=False,
        )
        worker.log_update.connect(logs.append)
        worker.step(capture, recognizer)
        self.assertTrue(worker._stop_event.is_set())
        self.assertEqual(keyboard.events, [])
        self.assertTrue(any("疑似测谎" in msg for msg in logs))

        with tempfile.TemporaryDirectory() as temp_dir:
            path = str(Path(temp_dir) / "settings.ini")
            manager = SettingsManager(config_path=path)
            manager.save_settings(
                buffs=[],
                mode="super_prayer",
                super_prayer_genesis_key="Q",
                super_prayer_skill_key="W",
                super_prayer_verification_enabled=True,
            )
            loaded = manager.load_settings()
            self.assertTrue(loaded["super_prayer_verification_enabled"])
            panel = SuperPrayerPanel()
            panel.restore_settings(loaded)
            self.assertTrue(panel.verification_checkbox.isChecked())

    def test_smart_walk_is_mandatory_and_fires_every_10s_while_stacking(self):
        # Default smart_walk_enabled=True must block starting without anchor/region
        with self.assertRaises(ValueError):
            SuperPrayerWorker(hwnd=1, genesis_key="q", super_prayer_key="w")

        clock = FakeClock(6000.0)
        keyboard = FakeKeyboard(clock)
        capture = FakeCapture()
        recognizer = SequenceRecognizer([(50, 0.99)])

        class FakeSmartWalkController:
            def __init__(self):
                self.perform_calls = 0
                self.schedule_calls = 0
                self.due = False

            def is_due(self, _now=None):
                return self.due

            def perform(self):
                self.perform_calls += 1

            def schedule_next(self, _now=None):
                self.schedule_calls += 1
                self.due = False

            def stop(self):
                pass

        controller = FakeSmartWalkController()
        worker = SuperPrayerWorker(
            hwnd=1,
            genesis_key="q",
            super_prayer_key="w",
            capture_factory=lambda _hwnd: capture,
            recognizer=recognizer,
            keyboard=keyboard,
            clock=clock,
            sleep_fn=clock.advance,
            focus_checker=lambda: True,
            rng=random.Random(9),
            smart_walk_enabled=True,
            smart_walk_anchor_pos=(50, 20),
            smart_walk_minimap_region=(0, 0, 100, 100),
            smart_walk_controller=controller,
        )

        # First cast at t=6000 -> sets 10s anti-lock timer
        worker.step(capture, recognizer)
        self.assertEqual(controller.perform_calls, 0)
        self.assertIsNotNone(worker._next_genesis_anti_lock_walk_at)

        # At +5s -> still < 10s, should cast Genesis, NOT smart walk
        clock.advance(5.0)
        worker.step(capture, recognizer)
        self.assertEqual(controller.perform_calls, 0)

        # Past +10s -> triggers 10s anti-lock smart walk!
        clock.advance(6.5)
        worker.step(capture, recognizer)
        self.assertEqual(controller.perform_calls, 1)

        # At 300 stacks in PHASE_WAITING_TIMER -> 10s walk does NOT fire, only normal is_due() fires
        worker._phase = worker.PHASE_WAITING_TIMER
        worker._next_super_prayer_at = clock.now + 200.0
        clock.advance(15.0)
        worker.step(capture, recognizer)
        self.assertEqual(controller.perform_calls, 1)

        controller.due = True
        worker.step(capture, recognizer)
        self.assertEqual(controller.perform_calls, 2)
        self.assertEqual(controller.schedule_calls, 1)

    def test_cherry_pie_auto_eat_threshold_burst_and_persistence(self):
        from detection.super_prayer_stack_recognizer import VitalsRecognitionResult

        self.assertEqual(SuperPrayerWorker.cherry_pie_count_needed(10485, 13485), 0)
        self.assertEqual(SuperPrayerWorker.cherry_pie_count_needed(10484, 13485), 1)
        self.assertEqual(SuperPrayerWorker.cherry_pie_count_needed(8485, 13485), 1)
        self.assertEqual(SuperPrayerWorker.cherry_pie_count_needed(8484, 13485), 2)
        self.assertEqual(SuperPrayerWorker.cherry_pie_count_needed(5485, 13485), 3)

        # Reject duplicate cherry pie key
        with self.assertRaises(ValueError):
            SuperPrayerWorker(
                hwnd=1,
                genesis_key="q",
                super_prayer_key="w",
                cherry_pie_key="q",
                smart_walk_enabled=False,
            )

        clock = FakeClock(7000.0)
        keyboard = FakeKeyboard(clock)
        capture = FakeCapture()

        class LowMpRecognizer(SequenceRecognizer):
            def __init__(self):
                super().__init__([(100, 0.99)])
                self.mp_values = [6000, 11000]  # deficit 7485 -> 3 pies; then deficit 2485 -> 0 pies
                self.idx = 0

            def recognize_hp_mp(self, _frame):
                mp = self.mp_values[min(self.idx, len(self.mp_values) - 1)]
                self.idx += 1
                return VitalsRecognitionResult(
                    hp_current=2400, hp_max=2638, mp_current=mp, mp_max=13485
                )

        recognizer = LowMpRecognizer()
        worker = SuperPrayerWorker(
            hwnd=1,
            genesis_key="q",
            super_prayer_key="w",
            cherry_pie_key="f",
            capture_factory=lambda _hwnd: capture,
            recognizer=recognizer,
            keyboard=keyboard,
            clock=clock,
            sleep_fn=clock.advance,
            focus_checker=lambda: True,
            rng=random.Random(11),
            smart_walk_enabled=False,
        )
        worker._next_genesis_at = 9999.0  # isolate cherry pie keypresses

        # First poll: deficit = 7485 > 3000 -> ceil((7485-3000)/2000) = 3 presses of 'f'
        worker.step(capture, recognizer)
        pie_presses = [ev for ev in keyboard.events if ev[0] == "press" and ev[1] == "f"]
        self.assertEqual(len(pie_presses), 3)

        # Second poll 1.1s later: deficit = 2485 <= 3000 -> 0 new presses
        clock.advance(1.1)
        worker.step(capture, recognizer)
        pie_presses = [ev for ev in keyboard.events if ev[0] == "press" and ev[1] == "f"]
        self.assertEqual(len(pie_presses), 3)

        # Persistence round-trip
        with tempfile.TemporaryDirectory() as temp_dir:
            path = str(Path(temp_dir) / "settings.ini")
            manager = SettingsManager(config_path=path)
            manager.save_settings(
                buffs=[],
                mode="super_prayer",
                super_prayer_genesis_key="Shift",
                super_prayer_skill_key="Ctrl",
                super_prayer_cherry_pie_key="Del",
            )
            loaded = manager.load_settings()
            self.assertEqual(loaded["super_prayer_cherry_pie_key"], "Del")
            panel = SuperPrayerPanel()
            panel.restore_settings(loaded)
            self.assertEqual(panel.cherry_pie_key, "Del")
            self.assertEqual(panel.cherry_pie_button.text(), "Del")
            self.assertEqual(panel.worker_options()["cherry_pie_key"], "Del")
            self.assertFalse(hasattr(panel, "key_countdown_badge"))

            # Session-only per-300-stack cherry pie average stats
            panel.update_cherry_pie_stats(4, True)
            self.assertIn("本轮 4 次", panel.cherry_pie_stats_label.text())
            self.assertIn("平均每300层 4.0 次", panel.cherry_pie_stats_label.text())
            panel.update_cherry_pie_stats(2, True)
            self.assertIn("本轮 2 次", panel.cherry_pie_stats_label.text())
            self.assertIn("平均每300层 3.0 次", panel.cherry_pie_stats_label.text())

    def test_direct_bark_push_settings_and_simulation(self):
        import json
        from unittest import mock
        from PyQt6.QtCore import QObject, pyqtSignal
        from ui.modern_main_window import MainWindow
        from utils.bark_notifier import (
            DEFAULT_BARK_SERVER_URL,
            parse_bark_input,
            send_bark_push,
        )

        # URL and bare DeviceKey parsing
        self.assertEqual(
            parse_bark_input("MyKey12345"),
            (DEFAULT_BARK_SERVER_URL, "MyKey12345"),
        )
        self.assertEqual(
            parse_bark_input("https://api.day.app/MyKey12345/"),
            ("https://api.day.app", "MyKey12345"),
        )
        self.assertEqual(
            parse_bark_input("http://106.52.208.129:29687/AbCd1234/"),
            ("http://106.52.208.129:29687", "AbCd1234"),
        )

        # Empty key fails cleanly without network call
        ok, _msg = send_bark_push("", "test")
        self.assertFalse(ok)

        # Mocked HTTP push verifies exact JSON payload
        fake_resp = mock.MagicMock()
        fake_resp.status = 200
        fake_resp.read.return_value = b'{"code":200,"message":"success"}'
        fake_resp.__enter__.return_value = fake_resp
        fake_resp.__exit__.return_value = False
        with mock.patch("urllib.request.urlopen", return_value=fake_resp) as urlopen:
            ok, msg = send_bark_push(
                "AbCd1234",
                "测试推送",
                server_url="http://106.52.208.129:29687",
                level="critical",
                volume=10,
            )
            self.assertTrue(ok, msg)
            req = urlopen.call_args[0][0]
            self.assertEqual(req.full_url, "http://106.52.208.129:29687/push")
            body = json.loads(req.data.decode("utf-8"))
            self.assertEqual(body["device_key"], "AbCd1234")
            self.assertEqual(body["body"], "测试推送")
            self.assertEqual(body["level"], "critical")
            self.assertEqual(body["volume"], 10)

        # Settings persistence round-trip
        with tempfile.TemporaryDirectory() as temp_dir:
            path = str(Path(temp_dir) / "settings.ini")
            manager = SettingsManager(config_path=path)
            manager.save_settings(
                buffs=[],
                mode="super_prayer",
                bark_server_url="http://106.52.208.129:29687",
                bark_device_key="MySecretKey99",
            )
            loaded = manager.load_settings()
            self.assertEqual(loaded["bark_server_url"], "http://106.52.208.129:29687")
            self.assertEqual(loaded["bark_device_key"], "MySecretKey99")

        # MainWindow dispatches direct Bark on confirmed verification & 3 simulate buttons
        class FakeService(QObject):
            confirmed = pyqtSignal(str)
            cleared = pyqtSignal()

            def stop(self):
                pass

            def wait(self, _ms=0):
                pass

            def blocks_taunt(self):
                return False

        window = MainWindow(authorized_modes=AccountManager.ALL_CLIENT_MODES)
        try:
            sent = []
            with mock.patch(
                "ui.modern_main_window.send_bark_push_async",
                side_effect=lambda key, body, **kw: sent.append((key, body, kw.get("server_url"))),
            ):
                # Empty key -> does not send
                window.app_settings_panel.bark_key_input.setText("")
                service = FakeService()
                window._taunt_verification_worker = service
                service.confirmed.connect(window._on_taunt_verification_confirmed)
                service.confirmed.emit("鼠标跟随／寻找透明图形")
                self.assertEqual(sent, [])

                # Configured key -> sends on confirmed and on all 3 simulate buttons
                window.app_settings_panel.bark_key_input.setText("MyKey99999")
                service.confirmed.emit("鼠标跟随／寻找透明图形")
                window._simulate_bark_alert("鼠标跟随／寻找透明图形")
                window._simulate_bark_alert("输入答案")
                window._simulate_bark_alert("符文诅咒")
                self.assertEqual(len(sent), 4)
                self.assertTrue(all(item[0] == "MyKey99999" for item in sent))
                self.assertIn("紫色符文", sent[-1][1])
        finally:
            window._taunt_verification_worker = None
            window.close()


if __name__ == "__main__":
    unittest.main()
