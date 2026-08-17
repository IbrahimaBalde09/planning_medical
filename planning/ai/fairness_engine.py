from collections import defaultdict
from typing import Dict


class FairnessEngine:

    def __init__(self):
        self.data = defaultdict(lambda: {
            "hours": 0,
            "night": 0,
            "weekend": 0,
        })

    def update(self, med_id: int, hours: float, is_night: bool, is_weekend: bool):
        self.data[med_id]["hours"] += hours

        if is_night:
            self.data[med_id]["night"] += 1

        if is_weekend:
            self.data[med_id]["weekend"] += 1

    def compute_penalty(self, med_id: int) -> float:
        if med_id not in self.data:
            return 0.0

        avg_hours = sum(d["hours"] for d in self.data.values()) / max(1, len(self.data))
        avg_night = sum(d["night"] for d in self.data.values()) / max(1, len(self.data))
        avg_weekend = sum(d["weekend"] for d in self.data.values()) / max(1, len(self.data))

        d = self.data[med_id]

        penalty = 0

        penalty += max(0, d["hours"] - avg_hours) * 0.02
        penalty += max(0, d["night"] - avg_night) * 0.5
        penalty += max(0, d["weekend"] - avg_weekend) * 0.3

        return penalty