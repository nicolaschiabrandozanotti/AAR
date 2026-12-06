"""Feature flags. Value precedence: code DEFAULTS < flags section of the merged config (see config.py)."""
from . import config

DEFAULTS = {
    "vip_bundle_pricing": False,
    "vip_campaign_stack": True,
    "vip_loyalty_sync": False,
    "vip_marketplace": False,
    "vip_on_cart": False,
    "vip_on_renewal": True,
    "vip_partner_channel": False,
    "vip_subscription_tier": False,
    "vip_support_override": False,
    "vip_wholesale_terms": True,
    "vip_pricing_v2": False,  # experiment, no consumers yet
    "vip_pricing": False,
}


def enabled(name, ctx=None):
    """True if the flag is on. Unknown flags are off."""
    return bool(config.get("flags.%s" % name, DEFAULTS.get(name, False)))
