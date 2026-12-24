-- Un feu déclaré australien n'est compté qu'une fois, et un délai accompagne chaque feu vu.
{{ config(enabled=(pays() == 'australie')) }}

select feu_id
from {{ ref('fct_feux_declares_au') }}
group by feu_id
having count(*) > 1 or bool_or(est_vu <> (delai_detection_jours is not null))
