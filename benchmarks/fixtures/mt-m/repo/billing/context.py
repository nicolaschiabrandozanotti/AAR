from .models import Ctx


def context_from_request(request):
    h = request.headers
    return Ctx(customer_id=h.get("X-Customer", ""), plan=h.get("X-Plan", "basic"), region=h.get("X-Region", "US"), channel=h.get("X-Channel", "web"))


def context_from_event(event):
    return Ctx(**{k: event.get(k) for k in ("customer_id", "plan", "region", "channel") if event.get(k)})


def context_for_customer(customer, channel):
    return Ctx(customer_id=customer.id, plan=customer.plan, region=customer.region, channel=channel)
