from billing import boot, registry


def setup_module():
    boot.boot()


def test_renewal_kiosk_is_registered():
    assert "renewal.kiosk" in registry.ROUTES


def test_on_reprice_support_is_registered():
    assert "evt.reprice.support" in registry.EVENT_HANDLERS


def test_quote_reseller_is_registered():
    assert "quote.reseller" in registry.ROUTES


def test_job_job_checkout_web_is_registered():
    assert "job.checkout.web" in registry.JOBS


def test_addon_campaign_is_registered():
    assert "addon.campaign" in registry.ROUTES


def test_on_reorder_kiosk_is_registered():
    assert "evt.reorder.kiosk" in registry.EVENT_HANDLERS


def test_reprice_mobile_is_registered():
    assert "reprice.mobile" in registry.ROUTES


def test_job_job_renewal_reseller_is_registered():
    assert "job.renewal.reseller" in registry.JOBS
