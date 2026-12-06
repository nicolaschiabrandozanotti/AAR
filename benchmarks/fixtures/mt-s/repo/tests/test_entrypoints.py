from billing import boot, registry


def setup_module():
    boot.boot()


def test_reprice_pos_is_registered():
    assert "reprice.pos" in registry.ROUTES
