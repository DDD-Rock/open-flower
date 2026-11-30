"""超级祈祷模式：右侧偏上方固定 ROI 层数识别（高性能常驻 RapidOCR 管道）。"""

from __future__ import annotations

import base64
import json
import re
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Tuple

try:
    import cv2
    import numpy as np
except ImportError:
    cv2 = None
    np = None


# 基于游戏客户区归一化坐标 (left, top, right, bottom)
# 实测 6 种游戏分辨率分为两类宽高比，层数位置均非常稳定：
# - 16:9 (ar >= 1.70):  x=[0.954, 0.972], y=[0.192, 0.208]
# - 16:10 (ar < 1.70):  x=[0.958, 0.971], y=[0.224, 0.243]
# 分别使用紧致小块 ROI，兼顾 1~3 位数边距、避开右上角按钮，同时保持极高识别性能。
ROI_16_9_NORM: Tuple[float, float, float, float] = (0.915, 0.165, 0.995, 0.245)
ROI_16_10_NORM: Tuple[float, float, float, float] = (0.915, 0.190, 0.995, 0.275)
DEFAULT_STACK_ROI_NORM: Tuple[float, float, float, float] = ROI_16_10_NORM
WIDE_ASPECT_THRESHOLD = 1.70
HP_MP_ROI_NORM: Tuple[float, float, float, float] = (0.255, 0.915, 0.545, 0.968)
MAX_STACK_VALUE = 300
TARGET_ROI_HEIGHT = 150
TARGET_HP_MP_HEIGHT = 76
_DIGITS_RE = re.compile(r"^\d{1,3}$")
_HP_MP_LABEL_RE = re.compile(
    r"(HP|MP)\s*[\[\(\{]?\s*(\d{1,6})\s*/\s*(\d{1,6})\s*[\]\)\}]?",
    re.IGNORECASE,
)
_PAIR_RE = re.compile(r"[\[\(\{]?\s*(\d{1,6})\s*/\s*(\d{1,6})\s*[\]\)\}]?")


@dataclass(frozen=True)
class StackRecognitionResult:
    """单次层数识别结果。"""

    stacks: Optional[int]
    confidence: float = 0.0
    raw_text: str = ""
    roi_rect: Optional[Tuple[int, int, int, int]] = None


@dataclass(frozen=True)
class VitalsRecognitionResult:
    """单次 HP / MP 识别结果（[当前/最大]）。"""

    hp_current: Optional[int] = None
    hp_max: Optional[int] = None
    mp_current: Optional[int] = None
    mp_max: Optional[int] = None
    confidence: float = 0.0
    roi_rect: Optional[Tuple[int, int, int, int]] = None

    @property
    def hp_ratio(self) -> Optional[float]:
        if self.hp_current is None or not self.hp_max:
            return None
        return self.hp_current / float(self.hp_max)

    @property
    def mp_ratio(self) -> Optional[float]:
        if self.mp_current is None or not self.mp_max:
            return None
        return self.mp_current / float(self.mp_max)


