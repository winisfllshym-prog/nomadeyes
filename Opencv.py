from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass, field
from math import atan2, degrees

import cv2
import mediapipe as mp
import numpy as np
from pygrabber.dshow_graph import FilterGraph


mp_hands = mp.solutions.hands
mp_drawing = mp.solutions.drawing_utils
mp_drawing_styles = mp.solutions.drawing_styles

TIP_IDS = {
    "Thumb": 4,
    "Index": 8,
    "Middle": 12,
    "Ring": 16,
    "Pinky": 20,
}


@dataclass(frozen=True)
class PointTarget:
    x: float
    y: float


@dataclass(frozen=True)
class StrumZone:
    x_min: float
    x_max: float
    y_min: float
    y_max: float


@dataclass(frozen=True)
class StepConfig:
    song: str
    step_name: str
    instruction: str
    left_hand_targets: dict[str, PointTarget]
    strum_zone: StrumZone
    right_hand_sequence: list[str]
    placement_tolerance: float
    movement_threshold: float = 0.015
    tracking_point: str = "Wrist"
    smoothing_alpha: float = 0.22
    history_length: int = 28
    use_fake_strum_zone: bool = True
    min_stroke_interval: float = 0.25
    min_stroke_pixel_delta: float = 18.0
    min_direction_pixel_delta: float = 3.0
    min_direction_frames: int = 2
    pinch_distance_threshold: float = 0.42
    folded_finger_threshold: float = 0.02
    min_wrist_angle_delta: float = 4.0
    min_wrist_angle_total: float = 12.0


ERKEM_AI_STEP_1 = StepConfig(
    song="Erkem-AI",
    step_name="Step 1",
    instruction="Hold the picking pose and perform upstroke, downstroke, upstroke, downstroke.",
    left_hand_targets={
        "Thumb": PointTarget(x=0.245, y=0.245),
        "Pinky": PointTarget(x=0.312, y=0.315),
    },
    strum_zone=StrumZone(x_min=0.58, x_max=0.70, y_min=0.28, y_max=0.56),
    right_hand_sequence=[
        "upstroke",
        "downstroke",
        "upstroke",
        "downstroke",
    ],
    placement_tolerance=0.035,
)


@dataclass
class SequenceState:
    expected_index: int = 0
    last_strum_y: float | None = None
    last_strum_y_pixels: float | None = None
    last_motion_time: float = 0.0
    pending_direction: str | None = None
    pending_direction_frames: int = 0
    pending_direction_total_pixels: float = 0.0
    last_wrist_angle: float | None = None
    pending_direction_total_angle: float = 0.0
    picking_pose_ok: bool = False
    status_message: str = "Hold left thumb and pinky on the dots"
    status_until: float = field(default_factory=lambda: time.time() + 2.0)
    completed: bool = False

    def show_status(self, text: str, seconds: float = 2.0) -> None:
        self.status_message = text
        self.status_until = time.time() + seconds

    def reset(self, message: str = "Sequence reset") -> None:
        self.expected_index = 0
        self.last_strum_y = None
        self.last_strum_y_pixels = None
        self.last_motion_time = 0.0
        self.pending_direction = None
        self.pending_direction_frames = 0
        self.pending_direction_total_pixels = 0.0
        self.last_wrist_angle = None
        self.pending_direction_total_angle = 0.0
        self.picking_pose_ok = False
        self.completed = False
        self.show_status(message)


