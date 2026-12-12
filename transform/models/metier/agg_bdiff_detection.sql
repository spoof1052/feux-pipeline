-- Taux de détection des feux déclarés, par année et classe de surface.
-- Seuls les feux de métropole dont la commune a été localisée comptent : les autres ne
-- peuvent pas être vus (hors de la zone interrogée, ou sans position).

select
    annee || '-' || ordre_classe_surface as annee_classe_id,
    annee,
    classe_surface,
    ordre_classe_surface,
    count(*) as nb_feux,
    count(*) filter (where est_vu) as nb_vus,
    count(*) filter (where est_vu_modis) as nb_vus_modis,
    count(*) filter (where est_vu_viirs) as nb_vus_viirs,
    count(*) filter (where viirs_disponible) as nb_feux_periode_viirs,
    count(*) filter (where est_vu_firms) as nb_vus_firms,
    count(*) filter (where est_vu_effis) as nb_vus_effis,
    count(*) filter (where est_vu_effis and not est_vu_firms) as nb_vus_effis_seul,
    count(*) filter (where effis_disponible) as nb_feux_periode_effis,
    round(sum(surface_ha), 2) as surface_ha,
    round(sum(surface_ha) filter (where est_vu), 2) as surface_vue_ha
from {{ ref('fct_incendies_declares') }}
where commune_trouvee and est_metropole
group by all
