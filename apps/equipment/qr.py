import segno
from django.conf import settings


def qr_data_uri(equipment, scale=6):
    url = f"{settings.SITE_URL}{equipment.get_absolute_url()}"
    return segno.make(url, error="m", micro=False).svg_data_uri(scale=scale, border=1)