@dataclass
class MotionTracker:
    point_name: str
    smoothing_alpha: float
    history_length: int
    smoothed_point: tuple[float, float] | None = None
    previous_point: tuple[float, float] | None = None
    previous_timestamp: float | None = None
    velocity: tuple[float, float] = (0.0, 0.0)
    history: deque[tuple[int, int]] = field(init=False)

    def __post_init__(self) -> None:
        self.history = deque(maxlen=self.history_length)

    def update(self, raw_point: tuple[float, float], timestamp: float) -> tuple[float, float]:
        if self.smoothed_point is None:
            smoothed = raw_point
        else:
            smoothed = (
                (1.0 - self.smoothing_alpha) * self.smoothed_point[0] + self.smoothing_alpha * raw_point[0],
                (1.0 - self.smoothing_alpha) * self.smoothed_point[1] + self.smoothing_alpha * raw_point[1],
            )

        if self.previous_point is not None and self.previous_timestamp is not None:
            dt = max(timestamp - self.previous_timestamp, 1e-6)
            self.velocity = (
                (smoothed[0] - self.previous_point[0]) / dt,
                (smoothed[1] - self.previous_point[1]) / dt,
            )
        else:
            self.velocity = (0.0, 0.0)

        self.smoothed_point = smoothed
        self.previous_point = smoothed
        self.previous_timestamp = timestamp
        self.history.append((int(smoothed[0]), int(smoothed[1])))
        return smoothed

    def clear(self) -> None:
        self.smoothed_point = None
        self.previous_point = None
        self.previous_timestamp = None
        self.velocity = (0.0, 0.0)
        self.history.clear()


@dataclass(frozen=True)
class PixelZone:
    x_min: int
    y_min: int
    x_max: int
    y_max: int


class DirectShowCamera:
    def __init__(self, graph: FilterGraph, frame_store: dict[str, np.ndarray | None]) -> None:
        self.graph = graph
        self.frame_store = frame_store

    def read(self) -> tuple[bool, np.ndarray | None]:
        self.graph.grab_frame()
        time.sleep(0.01)
        frame = self.frame_store["frame"]
        if frame is None:
            return False, None
        return True, frame.copy()

    def release(self) -> None:
        self.graph.stop()


def is_usable_frame(frame: np.ndarray | None) -> bool:
    return frame is not None and frame.size > 0 and float(frame.mean()) > 5.0


def put_text(
    frame: np.ndarray,
    text: str,
    position: tuple[int, int],
    color: tuple[int, int, int] = (255, 255, 255),
    scale: float = 0.7,
) -> None:
    cv2.putText(
        frame,
        text,
        position,
        cv2.FONT_HERSHEY_SIMPLEX,
        scale,
        color,
        2,
    )


def hand_center_x(hand_landmarks) -> float:
    xs = [landmark.x for landmark in hand_landmarks.landmark]
    return float(sum(xs) / len(xs))


def normalized_distance(landmark, target: PointTarget) -> float:
    return float(np.hypot(landmark.x - target.x, landmark.y - target.y))


def landmark_pixel(landmark, width: int, height: int) -> tuple[float, float]:
    return landmark.x * width, landmark.y * height


def landmark_distance(a, b) -> float:
    return float(np.hypot(a.x - b.x, a.y - b.y))


def pinch_center_pixel(hand_landmarks, width: int, height: int) -> tuple[float, float]:
    thumb = hand_landmarks.landmark[4]
    index_tip = hand_landmarks.landmark[8]
    return (
        ((thumb.x + index_tip.x) * 0.5) * width,
        ((thumb.y + index_tip.y) * 0.5) * height,
    )


def wrist_stroke_angle(hand_landmarks) -> float:
    wrist = hand_landmarks.landmark[0]
    index_mcp = hand_landmarks.landmark[5]
    pinky_mcp = hand_landmarks.landmark[17]
    center_x = (index_mcp.x + pinky_mcp.x) * 0.5
    center_y = (index_mcp.y + pinky_mcp.y) * 0.5
    return float(degrees(atan2(center_y - wrist.y, center_x - wrist.x)))


def wrap_angle_delta(current: float, previous: float) -> float:
    delta = current - previous
    while delta > 180.0:
        delta -= 360.0
    while delta < -180.0:
        delta += 360.0
    return delta


