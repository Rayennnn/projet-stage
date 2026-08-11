from fastapi import FastAPI
from datetime import datetime, timedelta

app = FastAPI()
TOTAL = 1_000_000
BASE_DATE = datetime(2026, 1, 1)

@app.get("/records")
def get_records(offset: int = 0, limit: int = 1000):
    if offset >= TOTAL:
        return []
    end = min(offset + limit, TOTAL)
    return [
        {
            "id": i,
            "nom": f"Client_{i}",
            "updated_at": (BASE_DATE + timedelta(minutes=i)).isoformat()
        }
        for i in range(offset, end)
    ]