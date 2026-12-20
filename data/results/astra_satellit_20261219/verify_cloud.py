"""Additional validation-only observations. Never input features."""

from archive import DAYS, scene

if __name__ == "__main__":
    for d in DAYS[-23:]:
        scene(d, 51, True)
