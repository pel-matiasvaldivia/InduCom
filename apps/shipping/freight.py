"""Distancia desde el taller y costo estimado del flete."""

import urllib.parse
from dataclasses import dataclass
from decimal import Decimal

from apps.core import geo
from apps.core.models import Company, cents

VAT = Decimal("21.00")


@dataclass
class Freight:
    place: str
    km: int
    measured: bool  # kilometraje por ruta cargado a mano
    cost: Decimal | None  # neto, por tramo
    route: str

    @property
    def total(self):
        return None if self.cost is None else cents(self.cost * (1 + VAT / 100))

    @property
    def label(self):
        return f"Flete {self.place} ({self.km} km)"


def _point(place):
    if place.latitude is None and place.city:
        point = geo.locate_city(place.city, place.province)
        if point:
            place.latitude, place.longitude = point
            type(place).objects.filter(pk=place.pk).update(latitude=point[0], longitude=point[1])
    return None if place.latitude is None else (place.latitude, place.longitude)


def cost_for(km, company):
    if company.freight_km is None:
        return None
    return cents(max((company.freight_base or 0) + company.freight_km * km, company.freight_min or 0))


def estimate(customer, site=None):
    """Flete de un tramo entre el taller y la planta (o el domicilio del cliente). None si no hay datos."""
    company = Company.get()
    for place in (site, customer):
        if place is None:
            continue
        point = _point(place)
        measured = place.road_km is not None
        if measured:
            km = place.road_km
        elif point and company.latitude is not None:
            km = round(geo.straight_km((company.latitude, company.longitude), point) * geo.ROAD_FACTOR)
        else:
            continue
        origin = company.google_place or company.address or f"{company.latitude},{company.longitude}"
        address = ", ".join(p for p in (place.address, place.city, place.province) if p)
        target = address if place.address or not point else f"{point[0]},{point[1]}"
        route = "https://www.google.com/maps/dir/?" + urllib.parse.urlencode({"api": 1, "origin": origin, "destination": target})
        return Freight(place.city or str(place), km, measured, cost_for(km, company), route)
    return None
