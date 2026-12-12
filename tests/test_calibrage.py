import pytest

from feux_pipeline.calibrage import seuil_equivalent


def test_seuil_equivalent_donne_le_nombre_le_plus_proche():
    tailles = [1, 2, 3, 5, 6, 8, 9, 12]
    assert seuil_equivalent(3, tailles) == 7  # 8, 9, 12 (7 et 8 donnent les mêmes)
    assert seuil_equivalent(4, tailles) == 6  # 6, 8, 9, 12
    # Égalité (4 ou 2 épisodes pour une cible de 3) : le plus petit seuil.
    assert seuil_equivalent(3, [4, 4, 9, 9]) == 1
    assert seuil_equivalent(0, tailles) == 13


def test_seuil_equivalent_sans_episode():
    with pytest.raises(ValueError):
        seuil_equivalent(3, [])
