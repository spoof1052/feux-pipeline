from __future__ import annotations

import pytest

from feux_pipeline import ifm


def test_exemple_van_wagner():
    # Exemple de Van Wagner et Pickett (1985), trois jours d'avril depuis 85 / 6 / 15.
    jours = [(4, 17.0, 42.0, 25.0, 0.0), (4, 20.0, 21.0, 25.0, 2.4), (4, 8.5, 40.0, 17.0, 0.0)]
    attendu = [(10.1, 19.0, 8.5, 87.7), (9.3, 23.6, 10.4, 86.2), (7.6, 26.1, 11.8, 87.0)]
    for valeurs, ref in zip(ifm.serie(jours), attendu, strict=True):
        assert valeurs == pytest.approx(ref, abs=0.06)


def test_jour_manquant_laisse_les_codes():
    jours = [(7, 30.0, 20.0, 20.0, 0.0), (7, None, 20.0, 20.0, 0.0), (7, 30.0, 20.0, 20.0, 0.0)]
    premier, manquant, suivant = ifm.serie(jours)
    assert manquant is None
    assert suivant == ifm.serie([jours[0], jours[2]])[1]
    # Grosse pluie : les codes de sécheresse retombent.
    apres_pluie = ifm.serie([jours[0], (7, 20.0, 80.0, 10.0, 40.0)])[1]
    assert apres_pluie[1] < premier[1] and apres_pluie[0] < premier[0]