def open_directshow_camera() -> DirectShowCamera | None:
    try:
        device_names = FilterGraph().get_input_devices()
    except Exception:
        return None

    preferred_devices = sorted(
        range(len(device_names)),
        key=lambda idx: (
            "logi" not in device_names[idx].lower(),
            "webcam" not in device_names[idx].lower(),
            idx,
        ),
    )

    for device_index in preferred_devices:
        graph = FilterGraph()
        frame_store: dict[str, np.ndarray | None] = {"frame": None}

        try:
            graph.add_video_input_device(device_index)
            formats = graph.get_input_device().get_formats()
            preferred_format = next(
                (
                    fmt["index"]
                    for fmt in formats
                    if fmt["media_type_str"] == "YUY2"
                    and fmt["width"] == 1280
                    and fmt["height"] == 720
                ),
                0 if formats else None,
            )
            if preferred_format is not None:
                graph.get_input_device().set_format(preferred_format)

            def on_frame(frame: np.ndarray) -> None:
                frame_store["frame"] = frame

            graph.add_sample_grabber(on_frame)
            graph.add_null_render()
            graph.prepare_preview_graph()
            graph.run()

            for _ in range(40):
                graph.grab_frame()
                time.sleep(0.05)
                if is_usable_frame(frame_store["frame"]):
                    return DirectShowCamera(graph, frame_store)

            graph.stop()
        except Exception:
            try:
                graph.stop()
            except Exception:
                pass

    return None


def open_camera():
    directshow_camera = open_directshow_camera()
    if directshow_camera is not None:
        return directshow_camera

    for camera_index in (0, 1, 2, 3):
        for backend in (cv2.CAP_MSMF, cv2.CAP_DSHOW, cv2.CAP_ANY):
            cap = cv2.VideoCapture(camera_index, backend)
            if not cap.isOpened():
                cap.release()
                continue

            for _ in range(20):
                success, frame = cap.read()
                if success and is_usable_frame(frame):
                    return cap
            cap.release()

    raise RuntimeError("Could not open a usable webcam feed.")


def classify_hands(results) -> tuple[tuple | None, tuple | None]:
    detected = []
    if results.multi_hand_landmarks and results.multi_handedness:
        for hand_landmarks, handedness in zip(results.multi_hand_landmarks, results.multi_handedness):
            label = handedness.classification[0].label
            detected.append((label, hand_landmarks, handedness))

    left_hand = next((item for item in detected if item[0] == "Left"), None)
    right_hand = next((item for item in detected if item[0] == "Right"), None)

    if left_hand is None or right_hand is None:
        sorted_detected = sorted(detected, key=lambda item: hand_center_x(item[1]))
        if left_hand is None and sorted_detected:
            left_hand = sorted_detected[0]
        if right_hand is None and len(sorted_detected) > 1:
            right_hand = sorted_detected[-1]

    return left_hand, right_hand


def check_left_pose(config: StepConfig, left_hand_landmarks) -> tuple[bool, dict[str, float]]:
    thumb_distance = normalized_distance(
        left_hand_landmarks.landmark[TIP_IDS["Thumb"]],
        config.left_hand_targets["Thumb"],
    )
    pinky_distance = normalized_distance(
        left_hand_landmarks.landmark[TIP_IDS["Pinky"]],
        config.left_hand_targets["Pinky"],
    )
    pose_ok = (
        thumb_distance <= config.placement_tolerance
        and pinky_distance <= config.placement_tolerance
    )
    return pose_ok, {"Thumb": thumb_distance, "Pinky": pinky_distance}


def in_strum_zone(config: StepConfig, landmark) -> bool:
    zone = config.strum_zone
    return (
        zone.x_min <= landmark.x <= zone.x_max
        and zone.y_min <= landmark.y <= zone.y_max
    )


def make_fake_strum_zone(frame_width: int, frame_height: int) -> PixelZone:
    box_width = int(frame_width * 0.18)
    box_height = int(frame_height * 0.38)
    center_x = int(frame_width * 0.72)
    center_y = int(frame_height * 0.50)
    return PixelZone(
        x_min=center_x - box_width // 2,
        y_min=center_y - box_height // 2,
        x_max=center_x + box_width // 2,
        y_max=center_y + box_height // 2,
    )


def point_in_pixel_zone(point: tuple[float, float], zone: PixelZone) -> bool:
    return zone.x_min <= point[0] <= zone.x_max and zone.y_min <= point[1] <= zone.y_max


def expected_direction(config: StepConfig, sequence_state: SequenceState) -> str | None:
    if sequence_state.expected_index >= len(config.right_hand_sequence):
        return None
    return config.right_hand_sequence[sequence_state.expected_index]


