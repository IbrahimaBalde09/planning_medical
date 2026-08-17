def explain_decision(row_dict, final_score):
    reasons = []

    if row_dict["specialite_match"]:
        reasons.append("✔ spécialité compatible")

    if row_dict["med_poste_recent_count"] > 2:
        reasons.append("✔ expérience récente sur ce poste")

    if row_dict["days_since_last_shift"] >= 3:
        reasons.append("✔ repos suffisant")

    if row_dict["med_week_hours"] < 30:
        reasons.append("✔ charge hebdomadaire faible")

    if row_dict["med_night_rate"] > 0.5:
        reasons.append("⚠ beaucoup de nuits récemment")

    if row_dict["med_weekend_rate"] > 0.5:
        reasons.append("⚠ beaucoup de week-ends récemment")

    return {
        "score": round(final_score, 3),
        "explanations": reasons
    }