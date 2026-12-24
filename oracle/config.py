"""Настройки. Все значения можно переопределить переменными окружения (см. .env.example)."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.getenv("ORACLE_DATA_DIR", ROOT / "data"))

BINANCE_URL = os.getenv("ORACLE_BINANCE_URL", "https://data-api.binance.vision")
COINBASE_URL = os.getenv("ORACLE_COINBASE_URL", "https://api.exchange.coinbase.com")

HISTORY_DAYS_1H = int(os.getenv("ORACLE_HISTORY_DAYS_1H", "1095"))
HISTORY_DAYS_1D = int(os.getenv("ORACLE_HISTORY_DAYS_1D", "3000"))

FEE = float(os.getenv("ORACLE_FEE", "0.001"))          # на одну сторону
SLIPPAGE = float(os.getenv("ORACLE_SLIPPAGE", "0.0005"))  # на одну сторону

# h - горизонт в свечах; every - как часто публикуется прогноз (сек)
HORIZONS = {
    "1h":  {"interval": "1h", "h": 1,  "every": 3600},
    "24h": {"interval": "1h", "h": 24, "every": 4 * 3600},
    "7d":  {"interval": "1d", "h": 7,  "every": 86400},
}
SECONDS = {"1h": 3600, "1d": 86400}
MODEL_VERSION = "mvp-1"