def is_picking_pose(config: StepConfig, hand_landmarks) -> bool:
    landmarks = hand_landmarks.landmark
    wrist = landmarks[0]
    middle_mcp = landmarks[9]
    reference = max(landmark_distance(wrist, middle_mcp), 1e-6)

    pinch_ratio = landmark_distance(landmarks[4], landmarks[8]) / reference
    middle_fold = landmarks[12].y - landmarks[10].y
    ring_fold = landmarks[16].y - landmarks[14].y
    pinky_fold = landmarks[20].y - landmarks[18].y

    return (
        pinch_ratio <= config.pinch_distance_threshold
        and middle_fold >= -config.folded_finger_threshold
        and ring_fold >= -config.folded_finger_threshold
        and pinky_fold >= -config.folded_finger_threshold
    )


def update_sequence(
    config: StepConfig,
    sequence_state: SequenceState,
    right_hand_landmarks,
    left_pose_ok: bool,
    tracking_point: tuple[float, float] | None = None,
    fake_zone: PixelZone | None = None,
) -> None:
    current_time = time.time()
    index_tip = right_hand_landmarks.landmark[TIP_IDS["Index"]]
    sequence_state.picking_pose_ok = is_picking_pose(config, right_hand_landmarks)
    current_wrist_angle = wrist_stroke_angle(right_hand_landmarks)

    zone_is_active = False
    if config.use_fake_strum_zone and tracking_point is not None and fake_zone is not None:
        zone_is_active = point_in_pixel_zone(tracking_point, fake_zone)
    else:
        zone_is_active = in_strum_zone(config, index_tip)

    if not config.use_fake_strum_zone and not left_pose_ok:
        sequence_state.last_strum_y = None
        sequence_state.last_strum_y_pixels = None
        sequence_state.pending_direction = None
        sequence_state.pending_direction_frames = 0
        sequence_state.pending_direction_total_pixels = 0.0
        sequence_state.pending_direction_total_angle = 0.0
        sequence_state.last_wrist_angle = None
        if sequence_state.expected_index > 0:
            sequence_state.reset("Left-hand pose lost")
        return

    if not sequence_state.picking_pose_ok:
        sequence_state.last_strum_y = None
        sequence_state.last_strum_y_pixels = None
        sequence_state.pending_direction = None
        sequence_state.pending_direction_frames = 0
        sequence_state.pending_direction_total_pixels = 0.0
        sequence_state.pending_direction_total_angle = 0.0
        sequence_state.last_wrist_angle = None
        return

    if not zone_is_active:
        sequence_state.last_strum_y = None
        sequence_state.last_strum_y_pixels = None
        sequence_state.pending_direction = None
        sequence_state.pending_direction_frames = 0
        sequence_state.pending_direction_total_pixels = 0.0
        sequence_state.pending_direction_total_angle = 0.0
        sequence_state.last_wrist_angle = None
        return

    if tracking_point is None:
        return

    if sequence_state.last_strum_y_pixels is None:
        sequence_state.last_strum_y_pixels = tracking_point[1]
        return

    previous_pixels = sequence_state.last_strum_y_pixels
    sequence_state.last_strum_y_pixels = tracking_point[1]
    pixel_delta_y = tracking_point[1] - previous_pixels

    if sequence_state.last_wrist_angle is None:
        sequence_state.last_wrist_angle = current_wrist_angle
        return

    angle_delta = wrap_angle_delta(current_wrist_angle, sequence_state.last_wrist_angle)
    sequence_state.last_wrist_angle = current_wrist_angle

    if current_time - sequence_state.last_motion_time < config.min_stroke_interval:
        return

    direction = None
    if angle_delta >= config.min_wrist_angle_delta or pixel_delta_y >= config.min_direction_pixel_delta:
        direction = "downstroke"
    elif angle_delta <= -config.min_wrist_angle_delta or pixel_delta_y <= -config.min_direction_pixel_delta:
        direction = "upstroke"

    if direction is None:
        sequence_state.pending_direction = None
        sequence_state.pending_direction_frames = 0
        sequence_state.pending_direction_total_pixels = 0.0
        sequence_state.pending_direction_total_angle = 0.0
        return

    if direction != sequence_state.pending_direction:
        sequence_state.pending_direction = direction
        sequence_state.pending_direction_frames = 1
        sequence_state.pending_direction_total_pixels = pixel_delta_y
        sequence_state.pending_direction_total_angle = angle_delta
        return

    sequence_state.pending_direction_frames += 1
    sequence_state.pending_direction_total_pixels += pixel_delta_y
    sequence_state.pending_direction_total_angle += angle_delta

    if sequence_state.pending_direction_frames < config.min_direction_frames:
        return

    if (
        abs(sequence_state.pending_direction_total_pixels) < config.min_stroke_pixel_delta
        and abs(sequence_state.pending_direction_total_angle) < config.min_wrist_angle_total
    ):
        return

    detected_motion = sequence_state.pending_direction
    sequence_state.last_motion_time = current_time
    sequence_state.pending_direction = None
    sequence_state.pending_direction_frames = 0
    sequence_state.pending_direction_total_pixels = 0.0
    sequence_state.pending_direction_total_angle = 0.0

    expected = expected_direction(config, sequence_state)
    if detected_motion == expected:
        sequence_state.expected_index += 1
        if sequence_state.expected_index >= len(config.right_hand_sequence):
            sequence_state.completed = True
            sequence_state.show_status("Correct: completed the stroke sequence", 3.0)
        else:
            sequence_state.show_status(f"Good: {detected_motion}, now {expected_direction(config, sequence_state)}")
        return

    if sequence_state.expected_index > 0 or detected_motion != config.right_hand_sequence[0]:
        sequence_state.reset(f"Wrong order: saw {detected_motion}")


