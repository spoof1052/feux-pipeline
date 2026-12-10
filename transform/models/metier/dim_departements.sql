-- Couche métier : un département par ligne, avec sa région et sa surface.
-- La géométrie est exportée en GeoJSON (texte) pour que n'importe quel outil de
-- restitution puisse tracer une carte sans l'extension spatiale.

select
    d.code_departement,
    d.nom_departement,
    d.code_region,
    r.nom_region,
    d.est_metropole,
    d.superficie_km2,
    ST_AsGeoJSON(d.geometrie) as geometrie_geojson
from {{ ref('stg_ref__departements') }} as d
left join {{ ref('regions') }} as r using (code_region)
