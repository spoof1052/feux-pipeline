-- Couche nettoyée : météo quotidienne au centre de chaque département de métropole
-- (Open-Meteo, réanalyse ERA5). Jour en UTC, comme les détections FIRMS.

select
    code_departement,
    jour,
    latitude,
    longitude,
    temperature_max_c,
    precipitation_mm,
    vent_max_kmh,
    humidite_min_pct,
    evapotranspiration_mm,
    deficit_vapeur_max_kpa
from {{ source('meteo', 'meteo_jour') }}
