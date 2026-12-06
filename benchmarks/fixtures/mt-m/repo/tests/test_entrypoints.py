from billing import boot, registry


def setup_module():
    boot.boot()


def test_checkout_partner_is_registered():
    assert "checkout.partner" in registry.ROUTES


def test_on_bundle_b2b_is_registered():
    assert "evt.bundle.b2b" in registry.EVENT_HANDLERS


def test_bundle_kiosk_is_registered():
    assert "bundle.kiosk" in registry.ROUTES


def test_job_job_checkout_api_is_registered():
    assert "job.checkout.api" in registry.JOBS
