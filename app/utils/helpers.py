"""Helper utility functions"""
from decimal import Decimal
import datetime
from typing import Any

def convert_json_safe(obj: Any) -> Any:
    """Convert objects to JSON-safe format"""
    if isinstance(obj, Decimal):
        return float(obj)
    elif isinstance(obj, (datetime.date, datetime.datetime)):
        return obj.isoformat()
    elif isinstance(obj, dict):
        return {k: convert_json_safe(v) for k, v in obj.items()}
    elif isinstance(obj, list):
        return [convert_json_safe(i) for i in obj]
    else:
        return obj