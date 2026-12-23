"""Load from a Wi-Fi client"""

# Run with `make load`. It uploads up to a few GB from the client.

import pytest

pytestmark = pytest.mark.load

CLIENT_IS_HERE_MB = 100  # the stations sent this much during the load, so it did come through this device


def test_nss_takes_every_connection_of_a_loaded_client(settings, client_load, report):
    """The NSS refuses no connection while a client opens hundreds of them"""
    load = client_load()
    assert not load["refused"], f"{load['refused']} refused, {load['offered']} offered"
    if load["offered"] < settings["load_min_connections"]:
        said = f"only {load['offered']} connections were offered to the NSS for {load['uploads']} uploads"
        assert load["received_mb"] < CLIENT_IS_HERE_MB, f"{said}, yet {load['received_mb']} MB came in over Wi-Fi"
        pytest.skip(f"{said}: is the client on this device?")
    assert load["succeeded"], f"none of {load['uploads']} uploads finished; does load_url answer?"
    report.note(f"{load['offered']} connections, none refused; "
                f"{load['succeeded']} of {load['uploads']} uploads done")
