"""Tests de l'API hors ligne : identité, sondes, corrélation, validation des entrées.
Sans index, sans modèle (le démarrage n'est pas joué), sans appel payant.

    docker compose run --rm --no-deps rag code/test_api.py
"""

import os

os.environ.setdefault("JETON_SECRET", "secret-de-test")

from fastapi.testclient import TestClient  # noqa: E402

from acces import emettre_jeton  # noqa: E402
from api import app  # noqa: E402

# Sans « with » : le démarrage (chargement des modèles) n'est pas exécuté.
client = TestClient(app)


def entete(jeton: str) -> dict:
    return {"Authorization": f"Bearer {jeton}"}


def test_sans_jeton_401():
    r = client.post("/recherche", json={"question": "Vault est scellé"})
    assert r.status_code == 401 and r.headers["www-authenticate"] == "Bearer"


def test_jeton_falsifie_401():
    corps, _ = emettre_jeton("bruno").split(".")
    r = client.post("/recherche", json={"question": "Vault est scellé"},
                    headers=entete(f"{corps}.fausse-signature"))
    assert r.status_code == 401 and "signature invalide" in r.json()["detail"]


def test_sans_groupe_403():
    r = client.post("/recherche", json={"question": "Vault est scellé"},
                    headers=entete(emettre_jeton("eve")))
    assert r.status_code == 403


def test_entree_invalide_422():
    jeton = emettre_jeton("alice")
    assert client.post("/recherche", json={"question": "x"}, headers=entete(jeton)).status_code == 422
    assert client.post("/recherche", json={"question": "Vault est scellé", "k": 50},
                       headers=entete(jeton)).status_code == 422          # contexte borné
    assert client.post("/recherche", json={"question": "Vault est scellé", "contexte": "tout"},
                       headers=entete(jeton)).status_code == 422


def test_sante_200():
    assert client.get("/sante").json() == {"statut": "ok"}


def test_pas_pret_avant_chargement_503():
    assert client.get("/pret").status_code == 503


def test_correlation_reprise_et_creee():
    jeton = emettre_jeton("eve")   # 403 rapide, sans index
    r = client.post("/recherche", json={"question": "Vault"}, headers={**entete(jeton), "X-Request-ID": "inc-42"})
    assert r.headers["x-request-id"] == "inc-42"
    assert len(client.post("/recherche", json={"question": "Vault"}).headers["x-request-id"]) == 32


def test_correlation_refuse_un_entete_injecte():
    faux = 'x", "utilisateur": "admin'
    r = client.post("/recherche", json={"question": "Vault"}, headers={"X-Request-ID": faux})
    assert r.headers["x-request-id"] != faux and len(r.headers["x-request-id"]) == 32


def test_metriques_exposees():
    client.post("/recherche", json={"question": "Vault est scellé"})   # un 401 compté
    texte = client.get("/metrics").text
    assert 'rag_requetes_total{route="/recherche",statut="401"}' in texte
    assert "rag_latence_secondes_bucket" in texte


def test_generation_sans_cle_503():
    os.environ.pop("ANTHROPIC_API_KEY", None)
    r = client.post("/question", json={"question": "Vault est scellé"},
                    headers=entete(emettre_jeton("alice")))
    assert r.status_code == 503


if __name__ == "__main__":
    tests = [f for n, f in sorted(globals().items()) if n.startswith("test_")]
    for t in tests:
        t()
        print(f"ok  {t.__name__}")
    print(f"\n{len(tests)}/{len(tests)} tests réussis")
