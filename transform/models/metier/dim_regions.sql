-- Couche métier : une région par ligne, avec sa surface (somme de ses départements)
-- pour comparer des régions de tailles différentes (mailles-jours pour 10 000 km² sur le site),
-- et son contour : l'union de ceux de ses départements (premier niveau de la carte des feux),
-- rendus valides avant : certains contours (Bretagne, Polynésie) font échouer l'union sinon.

select
    r.code_region,
    r.nom_region,
    count(d.code_departement) as nb_departements,
    bool_and(d.est_metropole) as est_metropole,
    sum(d.superficie_km2) as superficie_km2,
    ST_AsGeoJSON(ST_Union_Agg(ST_MakeValid(d.geometrie))) as geometrie_geojson
from {{ ref('regions') }} as r
left join {{ ref('stg_ref__departements') }} as d using (code_region)
where r.pays = '{{ pays() }}'
group by r.code_region, r.nom_region
