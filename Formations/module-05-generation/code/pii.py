"""Masquage des données personnelles AVANT le calcul des embeddings (module 3).

Des règles simples (expressions régulières) pour les formats stables : e-mail, IBAN,
téléphone français. Les noms de personnes demandent une reconnaissance d'entités
(Presidio, spaCy) : hors de portée des expressions régulières.
"""

import re

PATTERNS = {
    "EMAIL": re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.[a-z]{2,}\b", re.IGNORECASE),
    # 2 lettres pays + 2 chiffres de contrôle + 11 à 30 caractères, par groupes de 4
    "IBAN": re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,3})?\b"),
    # 0X XX XX XX XX ou +33 X XX XX XX XX, séparateurs espace, point ou tiret
    "TEL": re.compile(r"(?<![\w+])(?:\+33 ?|0)[1-9](?:[ .-]?\d{2}){4}(?!\d)"),
}


def mask_pii(text: str) -> tuple[str, dict[str, int]]:
    """Remplace chaque donnée détectée par [EMAIL], [IBAN] ou [TEL] ; renvoie aussi le
    nombre de remplacements par type (à journaliser, contrairement au texte)."""
    counts = {}
    for label, pattern in PATTERNS.items():
        text, n = pattern.subn(f"[{label}]", text)
        if n:
            counts[label] = n
    return text, counts
