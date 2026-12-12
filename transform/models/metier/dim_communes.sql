-- Couche métier : une commune de métropole par ligne, avec son centre et son département.
-- Sert d'index à la recherche par commune du site : pas de contour (35 000 contours
-- alourdiraient la base pour rien), le centre suffit pour chercher les feux alentour.

select
    c.code as code_commune,
    c.nom as nom_commune,
    c.code_departement,
    d.nom_departement,
    round(c.latitude, 5) as latitude,
    round(c.longitude, 5) as longitude
from {{ source('referentiel', 'ref_communes_centres') }} as c
left join {{ ref('dim_departements') }} as d using (code_departement)
