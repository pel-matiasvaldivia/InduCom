from django.conf import settings
from django.http import HttpResponse
from django.template.loader import render_to_string


def pdf_response(template, context, filename):
    # Carga diferida: sólo se necesita al emitir un PDF
    from weasyprint import HTML
    from weasyprint.urls import URLFetcher

    from .models import Company

    html = render_to_string(template, {"company": Company.get(), "site_url": settings.SITE_URL, **context})
    # Sólo recursos incrustados: un documento nunca dispara pedidos externos
    fetcher = URLFetcher(allowed_protocols=["data"])
    response = HttpResponse(HTML(string=html, url_fetcher=fetcher).write_pdf(), content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="{filename}.pdf"'
    return response
