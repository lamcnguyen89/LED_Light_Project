"""Read project-root .env settings, with process environment taking precedence."""
import os
from pathlib import Path

from dotenv import dotenv_values

PROJECT_ROOT = Path(__file__).resolve().parents[1]
INPUT_FOLDER = PROJECT_ROOT / "Input"


def read_environment():
    # Use an explicit path so manual startup works from any working directory.
    # Do not execute shell commands or expand references to other variables.
    values = dotenv_values(PROJECT_ROOT / ".env", interpolate=False)
    return {**{key: value for key, value in values.items() if value is not None}, **os.environ}


def read_matrix_size(environment=None):
    """Read positive matrix dimensions in pixels, defaulting to 20 by 15."""
    if environment is None:
        environment = read_environment()
    dimensions = []
    for key, default in (("LEDART_MATRIX_WIDTH", 20), ("LEDART_MATRIX_HEIGHT", 15)):
        try:
            value = int(environment.get(key, default))
        except (TypeError, ValueError):
            raise ValueError(f"{key} must be a positive integer.") from None
        if value < 1:
            raise ValueError(f"{key} must be a positive integer.")
        dimensions.append(value)
    return tuple(dimensions)
