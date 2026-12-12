"""Contrôle d'accès au RETRIEVAL : qui demande, et quels passages il a le droit de lire.

Trois règles, dans cet ordre :

1. Les groupes de l'utilisateur viennent d'un JETON VÉRIFIÉ, jamais de la requête.
   En production : un jeton OIDC (Keycloak) dont l'API vérifie la signature. Ici, pour
   rester hors ligne : un jeton signé HMAC-SHA256 avec un secret partagé. Même idée :
   modifier les groupes casse la signature.
2. Le filtre est appliqué DANS la requête vectorielle (Qdrant), pas après la génération.
   Un passage que le modèle a lu peut fuiter : dans la réponse, dans un résumé, dans une
   reformulation. Filtrer la réponse ne suffit pas.
3. Pas de métadonnée de droits = pas d'accès. Un passage sans `allowed_groups` ne
   correspond à aucun groupe : il est invisible. Un utilisateur sans groupe ne voit rien.
"""

import base64
import hashlib
import hmac
import json
import os
import time
from dataclasses import dataclass

from qdrant_client import models

# Secret de signature. En production : dans Vault (module 9), jamais dans le code.
# La valeur par défaut ne sert qu'aux labs hors ligne.
SECRET = os.getenv("JETON_SECRET", "secret-de-lab-a-ne-pas-utiliser-en-production").encode()
DUREE = 3600  # validité d'un jeton, en secondes


@dataclass(frozen=True)
class Utilisateur:
    id: str
    groupes: tuple[str, ...]


class AccesRefuse(Exception):
    pass


# Annuaire du lab (en production : l'annuaire LDAP derrière Keycloak).
ANNUAIRE = {
    "alice": ("infra", "astreinte"),     # ingénieure d'astreinte
    "bruno": ("rh",),                    # gestionnaire RH
    "chloe": ("juridique",),             # juriste
    "david": ("infra", "rh"),            # deux casquettes
    "eve": (),                           # compte sans aucun groupe
}


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _unb64(texte: str) -> bytes:
    return base64.urlsafe_b64decode(texte + "=" * (-len(texte) % 4))


def emettre_jeton(uid: str, maintenant: float | None = None) -> str:
    """Rôle du fournisseur d'identité : il connaît les groupes, il signe."""
    if uid not in ANNUAIRE:
        raise AccesRefuse(f"utilisateur inconnu : {uid}")
    t = int(maintenant if maintenant is not None else time.time())
    corps = _b64(json.dumps({"sub": uid, "groups": list(ANNUAIRE[uid]), "exp": t + DUREE},
                            separators=(",", ":")).encode())
    signature = _b64(hmac.new(SECRET, corps.encode(), hashlib.sha256).digest())
    return f"{corps}.{signature}"


def verifier_jeton(jeton: str, maintenant: float | None = None) -> Utilisateur:
    """Rôle de l'API RAG : elle ne croit que ce qui est signé et non expiré."""
    try:
        corps, signature = jeton.split(".")
    except ValueError:
        raise AccesRefuse("jeton mal formé") from None
    attendue = _b64(hmac.new(SECRET, corps.encode(), hashlib.sha256).digest())
    # compare_digest : comparaison en temps constant (pas d'indice sur la signature)
    if not hmac.compare_digest(signature, attendue):
        raise AccesRefuse("signature invalide")
    donnees = json.loads(_unb64(corps))
    if donnees["exp"] < (maintenant if maintenant is not None else time.time()):
        raise AccesRefuse("jeton expiré")
    return Utilisateur(donnees["sub"], tuple(donnees["groups"]))


def utilisateur_de_lab(uid: str) -> Utilisateur:
    """Raccourci des scripts de lab : émet puis vérifie, comme le ferait l'API."""
    return verifier_jeton(emettre_jeton(uid))


# Profil par défaut des bancs d'essai des modules 1 à 7 : l'astreinte infra.
ASTREINTE = Utilisateur("alice", ANNUAIRE["alice"])


def filtre_droits(utilisateur: Utilisateur, autres: list | None = None) -> models.Filter:
    """Filtre Qdrant : au moins un groupe en commun avec le passage, ET les autres
    conditions (service, doc_id…). Un utilisateur sans groupe est refusé ici, avant toute
    requête : MatchAny sur une liste vide n'a pas de sens, et le cas doit être explicite."""
    if not utilisateur.groupes:
        raise AccesRefuse(f"{utilisateur.id} n'appartient à aucun groupe")
    droits = models.FieldCondition(key="allowed_groups",
                                   match=models.MatchAny(any=list(utilisateur.groupes)))
    # Module 8 : les passages marqués suspects à l'ingestion (injection.py) sont exclus.
    # Un passage sans le champ n'est pas exclu : must_not ne vise que suspect == true.
    suspect = models.FieldCondition(key="suspect", match=models.MatchValue(value=True))
    return models.Filter(must=[droits, *(autres or [])], must_not=[suspect])


def peut_lire(utilisateur: Utilisateur, payload: dict) -> bool:
    """Le même contrôle, en Python : pour les TESTS (vérifier ce que Qdrant a renvoyé),
    pas pour filtrer en production (trop tard : le passage a déjà été lu)."""
    return bool(set(utilisateur.groupes) & set(payload.get("allowed_groups") or []))
