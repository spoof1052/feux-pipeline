-- Observabilité : une ligne par exécution du pipeline, quel que soit son lanceur.
--
-- Statut de l'exécution, déduit de ses étapes (meta.pipeline_etapes) :
--   echec      une étape a rencontré une erreur inattendue (réseau, bug...) ;
--   bloquee    un contrôle a fait son travail et arrêté la publication ;
--   publiee    la publication a réussi ;
--   incomplete aucune des trois : exécution en cours, ou arrêtée net (délai dépassé).
-- L'exécution qui construit cette table est forcément « incomplete » à ce moment : le
-- tableau de bord la reconnaît grâce au run_id du manifeste de publication.

with etapes as (

    select * from {{ source('meta', 'pipeline_etapes') }}

),

par_execution as (

    select
        run_id,
        min(debut) as debut,
        max(fin) as fin,
        count(*) as nb_etapes,
        bool_or(statut = 'echec') as a_echec,
        bool_or(statut = 'bloque') as a_blocage,
        bool_or(etape = 'publication' and statut = 'succes') as a_publie,
        bool_or(statut = 'avertissement') as a_avertissement,
        string_agg(etape, ', ' order by debut)
            filter (where statut in ('echec', 'bloque')) as etapes_en_echec,
        string_agg(etape, ', ' order by debut)
            filter (where statut = 'avertissement') as etapes_en_avertissement,
        max(fin) filter (where etape = 'ingestion') as fin_ingestion,
        max(cast(json_extract_string(details, '$.lignes_nouvelles') as bigint))
            filter (where etape = 'ingestion') as nouvelles_detections,
        max(json_extract_string(details, '$.erreur'))
            filter (where statut in ('echec', 'bloque')) as erreur
    from etapes
    group by run_id

),

controles as (

    select
        run_id,
        count(*) filter (where statut = 'pass') as controles_reussis,
        count(*) filter (where statut = 'warn') as controles_en_alerte,
        count(*) filter (where statut in ('fail', 'error')) as controles_en_echec
    from {{ source('meta', 'resultats_dbt') }}
    where type_noeud in ('test', 'unit_test')
    group by run_id

),

-- Âge de la détection la plus récente au moment de l'ingestion : mesure la fraîcheur réelle
-- des données (délai de FIRMS + heure de passage du pipeline), pas seulement le fait que
-- le pipeline ait tourné.
age as (

    select
        e.run_id,
        max(d.acquis_le_utc) as derniere_detection_utc
    from par_execution as e
    inner join {{ ref('stg_firms__detections') }} as d
        on d.ingere_le <= e.fin_ingestion
    group by e.run_id

)

select
    e.run_id,
    e.debut,
    e.fin,
    cast(date_diff('millisecond', e.debut, e.fin) as double) / 1000 as duree_s,
    case
        when e.a_echec then 'echec'
        when e.a_blocage then 'bloquee'
        when e.a_publie then 'publiee'
        else 'incomplete'
    end as statut,
    e.a_avertissement as avec_avertissement,
    e.etapes_en_echec,
    e.etapes_en_avertissement,
    e.erreur,
    e.nb_etapes,
    e.nouvelles_detections,
    c.controles_reussis,
    c.controles_en_alerte,
    c.controles_en_echec,
    a.derniere_detection_utc,
    round(cast(date_diff('minute', a.derniere_detection_utc, e.fin_ingestion) as double) / 60, 1)
        as age_donnees_h
from par_execution as e
left join controles as c using (run_id)
left join age as a using (run_id)
