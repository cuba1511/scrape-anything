"""El catálogo en la web y en la API (/api/items, /api/items/<id>, /api/sources). Todo de solo lectura."""

from django.core.paginator import EmptyPage, PageNotAnInteger, Paginator
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render

from . import schema, selectors
from .filters import SORT_LABELS, ItemFilters
from .models import Item


def _page(queryset, number, size=selectors.PAGE_SIZE):
    paginator = Paginator(queryset, size)
    try:
        return paginator.page(number)
    except PageNotAnInteger:
        return paginator.page(1)
    except EmptyPage:
        return paginator.page(paginator.num_pages)


def item_list(request):
    filters = ItemFilters.from_query(request.GET)
    page = _page(selectors.search_items(filters), request.GET.get("page", 1))
    cards = [{"item": item, "data": selectors.item_payload(item), "attributes": selectors.card_attributes(item)} for item in page.object_list]
    return render(request, "catalog/list.html", {
        "filters": filters, "page": page, "cards": cards, "options": selectors.filter_options(), "sorts": SORT_LABELS,
        "fields": [spec for spec in schema.FIELDS if spec.filter], "core": schema.CORE_FIELDS,
        "query_without_page": filters.to_query(),
    })


def item_detail(request, pk):
    item = get_object_or_404(Item, pk=pk)
    return render(request, "catalog/detail.html", {
        "item": item, "data": selectors.item_payload(item, detail=True), "attributes": selectors.attribute_rows(item), "core": schema.CORE_FIELDS,
    })


def api_items(request):
    filters = ItemFilters.from_query(request.GET)
    try:
        size = max(1, min(100, int(request.GET.get("page_size", selectors.PAGE_SIZE))))
    except ValueError:
        size = selectors.PAGE_SIZE
    page = _page(selectors.search_items(filters), request.GET.get("page", 1), size)
    return JsonResponse({
        "count": page.paginator.count, "page": page.number, "pages": page.paginator.num_pages,
        "results": [selectors.item_payload(item) for item in page.object_list],
    }, json_dumps_params={"ensure_ascii": False})


def api_item(request, pk):
    item = get_object_or_404(Item, pk=pk)
    return JsonResponse(selectors.item_payload(item, detail=True), json_dumps_params={"ensure_ascii": False})


def api_sources(request):
    from scraper.panel import public_sources

    return JsonResponse({"sources": public_sources()}, json_dumps_params={"ensure_ascii": False})
