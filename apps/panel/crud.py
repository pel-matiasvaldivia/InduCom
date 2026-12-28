"""Listados, altas, ediciones y bajas genéricas del panel."""

from dataclasses import dataclass
from typing import Callable

from django.contrib import messages
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import ProtectedError, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path, reverse
from django.views.decorators.http import require_POST

from apps.core.access import OFFICE, TEAM, team


@dataclass
class Section:
    key: str  # prefijo de los nombres de URL
    slug: str
    model: type
    title: str
    columns: list  # (encabezado, atributo | función, formato: text|call|money|qty|badge|date|datetime)
    form: type = None
    search: tuple = ()
    filters: tuple = ()  # campos con choices
    related: tuple = ()
    roles: tuple = TEAM
    write_roles: tuple = OFFICE
    new_label: str = "Nuevo"
    detail: bool = False
    deletable: bool = False
    can_create: bool = True
    base: Callable = None  # queryset inicial
    extra_filter: Callable = None  # (request, queryset) -> queryset
    after_save: Callable = None  # (request, objeto, creado)
    toggles: tuple = ()  # (parámetro, etiqueta)
    custom: bool = False  # el alta y la edición son vistas propias en views.py
    hint: str = ""

    def queryset(self):
        qs = self.base() if self.base else self.model.objects.all()
        return qs.select_related(*self.related) if self.related else qs

    # --- vistas ---
    def list_view(self, request):
        qs = self.queryset()
        term = request.GET.get("q", "").strip()
        if term and self.search:
            condition = Q()
            for name in self.search:
                condition |= Q(**{f"{name}__icontains": term})
            qs = qs.filter(condition)
        filters = []
        for name in self.filters:
            model_field = self.model._meta.get_field(name)
            value = request.GET.get(name, "")
            if value in dict(model_field.choices):
                qs = qs.filter(**{name: value})
            filters.append((name, model_field.verbose_name, model_field.choices, value))
        if self.extra_filter:
            qs = self.extra_filter(request, qs)
        page = Paginator(qs, 40).get_page(request.GET.get("page"))
        writable = request.user.role in self.write_roles
        rows = [self._row(obj, writable) for obj in page]
        return render(request, "panel/list.html", {
            "section": self, "page": page, "rows": rows, "term": term, "filters": filters,
            "toggles": [(k, label, request.GET.get(k) == "1") for k, label in self.toggles],
            "create_url": reverse(f"panel:{self.key}_create") if writable and self.can_create and (self.form or self.custom) else "",
        })

    def _row(self, obj, writable):
        cells = []
        for header, source, kind in self.columns:
            value = source(obj) if callable(source) else getattr(obj, source)
            if kind == "call":
                value = value()
            text = value
            if kind == "badge":
                label = getattr(obj, f"get_{source}_display", None) if isinstance(source, str) else None
                value, text = (value, label()) if label else (value or ("", ""))
            cells.append({"header": header, "value": value, "text": text, "kind": kind})
        if self.detail:
            url = reverse(f"panel:{self.key}_detail", args=[obj.pk])
        else:
            url = reverse(f"panel:{self.key}_edit", args=[obj.pk]) if writable and (self.form or self.custom) else ""
        return {"url": url, "cells": cells}

    def form_view(self, request, pk=None):
        obj = get_object_or_404(self.model, pk=pk) if pk else None
        form = self.form(request.POST or None, request.FILES or None, instance=obj)
        if request.method == "POST" and form.is_valid():
            with transaction.atomic():
                saved = form.save()
                if self.after_save:
                    self.after_save(request, saved, obj is None)
            messages.success(request, "Cambios guardados.")
            return redirect(self.home(saved))
        return render(request, "panel/form.html", {
            "form": form, "object": obj, "title": f"Editar {obj}" if obj else self.new_label,
            "back": self.home(obj) if obj else reverse(f"panel:{self.key}_list"),
            "delete_url": reverse(f"panel:{self.key}_delete", args=[pk]) if obj and self.deletable else "",
        })

    def delete_view(self, request, pk):
        obj = get_object_or_404(self.model, pk=pk)
        try:
            obj.delete()
        except ProtectedError:
            messages.error(request, f"No se puede eliminar «{obj}» porque está en uso.")
            return redirect(self.home(obj))
        messages.success(request, "Registro eliminado.")
        return redirect(f"panel:{self.key}_list")

    def home(self, obj):
        if self.detail:
            return reverse(f"panel:{self.key}_detail", args=[obj.pk])
        return reverse(f"panel:{self.key}_list")

    def urls(self):
        yield path(f"{self.slug}/", team(*self.roles)(self.list_view), name=f"{self.key}_list")
        if self.form:
            write = team(*self.write_roles)
            if self.can_create:
                yield path(f"{self.slug}/nuevo/", write(self.form_view), name=f"{self.key}_create")
            yield path(f"{self.slug}/<int:pk>/editar/", write(self.form_view), name=f"{self.key}_edit")
            if self.deletable:
                yield path(
                    f"{self.slug}/<int:pk>/eliminar/", write(require_POST(self.delete_view)), name=f"{self.key}_delete"
                )
