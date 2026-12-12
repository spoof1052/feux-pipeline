-- Départs de grands feux selon la sécheresse : combien de départements-jours dans chaque
-- classe de « jours sans pluie », et combien de grands feux y ont démarré. Séparé entre la
-- saison estivale et le reste de l'année (écobuages d'hiver, autre mécanique).

with classes as (

    select
        *,
        case
            when jours_sans_pluie is null then null
            when jours_sans_pluie = 0 then 1
            when jours_sans_pluie <= 3 then 2
            when jours_sans_pluie <= 7 then 3
            when jours_sans_pluie <= 14 then 4
            when jours_sans_pluie <= 30 then 5
            else 6
        end as ordre_classe,
        mois between {{ var('saison_mois_debut') }} and {{ var('saison_mois_fin') }} as est_saison
    from {{ ref('fct_meteo_departement_jour') }}

)

select
    case when est_saison then 'saison' else 'hors_saison' end || '-' || ordre_classe as classe_id,
    est_saison,
    ordre_classe,
    case ordre_classe
        when 1 then 'pluie le jour même'
        when 2 then '1 à 3 jours'
        when 3 then '4 à 7 jours'
        when 4 then '8 à 14 jours'
        when 5 then '15 à 30 jours'
        else 'plus de 30 jours'
    end as classe_jours_sans_pluie,
    count(*) as nb_departements_jours,
    sum(nb_departs_grands_feux) as nb_departs_grands_feux,
    round(1000 * sum(nb_departs_grands_feux)::double / count(*), 3) as departs_pour_1000_jours
from classes
where ordre_classe is not null
group by all
