-- Jours collectés où le satellite n'a rien envoyé (Australie ; vide en France).
--
-- En Australie, il y a toujours un feu quelque part, même au plus calme de l'année (13
-- détections de jour le 25 décembre 2020) : un jour sans aucune détection de jour est une panne
-- de NOAA-20 ou de la NASA, pas un jour sans feu. De 2018 à 2026 : du 19 au 22 juillet et le
-- 30 septembre 2023, les 4 et 5 février 2024 (rien), le 1er octobre 2023 (la nuit seulement).

{{ config(materialized='table') }}

select jour from ({{ jours_couverts() }}) as collectes
where {% if pays() == 'australie' -%}
    jour not in (
        select cast(acq_date as date) from {{ source('firms', 'firms_detections') }}
        where daynight = 'D'
    )
{%- else -%}
    false
{%- endif %}
