-- Couples de blocs voisins dans l'espace et dans le temps (chaque couple dans les deux sens) :
-- deux blocs sont voisins si une maille-jour de l'un est voisine d'une maille-jour de l'autre.
-- Ce sont les liens qui forment les épisodes de feu dans `fct_mailles_jours`.
--
-- On cherche chaque case voisine par égalité (jour, ligne, colonne), et non par des écarts :
-- sur un an d'Australie, 10 s au lieu de 158 s.

{{ config(materialized='table') }}

{%- set v = var('episode_voisinage_mailles') %}
{%- set j = var('episode_ecart_jours') %}

with cases_voisines as (

    select
        n.bloc_id,
        n.date_acquisition + cast(dj.v as integer) as date_acquisition,
        n.ligne + dl.v as ligne,
        n.colonne + dc.v as colonne
    from {{ ref('int_mailles_jours') }} as n
    cross join range(-{{ j }}, {{ j }} + 1) as dj(v)
    cross join range(-{{ v }}, {{ v }} + 1) as dl(v)
    cross join range(-{{ v }}, {{ v }} + 1) as dc(v)

)

select distinct a.bloc_id as depart, b.bloc_id as arrivee
from cases_voisines as a
inner join {{ ref('int_mailles_jours') }} as b using (date_acquisition, ligne, colonne)
where a.bloc_id <> b.bloc_id
