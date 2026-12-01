"""Noms de mois en français, comme l'ancienne application Gradio."""

from __future__ import annotations

MONTHS_FR = {
    "01": "Janvier",
    "02": "Février",
    "03": "Mars",
    "04": "Avril",
    "05": "Mai",
    "06": "Juin",
    "07": "Juillet",
    "08": "Août",
    "09": "Septembre",
    "10": "Octobre",
    "11": "Novembre",
    "12": "Décembre",
}


def month_decoder(month: str) -> str:
    """'07' -> 'Juillet' (accepte aussi '7')."""
    return MONTHS_FR[f"{int(month):02d}"]


def label_for(rel_path: str, photos_dir: str = "Photos") -> str:
    """« Photos/2024/07/IMG_0042.JPG » -> « Juillet 2024 ».

    Retourne une chaîne vide si le chemin n'a pas la structure YYYY/MM attendue.
    """
    parts = [p for p in rel_path.split("/") if p]
    base = [p for p in photos_dir.split("/") if p]
    if len(parts) < len(base) + 2:
        return ""
    year, month = parts[len(base)], parts[len(base) + 1]
    if not (year.isdigit() and month.isdigit()):
        return ""
    try:
        return f"{month_decoder(month)} {year}"
    except (KeyError, ValueError):
        return ""
