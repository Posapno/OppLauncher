"""Точка входа rhythm game, запускаемая лаунчером."""

import logging
import wave
from pathlib import Path

import pygame

try:
    from .config import (
        BG,
        CARD,
        CARD_HOVER,
        DIFFICULTIES,
        GREEN,
        GREEN_HOVER,
        HEIGHT,
        MUTED,
        SUPPORTED_AUDIO,
        TEXT,
        TRACKS_DIR,
        WHITE,
        WIDTH,
        FPS,
        TITLE,
    )
    from .game import RhythmGame, Track, format_time
except ImportError:
    from config import (
        BG,
        CARD,
        CARD_HOVER,
        DIFFICULTIES,
        GREEN,
        GREEN_HOVER,
        HEIGHT,
        MUTED,
        SUPPORTED_AUDIO,
        TEXT,
        TRACKS_DIR,
        WHITE,
        WIDTH,
        FPS,
        TITLE,
    )
    from game import RhythmGame, Track, format_time


def audio_duration(path: Path) -> float:
    try:
        with wave.open(str(path), "rb") as audio_file:
            return audio_file.getnframes() / float(audio_file.getframerate())
    except (wave.Error, OSError, ZeroDivisionError):
        pass

    if pygame.mixer.get_init():
        try:
            return float(pygame.mixer.Sound(str(path)).get_length())
        except (pygame.error, OSError):
            pass

    try:
        import librosa

        return float(librosa.get_duration(path=str(path)))
    except Exception as exc:
        # Неизвестная длительность не мешает загрузке: окончание определит SDL_mixer.
        logging.getLogger(__name__).warning(
            "Не удалось определить длительность %s; используется оценка 180 секунд: %s",
            path.name,
            exc,
        )
        return 180.0


def scan_tracks() -> list[Track]:
    TRACKS_DIR.mkdir(parents=True, exist_ok=True)
    paths = sorted(
        (path for path in TRACKS_DIR.iterdir() if path.is_file() and path.suffix.lower() in SUPPORTED_AUDIO),
        key=lambda path: (
            path.name.casefold() != "menu super cool music (1).mp3",
            path.name.casefold(),
        ),
    )
    return [
        Track(
            path,
            "psihoz" if path.name.casefold() == "menu super cool music (1).mp3"
            else path.stem.replace("_", " "),
            audio_duration(path),
        )
        for path in paths
    ]


def draw_text(surface, text, font, color, position):
    surface.blit(font.render(text, True, color), position)


class GameApp:
    MENU = "MENU"
    PLAYING = "PLAYING"
    RESULTS = "RESULTS"
    CONTROLS = "CONTROLS"
    PAUSE_BUTTONS = (
        ("Продолжить", pygame.Rect(350, 300, 300, 58)),
        ("Перезапустить уровень", pygame.Rect(350, 374, 300, 58)),
        ("Выйти в меню", pygame.Rect(350, 448, 300, 58)),
    )

    def __init__(self, screen: pygame.Surface, audio_enabled: bool):
        self.screen = screen
        self.audio_enabled = audio_enabled
        self.state = self.MENU
        self.tracks = scan_tracks()
        self.selected = 0
        self.pause_selected = 0
        self.difficulty = "Normal"
        self.scroll = 0
        self.game: RhythmGame | None = None
        self.error_message = ""
        self.font = pygame.font.SysFont("Segoe UI", 20)
        self.small_font = pygame.font.SysFont("Segoe UI", 15)
        self.title_font = pygame.font.SysFont("Segoe UI", 34, bold=True)
        self.button_font = pygame.font.SysFont("Segoe UI", 18, bold=True)

    def start_selected(self):
        if not self.tracks:
            self.error_message = "Не удалось начать игру."
            return
        track = self.tracks[self.selected]
        game = RhythmGame(track, self.difficulty, self.audio_enabled)
        error = game.start()
        if error:
            self.error_message = error
            return
        self.game = game
        self.state = self.PLAYING
        self.error_message = ""

    def return_to_menu(self):
        if self.audio_enabled:
            pygame.mixer.music.stop()
        self.state = self.MENU
        self.game = None

    def restart_level(self):
        if self.audio_enabled:
            pygame.mixer.music.stop()
        track = self.game.track
        game = RhythmGame(track, self.difficulty, self.audio_enabled)
        error = game.start()
        if error:
            self.error_message = error
            self.return_to_menu()
            return
        self.game = game
        self.pause_selected = 0

    def _pause_action(self, action):
        if action == 0:
            self.game.toggle_pause()
        elif action == 1:
            self.restart_level()
        else:
            self.return_to_menu()

    def add_dropped_track(self, dropped_path):
        path = Path(dropped_path)
        if not path.is_file() or path.suffix.lower() not in SUPPORTED_AUDIO:
            return
        if any(track.path.resolve() == path.resolve() for track in self.tracks):
            self.selected = next(
                index for index, track in enumerate(self.tracks)
                if track.path.resolve() == path.resolve()
            )
            return
        self.tracks.append(Track(path, path.stem.replace("_", " "), audio_duration(path)))
        self.selected = len(self.tracks) - 1

    def handle_event(self, event):
        if self.state == self.PLAYING:
            quick_exit = pygame.Rect(24, 12, 132, 32)
            if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                if quick_exit.collidepoint(event.pos):
                    self.return_to_menu()
                    return
                if self.game.paused:
                    for index, (_, rect) in enumerate(self.PAUSE_BUTTONS):
                        if rect.collidepoint(event.pos):
                            self._pause_action(index)
                            return
            if event.type == pygame.KEYDOWN:
                if self.game.paused:
                    if event.key in (pygame.K_UP, pygame.K_DOWN):
                        direction = -1 if event.key == pygame.K_UP else 1
                        self.pause_selected = (self.pause_selected + direction) % len(self.PAUSE_BUTTONS)
                    elif event.key in (pygame.K_RETURN, pygame.K_SPACE):
                        self._pause_action(self.pause_selected)
                    elif event.key == pygame.K_ESCAPE:
                        self._pause_action(0)
                elif event.key == pygame.K_ESCAPE:
                    self.game.toggle_pause()
                    self.pause_selected = 0
                else:
                    self.game.handle_key(event.key)
            elif event.type == pygame.KEYUP:
                self.game.release_key(event.key)
            return

        if self.state == self.CONTROLS:
            if event.type == pygame.KEYDOWN and event.key in (pygame.K_ESCAPE, pygame.K_RETURN):
                self.state = self.MENU
            elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                if pygame.Rect(375, 610, 250, 54).collidepoint(event.pos):
                    self.state = self.MENU
            return

        if self.state == self.RESULTS:
            if event.type == pygame.KEYDOWN and event.key in (pygame.K_RETURN, pygame.K_ESCAPE):
                self.state = self.MENU
            elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                if pygame.Rect(375, 550, 250, 54).collidepoint(event.pos):
                    self.state = self.MENU
            return

        if event.type == pygame.MOUSEWHEEL:
            max_scroll = max(0, len(self.tracks) * 64 - 385)
            self.scroll = min(max_scroll, max(0, self.scroll - event.y * 45))
        elif event.type == pygame.KEYDOWN:
            if event.key == pygame.K_UP:
                self.selected = max(0, self.selected - 1)
            elif event.key == pygame.K_DOWN:
                self.selected = min(len(self.tracks) - 1, self.selected + 1)
            elif event.key in (pygame.K_RETURN, pygame.K_SPACE):
                self.start_selected()
            elif event.key == pygame.K_ESCAPE:
                self.state = self.MENU
        elif event.type == pygame.DROPFILE:
            self.add_dropped_track(event.file)
        elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            for index in range(len(self.tracks)):
                y = 228 + index * 64 - self.scroll
                if pygame.Rect(65, y, 560, 56).collidepoint(event.pos):
                    self.selected = index
                    break
            for index, difficulty in enumerate(DIFFICULTIES):
                if pygame.Rect(680 + index * 92, 580, 82, 38).collidepoint(event.pos):
                    self.difficulty = difficulty
            if pygame.Rect(720, 500, 205, 56).collidepoint(event.pos):
                self.start_selected()
            if pygame.Rect(710, 425, 225, 52).collidepoint(event.pos):
                self.state = self.CONTROLS

    def update(self):
        if self.state == self.PLAYING:
            self.game.update()
            if self.game.finished:
                self.state = self.RESULTS

    def draw_menu(self):
        self.screen.fill(BG)
        draw_text(self.screen, "Spotify Rhythm", self.title_font, WHITE, (52, 39))
        draw_text(self.screen, "Выбери трек и попади в ритм", self.small_font, MUTED, (52, 94))

        draw_text(self.screen, "ТВОЯ МУЗЫКА", self.small_font, MUTED, (65, 160))
        list_area = pygame.Rect(55, 190, 590, 420)
        self.screen.set_clip(list_area)
        for index, track in enumerate(self.tracks):
            y = 210 + index * 64 - self.scroll
            rect = pygame.Rect(65, y, 560, 56)
            background = CARD_HOVER if index == self.selected else CARD
            pygame.draw.rect(self.screen, background, rect, border_radius=7)
            pygame.draw.rect(self.screen, GREEN if index == self.selected else background, (78, y + 12, 4, 32), border_radius=2)
            draw_text(self.screen, track.title[:42], self.font, WHITE, (96, y + 7))
            draw_text(self.screen, format_time(track.duration), self.small_font, MUTED, (96, y + 32))
        if not self.tracks:
            draw_text(self.screen, "Пока нет треков", self.font, WHITE, (80, 225))
        self.screen.set_clip(None)

        pygame.draw.rect(self.screen, CARD, (675, 185, 270, 425), border_radius=12)
        draw_text(self.screen, "СЛОЖНОСТЬ", self.small_font, MUTED, (700, 220))
        for index, difficulty in enumerate(DIFFICULTIES):
            rect = pygame.Rect(680 + index * 92, 580, 82, 38)
            selected = difficulty == self.difficulty
            pygame.draw.rect(self.screen, GREEN if selected else CARD_HOVER, rect, border_radius=18)
            label = self.small_font.render(difficulty, True, WHITE)
            self.screen.blit(label, label.get_rect(center=rect.center))
        controls_button = pygame.Rect(710, 425, 225, 52)
        pygame.draw.rect(self.screen, CARD_HOVER, controls_button, border_radius=26)
        controls_label = self.button_font.render("Управление", True, WHITE)
        self.screen.blit(controls_label, controls_label.get_rect(center=controls_button.center))

        button = pygame.Rect(720, 500, 205, 56)
        pygame.draw.rect(self.screen, GREEN if self.tracks else CARD_HOVER, button, border_radius=28)
        label = self.button_font.render("▶   ИГРАТЬ" if self.tracks else "НЕТ ТРЕКОВ", True, WHITE)
        self.screen.blit(label, label.get_rect(center=button.center))
        if self.error_message:
            draw_text(self.screen, self.error_message[:42], self.small_font, (255, 110, 110), (65, 620))
        hint = pygame.Surface((WIDTH - 96, 38), pygame.SRCALPHA)
        hint.fill((24, 24, 24, 210))
        self.screen.blit(hint, (48, 648))
        hint_text = "Выбери трек или перетащи MP3 прямо в окно  •  Стрелки — дорожки  •  ESC — Пауза"
        draw_text(self.screen, hint_text, self.small_font, MUTED, (64, 659))

    def draw_controls(self):
        self.screen.fill(BG)
        title = self.title_font.render("Управление", True, WHITE)
        self.screen.blit(title, title.get_rect(center=(WIDTH // 2, 70)))
        draw_text(self.screen, "КЛАВИШИ-СТРЕЛКИ", self.small_font, MUTED, (365, 145))
        key_names = ("←", "↓", "↑", "→")
        lane_names = ("1-я дорожка", "2-я дорожка", "3-я дорожка", "4-я дорожка")
        for index, key in enumerate(key_names):
            x = 225 + index * 145
            shadow = pygame.Rect(x + 5, 210 + 7, 100, 100)
            keycap = pygame.Rect(x, 210, 100, 100)
            pygame.draw.rect(self.screen, (8, 8, 8), shadow, border_radius=14)
            pygame.draw.rect(self.screen, CARD_HOVER, keycap, border_radius=14)
            pygame.draw.rect(self.screen, GREEN if index < 2 else GREEN_HOVER, keycap, 3, border_radius=14)
            key_label = self.title_font.render(key, True, WHITE)
            self.screen.blit(key_label, key_label.get_rect(center=keycap.center))
            lane_label = self.small_font.render(lane_names[index], True, MUTED)
            self.screen.blit(lane_label, lane_label.get_rect(center=(keycap.centerx, 335)))
        lines = (
            "Нажимай клавишу, когда нота пересекает зелёную линию.",
            "ESC — пауза; в меню паузы можно продолжить или выйти.",
            "ENTER / ЛКМ — выбрать трек.",
            "PERFECT — точное попадание, GOOD — попадание рядом.",
            "Комбо увеличивает множитель счёта: x2, x3, x4.",
        )
        for index, text in enumerate(lines):
            line = self.font.render(text, True, TEXT if index < 3 else MUTED)
            self.screen.blit(line, line.get_rect(center=(WIDTH // 2, 405 + index * 38)))
        back_button = pygame.Rect(375, 610, 250, 54)
        pygame.draw.rect(self.screen, GREEN, back_button, border_radius=27)
        label = self.button_font.render("Назад в меню", True, WHITE)
        self.screen.blit(label, label.get_rect(center=back_button.center))

    def draw_pause(self):
        shade = pygame.Surface((WIDTH, HEIGHT), pygame.SRCALPHA)
        shade.fill((0, 0, 0, 190))
        self.screen.blit(shade, (0, 0))
        title = self.title_font.render("Пауза", True, WHITE)
        self.screen.blit(title, title.get_rect(center=(WIDTH // 2, 230)))
        for index, (text, rect) in enumerate(self.PAUSE_BUTTONS):
            color = GREEN if index == self.pause_selected else CARD_HOVER
            pygame.draw.rect(self.screen, color, rect, border_radius=29)
            label = self.button_font.render(text, True, WHITE)
            self.screen.blit(label, label.get_rect(center=rect.center))

    def draw_results(self):
        self.screen.fill(BG)
        game = self.game
        label = self.small_font.render("ТРЕК ЗАВЕРШЁН", True, GREEN)
        self.screen.blit(label, label.get_rect(center=(WIDTH // 2, 118)))
        title = self.title_font.render(game.track.title, True, WHITE)
        self.screen.blit(title, title.get_rect(center=(WIDTH // 2, 185)))
        lines = (
            (f"РАНГ  {game.rank}", self.title_font, GREEN, 260),
            (f"Счёт: {game.score}", self.font, WHITE, 340),
            (f"Максимальное комбо: {game.max_combo}", self.font, WHITE, 382),
            (f"Точность: {game.accuracy:.1f}%", self.font, WHITE, 424),
            (
                f"PERFECT {game.perfect}     GOOD {game.good}     MISS {game.misses}",
                self.small_font,
                MUTED,
                474,
            ),
        )
        for text, font, color, y in lines:
            label = font.render(text, True, color)
            self.screen.blit(label, label.get_rect(center=(WIDTH // 2, y)))
        button = pygame.Rect(375, 550, 250, 54)
        pygame.draw.rect(self.screen, GREEN, button, border_radius=27)
        label = self.button_font.render("В МЕНЮ", True, WHITE)
        self.screen.blit(label, label.get_rect(center=button.center))

    def draw(self):
        if self.state == self.MENU:
            self.draw_menu()
        elif self.state == self.CONTROLS:
            self.draw_controls()
        elif self.state == self.PLAYING:
            self.game.draw(self.screen)
            if self.game.paused:
                self.draw_pause()
        else:
            self.draw_results()


def main():
    pygame.display.init()
    pygame.font.init()
    screen = pygame.display.set_mode((WIDTH, HEIGHT))
    pygame.display.set_caption(TITLE)

    audio_enabled = False
    try:
        pygame.mixer.init(frequency=44100, size=-16, channels=2, buffer=512)
        audio_enabled = True
    except pygame.error:
        # Игра останется доступна в беззвучном режиме.
        pass

    app = GameApp(screen, audio_enabled)
    clock = pygame.time.Clock()
    running = True
    while running:
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                running = False
            else:
                app.handle_event(event)
        app.update()
        app.draw()
        pygame.display.flip()
        clock.tick(FPS)

    if audio_enabled:
        pygame.mixer.quit()
    pygame.quit()


if __name__ == "__main__":
    main()
