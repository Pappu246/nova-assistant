"""Test double for ``keyring.backends.SecretService``."""


class Keyring:
    @property
    def name(self):
        return "SecretService Keyring (TEST DOUBLE)"

    @property
    def priority(self):
        return 5

    def set_password(self, service, username, password):
        raise RuntimeError("no secret service on this host")

    def get_password(self, service, username):
        raise RuntimeError("no secret service on this host")

    def delete_password(self, service, username):
        raise RuntimeError("no secret service on this host")
