"""Apply the network deny guard to Python children spawned by the suite."""
import os

if os.environ.get("NOVA_TEST_NETWORK_GUARD") == "1":
    from nova_test_safety import install
    install()
