-- Couche métier : une commune de métropole par ligne, avec son centre et son département.
-- Sert d'index à la recherche par commune du site (le centre suffit pour chercher les feux
-- alentour) et de fond à la carte des feux zoomée sur un département (contour allégé).

select
    c.code as code_commune,
    c.nom as nom_commune,
    c.code_departement,
    d.nom_departement,
    round(c.latitude, 5) as latitude,
    round(c.longitude, 5) as longitude,
    c.contour_carte
from {{ source('referentiel', 'ref_communes_centres') }} as c
left join {{ ref('dim_departements') }} as d using (code_departement)