def get_tracking_point(hand_landmarks, width: int, height: int, point_name: str) -> tuple[float, float]:
    if point_name == "Palm":
        indices = (0, 5, 9, 13, 17)
        xs = [hand_landmarks.landmark[index].x * width for index in indices]
        ys = [hand_landmarks.landmark[index].y * height for index in indices]
        return float(sum(xs) / len(xs)), float(sum(ys) / len(ys))
    if point_name == "Wrist":
        return landmark_pixel(hand_landmarks.landmark[0], width, height)
    return landmark_pixel(hand_landmarks.landmark[TIP_IDS["Index"]], width, height)


def draw_landmarks(frame: np.ndarray, hand_landmarks) -> None:
    mp_drawing.draw_landmarks(
        frame,
        hand_landmarks,
        mp_hands.HAND_CONNECTIONS,
        mp_drawing_styles.get_default_hand_landmarks_style(),
        mp_drawing_styles.get_default_hand_connections_style(),
    )


def draw_hand_info(frame: np.ndarray, hand_landmarks, handedness, hand_index: int) -> None:
    height, width, _ = frame.shape
    label = handedness.classification[0].label
    score = handedness.classification[0].score
    wrist = hand_landmarks.landmark[0]
    base_x = int(wrist.x * width)
    base_y = max(int(wrist.y * height) - 20, 30)

    put_text(frame, f"Hand {hand_index + 1}: {label} ({score:.2f})", (base_x, base_y), (0, 255, 0))

    for finger_name, tip_id in TIP_IDS.items():
        tip = hand_landmarks.landmark[tip_id]
        tip_x = int(tip.x * width)
        tip_y = int(tip.y * height)
        cv2.circle(frame, (tip_x, tip_y), 7, (0, 140, 255), -1)
        put_text(frame, finger_name, (tip_x + 10, tip_y - 10), (255, 255, 255), 0.45)


def draw_tracking_overlay(frame: np.ndarray, tracker: MotionTracker) -> None:
    points = list(tracker.history)
    for start, end in zip(points, points[1:]):
        cv2.line(frame, start, end, (255, 120, 0), 2)

    if tracker.smoothed_point is not None:
        center = (int(tracker.smoothed_point[0]), int(tracker.smoothed_point[1]))
        cv2.circle(frame, center, 10, (0, 255, 255), 2)
        cv2.circle(frame, center, 4, (0, 255, 255), -1)


