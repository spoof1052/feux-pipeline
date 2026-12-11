-- Couche nettoyée : feux de forêt déclarés (BDIFF), un par ligne, avec une classe de surface.
-- La BDIFF ne donne que la commune : la localisation se fait par ses contours (stg_ref__communes).

with source as (

    select * from {{ source('bdiff', 'bdiff_incendies') }}

)

select
    annee || '-' || code_departement || '-' || numero as incendie_id,
    annee,
    numero,
    code_departement,
    code_insee,
    nom_commune,
    -- Heure locale de la première alerte reçue par les pompiers (CODIS).
    alerte_le,
    cast(alerte_le as date) as date_alerte,
    surface_m2 / 10000.0 as surface_ha,
    surface_foret_m2 / 10000.0 as surface_foret_ha,
    case
        when surface_m2 is null then 'inconnue'
        when surface_m2 < 10000 then 'moins de 1 ha'
        when surface_m2 < 100000 then '1 à 10 ha'
        when surface_m2 < 1000000 then '10 à 100 ha'
        else '100 ha et plus'
    end as classe_surface,
    case
        when surface_m2 is null then 0
        when surface_m2 < 10000 then 1
        when surface_m2 < 100000 then 2
        when surface_m2 < 1000000 then 3
        else 4
    end as ordre_classe_surface,
    precision_surfaces,
    nature,
    fichier_source,
    loaded_at as charge_le
from source
