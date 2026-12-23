"""Streamlit entry point for local or hosted deployment."""
from pathlib import Path
import sys

# Ensure the src-layout package is importable on platforms that install only requirements.txt.
_SRC = Path(__file__).resolve().parents[1] / "src"
if _SRC.is_dir():
    try:
        import customer_segmentation  # noqa: F401
    except ImportError:
        sys.path.insert(0, str(_SRC))

from customer_segmentation.dashboard.app import main  # noqa: E402

main()