def draw_dombyra_ui(
    frame: np.ndarray,
    config: StepConfig,
    fps: float,
    sequence_state: SequenceState,
    pose_ok: bool,
    pose_distances: dict[str, float] | None,
    tracker: MotionTracker,
    fake_zone: PixelZone | None,
) -> None:
    height, width, _ = frame.shape

    put_text(frame, config.song, (20, 30), (255, 255, 0), 0.8)
    put_text(frame, config.step_name, (20, 60), (255, 255, 0), 0.8)
    put_text(frame, f"FPS: {fps:.1f}", (20, 90), (255, 255, 0), 0.7)
    put_text(frame, config.instruction, (20, 125), (255, 255, 255), 0.55)

    thumb_target = config.left_hand_targets["Thumb"]
    pinky_target = config.left_hand_targets["Pinky"]
    thumb_point = (int(thumb_target.x * width), int(thumb_target.y * height))
    pinky_point = (int(pinky_target.x * width), int(pinky_target.y * height))
    zone = config.strum_zone
    zone_top_left = (int(zone.x_min * width), int(zone.y_min * height))
    zone_bottom_right = (int(zone.x_max * width), int(zone.y_max * height))

    cv2.circle(frame, thumb_point, 18, (0, 255, 255), 2)
    cv2.circle(frame, pinky_point, 18, (255, 0, 255), 2)
    put_text(frame, "Thumb", (thumb_point[0] + 20, thumb_point[1]), (0, 255, 255), 0.5)
    put_text(frame, "Pinky", (pinky_point[0] + 20, pinky_point[1]), (255, 0, 255), 0.5)
    if config.use_fake_strum_zone and fake_zone is not None:
        cv2.rectangle(frame, (fake_zone.x_min, fake_zone.y_min), (fake_zone.x_max, fake_zone.y_max), (255, 160, 0), 2)
        put_text(frame, "Fake Test Zone", (fake_zone.x_min, max(fake_zone.y_min - 10, 20)), (255, 160, 0), 0.55)
    else:
        cv2.rectangle(frame, zone_top_left, zone_bottom_right, (0, 200, 255), 2)
        put_text(frame, "Strum Zone", (zone_top_left[0], zone_top_left[1] - 10), (0, 200, 255), 0.55)

    pose_color = (0, 255, 0) if pose_ok or config.use_fake_strum_zone else (0, 0, 255)
    pose_text = "Left pose: skipped in fake-zone mode" if config.use_fake_strum_zone else (
        "Left pose: correct" if pose_ok else "Left pose: adjust thumb/pinky"
    )
    put_text(frame, pose_text, (20, 160), pose_color)
    picking_color = (0, 255, 0) if sequence_state.picking_pose_ok else (0, 0, 255)
    picking_text = "Picking pose: OK" if sequence_state.picking_pose_ok else "Picking pose: thumb-index pinch + fold other fingers"
    put_text(frame, picking_text, (20, 190), picking_color, 0.58)

    if pose_distances is not None and not config.use_fake_strum_zone:
        put_text(frame, f"Thumb error: {pose_distances['Thumb']:.3f}", (20, 225), (255, 255, 255), 0.6)
        put_text(frame, f"Pinky error: {pose_distances['Pinky']:.3f}", (20, 255), (255, 255, 255), 0.6)

    put_text(frame, f"Tracking: {tracker.point_name}", (20, 290), (255, 255, 255), 0.6)
    put_text(frame, f"Velocity Y: {tracker.velocity[1]:.1f}px/s", (20, 320), (255, 255, 255), 0.6)
    angle_text = "n/a" if sequence_state.last_wrist_angle is None else f"{sequence_state.last_wrist_angle:.1f} deg"
    put_text(frame, f"Wrist angle: {angle_text}", (20, 350), (255, 255, 255), 0.6)
    pending = sequence_state.pending_direction or "none"
    put_text(frame, f"Pending: {pending} ({sequence_state.pending_direction_frames})", (20, 380), (255, 255, 255), 0.6)

    progress = " -> ".join(
        [
            f"[{step}]" if index == sequence_state.expected_index and not sequence_state.completed else step
            for index, step in enumerate(config.right_hand_sequence)
        ]
    )
    if sequence_state.completed:
        progress = "downstroke -> upstroke -> done"
    put_text(frame, f"Sequence: {progress}", (20, 410), (0, 255, 255), 0.65)

    if time.time() < sequence_state.status_until:
        status_color = (0, 255, 0) if sequence_state.completed else (0, 140, 255)
        put_text(frame, sequence_state.status_message, (20, 440), status_color, 0.7)

    put_text(frame, "Keys: r reset, q/esc quit", (20, height - 20), (200, 200, 200), 0.6)


