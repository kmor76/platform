import sys
from pathlib import Path

# Позволяет запускать pytest из каталога образа без установки пакета app.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
