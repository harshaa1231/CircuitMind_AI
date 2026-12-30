"""Puts services/api on sys.path so tests import the `cm` package."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
