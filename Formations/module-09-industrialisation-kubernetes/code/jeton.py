"""Module 9 : émettre un jeton de lab (rôle du fournisseur d'identité) pour appeler l'API.
Le secret est JETON_SECRET, le même que celui de l'API ; en production, c'est l'OIDC.

    python code/jeton.py alice
    kubectl -n rag exec deploy/rag-api -- python code/jeton.py bruno
"""

import sys

from acces import ANNUAIRE, emettre_jeton

if len(sys.argv) != 2 or sys.argv[1] not in ANNUAIRE:
    raise SystemExit(f"usage : jeton.py <{'|'.join(ANNUAIRE)}>")
print(emettre_jeton(sys.argv[1]))
