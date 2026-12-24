{#
  Capteur muet : un capteur interrogé avec succès qui ne renvoie plus aucune détection,
  alors que les autres capteurs en voient beaucoup sur la même période.

  C'est le cas vécu à l'étape 2 : VIIRS S-NPP a cessé d'être produit sans que l'API renvoie
  d'erreur. Une seule journée sans détection est normale (hiver, petite zone) ; ce test ne
  regarde donc que les `jours` derniers jours couverts par l'ingestion, et seulement si les
  autres capteurs ont vu au moins `min_autres` détections pendant ce temps.

  `capteurs` (motif LIKE) limite le contrôle à certains capteurs, par exemple 'VIIRS%'.

  S'applique à la source des détections ; lit aussi l'historique des fenêtres d'ingestion.
#}
{% test capteur_muet(model, jours, min_autres, capteurs='%') %}

with fenetres as (
    select source, window_end
    from {{ source('meta', 'ingestion_windows') }}
    where status = 'success'
),

fin as (
    select max(window_end) as derniere_date from fenetres
),

-- Capteurs interrogés lors de la dernière ingestion terminée : un capteur retiré de la
-- configuration (comme S-NPP) ne doit plus déclencher d'alerte.
derniere_execution as (
    select run_id
    from {{ source('meta', 'ingestion_runs') }}
    where status in ('success', 'partial') and {{ est_ingestion_quotidienne() }}
    order by started_at desc
    limit 1
),

interroges as (
    select distinct w.source
    from {{ source('meta', 'ingestion_windows') }} as w
    inner join derniere_execution using (run_id)
    where w.status = 'success'
),

detections as (
    select d.source, count(*) as nb
    from {{ model }} as d, fin
    where try_cast(d.acq_date as date) > fin.derniere_date - {{ jours }}
    group by d.source
),

bilan as (
    select
        i.source,
        coalesce(d.nb, 0) as nb_detections,
        (select coalesce(sum(nb), 0) from detections where source <> i.source) as nb_autres
    from interroges as i
    left join detections as d using (source)
)

select *
from bilan
where nb_detections = 0 and nb_autres >= {{ min_autres }} and source like '{{ capteurs }}'

{% endtest %}