class DombyraTrainer:
    def __init__(self, config: StepConfig) -> None:
        self.config = config
        self.sequence_state = SequenceState()
        self.previous_time = time.time()
        self.right_hand_tracker = MotionTracker(
            point_name=config.tracking_point,
            smoothing_alpha=config.smoothing_alpha,
            history_length=config.history_length,
        )

    def process_frame(self, frame: np.ndarray, hands) -> np.ndarray:
        frame = cv2.flip(frame, 1)
        rgb_frame = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        results = hands.process(rgb_frame)
        height, width, _ = frame.shape
        fake_zone = make_fake_strum_zone(width, height) if self.config.use_fake_strum_zone else None

        pose_ok = False
        pose_distances = None
        left_hand, right_hand = classify_hands(results)

        if left_hand is not None:
            _, left_landmarks, left_handedness = left_hand
            draw_landmarks(frame, left_landmarks)
            pose_ok, pose_distances = check_left_pose(self.config, left_landmarks)
            draw_hand_info(frame, left_landmarks, left_handedness, 0)

        if right_hand is not None:
            _, right_landmarks, right_handedness = right_hand
            draw_landmarks(frame, right_landmarks)
            draw_hand_info(frame, right_landmarks, right_handedness, 1)
            tracking_point = get_tracking_point(right_landmarks, width, height, self.right_hand_tracker.point_name)
            self.right_hand_tracker.update(tracking_point, time.time())
            draw_tracking_overlay(frame, self.right_hand_tracker)
            update_sequence(
                self.config,
                self.sequence_state,
                right_landmarks,
                pose_ok,
                tracking_point=tracking_point,
                fake_zone=fake_zone,
            )
        else:
            self.sequence_state.last_strum_y = None
            self.sequence_state.last_wrist_angle = None
            self.right_hand_tracker.clear()

        current_time = time.time()
        fps = 1.0 / max(current_time - self.previous_time, 1e-6)
        self.previous_time = current_time
        draw_dombyra_ui(
            frame,
            self.config,
            fps,
            self.sequence_state,
            pose_ok,
            pose_distances,
            self.right_hand_tracker,
            fake_zone,
        )
        return frame

    def handle_key(self, key: int) -> bool:
        if key in (27, ord("q")):
            return False
        if key == ord("r"):
            self.sequence_state.reset("Manual reset")
        return True


def main() -> None:
    cap = open_camera()
    trainer = DombyraTrainer(ERKEM_AI_STEP_1)

    with mp_hands.Hands(
        static_image_mode=False,
        max_num_hands=2,
        min_detection_confidence=0.5,
        min_tracking_confidence=0.5,
    ) as hands:
        while True:
            success, frame = cap.read()
            if not success or frame is None:
                break

            if not is_usable_frame(frame):
                fallback = np.zeros((480, 640, 3), dtype=np.uint8)
                put_text(fallback, "Camera opened, but no valid image was received.", (20, 40), (0, 0, 255), 0.8)
                cv2.imshow("Erkem-AI Step 1 Trainer", fallback)
                if cv2.waitKey(1) & 0xFF in (27, ord("q")):
                    break
                continue

            output_frame = trainer.process_frame(frame, hands)
            cv2.imshow("Erkem-AI Step 1 Trainer", output_frame)

            key = cv2.waitKey(1) & 0xFF
            if not trainer.handle_key(key):
                break

    cap.release()
    cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
