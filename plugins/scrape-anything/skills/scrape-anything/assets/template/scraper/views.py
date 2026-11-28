"""Panel del motor (/panel/, solo personal) y /healthz."""

from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.db import DatabaseError, transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from catalog.models import Item

from . import crawl, panel
from .models import ScrapeRun, Source


@staff_member_required
def dashboard(request):
    return render(request, "scraper/panel.html", {
        "sources": panel.source_rows(), "runs": panel.recent_runs(), "totals": panel.totals(), "status": panel.engine_status(),
    })


@staff_member_required
@require_POST
def trigger(request, slug):
    source = get_object_or_404(Source, slug=slug)
    requested = ScrapeRun.Trigger.BACKFILL if request.POST.get("backfill") else ScrapeRun.Trigger.WEB
    try:
        run, created = crawl.request_run(source, crawl.trigger_for(source, requested), f"panel: {request.user.get_username()}")
    except crawl.RunNotAllowed as exc:
        messages.warning(request, str(exc))
        return redirect("scraper:dashboard")
    if created or run.status == ScrapeRun.Status.QUEUED:
        transaction.on_commit(lambda: crawl.dispatch(run))
    messages.success(request, f"{source.name}: rastreo {run.pk} {'en cola' if created else 'ya estaba en marcha'}.")
    return redirect("scraper:dashboard")


@staff_member_required
@require_POST
def toggle(request, slug):
    source = get_object_or_404(Source, slug=slug)
    source.enabled = not source.enabled
    if source.enabled:
        source.paused_until = None
        source.pause_reason = ""
    source.save()
    messages.success(request, f"{source.name} {'activada' if source.enabled else 'apagada'}.")
    return redirect("scraper:dashboard")


@staff_member_required
@require_POST
def unpause(request, slug):
    Source.objects.filter(slug=slug).update(paused_until=None, pause_reason="")
    messages.success(request, "Pausa quitada. Si la fuente vuelve a decir que no, se pausará otra vez.")
    return redirect("scraper:dashboard")


@staff_member_required
@require_POST
def pause_all(request):
    paused = not crawl.is_paused()
    crawl.set_paused(paused, request.user.get_username())
    messages.success(request, "Rastreo en pausa: no se lanza nada nuevo." if paused else "Rastreo reanudado.")
    return redirect("scraper:dashboard")


def healthz(request):
    """Para el balanceador o un monitor: 200 si la BD responde."""
    try:
        active = Item.objects.filter(is_active=True).count()
        last = ScrapeRun.objects.filter(status=ScrapeRun.Status.SUCCESS).order_by("-finished_at").values_list("finished_at", flat=True).first()
    except DatabaseError:
        return JsonResponse({"ok": False, "db": "error"}, status=503)
    return JsonResponse({"ok": True, "db": "ok", "active_items": active, "last_success": last.isoformat() if last else None,
                         "crawl_enabled": crawl.is_automatic()})
