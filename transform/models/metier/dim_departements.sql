-- Couche métier : un département par ligne, avec sa région et sa surface.
-- La géométrie est exportée en GeoJSON (texte) pour que n'importe quel outil de
-- restitution puisse tracer une carte sans l'extension spatiale.
-- Australie : le sigle de l'État suit le nom de la région, qui ne dit pas toujours où elle est
-- (« North NRM Region » est en Tasmanie).

select
    d.code_departement,
    d.nom_departement{% if pays() == 'australie' %}
        -- « ACT » et « South East NSW » le portent déjà.
        || case when regexp_matches(d.nom_departement, '(^| )' || d.code_region || '$') then ''
            else ' (' || d.code_region || ')' end as nom_departement{% endif %},
    d.code_region,
    r.nom_region,
    d.est_metropole,
    d.superficie_km2,
    ST_AsGeoJSON(d.geometrie) as geometrie_geojson
from {{ ref('stg_ref__departements') }} as d
left join {{ ref('regions') }} as r using (code_region)
