-- Couche métier : activité des feux probables par jour et par département.
-- Répond à « quelles régions brûlent le plus » (en sommant par région) et sert de base
-- aux séries temporelles du tableau de bord.
--
-- Deux mesures complémentaires :
-- - nb_detections : simple à comprendre, mais dépend du nombre de satellites en service
--   (deux VIIRS aujourd'hui, un seul certaines années) ;
-- - nb_mailles_feu : nombre de mailles (~1 km²) touchées dans la journée, tous satellites
--   confondus. Une même zone vue par deux satellites ne compte qu'une fois : c'est la mesure
--   à utiliser pour comparer des années entre elles.

select
    date_acquisition,
    code_departement,
    any_value(code_region) as code_region,
    count(*) as nb_detections,
    count(*) filter (where instrument = 'VIIRS') as nb_detections_viirs,
    count(distinct maille_id) as nb_mailles_feu,
    round(sum(frp_mw), 1) as frp_total_mw,
    max(frp_mw) as frp_max_mw
from {{ ref('fct_detections') }}
where est_feu_probable
group by date_acquisition, code_departement
