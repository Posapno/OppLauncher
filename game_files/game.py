"""Игровая логика и отрисовка ритм-зоны."""

from dataclasses import dataclass
from pathlib import Path

import pygame

try:
    from .beatmap_generator import NoteEvent, generate_beatmap
    from .config import (
        BG,
        CARD,
        DIFFICULTIES,
        GREEN,
        GREEN_HOVER,
        HEIGHT,
        KEY_TO_LANE,
        LANE,
        LANE_KEYS,
        LINE,
        MUTED,
        RED,
        TEXT,
        WHITE,
        WIDTH,
    )
except ImportError:
    from beatmap_generator import NoteEvent, generate_beatmap
    from config import (
        BG,
        CARD,
        DIFFICULTIES,
        GREEN,
        GREEN_HOVER,
        HEIGHT,
        KEY_TO_LANE,
        LANE,
        LANE_KEYS,
        LINE,
        MUTED,
        RED,
        TEXT,
        WHITE,
        WIDTH,
    )


@dataclass
class Track:
    path: Path
    title: str
    duration: float


@dataclass
class LiveNote:
    event: NoteEvent
    judged: bool = False


def format_time(seconds: float) -> str:
    total = max(0, int(seconds))
    return f"{total // 60}:{total % 60:02d}"


class RhythmGame:
    """Один запуск композиции: синхронизация, оценки, счёт и игровая отрисовка."""

    HIT_WINDOW = 0.12
    PERFECT_WINDOW = 0.05
    HIT_Y = 555
    FIELD_X = 300
    FIELD_WIDTH = WIDTH - FIELD_X

    def __init__(self, track: Track, difficulty: str, audio_enabled: bool):
        self.track = track
        self.difficulty = difficulty
        self.audio_enabled = audio_enabled
        self.settings = DIFFICULTIES[difficulty]
        self.notes: list[LiveNote] = []
        self.score = 0
        self.combo = 0
        self.max_combo = 0
        self.perfect = 0
        self.good = 0
        self.misses = 0
        self.active_lanes: set[int] = set()
        self.message = ""
        self.message_color = WHITE
        self.message_until = 0
        self.paused = False
        self.finished = False
        self.elapsed = 0.0
        self.last_elapsed = 0.0
        self.started_at = 0
        self.paused_at = 0
        self.loaded = False
        cover_path = Path(__file__).resolve().parent / "assets" / "album_cover.jpg"
        cover = pygame.image.load(str(cover_path))
        self.cover_image = pygame.transform.smoothscale(cover, (210, 210))
        self.font = pygame.font.SysFont("Segoe UI", 22)
        self.small_font = pygame.font.SysFont("Segoe UI", 16)
        self.large_font = pygame.font.SysFont("Segoe UI", 30, bold=True)

    def start(self) -> str | None:
        if self.audio_enabled:
            try:
                pygame.mixer.music.load(str(self.track.path))
            except (pygame.error, OSError) as exc:
                return f"Не удалось открыть аудио: {exc}"

        self.notes = [
            LiveNote(event)
            for event in generate_beatmap(
                self.track.path,
                self.difficulty,
                duration=self.track.duration,
            )
        ]
        if self.audio_enabled:
            try:
                pygame.mixer.music.play()
                self.loaded = True
            except (pygame.error, OSError) as exc:
                return f"Не удалось запустить аудио: {exc}"
        self.started_at = pygame.time.get_ticks()
        return None

    def current_time(self) -> float:
        if self.paused:
            return self.elapsed
        if self.audio_enabled and self.loaded:
            try:
                position = pygame.mixer.music.get_pos()
                if position >= 0:
                    self.elapsed = position / 1000.0
                elif not pygame.mixer.music.get_busy():
                    self.elapsed = max(self.elapsed, self.track.duration)
            except pygame.error:
                pass
        else:
            self.elapsed = (pygame.time.get_ticks() - self.started_at) / 1000.0
        self.elapsed = max(self.elapsed, self.last_elapsed)
        self.last_elapsed = self.elapsed
        return self.elapsed

    def toggle_pause(self) -> None:
        if self.finished:
            return
        if not self.paused:
            self.elapsed = self.current_time()
            self.paused = True
            if self.loaded:
                pygame.mixer.music.pause()
        else:
            self.paused = False
            self.started_at = pygame.time.get_ticks() - int(self.elapsed * 1000)
            if self.loaded:
                pygame.mixer.music.unpause()

    def handle_key(self, key: int) -> None:
        lane = KEY_TO_LANE.get(pygame.key.name(key).lower())
        if lane is None or self.paused or self.finished:
            return
        self.active_lanes.add(lane)
        now = self.current_time()
        candidates = [
            note
            for note in self.notes
            if not note.judged
            and note.event.lane == lane
            and abs(now - note.event.time) <= self.HIT_WINDOW
        ]
        if not candidates:
            self._miss()
            return

        note = min(candidates, key=lambda item: abs(now - item.event.time))
        note.judged = True
        difference = abs(now - note.event.time)
        if difference <= self.PERFECT_WINDOW:
            self.perfect += 1
            base_score = 100
            self._show_message("PERFECT", GREEN_HOVER)
        else:
            self.good += 1
            base_score = 50
            self._show_message("GOOD", WHITE)
        multiplier = min(4, 1 + self.combo // 10)
        self.score += base_score * multiplier
        self.combo += 1
        self.max_combo = max(self.max_combo, self.combo)

    def release_key(self, key: int) -> None:
        lane = KEY_TO_LANE.get(pygame.key.name(key).lower())
        if lane is not None:
            self.active_lanes.discard(lane)

    def _miss(self) -> None:
        self.misses += 1
        self.combo = 0
        self._show_message("MISS", RED)

    def _show_message(self, message: str, color: tuple[int, int, int]) -> None:
        self.message = message
        self.message_color = color
        self.message_until = pygame.time.get_ticks() + 500

    def update(self) -> None:
        if self.paused or self.finished:
            return
        now = self.current_time()
        for note in self.notes:
            if not note.judged and now > note.event.time + self.HIT_WINDOW:
                note.judged = True
                self._miss()

        audio_ended = False
        if self.loaded:
            try:
                audio_ended = not pygame.mixer.music.get_busy()
            except pygame.error:
                audio_ended = False
        pending_notes = any(not note.judged for note in self.notes)
        if now >= self.track.duration or (audio_ended and not pending_notes):
            self.finished = True
            if self.loaded:
                pygame.mixer.music.stop()

    @property
    def accuracy(self) -> float:
        total = len(self.notes)
        if total == 0:
            return 0.0
        return (self.perfect + self.good * 0.5) / total * 100.0

    @property
    def rank(self) -> str:
        if self.accuracy >= 95:
            return "S"
        if self.accuracy >= 85:
            return "A"
        if self.accuracy >= 70:
            return "B"
        return "C"

    @staticmethod
    def _label(surface: pygame.Surface, text: str, font: pygame.font.Font, color, position) -> None:
        surface.blit(font.render(text, True, color), position)

    def _draw_cover(self, surface: pygame.Surface, current: float) -> None:
        cover = pygame.Rect(35, 205, 210, 210)
        pygame.draw.rect(surface, CARD, cover, border_radius=8)
        rotated = pygame.transform.rotate(self.cover_image, current * 36.0)
        rotated_rect = rotated.get_rect(center=cover.center)
        previous_clip = surface.get_clip()
        surface.set_clip(cover)
        surface.blit(rotated, rotated_rect)
        surface.set_clip(previous_clip)
        pygame.draw.rect(surface, LINE, cover, 2, border_radius=8)

    def draw(self, surface: pygame.Surface) -> None:
        surface.fill(BG)
        current = self.current_time()

        pygame.draw.rect(surface, CARD, (0, 0, self.FIELD_X, HEIGHT))
        self._label(surface, "СЕЙЧАС ИГРАЕТ", self.small_font, MUTED, (35, 42))
        self._draw_cover(surface, current)
        self._label(surface, self.track.title[:28], self.large_font, WHITE, (35, 438))
        self._label(surface, f"Сложность: {self.difficulty}", self.small_font, MUTED, (35, 478))
        self._label(surface, f"Счёт  {self.score}", self.font, WHITE, (35, 525))
        multiplier = min(4, 1 + self.combo // 10)
        self._label(surface, f"Комбо  {self.combo}   x{multiplier}", self.font, GREEN_HOVER, (35, 565))
        back_button = pygame.Rect(24, 12, 132, 32)
        pygame.draw.rect(surface, CARD, back_button, border_radius=16)
        pygame.draw.rect(surface, LINE, back_button, 1, border_radius=16)
        back_label = self.small_font.render("< В меню", True, WHITE)
        surface.blit(back_label, back_label.get_rect(center=back_button.center))
        self._label(surface, "←   ↓   ↑   →", self.small_font, MUTED, (35, 635))

        field = pygame.Rect(self.FIELD_X, 0, self.FIELD_WIDTH, HEIGHT)
        pygame.draw.rect(surface, BG, field)
        self._label(surface, "ПОПАДАЙ В РИТМ", self.small_font, MUTED, (self.FIELD_X + 35, 38))
        lane_width = 126
        gap = 18
        total_width = lane_width * 4 + gap * 3
        start_x = self.FIELD_X + (self.FIELD_WIDTH - total_width) // 2
        travel_time = self.HIT_Y / self.settings["fall_speed"]

        for lane in range(4):
            x = start_x + lane * (lane_width + gap)
            lane_rect = pygame.Rect(x, 100, lane_width, 500)
            pygame.draw.rect(surface, LANE, lane_rect, border_radius=9)
            key_rect = pygame.Rect(x + 24, self.HIT_Y + 18, lane_width - 48, 48)
            pygame.draw.rect(
                surface,
                GREEN_HOVER if lane in self.active_lanes else CARD,
                key_rect,
                border_radius=9,
            )
            pygame.draw.rect(surface, GREEN if lane in self.active_lanes else LINE, key_rect, 2, border_radius=9)
            key_text = self.font.render(LANE_KEYS[lane], True, WHITE)
            surface.blit(key_text, key_text.get_rect(center=key_rect.center))

        pygame.draw.line(
            surface,
            GREEN,
            (start_x - 8, self.HIT_Y + 10),
            (start_x + total_width + 8, self.HIT_Y + 10),
            3,
        )
        for note in self.notes:
            if note.judged:
                continue
            delta = note.event.time - current
            if delta > travel_time + 0.25 or delta < -self.HIT_WINDOW:
                continue
            x = start_x + note.event.lane * (lane_width + gap) + 10
            y = int(self.HIT_Y - delta * self.settings["fall_speed"])
            rect = pygame.Rect(x, y, lane_width - 20, 25)
            pygame.draw.rect(surface, GREEN, rect, border_radius=8)

        bar_x, bar_y, bar_width = self.FIELD_X + 35, 650, self.FIELD_WIDTH - 70
        pygame.draw.rect(surface, LINE, (bar_x, bar_y, bar_width, 5), border_radius=3)
        progress = min(1.0, current / max(0.1, self.track.duration))
        pygame.draw.rect(surface, GREEN, (bar_x, bar_y, int(bar_width * progress), 5), border_radius=3)
        self._label(
            surface,
            f"{format_time(current)}  /  {format_time(self.track.duration)}",
            self.small_font,
            MUTED,
            (bar_x, 660),
        )

        if self.message and pygame.time.get_ticks() < self.message_until:
            self._label(surface, self.message, self.large_font, self.message_color, (self.FIELD_X + 260, 82))