class SuperPrayerStackRecognizer:
    """只裁剪固定小块 ROI 并复用常驻 RapidOCR 进程识别层数（1~300 或空）。"""

    def __init__(
        self,
        engine_directory: Optional[str] = None,
        roi_norm: Optional[Tuple[float, float, float, float]] = None,
        min_confidence: float = 0.60,
        num_threads: int = 2,
    ):
        base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
        self.engine_directory = (
            Path(engine_directory)
            if engine_directory
            else base / "resources" / "rapidocr"
        )
        self.roi_norm = roi_norm
        self.min_confidence = float(min_confidence)
        self.num_threads = max(1, int(num_threads))
        self._proc: Optional[subprocess.Popen] = None
        self._lock = threading.Lock()

    @classmethod
    def resolve_roi_norm(
        cls,
        width: int,
        height: int,
        custom_roi_norm: Optional[Tuple[float, float, float, float]] = None,
    ) -> Tuple[float, float, float, float]:
        if custom_roi_norm is not None:
            return custom_roi_norm
        if height > 0 and (width / float(height)) >= WIDE_ASPECT_THRESHOLD:
            return ROI_16_9_NORM
        return ROI_16_10_NORM

    @property
    def is_available(self) -> bool:
        return (
            cv2 is not None
            and np is not None
            and (self.engine_directory / "RapidOCR-json.exe").is_file()
            and (self.engine_directory / "models" / "ch_PP-OCRv4_det_infer.onnx").is_file()
            and (self.engine_directory / "models" / "rec_ch_PP-OCRv4_infer.onnx").is_file()
            and (self.engine_directory / "models" / "ppocr_keys_v1.txt").is_file()
        )

    def roi_rect_for_frame(self, frame) -> Optional[Tuple[int, int, int, int]]:
        """返回 (x, y, width, height) 像素坐标。"""
        if frame is None or getattr(frame, "ndim", 0) != 3:
            return None
        height, width = int(frame.shape[0]), int(frame.shape[1])
        if width <= 0 or height <= 0:
            return None
        left_r, top_r, right_r, bottom_r = self.resolve_roi_norm(
            width, height, self.roi_norm
        )
        x1 = max(0, min(width - 1, int(round(width * left_r))))
        y1 = max(0, min(height - 1, int(round(height * top_r))))
        x2 = max(x1 + 1, min(width, int(round(width * right_r))))
        y2 = max(y1 + 1, min(height, int(round(height * bottom_r))))
        return (x1, y1, x2 - x1, y2 - y1)

    def crop_roi(self, frame):
        """从完整游戏客户区画面中仅裁剪层数所在的小区域。"""
        rect = self.roi_rect_for_frame(frame)
        if rect is None:
            return None, None
        x, y, w, h = rect
        return frame[y : y + h, x : x + w], rect

    def _prepare_roi(self, roi, target_height: int = TARGET_ROI_HEIGHT):
        h, w = roi.shape[:2]
        if h <= 0 or w <= 0:
            return roi
        scale = max(1.0, min(4.0, target_height / float(h)))
        if scale <= 1.05:
            return roi
        return cv2.resize(roi, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)

    def hp_mp_roi_rect_for_frame(self, frame) -> Optional[Tuple[int, int, int, int]]:
        """返回底部 HP/MP 文字条的像素区域 (x, y, width, height)。"""
        if frame is None or getattr(frame, "ndim", 0) != 3:
            return None
        height, width = int(frame.shape[0]), int(frame.shape[1])
        if width <= 0 or height <= 0:
            return None
        left_r, top_r, right_r, bottom_r = HP_MP_ROI_NORM
        x1 = max(0, min(width - 1, int(round(width * left_r))))
        y1 = max(0, min(height - 1, int(round(height * top_r))))
        x2 = max(x1 + 1, min(width, int(round(width * right_r))))
        y2 = max(y1 + 1, min(height, int(round(height * bottom_r))))
        return (x1, y1, x2 - x1, y2 - y1)

    def crop_hp_mp_roi(self, frame):
        """从完整游戏客户区画面中仅裁剪底部 HP/MP 数值小区域。"""
        rect = self.hp_mp_roi_rect_for_frame(frame)
        if rect is None:
            return None, None
        x, y, w, h = rect
        return frame[y : y + h, x : x + w], rect

    def _ensure_process(self) -> Optional[subprocess.Popen]:
        if self._proc is not None and self._proc.poll() is None:
            return self._proc
        self._terminate_process()
        if not self.is_available:
            return None
        executable = self.engine_directory / "RapidOCR-json.exe"
        command = [
            str(executable),
            "--models=models",
            "--det=ch_PP-OCRv4_det_infer.onnx",
            "--cls=ch_ppocr_mobile_v2.0_cls_infer.onnx",
            "--rec=rec_ch_PP-OCRv4_infer.onnx",
            "--keys=ppocr_keys_v1.txt",
            "--doAngle=0",
            "--mostAngle=0",
            "--padding=20",
            f"--numThread={self.num_threads}",
            "--ensureAscii=1",
        ]
        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            proc = subprocess.Popen(
                command,
                cwd=str(self.engine_directory),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                creationflags=creation_flags,
            )
            while True:
                line = proc.stdout.readline()
                if not line:
                    proc.terminate()
                    return None
                decoded = line.decode("utf-8", errors="replace").strip()
                if "OCR init completed" in decoded:
                    break
            self._proc = proc
            return proc
        except OSError:
            self._terminate_process()
            return None

    def _query_engine(self, image) -> Optional[dict]:
        encoded, png = cv2.imencode(".png", image)
        if not encoded:
            return None
        payload = json.dumps(
            {"image_base64": base64.b64encode(png.tobytes()).decode("ascii")}
        ) + "\n"
        payload_bytes = payload.encode("utf-8")

        for attempt in range(2):
            proc = self._ensure_process()
            if proc is None or proc.stdin is None or proc.stdout is None:
                return None
            try:
                proc.stdin.write(payload_bytes)
                proc.stdin.flush()
                response_line = proc.stdout.readline()
                if not response_line:
                    self._terminate_process()
                    continue
                text = response_line.decode("utf-8", errors="replace").strip()
                return json.loads(text) if text else None
            except (OSError, ValueError, json.JSONDecodeError):
                self._terminate_process()
                if attempt == 1:
                    return None
        return None

    @classmethod
    def parse_ocr_payload(
        cls,
        payload: Optional[dict],
        min_confidence: float = 0.60,
    ) -> Tuple[Optional[int], float, str]:
        """从 RapidOCR JSON 返回中解析层数；无数字时返回 (None, 0.0, '')。"""
        if not isinstance(payload, dict):
            return None, 0.0, ""
        code = payload.get("code")
        if code == 101:
            return None, 0.0, ""
        if code != 100:
            return None, 0.0, ""
        data = payload.get("data")
        if not isinstance(data, list):
            return None, 0.0, ""

        best_value: Optional[int] = None
        best_score = 0.0
        best_text = ""
        for item in data:
            if not isinstance(item, dict):
                continue
            raw_text = str(item.get("text") or "").strip()
            score = float(item.get("score") or 0.0)
            cleaned = raw_text.replace(" ", "")
            if not _DIGITS_RE.match(cleaned):
                continue
            value = int(cleaned)
            if not (0 <= value <= MAX_STACK_VALUE):
                continue
            if score < min_confidence:
                continue
            if score > best_score:
                best_value = value
                best_score = score
                best_text = cleaned
        return best_value, best_score, best_text

    @classmethod
    def parse_hp_mp_payload(
        cls,
        payload: Optional[dict],
        min_confidence: float = 0.50,
    ) -> VitalsRecognitionResult:
        """从 RapidOCR JSON 返回中解析 HP/MP 的 [当前/最大] 数值。"""
        if not isinstance(payload, dict) or payload.get("code") != 100:
            return VitalsRecognitionResult()
        data = payload.get("data")
        if not isinstance(data, list):
            return VitalsRecognitionResult()

        hp_pair: Optional[Tuple[int, int]] = None
        mp_pair: Optional[Tuple[int, int]] = None
        unlabeled: list[Tuple[float, int, int, float]] = []
        scores: list[float] = []

        for item in data:
            if not isinstance(item, dict):
                continue
            text = str(item.get("text") or "").strip()
            score = float(item.get("score") or 0.0)
            if not text or score < min_confidence:
                continue
            normalized = (
                text.replace("【", "[")
                .replace("】", "]")
                .replace("（", "(")
                .replace("）", ")")
                .replace("／", "/")
            )
            matched_labeled = False
            for match in _HP_MP_LABEL_RE.finditer(normalized):
                kind = match.group(1).upper()
                cur_val, max_val = int(match.group(2)), int(match.group(3))
                if max_val <= 0 or cur_val < 0 or cur_val > max_val:
                    continue
                if kind == "HP" and hp_pair is None:
                    hp_pair = (cur_val, max_val)
                    scores.append(score)
                    matched_labeled = True
                elif kind == "MP" and mp_pair is None:
                    mp_pair = (cur_val, max_val)
                    scores.append(score)
                    matched_labeled = True
            if not matched_labeled:
                pair_match = _PAIR_RE.search(normalized)
                if pair_match is not None:
                    cur_val, max_val = int(pair_match.group(1)), int(pair_match.group(2))
                    if max_val > 0 and 0 <= cur_val <= max_val:
                        box = item.get("box")
                        left_x = 0.0
                        if isinstance(box, list) and box and isinstance(box[0], (list, tuple)):
                            left_x = float(box[0][0])
                        unlabeled.append((left_x, cur_val, max_val, score))

        if (hp_pair is None or mp_pair is None) and unlabeled:
            unlabeled.sort(key=lambda entry: entry[0])
            for _left_x, cur_val, max_val, score in unlabeled:
                if hp_pair is None:
                    hp_pair = (cur_val, max_val)
                    scores.append(score)
                elif mp_pair is None:
                    mp_pair = (cur_val, max_val)
                    scores.append(score)

        return VitalsRecognitionResult(
            hp_current=hp_pair[0] if hp_pair else None,
            hp_max=hp_pair[1] if hp_pair else None,
            mp_current=mp_pair[0] if mp_pair else None,
            mp_max=mp_pair[1] if mp_pair else None,
            confidence=(sum(scores) / len(scores)) if scores else 0.0,
        )

    def recognize_hp_mp(self, frame) -> VitalsRecognitionResult:
        """识别底部固定区域中的 HP[xxx/yyy] 和 MP[xxx/yyy]。"""
        if cv2 is None or np is None:
            return VitalsRecognitionResult()
        roi, rect = self.crop_hp_mp_roi(frame)
        if roi is None or roi.size == 0:
            return VitalsRecognitionResult()
        prepared = self._prepare_roi(roi, target_height=TARGET_HP_MP_HEIGHT)
        with self._lock:
            payload = self._query_engine(prepared)
        parsed = self.parse_hp_mp_payload(payload)
        return VitalsRecognitionResult(
            hp_current=parsed.hp_current,
            hp_max=parsed.hp_max,
            mp_current=parsed.mp_current,
            mp_max=parsed.mp_max,
            confidence=parsed.confidence,
            roi_rect=rect,
        )

    def recognize(self, frame) -> StackRecognitionResult:
        """识别游戏画面中的超级祈祷层数；未显示数字时 stacks 为 None。"""
        if cv2 is None or np is None:
            return StackRecognitionResult(None)
        roi, rect = self.crop_roi(frame)
        if roi is None or roi.size == 0:
            return StackRecognitionResult(None)
        prepared = self._prepare_roi(roi)
        with self._lock:
            payload = self._query_engine(prepared)
        stacks, confidence, raw_text = self.parse_ocr_payload(
            payload, min_confidence=self.min_confidence
        )
        return StackRecognitionResult(
            stacks=stacks,
            confidence=confidence,
            raw_text=raw_text,
            roi_rect=rect,
        )

    def close(self):
        with self._lock:
            self._terminate_process()

    def _terminate_process(self):
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        try:
            if proc.stdin:
                proc.stdin.close()
        except OSError:
            pass
        try:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=2)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass
