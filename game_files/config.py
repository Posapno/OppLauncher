"""Настройки Spotify Rhythm Game."""

from pathlib import Path

WIDTH = 1000
HEIGHT = 700
FPS = 60
TITLE = "Spotify Rhythm"

BG = (18, 18, 18)             # #121212
CARD = (24, 24, 24)           # #181818
CARD_HOVER = (42, 42, 42)
GREEN = (29, 185, 84)         # #1DB954
GREEN_HOVER = (30, 215, 96)
WHITE = (255, 255, 255)
TEXT = (235, 235, 235)
MUTED = (165, 165, 165)
LANE = (32, 32, 32)
LINE = (70, 70, 70)
RED = (235, 70, 70)

LANE_KEYS = ("←", "↓", "↑", "→")
KEY_TO_LANE = {"left": 0, "down": 1, "up": 2, "right": 3}
DIFFICULTIES = {
    "Easy": {"density": 0.5, "fall_speed": 300},
    "Normal": {"density": 1.0, "fall_speed": 390},
    "Hard": {"density": 2.0, "fall_speed": 490},
}
DEFAULT_BPM = 120

ROOT_DIR = Path(__file__).resolve().parent
TRACKS_DIR = ROOT_DIR / "tracks"
SUPPORTED_AUDIO = {".mp3", ".ogg", ".wav"}
