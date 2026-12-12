import duckdb

from feux_pipeline import non_regression as nr

SORTES = {"lignes.t": nr.STOCK, "part_x": nr.PART}


def test_comparer_stocks_et_parts():
    avant = {"lignes.t": 1000.0, "part_x": 10.0}
    v = nr.comparer({"lignes.t": 1005.0, "part_x": 10.5}, SORTES, avant)
    assert not v.bloque and v.alertes == []
    v = nr.comparer({"lignes.t": 980.0, "part_x": 12.0}, SORTES, avant)
    assert v.bloque and v.bloquants[0].startswith("lignes.t : 1 000 → 980 (-2.0%)")
    assert v.alertes == ["part_x : 10.00 % → 12.00 %"]
    v = nr.comparer({"lignes.t": 1300.0, "part_x": 10.0}, SORTES, avant)
    assert not v.bloque and len(v.alertes) == 1  # hausse forte : rattrapage ?
    v = nr.comparer({"lignes.t": 500.0, "part_x": 10.0}, SORTES, avant, accepter_baisse=True)
    assert not v.bloque and len(v.alertes) == 1


def test_premier_passage_sans_reference():
    v = nr.comparer({"lignes.t": 5.0, "part_x": 50.0}, SORTES, {})
    assert not v.bloque and not v.alertes


def test_mesurer_ignore_les_indicateurs_sans_colonnes():
    con = duckdb.connect()
    con.execute("create schema metier")
    con.execute(
        "create table metier.fct_detections as "
        "select * from (values (true), (false), (true), (true)) t(est_feu_probable)"
    )
    con.execute("create table metier.fct_incendies_declares as select 1 as x")
    tables = [("metier", "fct_detections"), ("metier", "fct_incendies_declares")]
    m = nr.mesurer(con, tables)
    assert m["valeurs"]["lignes.fct_detections"] == 4
    assert m["valeurs"]["feux_probables"] == 3
    assert m["valeurs"]["part_feux_probables"] == 75.0
    assert "part_incendies_declares_vus" not in m["valeurs"]
