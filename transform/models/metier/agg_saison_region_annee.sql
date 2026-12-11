-- Couche métier : la saison estivale des feux, par région, par année et par instrument.
-- Répond à « la saison commence-t-elle plus tôt ? ».
--
-- En France, il y a des feux toute l'année : écobuage et brûlages agricoles en fin d'hiver,
-- incendies de végétation en été. Un seuil calculé sur l'année civile mélangerait les deux
-- et donnerait une « saison » de février à octobre, sans signification. On se limite donc à
-- la saison estivale (juin à octobre par défaut, réglable dans dbt_project.yml). La
-- répartition sur toute l'année est dans agg_feux_mois_region.
--
-- Le premier feu de la saison est trop sensible à un événement isolé. Le début de saison est
-- le jour où la région atteint 10 % de ses mailles en feu de la saison, la fin celui des 90 %.
-- MODIS (1 km, depuis 2000) et VIIRS (375 m, depuis 2012) sont calculés séparément, pour ne
-- pas mélanger des résolutions différentes : deux séries, chacune homogène en instrument.
-- MODIS est la plus longue (25 saisons), VIIRS la plus fine et celle qui continue (Terra
-- a cessé d'observer le 1er décembre 2026).
--
-- Une saison n'est comparable que si elle est entièrement couverte par l'ingestion :
-- d'où nb_jours_couverts et est_saison_complete.

with jour_region as (

    select
        code_region,
        instrument,
        date_acquisition,
        annee,
        count(distinct maille_id) as nb_mailles_feu
    from {{ ref('fct_detections') }}
    where est_feu_probable
        and instrument in ('MODIS', 'VIIRS')
        and month(date_acquisition)
            between {{ var('saison_mois_debut') }} and {{ var('saison_mois_fin') }}
    group by code_region, instrument, date_acquisition, annee

),

cumul as (

    select
        *,
        sum(nb_mailles_feu) over (
            partition by code_region, instrument, annee order by date_acquisition
            rows between unbounded preceding and current row
        ) as cumul_mailles,
        sum(nb_mailles_feu) over (partition by code_region, instrument, annee) as total_mailles
    from jour_region

),

saison as (

    select
        code_region,
        instrument,
        annee,
        any_value(total_mailles) as nb_mailles_feu,
        count(*) as nb_jours_avec_feu,
        min(date_acquisition) as premier_jour_feu,
        min(date_acquisition) filter (
            where cumul_mailles >= {{ var('saison_seuil_debut') }} * total_mailles
        ) as date_debut_saison,
        min(date_acquisition) filter (
            where cumul_mailles >= {{ var('saison_seuil_fin') }} * total_mailles
        ) as date_fin_saison,
        arg_max(date_acquisition, nb_mailles_feu) as date_pic
    from cumul
    group by code_region, instrument, annee

),

couverture as (

    select instrument, year(jour) as annee, count(*) as nb_jours_couverts
    from ({{ jours_couverts(par_instrument=true) }}) as j
    where month(jour) between {{ var('saison_mois_debut') }} and {{ var('saison_mois_fin') }}
    group by instrument, year(jour)

)

select
    s.code_region || '-' || s.annee || '-' || s.instrument as region_annee_id,
    s.code_region,
    s.instrument,
    s.annee,
    s.nb_mailles_feu,
    s.nb_jours_avec_feu,
    s.premier_jour_feu,
    s.date_debut_saison,
    dayofyear(s.date_debut_saison) as jour_debut_saison,
    s.date_fin_saison,
    dayofyear(s.date_fin_saison) as jour_fin_saison,
    s.date_pic,
    coalesce(c.nb_jours_couverts, 0) as nb_jours_couverts,
    -- longueur de la saison cette année-là (du 1er du mois de début au dernier jour du mois de fin)
    date_diff(
        'day',
        make_date(s.annee, {{ var('saison_mois_debut') }}, 1),
        last_day(make_date(s.annee, {{ var('saison_mois_fin') }}, 1))
    ) + 1 as nb_jours_saison,
    coalesce(c.nb_jours_couverts, 0) >= date_diff(
        'day',
        make_date(s.annee, {{ var('saison_mois_debut') }}, 1),
        last_day(make_date(s.annee, {{ var('saison_mois_fin') }}, 1))
    ) + 1 as est_saison_complete
from saison as s
left join couverture as c using (instrument, annee)
