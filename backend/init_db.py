"""
Initialize database script - can be run from backend directory
"""
import sys
from pathlib import Path

# Ensure we can import app module
backend_dir = Path(__file__).parent
if str(backend_dir) not in sys.path:
    sys.path.insert(0, str(backend_dir))

from app.utils.init_db import init_db

if __name__ == "__main__":
    init_db()

