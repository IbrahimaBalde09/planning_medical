from datetime import date, timedelta


class FatigueSimulator:

    def __init__(self):
        self.history = {}

    def update(self, med_id, day, hours, is_night):
        self.history.setdefault(med_id, []).append({
            "day": day,
            "hours": hours,
            "night": is_night
        })

    def compute_fatigue(self, med_id, current_day):
        data = self.history.get(med_id, [])

        fatigue = 0
        recent_7 = 0
        recent_28 = 0
        night_count = 0

        for d in data:
            delta = (current_day - d["day"]).days

            if delta <= 7:
                recent_7 += d["hours"]

            if delta <= 28:
                recent_28 += d["hours"]

            if d["night"] and delta <= 7:
                night_count += 1

        fatigue += recent_7 * 0.02
        fatigue += recent_28 * 0.01
        fatigue += night_count * 0.5

        return min(1.0, fatigue)